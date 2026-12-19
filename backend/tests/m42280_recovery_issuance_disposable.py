"""M42280: same disposable PG18; no real role, database or runtime changes."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from hashlib import sha256
import hmac
import os
import re
from uuid import uuid4

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import pytest

from app.m42280_recovery_issuance_candidate import (
    Enrollment,enrollment_message,issuance_message,verify_proofs,
)
from app.m42270_password_recovery_candidate import Reset,RecoveryDenied,PURPOSES,payload,hash_digest
from m42270_password_recovery_disposable import connect as previous_connect, reset, matches, snapshot
from m42260_authenticator_lifecycle_disposable import enrolled, attest as prior_attest
from m42240_master_approval_disposable import sample, public, HASHER
from m42230_invitation_transaction_disposable import db_now
from m42340_identity_key_ownership_disposable import check_key_ownership,lock_identities

ENROLL_PURPOSES=("POSSESSION","NEW_RECOVERY","REVIEW")
DDL="""
CREATE TABLE m42240.credential_issuance(
 id uuid PRIMARY KEY, actor uuid NOT NULL REFERENCES m42240.identity,
 reviewer uuid NOT NULL REFERENCES m42240.identity,
 operation text NOT NULL CHECK(operation IN ('ENROLL','ISSUE_RESET')),
 command_digest text NOT NULL, recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 CHECK(actor<>reviewer)
);
REVOKE ALL ON m42240.credential_issuance
 FROM PUBLIC,m40680_auth,m40650_app,m40680_auth_login,m40650_ci_login;
CREATE TRIGGER m42280_rows BEFORE UPDATE OR DELETE ON m42240.credential_issuance
 FOR EACH ROW EXECUTE FUNCTION m42240.reject_audit_mutation();
CREATE TRIGGER m42280_truncate BEFORE TRUNCATE ON m42240.credential_issuance
 FOR EACH STATEMENT EXECUTE FUNCTION m42240.reject_audit_mutation();
