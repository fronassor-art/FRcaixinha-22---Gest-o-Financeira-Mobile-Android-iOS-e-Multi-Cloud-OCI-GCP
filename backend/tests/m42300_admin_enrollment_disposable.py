"""M42300: existing disposable PG18, no original database or runtime access."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from hashlib import sha256
import hmac
import os
import re
import secrets
from uuid import uuid4

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey,Ed25519PublicKey
import pytest
from app.m42300_admin_enrollment_candidate import AdminEnrollment,PURPOSES,message
from app.m42280_recovery_issuance_candidate import verify_proofs
from app.m42290_admin_recovery_candidate import message as reset_message
from app.m42270_password_recovery_candidate import RecoveryDenied
from m42290_admin_recovery_disposable import (
    connect as prior_connect, context as reset_context, transition, admin,command,signatures,snapshot,
)
from m42260_authenticator_lifecycle_disposable import attest as prior_attest
from m42270_password_recovery_disposable import matches
from m42240_master_approval_disposable import HASHER,public
from m42230_invitation_transaction_disposable import db_now

from m42320_admin_security_shared import LIMIT,WINDOW,charge_locked,verify_key_ownership_locked
DDL="""
CREATE TABLE m42240.admin_session_binding(
 session_id uuid PRIMARY KEY REFERENCES m42240.session,
 grant_id uuid NOT NULL REFERENCES m42240.admin_role_grant,
 grant_version bigint NOT NULL
);
CREATE TABLE m42240.admin_enrollment_event(
 challenge uuid PRIMARY KEY, actor uuid NOT NULL REFERENCES m42240.identity,
 grant_id uuid NOT NULL REFERENCES m42240.admin_role_grant,
 reviewer uuid NOT NULL REFERENCES m42240.identity,
 digest text NOT NULL, recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(actor), CHECK(actor<>reviewer)
);
CREATE TABLE m42240.admin_recovery_budget(
 actor uuid PRIMARY KEY REFERENCES m42240.identity,
 window_start bigint NOT NULL, attempts integer NOT NULL CHECK(attempts>0),
 last_seen bigint NOT NULL
);
REVOKE ALL ON m42240.admin_session_binding,m42240.admin_enrollment_event,m42240.admin_recovery_budget
 FROM PUBLIC,m40680_auth,m40650_app,m40680_auth_login,m40650_ci_login;
CREATE TRIGGER m42300_rows BEFORE UPDATE OR DELETE ON m42240.admin_enrollment_event
 FOR EACH ROW EXECUTE FUNCTION m42240.reject_audit_mutation();
CREATE TRIGGER m42300_truncate BEFORE TRUNCATE ON m42240.admin_enrollment_event
 FOR EACH STATEMENT EXECUTE FUNCTION m42240.reject_audit_mutation();
