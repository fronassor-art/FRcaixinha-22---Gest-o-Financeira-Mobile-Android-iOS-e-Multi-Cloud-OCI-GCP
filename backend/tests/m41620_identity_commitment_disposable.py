"""M41620: ephemeral commitment authority, existing disposable CI only."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from hashlib import sha256
import hmac
import json
import os
import secrets
import socket
import subprocess
import sys
from threading import Lock
from time import monotonic, time
from uuid import UUID, uuid4

from m41240_target_signer_disposable import (
    GATE, HEX, VXID, MAX_FRAME, TIMEOUT, allowed, process_credentials, receive_frame,
)
from m41610_identity_authorization_disposable import V2, V3

V4="m40700.issue_bound_v4(text,uuid,uuid,bigint,text,uuid,text,bigint,text,uuid,text)"
LIMIT=128
FIELDS=("digest","session","tenant","nonce","expiry","scope","user","role","generation")


class AuthorityClock:
    """Nondecreasing effective wall time that continues advancing after rollback."""
    def __init__(self, wall=time, steady=monotonic):
        self.wall, self.steady = wall, steady
        self.last_wall, self.last_steady = wall(), steady()

    def now(self):
        current = self.steady()
        if current < self.last_steady:
            raise RuntimeError("M42531_MONOTONIC_CLOCK")
        self.last_wall = max(self.wall(), self.last_wall + current - self.last_steady)
        self.last_steady = current
        return self.last_wall


def strict_packet(raw):
    """Reject duplicate keys at every level and non-finite JSON constants."""
    def pairs(values):
        result = {}
        for key, value in values:
            if key in result:
                raise ValueError("M42531_DUPLICATE_FIELD")
            result[key] = value
        return result

    def invalid_constant(value):
        raise ValueError("M42531_NONFINITE_JSON")

    return json.loads(raw, object_pairs_hook=pairs, parse_constant=invalid_constant)


def message(p, *, now=None):
    now = int(time() if now is None else now)
    if type(p) is not dict or set(p)!=set(FIELDS):
        raise ValueError("M41620_FIELDS")
    for name in ("session","tenant","nonce","user"):
        if type(p[name]) is not str or str(UUID(p[name]))!=p[name] or UUID(p[name]).int==0:
            raise ValueError("M41620_UUID")
    if (type(p["digest"]) is not str or not HEX.fullmatch(p["digest"])
            or p["scope"]!="READ_ENTRIES" or p["role"]!="TENANT_ADMIN"
            or type(p["generation"]) is not int or not 0<=p["generation"]<2**63
            or type(p["expiry"]) is not int or not now<p["expiry"]<=now+30):
        raise ValueError("M41620_SCOPE")
    return ("FRF-M41620|v1|"+"|".join(str(p[k]) for k in FIELDS)).encode("ascii")


def commitment(p,token,*,now=None):
    if type(token) is not str or not HEX.fullmatch(token):
        raise ValueError("M41620_TOKEN")
    return sha256(message(p,now=now)+b"|"+token.encode("ascii")).hexdigest()


def target_enrollment(session_digest, target, challenge, challenge_key):
    """CI bootstrap only. The authority never returns its challenge key."""
    pid,vxid,started=target
    if not isinstance(started,datetime) or started.utcoffset() is None:
        raise ValueError("M42530_TARGET")
    delta=started-datetime(1970,1,1,tzinfo=timezone.utc)
    return dict(session_digest=session_digest,pid=pid,vxid=vxid,
                micros=(delta.days*86400+delta.seconds)*1000000+delta.microseconds,
                challenge=challenge,key=challenge_key.hex())


def verify_target(p,target,*,now=None):
    """Authenticate the actual pre-ticket SQL challenge inside the authority."""
    if type(target) is not dict or set(target)!={"session_digest","pid","vxid","micros","challenge","key"}:
        raise ValueError("M42530_TARGET")
    digest,pid,vxid,micros,challenge,key=(target[k] for k in
        ("session_digest","pid","vxid","micros","challenge","key"))
    if (any(type(v) is not str or not HEX.fullmatch(v) for v in (digest,challenge,key))
            or type(pid) is not int or not 0<pid<=2147483647
            or type(vxid) is not str or len(vxid)>32 or not VXID.fullmatch(vxid)
            or type(micros) is not int or not 0<micros<2**63):
        raise ValueError("M42530_TARGET")
    now=int((time() if now is None else now)*1000000)
    if not now-30_000_000<=micros<=now:
        raise ValueError("M42530_TARGET_EXPIRED")
    seed=sha256(("FRF-M41630-SEED|v1|"+p["nonce"]).encode("ascii")).hexdigest()
    sql_message=f"FRF-M41260|v1|{sha256(seed.encode('ascii')).hexdigest()}|{p['tenant']}|{pid}|{vxid}|{micros}"
    expected=hmac.new(bytes.fromhex(key),sql_message.encode("ascii"),sha256).hexdigest()
    bound=sha256(f"FRF-M41630|v1|{digest}|{challenge}".encode("ascii")).hexdigest()
    if not hmac.compare_digest(expected,challenge) or not hmac.compare_digest(bound,p["digest"]):
        raise ValueError("M42530_TARGET_DENIED")


def worker(parent_pid,fd):
    if (not allowed() or os.getppid()!=parent_pid or parent_pid<=1
            or set(os.environ)-(set(GATE)|{"PYTHONDONTWRITEBYTECODE","LC_CTYPE"})):
        return 2
    expected=process_credentials(parent_pid)
    with socket.socket(fileno=fd) as ch:
        if ch.family!=socket.AF_UNIX or ch.getsockopt(socket.SOL_SOCKET,socket.SO_TYPE)!=socket.SOCK_SEQPACKET:
            return 2
        ch.setsockopt(socket.SOL_SOCKET,socket.SO_PASSCRED,1)
        raw,cred=receive_frame(ch,MAX_FRAME)
        if cred!=expected:
            return 2
        try:
            bootstrap=strict_packet(raw)
            if type(bootstrap) is not dict or set(bootstrap)!={"identity","target"}:
                return 2
            frozen=bootstrap["identity"]
            target=bootstrap["target"]
        except (ValueError,TypeError):
            return 2
        if type(frozen) is not dict or set(frozen)!=(set(FIELDS)-{"nonce","expiry"}):
            return 2
        pending={}
        seen=set()
        clock=AuthorityClock()
        ch.sendall(b"READY")
        while os.getppid()==parent_pid:
            raw,cred=receive_frame(ch,MAX_FRAME)
            if not raw:
                return 0
            response=b"DENIED"
            if cred==expected and os.getppid()==parent_pid:
                try:
                    now=clock.now()
                    # Expired secrets are discarded; replay tombstones are never evicted.
                    for nonce, (_, _, expiry) in tuple(pending.items()):
                        if expiry<=int(now):
                            del pending[nonce]
                    request=strict_packet(raw)
                    if (type(request) is not dict or set(request)!={"op","request"}
                            or type(request["op"]) is not str
                            or request["op"] not in ("prepare","release")):
                        raise ValueError("M41620_PACKET")
                    p=request["request"]
                    canonical=message(p,now=now)
                    if target is not None:
                        verify_target(p,target,now=now)
                    if any(p[k]!=v for k,v in frozen.items()):
                        raise ValueError("M41620_IDENTITY")
                    nonce=p["nonce"]
                    if request["op"]=="prepare" and nonce not in seen and len(seen)<LIMIT:
                        token=secrets.token_hex(32)
                        response=commitment(p,token,now=now).encode("ascii")
                        pending[nonce]=(canonical,token,p["expiry"])
                        seen.add(nonce)
                    elif request["op"]=="release" and nonce in pending and pending[nonce][0]==canonical:
                        _,token,_=pending.pop(nonce)
                        response=token.encode("ascii")
                except (ValueError,TypeError,KeyError,OverflowError):
                    pass
            ch.sendall(response)
    return 2


class Authority:
    def __init__(self,frozen,*,target=None):
        if not allowed():
            raise RuntimeError("M41620_CI_ONLY")
        self.lock=Lock()
        self.channel,child=socket.socketpair(socket.AF_UNIX,socket.SOCK_SEQPACKET)
        self.proc=None
        try:
            for ch in (self.channel,child):
                ch.setsockopt(socket.SOL_SOCKET,socket.SO_PASSCRED,1)
            self.channel.settimeout(TIMEOUT)
            self.proc=subprocess.Popen(
                [sys.executable,"-B",__file__,"--worker",str(os.getpid()),str(child.fileno())],
                env={**GATE,"PYTHONDONTWRITEBYTECODE":"1"},
                stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                pass_fds=(child.fileno(),),close_fds=True,
            )
            child.close()
            if self.exchange({"identity":frozen,"target":target},bootstrap=True)!=b"READY":
                raise RuntimeError("M41620_BOOTSTRAP_DENIED")
        except BaseException:
            self.close()
            raise
        finally:
            child.close()

    def exchange(self,packet,*,bootstrap=False):
        with self.lock:
            try:
                if self.proc is None or self.proc.poll() is not None:
                    raise RuntimeError("M41620_UNAVAILABLE")
                data=json.dumps(packet,separators=(",",":"),allow_nan=False).encode("ascii")
                if len(data)>MAX_FRAME or self.channel.send(data)!=len(data):
                    raise RuntimeError("M41620_UNAVAILABLE")
                reply,cred=receive_frame(self.channel,64)
                valid = (reply==b"READY" if bootstrap else
                         reply==b"DENIED" or HEX.fullmatch(reply.decode("ascii")))
                if cred!=process_credentials(self.proc.pid) or not valid:
                    raise RuntimeError("M41620_UNAVAILABLE")
                return reply
            except (OSError,ValueError,TypeError,RuntimeError):
                # A timed-out response can arrive later. Never reuse this channel.
                self._close()
                raise RuntimeError("M41620_UNAVAILABLE") from None

    def request(self,op,p):
        result=self.exchange({"op":op,"request":p}).decode("ascii")
        if result=="DENIED":
            return None
        if not HEX.fullmatch(result):
            raise RuntimeError("M41620_BAD_RESPONSE")
        return result

    def _close(self):
        self.channel.close()
        if self.proc is not None:
            try:
                self.proc.wait(timeout=TIMEOUT)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=TIMEOUT)

    def close(self):
        with self.lock:
            self._close()


def require_registry(owner):
    """Use only the existing autocommit owner connection in disposable CI."""
    if (not allowed() or owner.info.dbname!="fr_m40700_disposable_ci"
            or owner.info.port!=55439 or owner.info.host!="127.0.0.1"
            or owner.info.user!="postgres" or owner.autocommit is not True
            or owner.info.transaction_status.name!="IDLE"):
        raise RuntimeError("M42532_REGISTRY_NOT_ATTESTED")


def prepare_registered(owner,authority,p):
    """Commit nonce registration before permitting the orchestrator to release."""
    try:
        require_registry(owner)
        digest=authority.request("prepare",p)
        if digest is None:
            return None
        if type(digest) is not str or not HEX.fullmatch(digest):
            raise RuntimeError("M42532_REGISTRY_BAD_COMMITMENT")
        row=owner.execute(
            "INSERT INTO m40700.identity_commitments(nonce,commitment,expiry) "
            "SELECT %s,%s,%s WHERE %s>pg_catalog.floor(pg_catalog.date_part('epoch',pg_catalog.clock_timestamp()))::bigint "
            "ON CONFLICT DO NOTHING RETURNING commitment",
            (UUID(p["nonce"]),digest,p["expiry"],p["expiry"])).fetchone()
        require_registry(owner)
        if row!=(digest,):
            # Never adopt, overwrite or recover a prior registration. A losing
            # or ambiguous worker must not retain a usable release channel.
            authority.close()
            return None
        return digest
    except Exception:
        authority.close()
        raise RuntimeError("M42532_REGISTRY_UNAVAILABLE") from None


def release_registered(owner,authority,p,digest):
    """Require the exact live committed row; never release on registry outage."""
    try:
        require_registry(owner)
        if type(digest) is not str or not HEX.fullmatch(digest):
            raise RuntimeError("M42532_REGISTRY_BAD_COMMITMENT")
        row=owner.execute(
            "SELECT commitment FROM m40700.identity_commitments WHERE nonce=%s "
            "AND commitment=%s AND expiry=%s AND consumed_at IS NULL "
            "AND expiry>pg_catalog.floor(pg_catalog.date_part('epoch',pg_catalog.clock_timestamp()))::bigint",
            (UUID(p["nonce"]),digest,p["expiry"])).fetchone()
        require_registry(owner)
        if row!=(digest,):
            authority.close()
            return None
        token=authority.request("release",p)
        if token is None:
            return None
        if not hmac.compare_digest(commitment(p,token),digest):
            raise RuntimeError("M42532_REGISTRY_TOKEN_MISMATCH")
        return token
    except Exception:
        authority.close()
        raise RuntimeError("M42532_REGISTRY_UNAVAILABLE") from None


def install(owner):
    if (not allowed() or owner.info.dbname!="fr_m40700_disposable_ci"
            or owner.info.port!=55439 or owner.info.host!="127.0.0.1"):
        raise RuntimeError("M41620_DISPOSABLE_ONLY")
    # Old proofs cannot be used via the issuer in this additional phase.
    owner.execute("REVOKE EXECUTE ON FUNCTION "+V3+" FROM m40680_auth")
    owner.execute("DELETE FROM m40700.identity_authorization_secret")
    owner.execute("""
        CREATE TABLE m40700.identity_commitments(
          nonce uuid PRIMARY KEY,
          commitment text UNIQUE NOT NULL CHECK(commitment ~ '^[0-9a-f]{64}$'),
          expiry bigint NOT NULL,
          consumed_at timestamptz
        )
    """)
    owner.execute("ALTER TABLE m40700.identity_commitments OWNER TO m40650_owner")
    owner.execute("REVOKE ALL ON m40700.identity_commitments FROM PUBLIC,m40680_auth,m40650_app")
    owner.execute("""
        CREATE FUNCTION m40700.issue_bound_v4(
          p_digest text,p_tenant uuid,p_nonce uuid,p_expiry bigint,p_scope text,
          p_user uuid,p_role text,p_generation bigint,p_proof text,
          p_session uuid,p_token text
        ) RETURNS text LANGUAGE plpgsql SECURITY DEFINER
        SET search_path=pg_catalog,pg_temp AS $body$
        DECLARE v_hash text; v_ticket text;
        BEGIN
          IF session_user<>'m40680_auth_login'
             OR p_digest IS NULL OR p_digest !~ '^[0-9a-f]{64}$'
             OR p_tenant IS NULL OR p_nonce IS NULL OR p_session IS NULL
             OR p_user IS NULL OR p_generation IS NULL OR p_generation<0
             OR p_role IS DISTINCT FROM 'TENANT_ADMIN'
             OR p_scope IS DISTINCT FROM 'READ_ENTRIES'
             OR p_token IS NULL OR p_token !~ '^[0-9a-f]{64}$'
             OR p_expiry IS NULL
             OR p_expiry<=pg_catalog.floor(pg_catalog.date_part('epoch',pg_catalog.clock_timestamp()))::bigint
             OR p_expiry>pg_catalog.floor(pg_catalog.date_part('epoch',pg_catalog.clock_timestamp()))::bigint+30
          THEN RETURN NULL; END IF;
          v_hash:=pg_catalog.encode(pg_catalog.sha256(pg_catalog.convert_to(
             'FRF-M41620|v1|'||p_digest||'|'||p_session::text||'|'||p_tenant::text||'|'||
             p_nonce::text||'|'||p_expiry::text||'|'||p_scope||'|'||p_user::text||'|'||
             p_role||'|'||p_generation::text||'|'||p_token,'UTF8')),'hex');
          PERFORM 1 FROM m40700.identity_commitments
            WHERE nonce=p_nonce AND commitment=v_hash AND expiry=p_expiry
              AND consumed_at IS NULL FOR UPDATE;
          IF NOT FOUND THEN RETURN NULL; END IF;
          PERFORM 1 FROM m40650.sessions AS s
            WHERE s.id=p_session AND s.token_digest=p_digest AND s.user_id=p_user
              AND s.active_role=p_role AND s.active_tenant_id=p_tenant
              AND s.context_generation=p_generation AND s.revoked_at IS NULL
              AND s.expires_at>pg_catalog.clock_timestamp() FOR SHARE OF s;
          IF NOT FOUND THEN RETURN NULL; END IF;
          v_ticket:=m40700.issue_bound_v2(p_digest,p_tenant,p_nonce,p_expiry,p_scope,
                                         p_user,p_role,p_generation,p_proof);
          IF v_ticket IS NULL THEN RETURN NULL; END IF;
          UPDATE m40700.identity_commitments SET consumed_at=pg_catalog.clock_timestamp()
            WHERE nonce=p_nonce;
          RETURN v_ticket;
        END
        $body$
    """)
    owner.execute("ALTER FUNCTION "+V4+" OWNER TO m40650_owner")
    owner.execute("REVOKE ALL ON FUNCTION "+V4+" FROM PUBLIC,m40650_app")
    owner.execute("GRANT EXECUTE ON FUNCTION "+V4+" TO m40680_auth")


async def exercise_commitment(*,owner,auth_dsn,app_dsn,key,fixture,provider,client,
                              read_paths,path_a,admin_headers,second_headers,admin_id,
                              second_digest,second_session_id,tenant_a,tenant_b):
    import psycopg
    ctx=fixture.fixture_context(owner,second_digest)
    assert ctx[:2]==(admin_id,"TENANT_ADMIN")
    frozen=dict(digest=second_digest,session=str(second_session_id),tenant=str(tenant_a),
                scope="READ_ENTRIES",user=str(admin_id),role="TENANT_ADMIN",generation=ctx[2])
    install(owner)
    authority=Authority(frozen)
    try:
        for dsn,role in ((auth_dsn,"m40680_auth"),(app_dsn,"m40650_app")):
            with psycopg.connect(dsn,autocommit=True) as c:
                c.execute("SET ROLE "+role)
                for signature in (V2,V3,V4):
                    actual=c.execute(
                        "SELECT has_function_privilege(current_user,p.oid,'EXECUTE') "
                        "FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace "
                        "WHERE n.nspname='m40700' AND p.proname=%s",
                        (signature.split(".")[1].split("(")[0],)
                    ).fetchone()[0]
                    assert actual==(role=="m40680_auth" and signature==V4)
                for sql in ("SELECT * FROM m40700.identity_commitments",
                            "INSERT INTO m40700.identity_commitments VALUES(gen_random_uuid(),'0',1,NULL)",
                            "UPDATE m40700.identity_commitments SET expiry=0",
                            "DELETE FROM m40700.identity_commitments"):
                    try:
                        c.execute(sql)
                    except psycopg.errors.InsufficientPrivilege:
                        pass
                    else:
                        raise AssertionError("M41620_COMMITMENT_ACL")
        assert owner.execute("SELECT count(*) FROM m40700.identity_authorization_secret").fetchone()[0]==0
        print("M41620_NO_SHARED_SECOND_KEY_LEGACY_AND_ACL=PASS")

        def packet(nonce=None):
            return {**frozen,"nonce":str(nonce or uuid4()),"expiry":int(time())+20}

        def first(p):
            return fixture.sign_context(key,p["digest"],UUID(p["tenant"]),UUID(p["nonce"]),
                       p["expiry"],p["scope"],(UUID(p["user"]),p["role"],p["generation"]))

        def submit(p,token,proof=None):
            with psycopg.connect(auth_dsn,autocommit=True) as c:
                c.execute("SET ROLE m40680_auth")
                return c.execute("SELECT m40700.issue_bound_v4(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    (p["digest"],UUID(p["tenant"]),UUID(p["nonce"]),p["expiry"],p["scope"],
                     UUID(p["user"]),p["role"],p["generation"],first(p) if proof is None else proof,
                     UUID(p["session"]),token)).fetchone()[0]

        def register(p):
            return prepare_registered(owner,authority,p)

        p=packet()
        assert submit(p,"0"*64) is None
        digest=register(p)
        assert digest
        assert authority.request("prepare",p) is None
        assert authority.request("release",{**p,"tenant":str(tenant_b)}) is None
        assert authority.request("prepare",{**packet(),"tenant":str(tenant_b)}) is None
        token=release_registered(owner,authority,p,digest)
        assert token and commitment(p,token)==digest and token!=digest
        assert authority.request("release",p) is None
        assert submit(p,digest) is None
        assert submit(p,token,"0"*64) is None
        for patch in ({"tenant":str(tenant_b)},{"nonce":str(uuid4())},{"session":str(uuid4())},
                      {"user":str(uuid4())},{"expiry":p["expiry"]+1},{"scope":"WRITE_TEST_ENTRY"},
                      {"role":"TENANT_MEMBER"},{"generation":ctx[2]+1}):
            assert submit({**p,**patch},token) is None
        result=await asyncio.gather(*(asyncio.to_thread(submit,p,token) for _ in range(2)))
        assert sum(t is not None for t in result)==1
        assert submit(p,token) is None
        row=owner.execute("SELECT commitment,consumed_at IS NOT NULL FROM m40700.identity_commitments WHERE nonce=%s",
                          (UUID(p["nonce"]),)).fetchone()
        assert row==(digest,True)
        print("M41620_BOUND_SINGLE_RELEASE_CONCURRENT_SQL_CONSUMPTION=PASS")

        def issue_authorized(digest,tenant,nonce,scope):
            if (digest,tenant,scope)!=(second_digest,tenant_a,"READ_ENTRIES"):
                return None
            p=packet(nonce)
            registered=register(p)
            if registered is None:
                return None
            token=release_registered(owner,authority,p,registered)
            if token is None:
                return None
            return submit(p,token)

        async def issue_ticket(session,*,scope,request_nonce):
            provider.issue_calls+=1
            digest=provider.session_digests.get((session.verified_session_id,session.user_id,session.role,session.tenant_id))
            ticket=issue_authorized(digest,UUID(session.tenant_id),request_nonce,scope)
            if ticket:
                provider.last_ticket=ticket
            return ticket

        provider.issue_ticket=issue_ticket
        responses=await asyncio.gather(*(client.get(p,headers=second_headers) for p in read_paths))
        assert all(response.status_code==200 for response in responses)
        assert (await client.get(path_a,headers=admin_headers)).status_code==401
        assert (await client.get(path_a.replace(str(tenant_a),str(tenant_b),1),headers=second_headers)).status_code==403
        # An expired/revoked commitment cannot be consumed even with its token.
        p=packet()
        registered=register(p)
        assert registered
        token=release_registered(owner,authority,p,registered)
        assert token
        owner.execute("UPDATE m40700.identity_commitments SET expiry=0 WHERE nonce=%s",(UUID(p["nonce"]),))
        assert submit(p,token) is None
        assert owner.execute("SELECT consumed_at FROM m40700.identity_commitments WHERE nonce=%s",(UUID(p["nonce"]),)).fetchone()[0] is None
        print("M41620_COMMITMENT_EXPIRY_AND_SIX_READS=PASS")
        return authority,issue_authorized
    except BaseException:
        authority.close()
        raise


if __name__=="__main__":
    if len(sys.argv)!=4 or sys.argv[1]!="--worker" or not all(s.isdigit() for s in sys.argv[2:]):
        raise SystemExit(2)
    raise SystemExit(worker(int(sys.argv[2]),int(sys.argv[3])))