"""


def gate():
    if os.environ.get("CI_M42280_DISPOSABLE")!="1":
        raise RuntimeError("M42280_DISPOSABLE_ONLY")


def connect():
    gate()
    return previous_connect()


def identities(conn,c):
    gate()
    prior_attest(conn)
    rows=conn.execute("""
      SELECT id,active,master,reviewer_eligible,email_verified,password_hash,public_key
      FROM m42240.identity WHERE id IN (%s,%s) ORDER BY id FOR UPDATE
    """,(c.actor,c.reviewer)).fetchall()
    by_id={r[0]:r for r in rows}
    a,v=by_id.get(c.actor),by_id.get(c.reviewer)
    if not a or not v or not (a[1] and a[2] and a[4] and v[1] and v[3] and v[4]):
        raise RecoveryDenied("M42280_CONTEXT")
    return a,v


def audit(conn,c,operation,message):
    if conn.execute("SELECT 1 FROM m42240.credential_issuance WHERE id=%s",(c.challenge,)).fetchone():
        raise RecoveryDenied("M42280_REPLAY")
    conn.execute("INSERT INTO m42240.credential_issuance(id,actor,reviewer,operation,command_digest) VALUES(%s,%s,%s,%s,%s)",
                 (c.challenge,c.actor,c.reviewer,operation,sha256(message(c,"POSSESSION")).hexdigest()))


def enroll(conn,c,*,bearer,password,signatures):
    gate()
    enrollment_message(c,"POSSESSION")
    if (type(bearer) is not str or not re.fullmatch(r"[0-9a-f]{64}",bearer)
            or type(password) is not str or not 1<=len(password)<=256):
        raise RecoveryDenied("M42280_CREDENTIAL")
    with conn.transaction():
        a,v=identities(conn,c)
        session=conn.execute("""SELECT bearer_digest,expiry FROM m42240.session
          WHERE id=%s AND actor=%s AND role='MASTER' AND NOT revoked FOR UPDATE""",
          (c.session,c.actor)).fetchone()
        now=db_now(conn)
        if (not session or session[1]<=now or c.expires>session[1]
                or not hmac.compare_digest(session[0],sha256(bearer.encode("ascii")).hexdigest())
                or type(a[5]) is not str or not a[5].startswith("$argon2id$")):
            raise RecoveryDenied("M42280_CREDENTIAL")
        # Prove possession before the password KDF; no unauthenticated grant.
        verify_proofs(c,enrollment_message,ENROLL_PURPOSES,(a[6],c.recovery,v[6]),signatures,now)
        check_key_ownership(conn, ((a[6],c.actor),(v[6],c.reviewer)), (c.recovery,), RecoveryDenied)
        if not matches(a[5],password):
            raise RecoveryDenied("M42280_CREDENTIAL")
        if conn.execute("SELECT 1 FROM m42240.authenticator_state WHERE actor=%s",(c.actor,)).fetchone():
            raise RecoveryDenied("M42280_ALREADY_ENROLLED")
        if conn.execute("SELECT 1 FROM m42240.authenticator_history WHERE actor=%s",(c.actor,)).fetchone():
            raise RecoveryDenied("M42280_HISTORY")
        audit(conn,c,"ENROLL",enrollment_message)
        conn.execute("INSERT INTO m42240.authenticator_state VALUES(%s,0,%s)",(c.actor,c.recovery))
        for key in (a[6],c.recovery):
            conn.execute("INSERT INTO m42240.authenticator_history VALUES(%s,%s)",(c.actor,sha256(key).hexdigest()))
        conn.execute("UPDATE m42240.session SET revoked=true WHERE actor=%s AND NOT revoked",(c.actor,))
        if db_now(conn)>=min(c.expires,session[1]):
            raise RecoveryDenied("M42280_EXPIRY")
    return "RECOVERY_ENROLLED_SYNTHETIC_ONLY"


def issue(conn,c,*,encoded,password,signatures):
    gate()
    issuance_message(c,"POSSESSION")
    if type(password) is not str or not 16<=len(password)<=256 or hash_digest(encoded)!=c.password_digest:
        raise RecoveryDenied("M42280_PASSWORD")
    with conn.transaction():
        a,v=identities(conn,c)
        state=conn.execute("SELECT generation,recovery_key FROM m42240.authenticator_state WHERE actor=%s FOR UPDATE",
                           (c.actor,)).fetchone()
        now=db_now(conn)
        if not state or state[0]!=c.generation:
            raise RecoveryDenied("M42280_GENERATION")
        verify_proofs(c,issuance_message,PURPOSES,(a[6],state[1],c.new_recovery,v[6]),signatures,now)
        if (type(a[5]) is not str or not a[5].startswith("$argon2id$")
                or not matches(encoded,password) or matches(a[5],password)):
            raise RecoveryDenied("M42280_PASSWORD")
        if conn.execute("SELECT 1 FROM m42240.authenticator_history WHERE actor=%s AND key_digest=%s",
                        (c.actor,sha256(c.new_recovery).hexdigest())).fetchone():
            raise RecoveryDenied("M42280_RETIRED_KEY")
        check_key_ownership(conn, ((a[6],c.actor),(state[1],c.actor),(v[6],c.reviewer)), (c.new_recovery,), RecoveryDenied)
        if conn.execute("SELECT 1 FROM m42240.reset_challenge WHERE actor=%s AND NOT consumed AND expires>%s",
                        (c.actor,now)).fetchone():
            raise RecoveryDenied("M42280_OUTSTANDING")
        if conn.execute("SELECT 1 FROM m42240.reset_challenge WHERE id=%s",(c.challenge,)).fetchone():
            raise RecoveryDenied("M42280_REPLAY")
        audit(conn,c,"ISSUE_RESET",issuance_message)
        conn.execute("UPDATE m42240.reset_challenge SET consumed=true WHERE actor=%s AND NOT consumed AND expires<=%s",
                     (c.actor,now))
        conn.execute("INSERT INTO m42240.reset_challenge VALUES(%s,%s,%s,%s,%s,%s,%s,false)",
                     (c.challenge,c.actor,c.reviewer,c.generation,c.expires,encoded,c.new_recovery))
        if db_now(conn)>=c.expires:
            raise RecoveryDenied("M42280_EXPIRY")
    return "RESET_ISSUED_SYNTHETIC_ONLY"


@pytest.fixture(scope="module",autouse=True)
def install():
    with connect() as conn:
        with conn.transaction():
            conn.execute(DDL)


def enrollment(sample,key=None):
    old,a,v,bearer,password=sample
    key=key or Ed25519PrivateKey.generate()
    with connect() as conn:
        c=Enrollment(old.master,old.reviewer,old.session,uuid4(),db_now(conn)+90,public(key))
    return c,dict(bearer=bearer,password=password,signatures=tuple(
        k.sign(enrollment_message(c,p)) for k,p in zip((a,key,v),ENROLL_PURPOSES))),key


def enrollment_state(c):
    with connect() as conn:
        return (conn.execute("SELECT generation,recovery_key FROM m42240.authenticator_state WHERE actor=%s",(c.actor,)).fetchone(),
                conn.execute("SELECT revoked FROM m42240.session WHERE id=%s",(c.session,)).fetchone()[0],
                conn.execute("SELECT count(*) FROM m42240.credential_issuance WHERE actor=%s",(c.actor,)).fetchone()[0])


def test_enroll_and_replay(sample):
    c,args,key=enrollment(sample)
    with connect() as conn:
        assert enroll(conn,c,**args)=="RECOVERY_ENROLLED_SYNTHETIC_ONLY"
    assert enrollment_state(c)==((0,public(key)),True,1)
    with connect() as conn,pytest.raises(RecoveryDenied):
        enroll(conn,c,**args)


@pytest.mark.parametrize("field",["bearer","password","possession","new","review","session","actor","expires"])
def test_enrollment_denied(sample,field):
    c,args,_=enrollment(sample)
    before=enrollment_state(c)
    if field in ("bearer","password"):
        args[field]="0"*64
    elif field in ("possession","new","review"):
        sig=list(args["signatures"]); sig[("possession","new","review").index(field)]=b"\0"*64
        args["signatures"]=tuple(sig)
    else:
        c2=replace(c,**{field:0 if field=="expires" else uuid4()})
    with connect() as conn,pytest.raises(RecoveryDenied):
        enroll(conn,c2 if field in ("session","actor","expires") else c,**args)
    assert enrollment_state(c)==before


def test_enroll_revoked_reviewer(sample):
    c,args,_=enrollment(sample)
    with connect() as conn:
        conn.execute("UPDATE m42240.identity SET reviewer_eligible=false WHERE id=%s",(c.reviewer,))
    with connect() as conn,pytest.raises(RecoveryDenied):
        enroll(conn,c,**args)
    assert enrollment_state(c)==(None,False,0)


def test_enroll_concurrent(sample):
    requests=[enrollment(sample) for _ in range(4)]
    def attempt(pair):
        c,args,_=pair
        try:
            with connect() as conn:
                return enroll(conn,c,**args)
        except RecoveryDenied:
            return "DENIED"
    with ThreadPoolExecutor(max_workers=4) as pool:
        results=list(pool.map(attempt,requests))
    assert results.count("RECOVERY_ENROLLED_SYNTHETIC_ONLY")==1
    assert results.count("DENIED")==3


def issuance(enrolled):
    old,recovery=enrolled
    key=Ed25519PrivateKey.generate()
    password="synthetic-M42280-new-password"
    encoded=HASHER.hash(password)
    with connect() as conn:
        generation=conn.execute("SELECT generation FROM m42240.authenticator_state WHERE actor=%s",(old[0].master,)).fetchone()[0]
        c=Reset(old[0].master,old[0].reviewer,uuid4(),generation,db_now(conn)+90,hash_digest(encoded),public(key))
    keys=(old[1],recovery,key,old[2])
    args=dict(encoded=encoded,password=password,signatures=tuple(k.sign(issuance_message(c,p)) for k,p in zip(keys,PURPOSES)))
    final=tuple(k.sign(payload(c,p)) for k,p in zip(keys,PURPOSES))
    return c,args,final


def issued(c):
    with connect() as conn:
        return (conn.execute("SELECT count(*) FROM m42240.reset_challenge WHERE actor=%s",(c.actor,)).fetchone()[0],
                conn.execute("SELECT count(*) FROM m42240.credential_issuance WHERE actor=%s",(c.actor,)).fetchone()[0])


def test_enroll_to_reset_end_to_end(sample):
    e,args,key=enrollment(sample)
    with connect() as conn:
        assert enroll(conn,e,**args)=="RECOVERY_ENROLLED_SYNTHETIC_ONLY"
    c,request,final=issuance((sample,key))
    with connect() as conn:
        assert issue(conn,c,**request)=="RESET_ISSUED_SYNTHETIC_ONLY"
    assert reset(c,final,request["password"])=="PASSWORD_RESET_SYNTHETIC_ONLY"
    assert snapshot(c)[0][1:]==(1,c.new_recovery)
    assert snapshot(c)[1:]==(0,True,1)
    assert issued(c)==(1,2)


@pytest.mark.parametrize("index",range(4))
def test_issue_requires_each_signature(enrolled,index):
    c,args,_=issuance(enrolled)
    sig=list(args["signatures"]);sig[index]=b"\0"*64;args["signatures"]=tuple(sig)
    with connect() as conn,pytest.raises(RecoveryDenied):
        issue(conn,c,**args)
    assert issued(c)==(0,0)


@pytest.mark.parametrize("field",["actor","reviewer","challenge","generation","expires","password_digest","new_recovery"])
def test_issue_context(enrolled,field):
    c,args,_=issuance(enrolled)
    changes=dict(actor=uuid4(),reviewer=uuid4(),challenge=uuid4(),generation=1,
                 expires=0,password_digest="f"*64,new_recovery=public(Ed25519PrivateKey.generate()))
    with connect() as conn,pytest.raises(RecoveryDenied):
        issue(conn,replace(c,**{field:changes[field]}),**args)
    assert issued(c)==(0,0)


def test_cross_domain_and_replay(enrolled):
    c,args,final=issuance(enrolled)
    with connect() as conn,pytest.raises(RecoveryDenied):
        issue(conn,c,**dict(args,signatures=final))
    with connect() as conn:
        assert issue(conn,c,**args)=="RESET_ISSUED_SYNTHETIC_ONLY"
    with pytest.raises(RecoveryDenied):
        reset(c,args["signatures"],args["password"])
    with connect() as conn,pytest.raises(RecoveryDenied):
        issue(conn,c,**args)
    assert issued(c)==(1,1)


def test_concurrent_issue_one_outstanding(enrolled):
    requests=[issuance(enrolled) for _ in range(4)]
    def attempt(pair):
        c,args,_=pair
        try:
            with connect() as conn:
                return issue(conn,c,**args)
        except RecoveryDenied:
            return "DENIED"
    with ThreadPoolExecutor(max_workers=4) as pool:
        results=list(pool.map(attempt,requests))
    assert results.count("RESET_ISSUED_SYNTHETIC_ONLY")==1
    assert results.count("DENIED")==3
    assert issued(requests[0][0])==(1,1)


def test_issue_rollback(enrolled):
    c,args,_=issuance(enrolled)
    with connect() as conn:
        with pytest.raises(RuntimeError,match="synthetic_rollback"):
            with conn.transaction():
                assert issue(conn,c,**args)=="RESET_ISSUED_SYNTHETIC_ONLY"
                raise RuntimeError("synthetic_rollback")
    assert issued(c)==(0,0)
    with connect() as conn:
        assert issue(conn,c,**args)=="RESET_ISSUED_SYNTHETIC_ONLY"


def test_expired_outstanding_replaced(enrolled):
    c,args,_=issuance(enrolled)
    with connect() as conn:
        assert issue(conn,c,**args)=="RESET_ISSUED_SYNTHETIC_ONLY"
        conn.execute("UPDATE m42240.reset_challenge SET expires=0 WHERE id=%s",(c.challenge,))
    new,other,_=issuance(enrolled)
    with connect() as conn:
        assert issue(conn,new,**other)=="RESET_ISSUED_SYNTHETIC_ONLY"
    assert issued(c)==(2,2)
    assert snapshot(c)[2] is True


def test_gate(monkeypatch):
    monkeypatch.setenv("CI_M42280_DISPOSABLE","0")
    with pytest.raises(RuntimeError,match="M42280_DISPOSABLE_ONLY"):
        connect()