"""


def gate():
    if os.environ.get("CI_M42300_DISPOSABLE")!="1":
        raise RuntimeError("M42300_DISPOSABLE_ONLY")


def connect():
    gate()
    return prior_connect()


def enrollment_context(conn,c):
    gate()
    prior_attest(conn)
    message(c,"POSSESSION")
    rows=conn.execute("""SELECT id,active,master,reviewer_eligible,email_verified,password_hash,public_key
      FROM m42240.identity WHERE id IN (%s,%s) ORDER BY id FOR UPDATE""",(c.actor,c.reviewer)).fetchall()
    by_id={r[0]:r for r in rows}
    a,v=by_id.get(c.actor),by_id.get(c.reviewer)
    if not a or not v or not (a[1] and not a[2] and a[4] and v[1] and v[3] and v[4]):
        raise RecoveryDenied("M42300_IDENTITY")
    g=conn.execute("""SELECT actor,tenant,role,revision,active_from,active_until,revoked
        FROM m42240.admin_role_grant WHERE id=%s FOR UPDATE""",(c.grant,)).fetchone()
    t=conn.execute("SELECT active FROM m42240.tenant WHERE id=%s FOR UPDATE",(c.tenant,)).fetchone()
    session=conn.execute("""SELECT s.actor,s.role,s.expiry,s.revoked,s.bearer_digest,b.grant_id,b.grant_version
       FROM m42240.session s JOIN m42240.admin_session_binding b ON b.session_id=s.id
       WHERE s.id=%s FOR UPDATE OF s,b""",(c.session,)).fetchone()
    now=db_now(conn)
    if (not g or g[:4]!=(c.actor,c.tenant,"TENANT_ADMIN",c.grant_version)
            or g[6] or not g[4]<=now<g[5] or c.expires>g[5] or t!=(True,)
            or not session or session[:2]!=(c.actor,"TENANT_ADMIN")
            or session[3] or session[2]<c.expires or session[5:]!=(c.grant,c.grant_version)
            or not now<c.expires<=now+120):
        raise RecoveryDenied("M42300_SCOPE")
    return a,v,session,now


def enroll(conn,c,bearer,password,proofs):
    gate()
    if (type(bearer) is not str or not re.fullmatch(r"[0-9a-f]{64}",bearer)
            or type(password) is not str or not 1<=len(password)<=256):
        raise RecoveryDenied("M42300_CREDENTIAL")
    with conn.transaction():
        a,v,session,now=enrollment_context(conn,c)
        if not hmac.compare_digest(session[4],sha256(bearer.encode("ascii")).hexdigest()):
            raise RecoveryDenied("M42300_CREDENTIAL")
        verify_proofs(c,message,PURPOSES,(a[6],c.recovery,v[6]),proofs,now)
        verify_key_ownership_locked(conn,c.actor,c.reviewer,(a[6],),v[6],c.recovery)
        if type(a[5]) is not str or not a[5].startswith("$argon2id$") or not matches(a[5],password):
            raise RecoveryDenied("M42300_CREDENTIAL")
        for table in ("authenticator_state","authenticator_history","admin_enrollment_event"):
            if conn.execute("SELECT 1 FROM m42240."+table+" WHERE actor=%s",(c.actor,)).fetchone():
                raise RecoveryDenied("M42300_ALREADY_ENROLLED")
        if conn.execute("SELECT 1 FROM m42240.admin_enrollment_event WHERE challenge=%s",(c.challenge,)).fetchone():
            raise RecoveryDenied("M42300_REPLAY")
        conn.execute("INSERT INTO m42240.authenticator_state VALUES(%s,0,%s)",(c.actor,c.recovery))
        for key in (a[6],c.recovery):
            conn.execute("INSERT INTO m42240.authenticator_history VALUES(%s,%s)",(c.actor,sha256(key).hexdigest()))
        conn.execute("INSERT INTO m42240.admin_enrollment_event(challenge,actor,grant_id,reviewer,digest) VALUES(%s,%s,%s,%s,%s)",
                     (c.challenge,c.actor,c.grant,c.reviewer,sha256(message(c,"POSSESSION")).hexdigest()))
        conn.execute("UPDATE m42240.session SET revoked=true WHERE actor=%s AND NOT revoked",(c.actor,))
        if db_now(conn)>=c.expires:
            raise RecoveryDenied("M42300_EXPIRED")
    return "ADMIN_RECOVERY_ENROLLED_SYNTHETIC_ONLY"


def reserve(c,phase,proof):
    # Independent committed budget; possession must be valid to charge an actor.
    # Identity-wide across grants and both phases; no reset on business rollback.
    if phase not in ("ISSUE","EXECUTE") or type(proof) is not bytes or len(proof)!=64:
        raise RecoveryDenied("M42300_PROOF")
    with connect() as conn:
        with conn.transaction():
            a,_,_,now=reset_context(conn,c)
            if not now<c.expires<=now+120 or type(a[6]) is not bytes or len(a[6])!=32:
                raise RecoveryDenied("M42300_PROOF")
            try:
                Ed25519PublicKey.from_public_bytes(a[6]).verify(proof,reset_message(c,phase,"POSSESSION"))
            except (InvalidSignature,ValueError):
                raise RecoveryDenied("M42300_PROOF") from None
            charge_locked(conn,c.actor,now,"M42300")


def limited(c,phase,proofs,encoded,password,conn=None):
    gate()
    if type(proofs) is not tuple or len(proofs)!=4:
        raise RecoveryDenied("M42300_PROOF")
    reserve(c,phase,proofs[0])
    # M42290 rechecks locked context, generation, expiry and all four proofs.
    if conn is not None:
        prior_attest(conn)
        return transition(conn,c,phase,proofs,encoded,password)
    with connect() as fresh:
        return transition(fresh,c,phase,proofs,encoded,password)


@pytest.fixture(scope="module",autouse=True)
def install():
    with connect() as conn:
        with conn.transaction():
            conn.execute(DDL)


@pytest.fixture
def unenrolled():
    actor,reviewer,tenant,grant,session,challenge=(uuid4() for _ in range(6))
    keys=tuple(Ed25519PrivateKey.generate() for _ in range(3))
    bearer=secrets.token_hex(32);password=secrets.token_urlsafe(24)
    with connect() as conn:
        now=db_now(conn)
        with conn.transaction():
            conn.execute("INSERT INTO m42240.identity VALUES(%s,true,false,false,true,%s,%s)",(actor,HASHER.hash(password),public(keys[0])))
            conn.execute("INSERT INTO m42240.identity VALUES(%s,true,false,true,true,NULL,%s)",(reviewer,public(keys[2])))
            conn.execute("INSERT INTO m42240.tenant VALUES(%s,true)",(tenant,))
            conn.execute("INSERT INTO m42240.admin_role_grant VALUES(%s,%s,%s,'TENANT_ADMIN',0,%s,%s,false)",(grant,actor,tenant,now-1,now+300))
            conn.execute("INSERT INTO m42240.session VALUES(%s,%s,%s,'TENANT_ADMIN',%s,false)",(session,actor,sha256(bearer.encode()).hexdigest(),now+300))
            conn.execute("INSERT INTO m42240.admin_session_binding VALUES(%s,%s,0)",(session,grant))
    return AdminEnrollment(actor,tenant,grant,reviewer,session,challenge,0,now+90,public(keys[1])),keys,bearer,password


def enrollment_state(c):
    with connect() as conn:
        return (conn.execute("SELECT generation,recovery_key FROM m42240.authenticator_state WHERE actor=%s",(c.actor,)).fetchone(),
                conn.execute("SELECT revoked FROM m42240.session WHERE id=%s",(c.session,)).fetchone()[0],
                conn.execute("SELECT count(*) FROM m42240.admin_enrollment_event WHERE actor=%s",(c.actor,)).fetchone()[0])


def enrollment_call(fixture,c=None,bearer=None,password=None,proofs=None,conn=None):
    base,keys,b,p=fixture
    c=base if c is None else c
    b=b if bearer is None else bearer
    p=p if password is None else password
    sig=tuple(k.sign(message(c,purpose)) for k,purpose in zip(keys,PURPOSES)) if proofs is None else proofs
    if conn is not None:
        return enroll(conn,c,b,p,sig)
    with connect() as fresh:
        return enroll(fresh,c,b,p,sig)


def test_enroll_then_replay(unenrolled):
    c=unenrolled[0]
    assert enrollment_call(unenrolled)=="ADMIN_RECOVERY_ENROLLED_SYNTHETIC_ONLY"
    assert enrollment_state(c)==((0,c.recovery),True,1)
    with pytest.raises(RecoveryDenied):
        enrollment_call(unenrolled)


@pytest.mark.parametrize("field",["tenant","grant","session","grant_version","reviewer","expires"])
def test_scope(unenrolled,field):
    c=unenrolled[0]
    altered=replace(c,**{field:1 if field=="grant_version" else 0 if field=="expires" else uuid4()})
    with pytest.raises(RecoveryDenied):
        enrollment_call(unenrolled,altered)
    assert enrollment_state(c)==(None,False,0)


@pytest.mark.parametrize("factor",["bearer","password","possession","new","review"])
def test_factors(unenrolled,factor):
    c,keys,_,_=unenrolled
    args={}
    if factor in ("bearer","password"):
        args[factor]="0"*64
    else:
        sig=[k.sign(message(c,p)) for k,p in zip(keys,PURPOSES)]
        sig[("possession","new","review").index(factor)]=b"\0"*64
        args["proofs"]=tuple(sig)
    with pytest.raises(RecoveryDenied):
        enrollment_call(unenrolled,**args)
    assert enrollment_state(c)==(None,False,0)


@pytest.mark.parametrize("state",["revoked","member","master","unverified","wrong_binding"])
def test_mutable_context(unenrolled,state):
    c=unenrolled[0]
    sql,arg={
       "revoked":("UPDATE m42240.admin_role_grant SET revoked=true WHERE id=%s",c.grant),
       "member":("UPDATE m42240.session SET role='TENANT_MEMBER' WHERE id=%s",c.session),
       "master":("UPDATE m42240.identity SET master=true WHERE id=%s",c.actor),
       "unverified":("UPDATE m42240.identity SET email_verified=false WHERE id=%s",c.actor),
       "wrong_binding":("UPDATE m42240.admin_session_binding SET grant_version=1 WHERE session_id=%s",c.session)}[state]
    with connect() as conn:
        if state=="member":
            from psycopg.errors import RaiseException
            with pytest.raises(RaiseException,match="M42410_SESSION_IMMUTABLE"):
                with conn.transaction():
                    conn.execute(sql,(arg,))
            member=replace(c,session=uuid4())
            conn.execute("INSERT INTO m42240.session VALUES(%s,%s,%s,'TENANT_MEMBER',%s,false)",
                         (member.session,c.actor,sha256(unenrolled[2].encode()).hexdigest(),db_now(conn)+300))
            conn.execute("INSERT INTO m42240.admin_session_binding VALUES(%s,%s,0)",(member.session,c.grant))
        else:
            conn.execute(sql,(arg,))
    with pytest.raises(RecoveryDenied):
        enrollment_call(unenrolled,member if state=="member" else c)
    assert enrollment_state(c)==(None,False,0)


def test_enroll_concurrency(unenrolled):
    def attempt(_):
        try:
            return enrollment_call(unenrolled)
        except RecoveryDenied:
            return "DENIED"
    with ThreadPoolExecutor(max_workers=4) as pool:
        results=list(pool.map(attempt,range(4)))
    assert results.count("ADMIN_RECOVERY_ENROLLED_SYNTHETIC_ONLY")==1
    assert results.count("DENIED")==3


def test_enroll_rollback(unenrolled):
    with connect() as conn:
        with pytest.raises(RuntimeError,match="rollback"):
            with conn.transaction():
                enrollment_call(unenrolled,conn=conn)
                raise RuntimeError("rollback")
    assert enrollment_state(unenrolled[0])==(None,False,0)
    assert enrollment_call(unenrolled)=="ADMIN_RECOVERY_ENROLLED_SYNTHETIC_ONLY"


def count(c):
    with connect() as conn:
        row=conn.execute("SELECT attempts FROM m42240.admin_recovery_budget WHERE actor=%s",(c.actor,)).fetchone()
        return row[0] if row else 0


def recover(admin,req,phase,proofs=None,conn=None):
    c,e,p=req
    return limited(c,phase,signatures(admin,c,phase) if proofs is None else proofs,e,p,conn)


def test_budget_success_and_revoke(admin):
    req=command(admin);c=req[0]
    assert recover(admin,req,"ISSUE")=="ISSUE_ADMIN_RESET_SYNTHETIC_ONLY"
    assert recover(admin,req,"EXECUTE")=="EXECUTE_ADMIN_RESET_SYNTHETIC_ONLY"
    assert count(c)==2 and snapshot(admin)[1]==(1,c.new_recovery)
    assert all(revoked==(actor==c.actor) for actor,_,revoked in snapshot(admin)[3])


def test_budget_bad_proof_and_no_refund(admin):
    req=command(admin);c=req[0]
    before=snapshot(admin)
    for _ in range(LIMIT):
        sig=list(signatures(admin,c,"ISSUE"));sig[1]=b"\0"*64
        with pytest.raises(RecoveryDenied):
            recover(admin,req,"ISSUE",tuple(sig))
    assert count(c)==LIMIT and snapshot(admin)==before
    with pytest.raises(RecoveryDenied,match="RATE_LIMIT"):
        recover(admin,req,"ISSUE")


def test_unproved_possession_cannot_charge(admin):
    req=command(admin);c=req[0]
    sig=list(signatures(admin,c,"ISSUE"));sig[0]=b"\0"*64
    with pytest.raises(RecoveryDenied):
        recover(admin,req,"ISSUE",tuple(sig))
    assert count(c)==0


def test_budget_survives_rollback(admin):
    req=command(admin);c=req[0]
    before=snapshot(admin)
    with connect() as conn:
        with pytest.raises(RuntimeError,match="rollback"):
            with conn.transaction():
                recover(admin,req,"ISSUE",conn=conn)
                raise RuntimeError("rollback")
    assert snapshot(admin)==before and count(c)==1


def test_budget_across_grants(admin):
    req=command(admin);c,e,p=req
    with connect() as conn:
        conn.execute("UPDATE m42240.admin_role_grant SET role='TENANT_ADMIN' WHERE id=%s",(admin[6],))
    alternate=(replace(c,tenant=admin[4],grant=admin[6],challenge=uuid4()),e,p)
    for request in (req,alternate,req,alternate):
        sig=list(signatures(admin,request[0],"ISSUE"));sig[2]=b"\0"*64
        with pytest.raises(RecoveryDenied):
            recover(admin,request,"ISSUE",tuple(sig))
    assert count(c)==LIMIT
    with pytest.raises(RecoveryDenied,match="RATE_LIMIT"):
        recover(admin,alternate,"ISSUE")


def test_concurrent_budget(admin):
    req=command(admin);c=req[0]
    sig=list(signatures(admin,c,"ISSUE"));sig[1]=b"\0"*64
    def attempt(_):
        try:
            recover(admin,req,"ISSUE",tuple(sig))
        except RecoveryDenied as exc:
            return str(exc)
    with ThreadPoolExecutor(max_workers=8) as pool:
        results=list(pool.map(attempt,range(8)))
    assert results.count("M42300_RATE_LIMIT")==4
    assert count(c)==LIMIT


def test_budget_window_reset(admin):
    req=command(admin);c=req[0]
    reserve(c,"ISSUE",signatures(admin,c,"ISSUE")[0])
    with connect() as conn:
        conn.execute("UPDATE m42240.admin_recovery_budget SET window_start=0,last_seen=0,attempts=%s WHERE actor=%s",(LIMIT,c.actor))
    assert recover(admin,req,"ISSUE")=="ISSUE_ADMIN_RESET_SYNTHETIC_ONLY"
    assert count(c)==1


def test_gate(monkeypatch):
    monkeypatch.setenv("CI_M42300_DISPOSABLE","0")
    with pytest.raises(RuntimeError,match="M42300_DISPOSABLE_ONLY"):
        connect()
