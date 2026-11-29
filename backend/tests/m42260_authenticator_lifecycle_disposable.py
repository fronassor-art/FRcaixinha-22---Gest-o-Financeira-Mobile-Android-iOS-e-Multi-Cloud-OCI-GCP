"""M42260 transaction experiment using existing M42240 and M40700 fixtures.

Recovery here means replacement of a lost possession key with password plus
pre-enrolled offline recovery key and independent reviewer. No password reset,
initial identity enrollment, real user, or new session issuance.
"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from hashlib import sha256
import os
from uuid import uuid4

from argon2.exceptions import VerificationError, InvalidHashError
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import pytest

from app.m42260_authenticator_lifecycle_candidate import (
    Replacement, LifecycleProofDenied, canonical, verify_replacement,
)
from m42240_master_approval_disposable import (
    sample, public, HASHER, submit, ApprovalDenied,
)
from m42250_master_security_disposable import connect as prior_connect, attest as prior_attest
from m42230_invitation_transaction_disposable import db_now
from m42340_identity_key_ownership_disposable import check_key_ownership,lock_identities

DDL = """
CREATE TABLE m42240.authenticator_challenge(
 id uuid PRIMARY KEY, actor uuid NOT NULL REFERENCES m42240.identity,
 reviewer uuid NOT NULL REFERENCES m42240.identity,
 generation bigint NOT NULL, operation text NOT NULL,
 new_key bytea NOT NULL CHECK(octet_length(new_key)=32),
 expires bigint NOT NULL, consumed boolean NOT NULL DEFAULT false
);
CREATE TABLE m42240.reset_challenge(
 id uuid PRIMARY KEY, actor uuid NOT NULL REFERENCES m42240.identity,
 reviewer uuid NOT NULL REFERENCES m42240.identity,
 generation bigint NOT NULL, expires bigint NOT NULL,
 new_hash text NOT NULL, new_recovery bytea NOT NULL CHECK(octet_length(new_recovery)=32),
 consumed boolean NOT NULL DEFAULT false, CHECK(actor<>reviewer)
);
REVOKE ALL ON m42240.reset_challenge FROM PUBLIC,m40680_auth,m40650_app,m40680_auth_login,m40650_ci_login;
CREATE TABLE m42240.authenticator_event(
 challenge uuid PRIMARY KEY REFERENCES m42240.authenticator_challenge,
 actor uuid NOT NULL REFERENCES m42240.identity,
 reviewer uuid NOT NULL REFERENCES m42240.identity,
 generation bigint NOT NULL, operation text NOT NULL,
 command_digest text NOT NULL,
 UNIQUE(actor,generation), CHECK(actor<>reviewer)
);
REVOKE ALL ON m42240.authenticator_state,m42240.authenticator_history,
 m42240.authenticator_challenge,m42240.authenticator_event
 FROM PUBLIC,m40680_auth,m40650_app,m40680_auth_login,m40650_ci_login;
CREATE TRIGGER m42260_event_rows BEFORE UPDATE OR DELETE ON m42240.authenticator_event
 FOR EACH ROW EXECUTE FUNCTION m42240.reject_audit_mutation();
CREATE TRIGGER m42260_event_truncate BEFORE TRUNCATE ON m42240.authenticator_event
 FOR EACH STATEMENT EXECUTE FUNCTION m42240.reject_audit_mutation();
