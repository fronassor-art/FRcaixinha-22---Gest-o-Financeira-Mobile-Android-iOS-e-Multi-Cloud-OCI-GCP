"""M42240: synthetic Master password + possession + independent approval.

Only the existing M40700 disposable PG18. No router, production credentials,
account activation, email, migrations, new PostgreSQL roles or real grants.
"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from hashlib import sha256
import hmac
import json
import os
import re
import secrets
from uuid import UUID, uuid4
from types import SimpleNamespace

from argon2 import PasswordHasher, Type
from argon2.exceptions import VerificationError, InvalidHashError
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey, Ed25519PublicKey,
)
import pytest

from m42230_invitation_transaction_disposable import (
    connect as previous_connect, attest as previous_attest, db_now, public,
)
from app.admin_onboarding_workflow import EDGES
from m42340_identity_key_ownership_disposable import check_key_ownership,lock_identities


from app.m42539_master_approval_core import (
    ApprovalDenied, Command, message, validate_proof_shape,
    verify_locked_approval, require_current_deadline,
)


# Low cost exclusively for synthetic CI. Never a production password policy.
HASHER = PasswordHasher(time_cost=2, memory_cost=8192, parallelism=1, type=Type.ID)
HEX = re.compile(r"[0-9a-f]{64}\Z")
ZERO = "0"*64
SCHEMA = """
CREATE SCHEMA m42240;
REVOKE ALL ON SCHEMA m42240 FROM PUBLIC;
CREATE TABLE m42240.identity(
 id uuid PRIMARY KEY, active boolean NOT NULL, master boolean NOT NULL,
 reviewer_eligible boolean NOT NULL, email_verified boolean NOT NULL,
 password_hash text, public_key bytea,
 CHECK(public_key IS NULL OR octet_length(public_key)=32)
);
CREATE TABLE m42240.session(
 id uuid PRIMARY KEY, actor uuid NOT NULL REFERENCES m42240.identity,
 bearer_digest text NOT NULL, role text NOT NULL, expiry bigint NOT NULL,
 revoked boolean NOT NULL
);
CREATE TABLE m42240.tenant(id uuid PRIMARY KEY, active boolean NOT NULL);
CREATE TABLE m42240.document(
 id uuid PRIMARY KEY, digest text NOT NULL, published boolean NOT NULL
);
CREATE TABLE m42240.request(
 id uuid PRIMARY KEY, tenant uuid NOT NULL REFERENCES m42240.tenant,
 candidate uuid NOT NULL REFERENCES m42240.identity,
 document uuid NOT NULL REFERENCES m42240.document,
 recipient_digest text NOT NULL,
 state text NOT NULL, revision bigint NOT NULL,
 challenge uuid UNIQUE NOT NULL, expires bigint NOT NULL,
 previous_hash text NOT NULL
);
CREATE TABLE m42240.audit(
 request_id uuid NOT NULL REFERENCES m42240.request,
 revision bigint NOT NULL, challenge uuid UNIQUE NOT NULL,
 actor uuid NOT NULL REFERENCES m42240.identity,
 reviewer uuid NOT NULL REFERENCES m42240.identity,
 command_digest text NOT NULL, previous_hash text NOT NULL,
 event_hash text UNIQUE NOT NULL, recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(request_id,revision), CHECK(actor<>reviewer)
);
CREATE TABLE m42240.authenticator_state(
 actor uuid PRIMARY KEY REFERENCES m42240.identity,
 generation bigint NOT NULL CHECK(generation>=0),
 recovery_key bytea NOT NULL CHECK(octet_length(recovery_key)=32)
);
CREATE TABLE m42240.authenticator_history(
 actor uuid REFERENCES m42240.identity,
 key_digest text NOT NULL,
 PRIMARY KEY(actor,key_digest)
);
REVOKE ALL ON ALL TABLES IN SCHEMA m42240 FROM PUBLIC;
REVOKE ALL ON m42240.authenticator_state,m42240.authenticator_history
 FROM m40680_auth,m40650_app,m40680_auth_login,m40650_ci_login;
CREATE FUNCTION m42240.reject_audit_mutation() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $m42250$
BEGIN
 RAISE EXCEPTION 'M42250_AUDIT_APPEND_ONLY' USING ERRCODE='42501';
END $m42250$;
REVOKE ALL ON FUNCTION m42240.reject_audit_mutation() FROM PUBLIC;
CREATE TABLE m42240.context_epoch(
 kind text NOT NULL CHECK(kind IN ('identity','authenticator_state','tenant',
     'admin_role_grant','request','document','initial_credential_challenge','session')),
 object_id uuid NOT NULL, epoch bigint NOT NULL CHECK(epoch>0),
 PRIMARY KEY(kind,object_id)
);
REVOKE ALL ON m42240.context_epoch
 FROM PUBLIC,m40680_auth,m40650_app,m40680_auth_login,m40650_ci_login;
CREATE FUNCTION m42240.bump_context_epoch() RETURNS trigger
 LANGUAGE plpgsql SET search_path=pg_catalog AS $m42410$
