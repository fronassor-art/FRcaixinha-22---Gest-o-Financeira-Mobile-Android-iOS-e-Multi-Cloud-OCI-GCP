"""M42310 uses ONLY existing M40700 disposable PG18 / m42240 fixtures."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from hashlib import sha256
import os
from uuid import uuid4
from argon2.exceptions import InvalidHashError
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey,Ed25519PublicKey
import pytest

from app.m42310_admin_replacement_candidate import AdminReplacement,PURPOSES,message,authority,verify
from app.m42270_password_recovery_candidate import RecoveryDenied
from m42300_admin_enrollment_disposable import connect as prior_connect,LIMIT,WINDOW,count,recover
from m42290_admin_recovery_disposable import admin,command,snapshot as prior_snapshot
from m42260_authenticator_lifecycle_disposable import attest as prior_attest
from m42270_password_recovery_disposable import matches
from m42240_master_approval_disposable import HASHER,public
from m42230_invitation_transaction_disposable import db_now
from m42320_admin_security_shared import locked_context,charge_locked,invalidate_locked,verify_key_ownership_locked

DDL="""
CREATE TABLE m42240.admin_replace_event(
 challenge uuid NOT NULL REFERENCES m42240.admin_replace_challenge,
 phase text NOT NULL CHECK(phase IN ('ISSUE','EXECUTE')),
 digest text NOT NULL, recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(challenge,phase)
);
REVOKE ALL ON m42240.admin_replace_challenge,m42240.admin_replace_event
 FROM PUBLIC,m40680_auth,m40650_app,m40680_auth_login,m40650_ci_login;
CREATE TRIGGER m42310_rows BEFORE UPDATE OR DELETE ON m42240.admin_replace_event
 FOR EACH ROW EXECUTE FUNCTION m42240.reject_audit_mutation();
CREATE TRIGGER m42310_truncate BEFORE TRUNCATE ON m42240.admin_replace_event
 FOR EACH STATEMENT EXECUTE FUNCTION m42240.reject_audit_mutation();