"""


def gate():
    if os.environ.get("CI_M42260_DISPOSABLE")!="1":
        raise RuntimeError("M42260_DISPOSABLE_ONLY")


def connect():
    gate()
    return prior_connect()


def attest(conn):
    gate()
    prior_attest(conn)


def replace_authenticator(conn,c,*,password,authority_signature,new_signature,reviewer_signature):
    """Commit key replacement, generation, challenge, all session revokes and audit together."""
    attest(conn)
    payload=canonical(c,"CURRENT_OR_RECOVERY")
    if type(password) is not str or not 1<=len(password)<=256:
        raise LifecycleProofDenied("M42260_CREDENTIAL")
    with conn.transaction():
        # Serialize participating identities in the same order as Admin.
        lock_identities(conn,c.actor,c.reviewer)
        row=conn.execute("""
          SELECT i.public_key,i.password_hash,a.generation,a.recovery_key,
                 v.public_key
          FROM m42240.identity i
          JOIN m42240.authenticator_state a ON a.actor=i.id
          JOIN m42240.identity v ON v.id=%s AND v.active AND v.reviewer_eligible AND v.email_verified
          WHERE i.id=%s AND i.active AND i.master AND i.email_verified
          FOR UPDATE OF i,a,v
        """,(c.reviewer,c.actor)).fetchone()
        if row is None or c.generation!=row[2] or c.old_key!=row[0]:
            raise LifecycleProofDenied("M42260_CONTEXT")
        q=conn.execute("""
          SELECT actor,reviewer,generation,operation,new_key,expires
          FROM m42240.authenticator_challenge WHERE id=%s AND NOT consumed
          FOR UPDATE
        """,(c.challenge,)).fetchone()
        if q!=(c.actor,c.reviewer,c.generation,c.operation,c.new_key,c.expires):
            raise LifecycleProofDenied("M42260_CHALLENGE")
        if c.new_key==row[3] or row[4] in (row[0],row[3]):
            raise LifecycleProofDenied("M42260_KEY_SEPARATION")
        digest=sha256(c.new_key).hexdigest()
        if conn.execute("SELECT 1 FROM m42240.authenticator_history WHERE actor=%s AND key_digest=%s",
                        (c.actor,digest)).fetchone():
            raise LifecycleProofDenied("M42260_RETIRED_KEY")
        try:
            if type(row[1]) is not str or not row[1].startswith("$argon2id$") or not HASHER.verify(row[1],password):
                raise LifecycleProofDenied("M42260_CREDENTIAL")
        except (VerificationError,InvalidHashError):
            raise LifecycleProofDenied("M42260_CREDENTIAL") from None
        expected=Replacement(q[0],q[1],c.challenge,q[2],q[5],q[3],row[0],q[4])
        verify_replacement(c,expected=expected,
            current_or_recovery_key=row[0] if c.operation=="ROTATE" else row[3],
            reviewer_key=row[4],authority_signature=authority_signature,
            new_signature=new_signature,reviewer_signature=reviewer_signature,now=db_now(conn))
        check_key_ownership(conn, ((row[0],c.actor),(row[3],c.actor),(row[4],c.reviewer)), (c.new_key,), LifecycleProofDenied)
        conn.execute("UPDATE m42240.identity SET public_key=%s WHERE id=%s",(c.new_key,c.actor))
        if conn.execute("UPDATE m42240.authenticator_state SET generation=generation+1 WHERE actor=%s AND generation=%s RETURNING generation",
                        (c.actor,c.generation)).fetchone()!=(c.generation+1,):
            raise LifecycleProofDenied("M42260_GENERATION")
        conn.execute("INSERT INTO m42240.authenticator_history VALUES(%s,%s)",(c.actor,digest))
        conn.execute("UPDATE m42240.authenticator_challenge SET consumed=true WHERE actor=%s AND NOT consumed",(c.actor,))
        conn.execute("UPDATE m42240.reset_challenge SET consumed=true WHERE actor=%s AND NOT consumed",(c.actor,))
        conn.execute("UPDATE m42240.session SET revoked=true WHERE actor=%s AND NOT revoked",(c.actor,))
        conn.execute("INSERT INTO m42240.authenticator_event VALUES(%s,%s,%s,%s,%s,%s)",
                     (c.challenge,c.actor,c.reviewer,c.generation+1,c.operation,sha256(payload).hexdigest()))
        if db_now(conn)>=c.expires:
            raise LifecycleProofDenied("M42260_EXPIRY")
    return "AUTHENTICATOR_REPLACED_SYNTHETIC_ONLY"


@pytest.fixture(scope="module",autouse=True)
def install():
    with connect() as conn:
        with conn.transaction():
            conn.execute(DDL)


@pytest.fixture
def enrolled(sample):
    old,master,reviewer,bearer,password=sample
    recovery=Ed25519PrivateKey.generate()
    with connect() as conn:
        with conn.transaction():
            conn.execute("INSERT INTO m42240.authenticator_state VALUES(%s,0,%s)",(old.master,public(recovery)))
            for key in (master,recovery):
                conn.execute("INSERT INTO m42240.authenticator_history VALUES(%s,%s)",
                             (old.master,sha256(public(key)).hexdigest()))
    return sample,recovery


def challenge(enrolled,operation="ROTATE",new=None):
    sample,recovery=enrolled
    c=sample[0]
    new=Ed25519PrivateKey.generate() if new is None else new
    with connect() as conn:
        row=conn.execute("SELECT i.public_key,a.generation FROM m42240.identity i JOIN m42240.authenticator_state a ON a.actor=i.id WHERE i.id=%s",
                         (c.master,)).fetchone()
        req=Replacement(c.master,c.reviewer,uuid4(),row[1],db_now(conn)+90,operation,row[0],public(new))
        conn.execute("INSERT INTO m42240.authenticator_challenge VALUES(%s,%s,%s,%s,%s,%s,%s,false)",
                     (req.challenge,req.actor,req.reviewer,req.generation,req.operation,req.new_key,req.expires))
    return req,new


def sign(enrolled,req,new,authority=None):
    sample,recovery=enrolled
    key=authority if authority is not None else (sample[1] if req.operation=="ROTATE" else recovery)
    return dict(password=sample[4],
        authority_signature=key.sign(canonical(req,"CURRENT_OR_RECOVERY")),
        new_signature=new.sign(canonical(req,"NEW_POSSESSION")),
        reviewer_signature=sample[2].sign(canonical(req,"INDEPENDENT_REVIEW")))


def execute(enrolled,req,new,overrides=None,conn=None,authority=None):
    p=sign(enrolled,req,new,authority)
    p.update(overrides or {})
    if conn is not None:
        return replace_authenticator(conn,req,**p)
    with connect() as fresh:
        return replace_authenticator(fresh,req,**p)


def snapshot(req):
    with connect() as conn:
        state=conn.execute("SELECT i.public_key,a.generation FROM m42240.identity i JOIN m42240.authenticator_state a ON a.actor=i.id WHERE i.id=%s",(req.actor,)).fetchone()
        live=conn.execute("SELECT count(*) FROM m42240.session WHERE actor=%s AND NOT revoked",(req.actor,)).fetchone()[0]
        audit=conn.execute("SELECT count(*) FROM m42240.authenticator_event WHERE actor=%s",(req.actor,)).fetchone()[0]
        consumed=conn.execute("SELECT consumed FROM m42240.authenticator_challenge WHERE id=%s",(req.challenge,)).fetchone()[0]
        return state,live,audit,consumed


@pytest.mark.parametrize("operation",["ROTATE","RECOVER_AUTHENTICATOR"])
def test_replace_revokes_all_sessions_and_old_approval(enrolled,operation):
    req,new=challenge(enrolled,operation)
    with connect() as conn:
        # Two additional sessions of the same identity.
        conn.execute("INSERT INTO m42240.session VALUES(%s,%s,%s,'MASTER',%s,false),(%s,%s,%s,'MASTER',%s,false)",
                     (uuid4(),req.actor,"1"*64,req.expires+60,uuid4(),req.actor,"2"*64,req.expires+60))
    assert execute(enrolled,req,new)=="AUTHENTICATOR_REPLACED_SYNTHETIC_ONLY"
    assert snapshot(req)==((public(new),1),0,1,True)
    with pytest.raises(ApprovalDenied):
        submit(enrolled[0])
    with pytest.raises(LifecycleProofDenied):
        execute(enrolled,req,new)


@pytest.mark.parametrize("field,value",[
    ("password","wrong"),("authority_signature",b"\0"*64),
    ("new_signature",b"\0"*64),("reviewer_signature",b"\0"*64),
])
def test_invalid_factor_no_change(enrolled,field,value):
    req,new=challenge(enrolled,"RECOVER_AUTHENTICATOR")
    before=snapshot(req)
    with pytest.raises(LifecycleProofDenied):
        execute(enrolled,req,new,{field:value})
    assert snapshot(req)==before


def test_old_key_not_recovery_authority(enrolled):
    req,new=challenge(enrolled,"RECOVER_AUTHENTICATOR")
    with pytest.raises(LifecycleProofDenied):
        execute(enrolled,req,new,authority=enrolled[0][1])
    assert snapshot(req)[0][1]==0


def test_recovery_key_not_rotation_authority(enrolled):
    req,new=challenge(enrolled)
    with pytest.raises(LifecycleProofDenied):
        execute(enrolled,req,new,authority=enrolled[1])
    assert snapshot(req)[0][1]==0


@pytest.mark.parametrize("change",["reviewer","operation","generation","expires","challenge"])
def test_signed_command_mismatch(enrolled,change):
    req,new=challenge(enrolled)
    values=dict(reviewer=uuid4(),operation="RECOVER_AUTHENTICATOR",generation=1,
                expires=req.expires-1,challenge=uuid4())
    before=snapshot(req)
    with pytest.raises(LifecycleProofDenied):
        execute(enrolled,replace(req,**{change:values[change]}),new)
    assert snapshot(req)==before


def test_expired_challenge(enrolled):
    req,new=challenge(enrolled)
    with connect() as conn:
        conn.execute("UPDATE m42240.authenticator_challenge SET expires=0 WHERE id=%s",(req.challenge,))
    with pytest.raises(LifecycleProofDenied):
        execute(enrolled,replace(req,expires=0),new)
    assert snapshot(req)[0][1]==0


def test_reviewer_revoked(enrolled):
    req,new=challenge(enrolled)
    with connect() as conn:
        conn.execute("UPDATE m42240.identity SET reviewer_eligible=false WHERE id=%s",(req.reviewer,))
    with pytest.raises(LifecycleProofDenied):
        execute(enrolled,req,new)
    assert snapshot(req)[0][1]==0


def test_retired_key_cannot_be_reinstalled(enrolled):
    req,new=challenge(enrolled)
    assert execute(enrolled,req,new)=="AUTHENTICATOR_REPLACED_SYNTHETIC_ONLY"
    second,old=challenge(enrolled,new=enrolled[0][1])
    with pytest.raises(LifecycleProofDenied,match="RETIRED_KEY"):
        execute(enrolled,second,old,authority=new)
    assert snapshot(req)[0]==(public(new),1)


def test_competing_challenges_one_winner(enrolled):
    pairs=[challenge(enrolled) for _ in range(8)]
    def attempt(pair):
        try:
            return execute(enrolled,*pair)
        except LifecycleProofDenied:
            return "DENIED"
    with ThreadPoolExecutor(max_workers=8) as pool:
        results=list(pool.map(attempt,pairs))
    assert results.count("AUTHENTICATOR_REPLACED_SYNTHETIC_ONLY")==1
    assert results.count("DENIED")==7
    assert snapshot(pairs[0][0])[1:]==(0,1,True)


def test_rollback_preserves_key_sessions_and_challenge(enrolled):
    req,new=challenge(enrolled)
    before=snapshot(req)
    with connect() as conn:
        with pytest.raises(RuntimeError,match="synthetic_rollback"):
            with conn.transaction():
                assert execute(enrolled,req,new,conn=conn)=="AUTHENTICATOR_REPLACED_SYNTHETIC_ONLY"
                raise RuntimeError("synthetic_rollback")
    assert snapshot(req)==before
    assert execute(enrolled,req,new)=="AUTHENTICATOR_REPLACED_SYNTHETIC_ONLY"


def test_distinct_signature_purposes(enrolled):
    req,new=challenge(enrolled)
    p=sign(enrolled,req,new)
    with pytest.raises(LifecycleProofDenied):
        execute(enrolled,req,new,{"new_signature":p["authority_signature"]})
    assert snapshot(req)[0][1]==0


def test_gate_before_connection(monkeypatch):
    monkeypatch.setenv("CI_M42260_DISPOSABLE","0")
    with pytest.raises(RuntimeError,match="M42260_DISPOSABLE_ONLY"):
        connect()