DECLARE k uuid;
BEGIN
 IF TG_OP='UPDATE' THEN
   IF to_jsonb(OLD)->>TG_ARGV[0] IS DISTINCT FROM to_jsonb(NEW)->>TG_ARGV[0] THEN
     RAISE EXCEPTION 'M42410_CONTEXT_ID_IMMUTABLE';
   END IF;
   IF to_jsonb(OLD)=to_jsonb(NEW) THEN RETURN NEW; END IF;
 END IF;
 IF TG_OP='DELETE' THEN k=(to_jsonb(OLD)->>TG_ARGV[0])::uuid;
 ELSE k=(to_jsonb(NEW)->>TG_ARGV[0])::uuid; END IF;
 INSERT INTO m42240.context_epoch(kind,object_id,epoch) VALUES(TG_TABLE_NAME,k,1)
 ON CONFLICT(kind,object_id) DO UPDATE SET epoch=context_epoch.epoch+1;
 IF TG_OP='DELETE' THEN RETURN OLD; END IF;
 RETURN NEW;
END $m42410$;
REVOKE ALL ON FUNCTION m42240.bump_context_epoch() FROM PUBLIC,
 m40680_auth,m40650_app,m40680_auth_login,m40650_ci_login;
CREATE TABLE m42240.context_epoch_event(
 kind text NOT NULL, object_id uuid NOT NULL, epoch bigint NOT NULL CHECK(epoch>0),
 recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(kind,object_id,epoch),
 FOREIGN KEY(kind,object_id) REFERENCES m42240.context_epoch(kind,object_id)
);
REVOKE ALL ON m42240.context_epoch_event FROM PUBLIC,m40680_auth,m40650_app,m40680_auth_login,m40650_ci_login;
CREATE FUNCTION m42240.guard_epoch_head() RETURNS trigger
 LANGUAGE plpgsql SET search_path=pg_catalog AS $m42420$
BEGIN
 IF TG_OP='INSERT' THEN
   IF NEW.epoch<>1 THEN RAISE EXCEPTION 'M42420_EPOCH_SEQUENCE'; END IF;
 ELSIF (OLD.kind,OLD.object_id) IS DISTINCT FROM (NEW.kind,NEW.object_id)
      OR NEW.epoch<>OLD.epoch+1 THEN
   RAISE EXCEPTION 'M42420_EPOCH_SEQUENCE';
 END IF;
 RETURN NEW;
END $m42420$;
CREATE FUNCTION m42240.record_epoch_event() RETURNS trigger
 LANGUAGE plpgsql SET search_path=pg_catalog AS $m42420$
BEGIN
 INSERT INTO m42240.context_epoch_event(kind,object_id,epoch)
 VALUES(NEW.kind,NEW.object_id,NEW.epoch);
 RETURN NEW;
END $m42420$;
REVOKE ALL ON FUNCTION m42240.guard_epoch_head(),m42240.record_epoch_event() FROM PUBLIC,m40680_auth,m40650_app,m40680_auth_login,m40650_ci_login;
CREATE TRIGGER m42420_head_guard BEFORE INSERT OR UPDATE ON m42240.context_epoch
 FOR EACH ROW EXECUTE FUNCTION m42240.guard_epoch_head();
CREATE TRIGGER m42420_head_event AFTER INSERT OR UPDATE ON m42240.context_epoch
 FOR EACH ROW EXECUTE FUNCTION m42240.record_epoch_event();
CREATE TRIGGER m42420_head_delete BEFORE DELETE ON m42240.context_epoch
 FOR EACH ROW EXECUTE FUNCTION m42240.reject_audit_mutation();
CREATE TRIGGER m42420_event_rows BEFORE UPDATE OR DELETE ON m42240.context_epoch_event
 FOR EACH ROW EXECUTE FUNCTION m42240.reject_audit_mutation();
CREATE TRIGGER m42410_context_epoch AFTER INSERT OR UPDATE OR DELETE ON m42240.identity FOR EACH ROW EXECUTE FUNCTION m42240.bump_context_epoch('id');
CREATE TRIGGER m42410_context_epoch AFTER INSERT OR UPDATE OR DELETE ON m42240.authenticator_state FOR EACH ROW EXECUTE FUNCTION m42240.bump_context_epoch('actor');
CREATE TRIGGER m42410_context_epoch AFTER INSERT OR UPDATE OR DELETE ON m42240.tenant FOR EACH ROW EXECUTE FUNCTION m42240.bump_context_epoch('id');
CREATE TRIGGER m42410_context_epoch AFTER INSERT OR UPDATE OR DELETE ON m42240.request FOR EACH ROW EXECUTE FUNCTION m42240.bump_context_epoch('id');
CREATE TRIGGER m42410_context_epoch AFTER INSERT OR UPDATE OR DELETE ON m42240.document FOR EACH ROW EXECUTE FUNCTION m42240.bump_context_epoch('id');
CREATE TRIGGER m42410_context_epoch AFTER INSERT OR UPDATE OR DELETE ON m42240.session FOR EACH ROW EXECUTE FUNCTION m42240.bump_context_epoch('id');
CREATE TRIGGER m42420_no_truncate BEFORE TRUNCATE ON m42240.context_epoch FOR EACH STATEMENT EXECUTE FUNCTION m42240.reject_audit_mutation();
CREATE TRIGGER m42420_no_truncate BEFORE TRUNCATE ON m42240.context_epoch_event FOR EACH STATEMENT EXECUTE FUNCTION m42240.reject_audit_mutation();
CREATE TRIGGER m42420_no_truncate BEFORE TRUNCATE ON m42240.identity FOR EACH STATEMENT EXECUTE FUNCTION m42240.reject_audit_mutation();
CREATE TRIGGER m42420_no_truncate BEFORE TRUNCATE ON m42240.authenticator_state FOR EACH STATEMENT EXECUTE FUNCTION m42240.reject_audit_mutation();
CREATE TRIGGER m42420_no_truncate BEFORE TRUNCATE ON m42240.tenant FOR EACH STATEMENT EXECUTE FUNCTION m42240.reject_audit_mutation();
CREATE TRIGGER m42420_no_truncate BEFORE TRUNCATE ON m42240.request FOR EACH STATEMENT EXECUTE FUNCTION m42240.reject_audit_mutation();
CREATE TRIGGER m42420_no_truncate BEFORE TRUNCATE ON m42240.document FOR EACH STATEMENT EXECUTE FUNCTION m42240.reject_audit_mutation();
CREATE TRIGGER m42420_no_truncate BEFORE TRUNCATE ON m42240.session FOR EACH STATEMENT EXECUTE FUNCTION m42240.reject_audit_mutation();
CREATE FUNCTION m42240.guard_session_monotonic() RETURNS trigger
 LANGUAGE plpgsql SET search_path=pg_catalog AS $m42410$
