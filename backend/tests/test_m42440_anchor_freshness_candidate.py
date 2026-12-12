"""M42440 tests of two-key challenge and monotonic in-memory anchor state."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier
from uuid import uuid4

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding,PublicFormat
from app.m42430_security_evidence_candidate import (
    Scope,Event,SignedAnchor,EvidenceDenied,snapshot,anchor_message,
)
from app.m42440_anchor_freshness_candidate import (
    FreshnessVerifier,TTL_NS,Challenge,witness_message,anchor_digest,
)


def public(k):
    return k.public_key().public_bytes(Encoding.Raw,PublicFormat.Raw)


def signed(k,scope,rows):
    a=snapshot(scope,rows)
    return SignedAnchor(a,k.sign(anchor_message(a)))


@pytest.fixture
def data():
    scope=Scope(uuid4(),"tenant",uuid4())
    a,w=Ed25519PrivateKey.generate(),Ed25519PrivateKey.generate()
    rows=(Event(1,100),Event(2,101),Event(3,102))
    old=signed(a,scope,rows[:1])
    new=signed(a,scope,rows)
    tick=[100]
    v=FreshnessVerifier(scope,public(a),public(w),old,clock=lambda:tick[0])
    return scope,a,w,rows,old,new,tick,v


def attest(w,c,new):
    return w.sign(witness_message(c,new))


def test_extension_and_same_checkpoint(data):
    scope,a,w,rows,old,new,tick,v=data
    c=v.begin()
    assert c.previous_digest==anchor_digest(old)
    assert v.accept(c,rows,new,attest(w,c,new))==new.anchor
    assert v.latest()==new
    c2=v.begin()
    assert c2!=c and c2.previous_digest==anchor_digest(new)
    assert v.accept(c2,rows,new,attest(w,c2,new))==new.anchor


def test_old_response_cannot_replay(data):
    scope,a,w,rows,old,new,tick,v=data
    c=v.begin(); sig=attest(w,c,new)
    v.accept(c,rows,new,sig)
    fresh=v.begin()
    with pytest.raises(EvidenceDenied,match="CHALLENGE"):
        v.accept(c,rows,new,sig)
    with pytest.raises(EvidenceDenied,match="WITNESS"):
        v.accept(fresh,rows,new,sig)
    assert v.latest()==new
    with pytest.raises(EvidenceDenied,match="CHALLENGE"):
        v.accept(fresh,rows,new,attest(w,fresh,new))


def test_fresh_signature_cannot_rollback(data):
    scope,a,w,rows,old,new,tick,v=data
    c=v.begin();v.accept(c,rows,new,attest(w,c,new))
    c=v.begin()
    with pytest.raises(EvidenceDenied,match="ROLLBACK"):
        v.accept(c,rows[:1],old,attest(w,c,old))
    assert v.latest()==new


@pytest.mark.parametrize("mutation",["nonce","previous","current","witness_key","anchor_key",
                                    "scope","prefix","tail","signature"])
def test_binding_and_failed_proof(data,mutation):
    scope,a,w,rows,old,new,tick,v=data
    c=v.begin();sig=attest(w,c,new)
    supplied=c
    if mutation=="nonce": supplied=replace(c,nonce=bytes(32))
    elif mutation=="previous": supplied=replace(c,previous_digest=bytes(32))
    elif mutation=="current": new=signed(a,scope,rows[:2]);rows=rows[:2]
    elif mutation=="witness_key": sig=attest(a,c,new)
    elif mutation=="anchor_key":
        new=signed(w,scope,rows);sig=attest(w,c,new)
    elif mutation=="scope":
        new=signed(a,replace(scope,object_id=uuid4()),rows);sig=attest(w,c,new)
    elif mutation=="prefix": rows=(Event(1,900),*rows[1:]);new=signed(a,scope,rows);sig=attest(w,c,new)
    elif mutation=="tail": rows=(*rows[:2],Event(3,999))
    else: sig=bytes(64)
    with pytest.raises(EvidenceDenied):
        v.accept(supplied,rows,new,sig)
    assert v.latest()==old


@pytest.mark.parametrize("offset",[TTL_NS,TTL_NS+1])
def test_expired_at_boundary(data,offset):
    scope,a,w,rows,old,new,tick,v=data
    c=v.begin();tick[0]+=offset
    with pytest.raises(EvidenceDenied,match="EXPIRED"):
        v.accept(c,rows,new,attest(w,c,new))
    assert v.latest()==old
    c2=v.begin()
    assert v.accept(c2,rows,new,attest(w,c2,new))==new.anchor


def test_clock_rollback_invalidates_pending(data):
    scope,a,w,rows,old,new,tick,v=data
    c=v.begin();tick[0]-=1
    with pytest.raises(EvidenceDenied,match="CLOCK"):
        v.accept(c,rows,new,attest(w,c,new))
    tick[0]+=1
    with pytest.raises(EvidenceDenied,match="CHALLENGE"):
        v.accept(c,rows,new,attest(w,c,new))
    assert v.latest()==old


def test_one_pending_and_replacement(data):
    scope,a,w,rows,old,new,tick,v=data
    c=v.begin()
    with pytest.raises(EvidenceDenied,match="PENDING"):v.begin()
    tick[0]+=TTL_NS
    fresh=v.begin()
    assert fresh!=c
    with pytest.raises(EvidenceDenied,match="CHALLENGE"):
        v.accept(c,rows,new,attest(w,c,new))
    assert v.accept(fresh,rows,new,attest(w,fresh,new))==new.anchor


def test_key_separation_and_invalid_bootstrap(data):
    scope,a,w,rows,old,new,tick,v=data
    with pytest.raises(EvidenceDenied,match="KEY_SEPARATION"):
        FreshnessVerifier(scope,public(a),public(a),old)
    with pytest.raises(EvidenceDenied,match="SIGNATURE"):
        FreshnessVerifier(scope,public(w),public(a),old)
    with pytest.raises(EvidenceDenied,match="SCOPE"):
        FreshnessVerifier(replace(scope,object_id=uuid4()),public(a),public(w),old)


def test_concurrent_accept_one_success(data):
    scope,a,w,rows,old,new,tick,v=data
    c=v.begin();sig=attest(w,c,new)
    barrier=Barrier(4,timeout=10)
    def work(_):
        barrier.wait()
        try:return v.accept(c,rows,new,sig)
        except EvidenceDenied:return None
    with ThreadPoolExecutor(max_workers=4) as pool:
        result=list(pool.map(work,range(4)))
    assert result.count(None)==3 and v.latest()==new


def test_restart_requires_independently_pinned_latest(data):
    scope,a,w,rows,old,new,tick,v=data
    c=v.begin();v.accept(c,rows,new,attest(w,c,new))
    restarted=FreshnessVerifier(scope,public(a),public(w),v.latest(),clock=lambda:tick[0])
    c=restarted.begin()
    with pytest.raises(EvidenceDenied,match="ROLLBACK"):
        restarted.accept(c,rows[:1],old,attest(w,c,old))
    assert restarted.latest()==new


def test_deadline_checked_after_verification(data):
    scope,a,w,rows,old,new,tick,v=data
    times=iter((100,101,100+TTL_NS))
    v=FreshnessVerifier(scope,public(a),public(w),old,clock=lambda:next(times))
    c=v.begin()
    with pytest.raises(EvidenceDenied,match="EXPIRED"):
        v.accept(c,rows,new,attest(w,c,new))
    assert v.latest()==old
