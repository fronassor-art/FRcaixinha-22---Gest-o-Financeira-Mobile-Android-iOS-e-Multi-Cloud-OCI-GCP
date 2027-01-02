"""M42400 process-local admission and raw ASGI abuse boundary."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from app import m42400_http_admission_candidate as m


@pytest.fixture(autouse=True)
def gate(monkeypatch):
    for k,v in {"GITHUB_ACTIONS":"true","FRCAIXINHA_CI_ISOLATED":"1",
                "CI_M42390_HTTP":"1","CI_M42370_DISPOSABLE":"1",
                "PIX_REAL":"OFF","PAGAMENTOS_REAIS":"OFF","ATIVACAO_REAL":"OFF"}.items():
        monkeypatch.setenv(k,v)


@pytest.mark.parametrize("lane",list(m.LIMITS))
def test_rolling_window(lane):
    now=[0]
    a=m.Admission(lambda:now[0])
    cap,_=m.LIMITS[lane]
    for _ in range(cap):
        assert a.acquire(lane)
        a.release(lane)
    assert not a.acquire(lane)
    now[0]=m.WINDOW_NS-1
    assert not a.acquire(lane)
    now[0]+=1
    assert a.acquire(lane)
    a.release(lane)
    assert len(a.history[lane])==1


@pytest.mark.parametrize("lane",list(m.LIMITS))
def test_concurrent_bound(lane):
    a=m.Admission(lambda:0)
    _,cap=m.LIMITS[lane]
    n=cap+6
    start=Barrier(n,timeout=5)
    finish=Barrier(n,timeout=5)
    def work(_):
        start.wait()
        admitted=a.acquire(lane)
        finish.wait()
        if admitted:
            a.release(lane)
        return admitted
    with ThreadPoolExecutor(max_workers=n) as pool:
        assert sum(pool.map(work,range(n)))==cap
    assert a.active[lane]==0


def test_rollback_clock_and_unknown_lane():
    now=[10]
    a=m.Admission(lambda:now[0])
    assert a.acquire("login")
    a.release("login")
    now[0]=9
    assert not a.acquire("logout")
    assert not a.acquire("arbitrary")
    now[0]=10
    assert a.acquire("logout")
    a.release("logout")
    assert set(a.history)==set(m.LIMITS)


def test_reserved_logout():
    a=m.Admission(lambda:0)
    for lane in ("challenge","login","context","other"):
        for _ in range(m.LIMITS[lane][1]):
            assert a.acquire(lane)
        assert not a.acquire(lane)
    assert a.acquire("logout")
    a.release("logout")


def scope(path="/ci/m42390/login", method="POST", headers=()):
    return {"type":"http","method":method,"path":path,"headers":list(headers)}


async def invoke(wrapper, events, sc=None):
    sent=[]
    queue=iter(events)
    async def receive():
        return next(queue)
    async def send(event):
        sent.append(event)
    await wrapper(sc or scope(),receive,send)
    return sent


def status(sent):
    return next(e["status"] for e in sent if e["type"]=="http.response.start")


def event(body=b"",more=False):
    return {"type":"http.request","body":body,"more_body":more}


async def downstream(sc,receive,send):
    msg=await receive()
    await send({"type":"http.response.start","status":200,"headers":[]})
    await send({"type":"http.response.body","body":msg["body"]})


@pytest.mark.parametrize("parts",[[b"abc"],[b"a",b"b",b"c"],[b"x"*4096]])
def test_replay_exact_body(parts):
    a=m.Admission(lambda:0)
    wrapped=m.BoundedHTTP(downstream,a)
    out=asyncio.run(invoke(wrapped,[event(p,i<len(parts)-1) for i,p in enumerate(parts)]))
    assert status(out)==200 and out[-1]["body"]==b"".join(parts)
    assert a.active["login"]==0


@pytest.mark.parametrize("events",[
    [event(b"x"*4097)],
    [event(b"x"*4096,True),event(b"y")],
    [{"type":"unexpected"}],
])
def test_bad_body_no_downstream(events):
    async def forbidden(*args):
        pytest.fail("downstream reached")
    a=m.Admission(lambda:0)
    out=asyncio.run(invoke(m.BoundedHTTP(forbidden,a),events))
    assert status(out)==400 and a.active["login"]==0


def test_disconnect_releases():
    async def forbidden(*args):
        pytest.fail("downstream reached")
    a=m.Admission(lambda:0)
    assert asyncio.run(invoke(m.BoundedHTTP(forbidden,a),[{"type":"http.disconnect"}]))==[]
    assert a.active["login"]==0


def test_body_deadline(monkeypatch):
    monkeypatch.setattr(m,"BODY_SECONDS",0.02)
    a=m.Admission(lambda:0)
    async def forbidden(*args):
        pytest.fail("downstream reached")
    async def run():
        sent=[]
        async def slow():
            await asyncio.sleep(1)
            return event()
        async def send(e):
            sent.append(e)
        await m.BoundedHTTP(forbidden,a)(scope(),slow,send)
        return sent
    out=asyncio.run(run())
    assert status(out)==408 and a.active["login"]==0


def test_total_deadline_not_per_chunk(monkeypatch):
    monkeypatch.setattr(m,"BODY_SECONDS",0.05)
    async def run():
        sent=[]
        async def slow():
            await asyncio.sleep(0.02)
            return event(b"x",True)
        async def send(e):
            sent.append(e)
        await m.BoundedHTTP(downstream)(scope(),slow,send)
        return sent
    assert status(asyncio.run(run()))==408


def test_downstream_exception_releases():
    a=m.Admission(lambda:0)
    async def broken(*args):
        raise RuntimeError("synthetic")
    with pytest.raises(RuntimeError,match="synthetic"):
        asyncio.run(invoke(m.BoundedHTTP(broken,a),[event()]))
    assert a.active["login"]==0


def test_gate_before_admission(monkeypatch):
    a=m.Admission(lambda:0)
    monkeypatch.setenv("PIX_REAL","ON")
    out=asyncio.run(invoke(m.BoundedHTTP(downstream,a),[]))
    assert status(out)==503 and len(a.history["login"])==0


def test_forwarded_and_actor_values_do_not_expand_quota():
    a=m.Admission(lambda:0)
    wrapper=m.BoundedHTTP(downstream,a)
    for i in range(m.LIMITS["login"][0]):
        sc=scope(headers=[(b"x-forwarded-for",str(i).encode())])
        assert status(asyncio.run(invoke(wrapper,[event(str(i).encode())],sc)))==200
    out=asyncio.run(invoke(wrapper,[],scope(headers=[(b"x-forwarded-for",b"new")])))
    assert status(out)==429
    headers=dict(out[0]["headers"])
    assert headers[b"retry-after"]==b"10" and headers[b"cache-control"]==b"no-store"


def test_unknown_paths_and_methods_share_bounded_lane():
    a=m.Admission(lambda:0)
    wrapper=m.BoundedHTTP(downstream,a)
    for i in range(m.LIMITS["other"][0]):
        assert status(asyncio.run(invoke(wrapper,[event()],scope("/random/"+str(i)))))==200
    assert status(asyncio.run(invoke(wrapper,[],scope(method="GET"))))==429
    assert status(asyncio.run(invoke(wrapper,[event()],scope())))==200


def test_inflight_slot_held_until_downstream_returns():
    async def run():
        a=m.Admission(lambda:0)
        entered=asyncio.Event()
        release=asyncio.Event()
        async def pending(sc,receive,send):
            entered.set()
            await release.wait()
            await downstream(sc,receive,send)
        wrapper=m.BoundedHTTP(pending,a)
        first=asyncio.create_task(invoke(wrapper,[event()]))
        await entered.wait()
        second=asyncio.create_task(invoke(wrapper,[event()]))
        while a.active["login"]!=2:
            await asyncio.sleep(0)
        assert status(await invoke(wrapper,[]))==429
        release.set()
        assert status(await first)==status(await second)==200
        assert a.active["login"]==0
    asyncio.run(run())