BEGIN
 IF (OLD.revoked AND NOT NEW.revoked) OR NEW.expiry>OLD.expiry
    OR (OLD.id,OLD.actor,OLD.role,OLD.bearer_digest)
       IS DISTINCT FROM (NEW.id,NEW.actor,NEW.role,NEW.bearer_digest) THEN
   RAISE EXCEPTION 'M42410_SESSION_IMMUTABLE';
 END IF;
 RETURN NEW;
END $m42410$;
REVOKE ALL ON FUNCTION m42240.guard_session_monotonic() FROM PUBLIC,
 m40680_auth,m40650_app,m40680_auth_login,m40650_ci_login;
CREATE TRIGGER m42410_session_monotonic BEFORE UPDATE ON m42240.session
 FOR EACH ROW EXECUTE FUNCTION m42240.guard_session_monotonic();
CREATE TRIGGER m42590_session_no_delete BEFORE DELETE ON m42240.session
 FOR EACH ROW EXECUTE FUNCTION m42240.reject_audit_mutation();
CREATE TABLE m42240.approval_issuance(
 request_id uuid PRIMARY KEY REFERENCES m42240.request,
 challenge uuid UNIQUE NOT NULL, master uuid NOT NULL REFERENCES m42240.identity,
 nonce uuid NOT NULL, command_digest text NOT NULL CHECK(command_digest ~ '^[0-9a-f]{64}$'),
 intent_digest text NOT NULL CHECK(intent_digest ~ '^[0-9a-f]{64}$'),
 issued_at bigint NOT NULL, expires bigint NOT NULL CHECK(expires>issued_at),
 UNIQUE(master,nonce)
);
REVOKE ALL ON m42240.approval_issuance FROM PUBLIC,m40680_auth,m40650_app,m40680_auth_login,m40650_ci_login;
CREATE TRIGGER m42600_issuance_rows BEFORE UPDATE OR DELETE ON m42240.approval_issuance
 FOR EACH ROW EXECUTE FUNCTION m42240.reject_audit_mutation();
CREATE TRIGGER m42600_issuance_truncate BEFORE TRUNCATE ON m42240.approval_issuance
 FOR EACH STATEMENT EXECUTE FUNCTION m42240.reject_audit_mutation();
