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
"""


def connect():
    if os.environ.get("CI_M42240_DISPOSABLE") != "1":
        raise RuntimeError("M42240_DISPOSABLE_ONLY")
    return previous_connect()


def attest(conn):
    if os.environ.get("CI_M42240_DISPOSABLE") != "1":
        raise RuntimeError("M42240_DISPOSABLE_ONLY")
    previous_attest(conn)



def approve_candidate(conn, c, *, bearer, password, possession, review):
    """Trusted synthetic executor: atomic transition + audit, never activation."""
    attest(conn)
    validate_proof_shape(c,bearer,password,possession,review)
    with conn.transaction():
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
          WHERE r.id=%s AND r.state='MASTER_REVIEW'
          FOR UPDATE OF r,s,m,v,u,t,d
        """,(c.session,c.master,c.reviewer,c.request)).fetchone()
        verified_at=db_now(conn)
        digest,event_hash=verify_locked_approval(
            c,row,now=verified_at,bearer=bearer,password=password,
            possession=possession,review=review,verify_password=HASHER.verify)
        check_key_ownership(conn, ((row[12],c.master),(row[13],c.reviewer)), (), ApprovalDenied)
        before_cas=db_now(conn)
        require_current_deadline(c,row[10],before_cas,not_before=verified_at)
        if conn.execute("""
            UPDATE m42240.request SET state='APPROVED',revision=revision+1,previous_hash=%s
            WHERE id=%s AND revision=%s AND state='MASTER_REVIEW'
            RETURNING revision
        """,(event_hash,c.request,c.revision)).fetchone()!=(c.revision+1,):
            raise ApprovalDenied("M42240_REVISION")
        conn.execute("""
            INSERT INTO m42240.audit(request_id,revision,challenge,actor,reviewer,
                                   command_digest,previous_hash,event_hash)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s)
        """,(c.request,c.revision+1,c.challenge,c.master,c.reviewer,
             digest,c.previous_hash,event_hash))
        require_current_deadline(c,row[10],db_now(conn),not_before=before_cas)
    return "APPROVED_SYNTHETIC_ONLY"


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
        c=Command(*(uuid4() for _ in range(8)),0,now+90,"a"*64,"b"*64,ZERO)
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
    ("UPDATE m42240.session SET role='TENANT_ADMIN' WHERE id=%s","session"),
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
    with pytest.raises(ApprovalDenied):
        submit(sample,overrides={"review":a.sign(message(c,"INDEPENDENT_REVIEW"))})
    unchanged(c)


def test_expired_challenge(sample):
    c=replace(sample[0],expires=0)
    with connect() as conn:
        conn.execute("UPDATE m42240.request SET expires=0 WHERE id=%s",(c.request,))
    with pytest.raises(ApprovalDenied):
        submit(sample,c)
    unchanged(c)


def test_rotation_invalidates_old_possession_proof(sample):
    c=sample[0]
    with connect() as conn:
        conn.execute("UPDATE m42240.identity SET public_key=%s WHERE id=%s",
                     (public(Ed25519PrivateKey.generate()),c.master))
    with pytest.raises(ApprovalDenied):
        submit(sample)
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
         now+180,HASHER.hash(password),public(a),public(b))
    kwargs=dict(p,now=now,verify_password=HASHER.verify)
    assert len(verify_locked_approval(c,row,**kwargs))==2
    if mode=="bool_revision":
        row=row[:4]+(False,)+row[5:]
    elif mode=="bool_clock":
        kwargs["now"]=True
    elif mode=="bad_digest":
        row=row[:9]+(None,)+row[10:]
    elif mode=="same_key":
        row=row[:13]+(row[12],)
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