"""


def gate():
    if os.environ.get("CI_M42310_DISPOSABLE")!="1":
        raise RuntimeError("M42310_DISPOSABLE_ONLY")


def connect():
    gate()
    return prior_connect()


def context(conn,c):
    gate()
    message(c,"ISSUE","AUTHORITY")
    a,v,state,now=locked_context(conn,c,"M42310")
    key=authority(c,a[6],state[1],v[6])
    return a,v,state,now,key


def reserve(c,phase,proof):
    if phase not in ("ISSUE","EXECUTE") or type(proof) is not bytes or len(proof)!=64:
        raise RecoveryDenied("M42310_PROOF")
    with connect() as conn:
        with conn.transaction():
            _,_,_,now,key=context(conn,c)
            try:
                Ed25519PublicKey.from_public_bytes(key).verify(proof,message(c,phase,"AUTHORITY"))
            except (InvalidSignature,ValueError):
                raise RecoveryDenied("M42310_PROOF") from None
            charge_locked(conn,c.actor,now,"M42310")


def _transition(conn,c,phase,proofs,password):
    gate()
    if phase not in ("ISSUE","EXECUTE") or type(password) is not str or not 1<=len(password)<=256:
        raise RecoveryDenied("M42310_CREDENTIAL")
    with conn.transaction():
        a,v,state,now,_=context(conn,c)
        verify(c,phase,a[6],state[1],v[6],proofs,now)
        try:
            if (type(a[5]) is not str or not a[5].startswith("$argon2id$")
                    or HASHER.check_needs_rehash(a[5]) or not matches(a[5],password)):
                raise RecoveryDenied("M42310_CREDENTIAL")
        except InvalidHashError:
            raise RecoveryDenied("M42310_CREDENTIAL") from None
        digest=sha256(c.new_key).hexdigest()
        if conn.execute("SELECT 1 FROM m42240.authenticator_history WHERE actor=%s AND key_digest=%s",(c.actor,digest)).fetchone():
            raise RecoveryDenied("M42310_RETIRED_KEY")
        verify_key_ownership_locked(conn,c.actor,c.reviewer,(a[6],state[1]),v[6],c.new_key)
        values=(c.actor,c.tenant,c.grant,c.reviewer,c.grant_version,c.generation,c.expires,c.operation,c.old_key,c.new_key)
        if phase=="ISSUE":
            if conn.execute("SELECT 1 FROM m42240.admin_replace_challenge WHERE id=%s OR (actor=%s AND NOT consumed AND expires>%s)",(c.challenge,c.actor,now)).fetchone():
                raise RecoveryDenied("M42310_OUTSTANDING")
            conn.execute("UPDATE m42240.admin_replace_challenge SET consumed=true WHERE actor=%s AND NOT consumed AND expires<=%s",(c.actor,now))
            conn.execute("INSERT INTO m42240.admin_replace_challenge VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,false)",(c.challenge,*values))
        else:
            q=conn.execute("""SELECT actor,tenant,grant_id,reviewer,grant_version,generation,expires,operation,old_key,new_key
                FROM m42240.admin_replace_challenge WHERE id=%s AND NOT consumed FOR UPDATE""",(c.challenge,)).fetchone()
            if q!=values:
                raise RecoveryDenied("M42310_CHALLENGE")
            conn.execute("UPDATE m42240.identity SET public_key=%s WHERE id=%s",(c.new_key,c.actor))
            conn.execute("UPDATE m42240.authenticator_state SET generation=generation+1 WHERE actor=%s",(c.actor,))
            conn.execute("INSERT INTO m42240.authenticator_history VALUES(%s,%s)",(c.actor,digest))
            invalidate_locked(conn,c.actor)
        conn.execute("INSERT INTO m42240.admin_replace_event(challenge,phase,digest) VALUES(%s,%s,%s)",
                     (c.challenge,phase,sha256(message(c,phase,"AUTHORITY")).hexdigest()))
        if db_now(conn)>=c.expires:
            raise RecoveryDenied("M42310_EXPIRED")
    return phase+"_ADMIN_REPLACEMENT_SYNTHETIC_ONLY"


def submit(c,phase,proofs,password,conn=None):
    gate()
    if type(proofs) is not tuple or len(proofs)!=3:
        raise RecoveryDenied("M42310_PROOF")
    reserve(c,phase,proofs[0])
    if conn is not None:
        return _transition(conn,c,phase,proofs,password)
    with connect() as fresh:
        return _transition(fresh,c,phase,proofs,password)


@pytest.fixture(scope="module",autouse=True)
def install():
    with connect() as conn:
        with conn.transaction():
            conn.execute(DDL)


def request(admin,operation="ROTATE",new=None):
    actor,reviewer,_,tenant,_,grant,_,_,keys=admin
    new=new or Ed25519PrivateKey.generate()
    with connect() as conn:
        c=AdminReplacement(actor,tenant,grant,reviewer,uuid4(),0,0,db_now(conn)+90,operation,public(keys[0]),public(new))
    return c,new


def sign(admin,c,new,phase,author=None):
    keys=admin[-1]
    author=author or keys[0 if c.operation=="ROTATE" else 1]
    return tuple(k.sign(message(c,phase,p)) for k,p in zip((author,new,keys[3]),PURPOSES))


def run(admin,req,phase,proofs=None,password="synthetic-existing-admin-password",conn=None):
    c,new=req
    return submit(c,phase,sign(admin,c,new,phase) if proofs is None else proofs,password,conn)


def state(admin):
    actor=admin[0]
    with connect() as conn:
        return (prior_snapshot(admin),
                conn.execute("SELECT public_key FROM m42240.identity WHERE id=%s",(actor,)).fetchone()[0],
                conn.execute("SELECT count(*) FROM m42240.admin_replace_challenge WHERE actor=%s",(actor,)).fetchone()[0],
                conn.execute("SELECT count(*) FROM m42240.admin_replace_event e JOIN m42240.admin_replace_challenge q ON q.id=e.challenge WHERE q.actor=%s",(actor,)).fetchone()[0])


@pytest.mark.parametrize("operation",["ROTATE","RECOVER"])
def test_replace_invalidates_pending_reset(admin,operation):
    reset=command(admin)
    assert recover(admin,reset,"ISSUE")=="ISSUE_ADMIN_RESET_SYNTHETIC_ONLY"
    req=request(admin,operation);c,new=req
    before=state(admin)
    assert run(admin,req,"ISSUE")=="ISSUE_ADMIN_REPLACEMENT_SYNTHETIC_ONLY"
    assert run(admin,req,"EXECUTE")=="EXECUTE_ADMIN_REPLACEMENT_SYNTHETIC_ONLY"
    after=state(admin)
    assert after[1]==public(new) and after[2:]==(1,2)
    assert after[0][0]==before[0][0] and after[0][1]==(1,before[0][1][1])
    assert after[0][2]==before[0][2]
    assert all(revoked==(actor==c.actor) for actor,_,revoked in after[0][3])
    with connect() as conn:
        assert conn.execute("SELECT consumed FROM m42240.admin_reset_challenge WHERE id=%s",(reset[0].challenge,)).fetchone()==(True,)
    with pytest.raises(RecoveryDenied):
        recover(admin,reset,"EXECUTE")
    with pytest.raises(RecoveryDenied):
        run(admin,req,"EXECUTE")


@pytest.mark.parametrize("operation",["ROTATE","RECOVER"])
def test_wrong_authority(admin,operation):
    req=request(admin,operation);c,new=req
    before=state(admin)
    sig=sign(admin,c,new,"ISSUE",admin[-1][1 if operation=="ROTATE" else 0])
    with pytest.raises(RecoveryDenied):
        run(admin,req,"ISSUE",sig)
    assert state(admin)==before and count(c)==0


@pytest.mark.parametrize("field",["tenant","grant","grant_version","generation","reviewer"])
def test_wrong_context(admin,field):
    c,new=request(admin)
    c=replace(c,**{field:1 if field in ("grant_version","generation") else uuid4()})
    before=state(admin)
    with pytest.raises(RecoveryDenied):
        run(admin,(c,new),"ISSUE")
    assert state(admin)==before


@pytest.mark.parametrize("kind",["revoked","master","reviewer","tenant"])
def test_recheck_after_issue(admin,kind):
    req=request(admin);c=req[0]
    run(admin,req,"ISSUE")
    sql,arg={
      "revoked":("UPDATE m42240.admin_role_grant SET revoked=true WHERE id=%s",c.grant),
      "master":("UPDATE m42240.identity SET master=true WHERE id=%s",c.actor),
      "reviewer":("UPDATE m42240.identity SET reviewer_eligible=false WHERE id=%s",c.reviewer),
      "tenant":("UPDATE m42240.tenant SET active=false WHERE id=%s",c.tenant)}[kind]
    with connect() as conn:
        conn.execute(sql,(arg,))
    before=state(admin)
    with pytest.raises(RecoveryDenied):
        run(admin,req,"EXECUTE")
    assert state(admin)==before


@pytest.mark.parametrize("index",[0,1,2])
def test_bad_factor(admin,index):
    req=request(admin);c,new=req
    sig=list(sign(admin,c,new,"ISSUE"));sig[index]=b"\0"*64
    before=state(admin)
    with pytest.raises(RecoveryDenied):
        run(admin,req,"ISSUE",tuple(sig))
    assert state(admin)==before
    assert count(c)==(0 if index==0 else 1)


def test_password(admin):
    req=request(admin);before=state(admin)
    with pytest.raises(RecoveryDenied):
        run(admin,req,"ISSUE",password="wrong")
    assert state(admin)==before and count(req[0])==1


def test_phase_replay(admin):
    req=request(admin);c,new=req
    before=state(admin)
    with pytest.raises(RecoveryDenied):
        run(admin,req,"EXECUTE",sign(admin,c,new,"ISSUE"))
    assert state(admin)==before and count(c)==0


@pytest.mark.parametrize("index",[0,1,3])
def test_key_separation(admin,index):
    before=state(admin)
    with pytest.raises(RecoveryDenied):
        run(admin,request(admin,new=admin[-1][index]),"ISSUE")
    assert state(admin)==before


def test_retired_key(admin):
    req=request(admin);c,new=req
    with connect() as conn:
        conn.execute("INSERT INTO m42240.authenticator_history VALUES(%s,%s)",(c.actor,sha256(public(new)).hexdigest()))
    before=state(admin)
    with pytest.raises(RecoveryDenied,match="RETIRED_KEY"):
        run(admin,req,"ISSUE")
    assert state(admin)==before


def test_concurrent_execute(admin):
    req=request(admin);run(admin,req,"ISSUE")
    def attempt(_):
        try:
            return run(admin,req,"EXECUTE")
        except RecoveryDenied:
            return "DENIED"
    with ThreadPoolExecutor(max_workers=5) as pool:
        results=list(pool.map(attempt,range(5)))
    assert results.count("EXECUTE_ADMIN_REPLACEMENT_SYNTHETIC_ONLY")==1
    assert results.count("DENIED")==4
    assert state(admin)[2:]==(1,2)


def test_rollback(admin):
    req=request(admin);run(admin,req,"ISSUE");before=state(admin)
    with connect() as conn:
        with pytest.raises(RuntimeError,match="rollback"):
            with conn.transaction():
                run(admin,req,"EXECUTE",conn=conn)
                raise RuntimeError("rollback")
    assert state(admin)==before and count(req[0])==2
    assert run(admin,req,"EXECUTE")=="EXECUTE_ADMIN_REPLACEMENT_SYNTHETIC_ONLY"


def test_shared_limit(admin):
    req=request(admin);c,new=req
    reset=command(admin)
    recover(admin,reset,"ISSUE")
    for _ in range(LIMIT-1):
        sig=list(sign(admin,c,new,"ISSUE"));sig[2]=b"\0"*64
        with pytest.raises(RecoveryDenied):
            run(admin,req,"ISSUE",tuple(sig))
    assert count(c)==LIMIT
    with pytest.raises(RecoveryDenied,match="RATE_LIMIT"):
        run(admin,req,"ISSUE")
    with pytest.raises(RecoveryDenied,match="RATE_LIMIT"):
        recover(admin,reset,"EXECUTE")


def test_gate(monkeypatch):
    monkeypatch.setenv("CI_M42310_DISPOSABLE","0")
    with pytest.raises(RuntimeError,match="M42310_DISPOSABLE_ONLY"):
        connect()