"""


def connect():
    if os.environ.get("CI_M42240_DISPOSABLE") != "1":
        raise RuntimeError("M42240_DISPOSABLE_ONLY")
    return previous_connect()


def attest(conn):
    if os.environ.get("CI_M42240_DISPOSABLE") != "1":
        raise RuntimeError("M42240_DISPOSABLE_ONLY")
    previous_attest(conn)



def read_context_epochs(conn,keys,denied=ApprovalDenied):
    # Each underlying row is already locked by context(); writers advance
    # the epoch in that same transaction. Missing history now fails closed.
    epochs=[]
    for kind,object_id in keys:
        row=conn.execute("""SELECT h.epoch,(SELECT count(*) FROM m42240.context_epoch_event e
              WHERE e.kind=h.kind AND e.object_id=h.object_id),
              (SELECT max(e.epoch) FROM m42240.context_epoch_event e
               WHERE e.kind=h.kind AND e.object_id=h.object_id)
              FROM m42240.context_epoch h WHERE h.kind=%s AND h.object_id=%s""",
                         (kind,object_id)).fetchone()
        if row is None or row[0]!=row[1] or row[0]!=row[2]:
            raise denied("M42420_EPOCH_HISTORY")
        epochs.append(row[0])
    return tuple(epochs)


def approval_epochs(conn,c):
    return read_context_epochs(conn, (("identity",c.master),("identity",c.reviewer),
        ("identity",c.candidate),("session",c.session),("tenant",c.tenant),
        ("document",c.document),("request",c.request)))


def approval_authenticators(conn,c):
    # Caller holds both identity locks. Existing authenticator rows are locked
    # as well; enrollment inserts must acquire the parent FK lock.
    result=[]
    for actor in sorted((c.master,c.reviewer)):
        row=conn.execute("SELECT generation FROM m42240.authenticator_state WHERE actor=%s FOR UPDATE",
                         (actor,)).fetchone()
        if row is None:
            # A removed authenticator is not a never-enrolled identity.
            if conn.execute("""SELECT 1 FROM m42240.context_epoch
                   WHERE kind='authenticator_state' AND object_id=%s""",(actor,)).fetchone():
                raise ApprovalDenied("M42590_AUTHENTICATOR_CONTEXT")
            pair=(0,0)
        else:
            pair=(*read_context_epochs(conn,(("authenticator_state",actor),)),row[0])
        result.append((actor,pair))
    by_actor=dict(result)
    return (*by_actor[c.master],*by_actor[c.reviewer])


def locked_approval_row(conn,c,*,expected_state="MASTER_REVIEW"):
    attest(conn)
    if expected_state not in ("MASTER_REVIEW","APPROVED","REVOKED"):
        raise ApprovalDenied("M42620_STATE")
    lock_identities(conn,c.master,c.reviewer,c.candidate)
    row=conn.execute("""
      SELECT r.tenant,r.candidate,r.document,r.challenge,r.revision,r.expires,
             d.digest,r.recipient_digest,r.previous_hash,s.bearer_digest,
             s.expiry,m.password_hash,m.public_key,v.public_key
      FROM m42240.request r
      JOIN m42240.session s ON s.id=%s AND s.actor=%s
         AND s.role='MASTER' AND NOT s.revoked
      JOIN m42240.identity m ON m.id=s.actor AND m.active AND m.master AND m.email_verified
      JOIN m42240.identity v ON v.id=%s AND v.active AND v.reviewer_eligible AND v.email_verified
      JOIN m42240.identity u ON u.id=r.candidate AND u.active AND u.email_verified
         AND NOT u.master
      JOIN m42240.tenant t ON t.id=r.tenant AND t.active
      JOIN m42240.document d ON d.id=r.document AND d.published
      WHERE r.id=%s AND r.state=%s
      FOR UPDATE OF r,s,m,v,u,t,d
    """,(c.session,c.master,c.reviewer,c.request,expected_state)).fetchone()
    if row is None:
        raise ApprovalDenied("M42240_CONTEXT")
    if row[1]!=c.candidate:
        raise ApprovalDenied("M42240_CONTEXT")
    return (*row,approval_epochs(conn,SimpleNamespace(master=c.master,reviewer=c.reviewer,candidate=c.candidate,session=c.session,tenant=row[0],document=row[2],request=c.request)),approval_authenticators(conn,c))


def require_issued_challenge(conn,c,now,*,required):
    row=conn.execute("""SELECT challenge,master,command_digest,issued_at,expires
        FROM m42240.approval_issuance WHERE request_id=%s FOR UPDATE""",(c.request,)).fetchone()
    if row is None:
        if required:
            raise ApprovalDenied("M42600_ISSUANCE_REQUIRED")
        return
    if (row[:3]!=(c.challenge,c.master,sha256(message(c,"MASTER_POSSESSION")).hexdigest())
            or type(now) is not int or not row[3]<=now<row[4] or row[4]!=c.expires):
        raise ApprovalDenied("M42600_ISSUANCE")


def approve_candidate(conn, c, *, bearer, password, possession, review, require_issued=False, decision="APPROVED", origin=None):
    """Trusted synthetic executor: atomic transition + audit, never activation."""
    attest(conn)
    if decision not in ("APPROVED","REVOKED") or (decision=="REVOKED" and not require_issued):
        raise ApprovalDenied("M42620_DECISION")
    validate_proof_shape(c,bearer,password,possession,review)
    with conn.transaction():
        row=locked_approval_row(conn,c)
        if origin is not None:
            origin(conn,c,bearer)
        verified_at=db_now(conn)
        digest,event_hash=verify_locked_approval(
            c,row,now=verified_at,bearer=bearer,password=password,
            possession=possession,review=review,verify_password=HASHER.verify,decision=decision)
        require_issued_challenge(conn,c,verified_at,required=require_issued)
        check_key_ownership(conn, ((row[12],c.master),(row[13],c.reviewer)), (), ApprovalDenied)
        before_cas=db_now(conn)
        require_current_deadline(c,row[10],before_cas,not_before=verified_at)
        if conn.execute("""
            UPDATE m42240.request SET state=%s,revision=revision+1,previous_hash=%s
            WHERE id=%s AND revision=%s AND state='MASTER_REVIEW'
            RETURNING revision
        """,(decision,event_hash,c.request,c.revision)).fetchone()!=(c.revision+1,):
            raise ApprovalDenied("M42240_REVISION")
        conn.execute("""
            INSERT INTO m42240.audit(request_id,revision,challenge,actor,reviewer,
                                   command_digest,previous_hash,event_hash)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s)
        """,(c.request,c.revision+1,c.challenge,c.master,c.reviewer,
             digest,c.previous_hash,event_hash))
        if origin is not None:
            origin(conn,c,bearer)
        require_current_deadline(c,row[10],db_now(conn),not_before=before_cas)
    return decision+"_SYNTHETIC_ONLY"


@pytest.fixture(scope="module",autouse=True)
def bootstrap():
    with connect() as conn:
        with conn.transaction():
            conn.execute(SCHEMA)


@pytest.fixture
def sample():
    a,b=Ed25519PrivateKey.generate(),Ed25519PrivateKey.generate()
    bearer=secrets.token_hex(32)
    password=secrets.token_urlsafe(24)
    with connect() as conn:
        now=db_now(conn)
        c=Command(*(uuid4() for _ in range(8)),0,now+90,"a"*64,"b"*64,ZERO,(1,)*7,(0,)*4)
        with conn.transaction():
            conn.execute("INSERT INTO m42240.identity VALUES(%s,true,true,false,true,%s,%s)",
                         (c.master,HASHER.hash(password),public(a)))
            conn.execute("INSERT INTO m42240.identity VALUES(%s,true,false,true,true,NULL,%s)",
                         (c.reviewer,public(b)))
            conn.execute("INSERT INTO m42240.identity VALUES(%s,true,false,false,true,NULL,NULL)",
                         (c.candidate,))
            conn.execute("INSERT INTO m42240.session VALUES(%s,%s,%s,'MASTER',%s,false)",
                         (c.session,c.master,sha256(bearer.encode()).hexdigest(),now+180))
            conn.execute("INSERT INTO m42240.tenant VALUES(%s,true)",(c.tenant,))
            conn.execute("INSERT INTO m42240.document VALUES(%s,%s,true)",
                         (c.document,c.document_hash))
            conn.execute("INSERT INTO m42240.request VALUES(%s,%s,%s,%s,%s,'MASTER_REVIEW',%s,%s,%s,%s)",
                         (c.request,c.tenant,c.candidate,c.document,c.recipient_digest,
                          c.revision,c.challenge,c.expires,c.previous_hash))
    return c,a,b,bearer,password


def proofs(sample,c=None):
    original,a,b,bearer,password=sample
    c=original if c is None else c
    return dict(bearer=bearer,password=password,
                possession=a.sign(message(c,"MASTER_POSSESSION")),
                review=b.sign(message(c,"INDEPENDENT_REVIEW")))


def submit(sample,c=None,overrides=None,conn=None):
    c=sample[0] if c is None else c
    p=proofs(sample,c)
    p.update(overrides or {})
    if conn is not None:
        return approve_candidate(conn,c,**p)
    with connect() as fresh:
        return approve_candidate(fresh,c,**p)


def state(c):
    with connect() as conn:
        row=conn.execute("SELECT state,revision,previous_hash FROM m42240.request WHERE id=%s",
                         (c.request,)).fetchone()
        events=conn.execute("SELECT revision,previous_hash,event_hash FROM m42240.audit WHERE request_id=%s",
                            (c.request,)).fetchall()
        return row,events


def unchanged(c):
    assert state(c)==(("MASTER_REVIEW",0,ZERO),[])


def test_approval_atomic_audit_and_replay(sample):
    c=sample[0]
    assert submit(sample)=="APPROVED_SYNTHETIC_ONLY"
    row,events=state(c)
    assert row[:2]==("APPROVED",1)
    assert len(events)==1 and events[0]==(1,ZERO,row[2])
    with pytest.raises(ApprovalDenied):
        submit(sample)
    assert state(c)==(row,events)


@pytest.mark.parametrize("field,value",[
    ("bearer","0"*64),("password","wrong-password"),
    ("possession",b"\0"*64),("review",b"\0"*64),
    ("possession",b""),("review",b""),
])
def test_wrong_factor_or_reviewer_signature(sample,field,value):
    with pytest.raises(ApprovalDenied):
        submit(sample,overrides={field:value})
    unchanged(sample[0])


def test_distinct_signature_domains(sample):
    p=proofs(sample)
    with pytest.raises(ApprovalDenied):
        submit(sample,overrides={"possession":p["review"],"review":p["possession"]})
    unchanged(sample[0])


@pytest.mark.parametrize("field,value",[
    ("tenant",uuid4()),("candidate",uuid4()),("document",uuid4()),
    ("document_hash","c"*64),("recipient_digest","d"*64),
    ("challenge",uuid4()),("revision",1),("previous_hash","e"*64),
    ("session",uuid4()),
])
def test_signed_but_wrong_context(sample,field,value):
    with pytest.raises(ApprovalDenied):
        submit(sample,replace(sample[0],**{field:value}))
    unchanged(sample[0])


@pytest.mark.parametrize("field,source",[
    ("reviewer","master"),("reviewer","candidate"),("candidate","master"),
])
def test_self_approval_rejected(sample,field,source):
    c=sample[0]
    with pytest.raises(ApprovalDenied):
        message(replace(c,**{field:getattr(c,source)}),"MASTER_POSSESSION")
    unchanged(c)


@pytest.mark.parametrize("sql,field",[
    ("UPDATE m42240.identity SET master=false WHERE id=%s","master"),
    ("UPDATE m42240.identity SET active=false WHERE id=%s","master"),
    ("UPDATE m42240.identity SET email_verified=false WHERE id=%s","master"),
    ("UPDATE m42240.identity SET reviewer_eligible=false WHERE id=%s","reviewer"),
    ("UPDATE m42240.identity SET active=false WHERE id=%s","reviewer"),
    ("UPDATE m42240.identity SET email_verified=false WHERE id=%s","candidate"),
    ("UPDATE m42240.identity SET active=false WHERE id=%s","candidate"),
    ("UPDATE m42240.session SET revoked=true WHERE id=%s","session"),
    ("UPDATE m42240.session SET expiry=0 WHERE id=%s","session"),
    ("UPDATE m42240.tenant SET active=false WHERE id=%s","tenant"),
    ("UPDATE m42240.document SET published=false WHERE id=%s","document"),
    ("UPDATE m42240.document SET digest=repeat('f',64) WHERE id=%s","document"),
])
def test_context_revoked_after_signing(sample,sql,field):
    c=sample[0]
    p=proofs(sample)
    with connect() as conn:
        conn.execute(sql,(getattr(c,field),))
    with pytest.raises(ApprovalDenied):
        submit(sample,overrides=p)
    unchanged(c)


def test_same_key_even_for_distinct_identities(sample):
    c,a,_,_,_=sample
    with connect() as conn:
        conn.execute("UPDATE m42240.identity SET public_key=%s WHERE id=%s",(public(a),c.reviewer))
        fresh=replace(c,epochs=approval_epochs(conn,c))
    with pytest.raises(ApprovalDenied,match="M42240_CREDENTIALS"):
        submit(sample,fresh,overrides={"review":a.sign(message(fresh,"INDEPENDENT_REVIEW"))})
    unchanged(c)


def test_expired_challenge(sample):
    c=replace(sample[0],expires=0)
    with connect() as conn:
        conn.execute("UPDATE m42240.request SET expires=0 WHERE id=%s",(c.request,))
        c=replace(c,epochs=approval_epochs(conn,c))
    with pytest.raises(ApprovalDenied,match="M42240_EXPIRY"):
        submit(sample,c)
    unchanged(c)


def test_rotation_invalidates_old_possession_proof(sample):
    c=sample[0]
    with connect() as conn:
        conn.execute("UPDATE m42240.identity SET public_key=%s WHERE id=%s",
                     (public(Ed25519PrivateKey.generate()),c.master))
        fresh=replace(c,epochs=approval_epochs(conn,c))
    with pytest.raises(ApprovalDenied,match="M42580_CONTEXT_EPOCH"):
        submit(sample)
    with pytest.raises(ApprovalDenied,match="M42240_CREDENTIALS"):
        submit(sample,fresh)
    unchanged(c)


def test_concurrent_approval_one_winner(sample):
    def attempt(_):
        try:
            return submit(sample)
        except ApprovalDenied:
            return "DENIED"
    with ThreadPoolExecutor(max_workers=8) as pool:
        results=list(pool.map(attempt,range(16)))
    assert results.count("APPROVED_SYNTHETIC_ONLY")==1
    assert results.count("DENIED")==15
    assert len(state(sample[0])[1])==1


def test_rollback_keeps_request_and_audit_consistent(sample):
    c=sample[0]
    with connect() as conn:
        with pytest.raises(RuntimeError,match="synthetic_rollback"):
            with conn.transaction():
                assert submit(sample,conn=conn)=="APPROVED_SYNTHETIC_ONLY"
                raise RuntimeError("synthetic_rollback")
    unchanged(c)
    assert submit(sample)=="APPROVED_SYNTHETIC_ONLY"
    assert len(state(c)[1])==1


def test_gate_before_connect(monkeypatch):
    monkeypatch.setenv("CI_M42240_DISPOSABLE","0")
    with pytest.raises(RuntimeError,match="M42240_DISPOSABLE_ONLY"):
        connect()


@pytest.mark.parametrize("mode",["bool_revision","bool_clock","bad_digest","same_key",
                                "short_row","false_verifier","non_boolean_verifier"])
def test_m42539_shared_core_rejects_malformed_locked_evidence(sample,mode):
    c,a,b,bearer,password=sample
    with connect() as conn:
        now=db_now(conn)
    p=proofs(sample)
    row=(c.tenant,c.candidate,c.document,c.challenge,c.revision,c.expires,
         c.document_hash,c.recipient_digest,c.previous_hash,sha256(bearer.encode("ascii")).hexdigest(),
         now+180,HASHER.hash(password),public(a),public(b),c.epochs,c.authenticator_context)
    kwargs=dict(p,now=now,verify_password=HASHER.verify)
    assert len(verify_locked_approval(c,row,**kwargs))==2
    if mode=="bool_revision":
        row=row[:4]+(False,)+row[5:]
    elif mode=="bool_clock":
        kwargs["now"]=True
    elif mode=="bad_digest":
        row=row[:9]+(None,)+row[10:]
    elif mode=="same_key":
        row=row[:13]+(row[12],)+row[14:]
    elif mode=="short_row":
        row=row[:-1]
    elif mode=="false_verifier":
        kwargs["verify_password"]=lambda *_:False
    elif mode=="non_boolean_verifier":
        kwargs["verify_password"]=lambda *_:1
    with pytest.raises(ApprovalDenied):
        verify_locked_approval(c,row,**kwargs)
    unchanged(c)


def test_m42539_deadline_exact_boundary_and_malformed_clock(sample):
    c=sample[0]
    require_current_deadline(c,c.expires+1,c.expires-1)
    for now in (c.expires,c.expires+1,True,-1):
        with pytest.raises(ApprovalDenied,match="M42240_EXPIRY"):
            require_current_deadline(c,c.expires+1,now)
    with pytest.raises(ApprovalDenied,match="M42240_EXPIRY"):
        require_current_deadline(c,c.expires-1,c.expires-1)
    unchanged(c)


@pytest.mark.parametrize("offsets,allowed", [
    ((0,0,0),True), ((0,1,2),True), ((0,-1,0),False),
    ((0,2,1),False), ((0,1,90),False), ((0,90,90),False),
])
def test_m42570_clock_regression_and_expiry_rollback(sample,monkeypatch,offsets,allowed):
    c=sample[0]
    p=proofs(sample)
    times=iter(c.expires-90+offset for offset in offsets)
    monkeypatch.setitem(globals(),"db_now",lambda _:next(times))
    if allowed:
        assert submit(sample,overrides=p)=="APPROVED_SYNTHETIC_ONLY"
        row,events=state(c)
        assert row[:2]==("APPROVED",1) and len(events)==1
    else:
        with pytest.raises(ApprovalDenied,match="M42240_EXPIRY"):
            submit(sample,overrides=p)
        unchanged(c)


# M42580: old signatures never regain validity after committed context changes.
@pytest.mark.parametrize("field,table,column,off,on,index",[
    ("master","identity","active",False,True,0),
    ("master","identity","master",False,True,0),
    ("master","identity","email_verified",False,True,0),
    ("reviewer","identity","reviewer_eligible",False,True,1),
    ("reviewer","identity","email_verified",False,True,1),
    ("candidate","identity","active",False,True,2),
    ("candidate","identity","email_verified",False,True,2),
    ("tenant","tenant","active",False,True,4),
    ("document","document","published",False,True,5),
    ("request","request","state","SUSPENDED","MASTER_REVIEW",6),
])
def test_m42580_restored_context_does_not_restore_proof(sample,field,table,column,off,on,index):
    c=sample[0]
    signed=proofs(sample)
    with connect() as conn:
        for value in (off,on):
            conn.execute(f"UPDATE m42240.{table} SET {column}=%s WHERE id=%s",
                         (value,getattr(c,field)))
        epochs=approval_epochs(conn,c)
    assert epochs[index]==c.epochs[index]+2
    with pytest.raises(ApprovalDenied,match="M42580_CONTEXT_EPOCH"):
        submit(sample,overrides=signed)
    unchanged(c)
    fresh=replace(c,epochs=epochs)
    with pytest.raises(ApprovalDenied,match="M42240_CREDENTIALS"):
        submit(sample,fresh,overrides=signed)
    unchanged(c)
    assert submit(sample,fresh)=="APPROVED_SYNTHETIC_ONLY"
    assert len(state(c)[1])==1


@pytest.mark.parametrize("epochs", [(),(1,)*6,(1,)*8,(True,)*7,(0,)*7,(-1,)*7,
                                      (2**63,)*7,[1]*7])
def test_m42580_malformed_epochs(sample,epochs):
    with pytest.raises(ApprovalDenied,match="M42240_COMMAND"):
        message(replace(sample[0],epochs=epochs),"MASTER_POSSESSION")
    unchanged(sample[0])


def test_m42580_context_rollback_does_not_invalidate(sample):
    c=sample[0]
    with connect() as conn:
        with pytest.raises(RuntimeError,match="synthetic_rollback"):
            with conn.transaction():
                conn.execute("UPDATE m42240.tenant SET active=false WHERE id=%s",(c.tenant,))
                raise RuntimeError("synthetic_rollback")
        assert approval_epochs(conn,c)==c.epochs
    assert submit(sample)=="APPROVED_SYNTHETIC_ONLY"


def test_m42580_corrupt_epoch_history_denies(sample):
    c=sample[0]
    with connect() as conn:
        conn.execute("INSERT INTO m42240.context_epoch_event(kind,object_id,epoch) VALUES('tenant',%s,100)",
                     (c.tenant,))
    with pytest.raises(ApprovalDenied,match="M42420_EPOCH_HISTORY"):
        submit(sample)
    unchanged(c)


def test_m42580_concurrent_restore_commits_before_approval(sample):
    from threading import Event
    c=sample[0]
    started=Event()
    def attempt():
        started.set()
        return submit(sample)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with connect() as conn:
            with conn.transaction():
                conn.execute("UPDATE m42240.identity SET active=false WHERE id=%s",(c.master,))
                conn.execute("UPDATE m42240.identity SET active=true WHERE id=%s",(c.master,))
                future=pool.submit(attempt)
                assert started.wait(5)
        with pytest.raises(ApprovalDenied,match="M42580_CONTEXT_EPOCH"):
            future.result(timeout=10)
    unchanged(c)


def test_m42581_legacy_signature_domain_is_rejected(sample):
    c,a,b,_,_=sample
    def legacy(purpose):
        payload=json.loads(message(c,purpose))
        assert payload.pop("epochs")==list(c.epochs)
        assert payload.pop("authenticator_context")==list(c.authenticator_context)
        payload["version"]="FR_FINANCE_M42240_V1"
        return json.dumps(payload,sort_keys=True,separators=(",",":"),ensure_ascii=True).encode("ascii")
    with pytest.raises(ApprovalDenied,match="M42240_CREDENTIALS"):
        submit(sample,overrides={"possession":a.sign(legacy("MASTER_POSSESSION")),
                                 "review":b.sign(legacy("INDEPENDENT_REVIEW"))})
    unchanged(c)
    assert submit(sample)=="APPROVED_SYNTHETIC_ONLY"


# M42590: generation-only changes, enrollment and permanent session revocation.
@pytest.mark.parametrize("field",["master","reviewer"])
@pytest.mark.parametrize("change",["generation","recovery","delete"])
def test_m42590_authenticator_change_and_restore(sample,field,change):
    c=sample[0]
    actor=getattr(c,field)
    key=public(Ed25519PrivateKey.generate())
    with connect() as conn:
        conn.execute("INSERT INTO m42240.authenticator_state VALUES(%s,0,%s)",(actor,key))
        fresh=replace(c,authenticator_context=approval_authenticators(conn,c))
        with pytest.raises(ApprovalDenied,match="M42590_AUTHENTICATOR_CONTEXT"):
            submit(sample,conn=conn)
        if change=="generation":
            conn.execute("UPDATE m42240.authenticator_state SET generation=1 WHERE actor=%s",(actor,))
            conn.execute("UPDATE m42240.authenticator_state SET generation=0 WHERE actor=%s",(actor,))
        elif change=="recovery":
            conn.execute("UPDATE m42240.authenticator_state SET recovery_key=%s WHERE actor=%s",
                         (public(Ed25519PrivateKey.generate()),actor))
            conn.execute("UPDATE m42240.authenticator_state SET recovery_key=%s WHERE actor=%s",(key,actor))
        else:
            conn.execute("DELETE FROM m42240.authenticator_state WHERE actor=%s",(actor,))
            with pytest.raises(ApprovalDenied,match="M42590_AUTHENTICATOR_CONTEXT"):
                submit(sample,conn=conn)
            conn.execute("INSERT INTO m42240.authenticator_state VALUES(%s,0,%s)",(actor,key))
        latest=replace(c,authenticator_context=approval_authenticators(conn,c))
    assert latest.authenticator_context!=fresh.authenticator_context
    assert latest.epochs==fresh.epochs
    with pytest.raises(ApprovalDenied,match="M42590_AUTHENTICATOR_CONTEXT"):
        submit(sample,fresh)
    with pytest.raises(ApprovalDenied,match="M42240_CREDENTIALS"):
        submit(sample,latest,overrides=proofs(sample,fresh))
    unchanged(c)
    assert submit(sample,latest)=="APPROVED_SYNTHETIC_ONLY"


@pytest.mark.parametrize("values", [(),(0,)*3,(0,)*5,(False,0,0,0),(-1,0,0,0),
                                     (0,1,0,0),(1,2**63,0,0),[0]*4])
def test_m42590_malformed_authenticator_context(sample,values):
    with pytest.raises(ApprovalDenied,match="M42240_COMMAND"):
        message(replace(sample[0],authenticator_context=values),"MASTER_POSSESSION")
    unchanged(sample[0])


def test_m42590_v2_proof_rejected(sample):
    c,a,b,_,_=sample
    def legacy(purpose):
        payload=json.loads(message(c,purpose))
        payload.pop("authenticator_context")
        payload["version"]="FR_FINANCE_M42240_V2"
        return json.dumps(payload,sort_keys=True,separators=(",",":"),ensure_ascii=True).encode("ascii")
    with pytest.raises(ApprovalDenied,match="M42240_CREDENTIALS"):
        submit(sample,overrides={"possession":a.sign(legacy("MASTER_POSSESSION")),
                                 "review":b.sign(legacy("INDEPENDENT_REVIEW"))})
    unchanged(c)
    assert submit(sample)=="APPROVED_SYNTHETIC_ONLY"


def test_m42590_authenticator_rollback_preserves_proof(sample):
    c=sample[0]
    with connect() as conn:
        with pytest.raises(RuntimeError,match="synthetic_rollback"):
            with conn.transaction():
                conn.execute("INSERT INTO m42240.authenticator_state VALUES(%s,0,%s)",
                             (c.master,public(Ed25519PrivateKey.generate())))
                assert approval_authenticators(conn,c)!=(0,)*4
                raise RuntimeError("synthetic_rollback")
        assert approval_authenticators(conn,c)==c.authenticator_context
    assert submit(sample)=="APPROVED_SYNTHETIC_ONLY"


def test_m42590_concurrent_authenticator_change(sample):
    from threading import Event
    c=sample[0]
    started=Event()
    def attempt():
        started.set()
        return submit(sample)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with connect() as conn:
            with conn.transaction():
                conn.execute("INSERT INTO m42240.authenticator_state VALUES(%s,0,%s)",
                             (c.master,public(Ed25519PrivateKey.generate())))
                future=pool.submit(attempt)
                assert started.wait(5)
        with pytest.raises(ApprovalDenied,match="M42590_AUTHENTICATOR_CONTEXT"):
            future.result(timeout=10)
    unchanged(c)


@pytest.mark.parametrize("mutation",["role","bearer","actor","expiry","restore","delete"])
def test_m42590_session_cannot_be_rewritten(sample,mutation):
    from psycopg.errors import RaiseException,InsufficientPrivilege
    c=sample[0]
    queries={
        "role":"UPDATE m42240.session SET role='TENANT_ADMIN' WHERE id=%s",
        "bearer":"UPDATE m42240.session SET bearer_digest=repeat('f',64) WHERE id=%s",
        "actor":"UPDATE m42240.session SET actor=gen_random_uuid() WHERE id=%s",
        "expiry":"UPDATE m42240.session SET expiry=expiry+1 WHERE id=%s",
        "restore":"UPDATE m42240.session SET revoked=false WHERE id=%s",
        "delete":"DELETE FROM m42240.session WHERE id=%s",
    }
    with connect() as conn:
        if mutation=="restore":
            conn.execute("UPDATE m42240.session SET revoked=true WHERE id=%s",(c.session,))
        with pytest.raises((RaiseException,InsufficientPrivilege),match="M42410_SESSION_IMMUTABLE|M42250_AUDIT_APPEND_ONLY"):
            with conn.transaction():
                conn.execute(queries[mutation],(c.session,))
    if mutation=="restore":
        with pytest.raises(ApprovalDenied,match="M42240_CONTEXT"):
            submit(sample)
        unchanged(c)
    else:
        assert submit(sample)=="APPROVED_SYNTHETIC_ONLY"


def test_m42590_actual_non_master_session_denied(sample):
    c=replace(sample[0],session=uuid4())
    with connect() as conn:
        conn.execute("INSERT INTO m42240.session VALUES(%s,%s,%s,'TENANT_ADMIN',%s,false)",
                     (c.session,c.master,sha256(sample[3].encode()).hexdigest(),db_now(conn)+180))
    with pytest.raises(ApprovalDenied,match="M42240_CONTEXT"):
        submit(sample,c)
    unchanged(c)
