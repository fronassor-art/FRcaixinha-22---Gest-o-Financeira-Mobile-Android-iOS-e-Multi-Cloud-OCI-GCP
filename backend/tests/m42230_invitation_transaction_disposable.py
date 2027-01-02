"""M42230 — transactional invitation candidate on the existing disposable CI PG18.

No production import, no M047/M048 replay, no operational binding.
The synthetic outbox has no delivery mechanism or real addresses.
"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from hashlib import sha256
import os
from uuid import uuid4

import psycopg
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from app.m42220_invitation_proof_candidate import (
    CandidateInvitationVerifier, InvitationIntent, InvitationProofDenied,
    canonical_message,
)
from m40700_request_proof_disposable import require_disposable_ci, DB, PORT

SCHEMA = """
CREATE SCHEMA m42230;
REVOKE ALL ON SCHEMA m42230 FROM PUBLIC;
CREATE TABLE m42230.actor(id uuid PRIMARY KEY, active boolean NOT NULL);
CREATE TABLE m42230.tenant(id uuid PRIMARY KEY, active boolean NOT NULL);
CREATE TABLE m42230.membership(
 actor uuid REFERENCES m42230.actor, tenant uuid REFERENCES m42230.tenant,
 role text NOT NULL, active boolean NOT NULL, PRIMARY KEY(actor,tenant)
);
CREATE TABLE m42230.session(
 id uuid PRIMARY KEY, actor uuid NOT NULL REFERENCES m42230.actor,
 tenant uuid NOT NULL REFERENCES m42230.tenant, role text NOT NULL,
 expiry bigint NOT NULL, revoked boolean NOT NULL
);
CREATE TABLE m42230.document(
 id uuid PRIMARY KEY, tenant uuid NOT NULL REFERENCES m42230.tenant,
 digest text NOT NULL, published boolean NOT NULL
);
CREATE TABLE m42230.license(
 tenant uuid PRIMARY KEY REFERENCES m42230.tenant, active boolean NOT NULL
);
CREATE TABLE m42230.authorization(
 nonce uuid PRIMARY KEY, command_digest text NOT NULL,
 tenant uuid NOT NULL REFERENCES m42230.tenant,
 expiry bigint NOT NULL, recorded_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE m42230.synthetic_outbox(
 nonce uuid PRIMARY KEY REFERENCES m42230.authorization,
 recipient_digest text NOT NULL, state text NOT NULL CHECK(state='SYNTHETIC_ONLY')
);
REVOKE ALL ON ALL TABLES IN SCHEMA m42230 FROM PUBLIC;
"""


def connect():
    require_disposable_ci()
    if os.environ.get("CI_M42230_DISPOSABLE") != "1":
        raise RuntimeError("M42230_DISPOSABLE_ONLY")
    conn = psycopg.connect(os.environ["CI_M40700_DATABASE_URL"], autocommit=True,
                           connect_timeout=5)
    try:
        attest(conn)
    except BaseException:
        conn.close()
        raise
    return conn


def attest(conn):
    require_disposable_ci()
    if (os.environ.get("CI_M42230_DISPOSABLE") != "1"
            or conn.info.host != "127.0.0.1" or conn.info.port != PORT
            or conn.info.dbname != DB or conn.info.user != "postgres"):
        raise RuntimeError("M42230_DISPOSABLE_ONLY")
    row = conn.execute("SELECT current_database(),session_user,current_user,"
                       "current_setting('server_version_num')::integer").fetchone()
    if row[:3] != (DB,"postgres","postgres") or not 180000 <= row[3] < 190000:
        raise RuntimeError("M42230_WRONG_DATABASE")


def db_now(conn):
    return conn.execute("SELECT floor(extract(epoch FROM clock_timestamp()))::bigint").fetchone()[0]


def public(key):
    return key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)


def sign(a,b,intent):
    return (a.sign(canonical_message(intent,"SESSION_AUTHORITY")),
            b.sign(canonical_message(intent,"INVITATION_AUTHORITY")))


def record_candidate(conn, intent, signatures, roots):
    """Recheck context, consume nonce and write synthetic event atomically.

    Test-only trusted executor uses disposable postgres. This does NOT prove
    independent custody, production grants, RLS or authorization to send.
    """
    attest(conn)
    canonical = canonical_message(intent,"SESSION_AUTHORITY")
    digest = sha256(canonical).hexdigest()
    with conn.transaction():
        # Lock all mutable context rows until commit. The selected document
        # is scoped to the SAME synthetic tenant, not just its global UUID.
        row = conn.execute("""
            SELECT s.actor,s.tenant,s.role,s.expiry,d.digest
            FROM m42230.session s
            JOIN m42230.actor u ON u.id=s.actor AND u.active
            JOIN m42230.tenant t ON t.id=s.tenant AND t.active
            JOIN m42230.membership m ON m.actor=s.actor AND m.tenant=s.tenant
               AND m.active AND m.role='TENANT_ADMIN'
            JOIN m42230.document d ON d.id=%s AND d.tenant=s.tenant AND d.published
            JOIN m42230.license e ON e.tenant=s.tenant AND e.active
            WHERE s.id=%s AND NOT s.revoked AND s.role='TENANT_ADMIN'
            FOR UPDATE OF s,u,t,m,d,e
        """,(intent.document_id,intent.session_id)).fetchone()
        if row is None:
            raise InvitationProofDenied("M42230_CONTEXT_DENIED")
        expected = replace(intent,actor_id=row[0],tenant_id=row[1],
                           actor_role=row[2],session_expires_at=row[3],
                           document_sha256=row[4])
        # Fresh verifier per transaction: replay control below is durable
        # across connections, not dependent on M42220 process memory.
        verifier = CandidateInvitationVerifier(session_key=roots[0],
                       invitation_key=roots[1],max_lifetime=120,capacity=1)
        verifier.verify_candidate(intent=intent,expected=expected,
                    session_signature=signatures[0],
                    invitation_signature=signatures[1],now=db_now(conn))
        inserted = conn.execute("""
            INSERT INTO m42230.authorization(nonce,command_digest,tenant,expiry)
            VALUES(%s,%s,%s,%s) ON CONFLICT(nonce) DO NOTHING RETURNING nonce
        """,(intent.request_id,digest,intent.tenant_id,intent.expires_at)).fetchone()
        if inserted is None:
            existing = conn.execute("""
                SELECT a.command_digest,a.tenant,o.recipient_digest
                FROM m42230.authorization a JOIN m42230.synthetic_outbox o USING(nonce)
                WHERE a.nonce=%s
            """,(intent.request_id,)).fetchone()
            if existing != (digest,intent.tenant_id,intent.recipient_digest):
                raise InvitationProofDenied("M42230_NONCE_CONFLICT")
            result = "ALREADY_RECORDED_SYNTHETIC_ONLY"
        else:
            conn.execute("""
                INSERT INTO m42230.synthetic_outbox(nonce,recipient_digest,state)
                VALUES(%s,%s,'SYNTHETIC_ONLY')
            """,(intent.request_id,intent.recipient_digest))
            result = "RECORDED_SYNTHETIC_ONLY"
        # Recheck expiry after lock/unique-index waits, before returning.
        if db_now(conn) >= intent.expires_at:
            raise InvitationProofDenied("M42230_EXPIRED")
    return result


@pytest.fixture(scope="module",autouse=True)
def bootstrap():
    with connect() as conn:
        with conn.transaction():
            conn.execute(SCHEMA)


@pytest.fixture
def sample():
    a,b=Ed25519PrivateKey.generate(),Ed25519PrivateKey.generate()
    with connect() as conn:
        now=db_now(conn)
        intent=InvitationIntent(uuid4(),uuid4(),uuid4(),uuid4(),uuid4(),
                                "a"*64,"b"*64,now,now+90,now+180)
        with conn.transaction():
            conn.execute("INSERT INTO m42230.actor VALUES(%s,true)",(intent.actor_id,))
            conn.execute("INSERT INTO m42230.tenant VALUES(%s,true)",(intent.tenant_id,))
            conn.execute("INSERT INTO m42230.membership VALUES(%s,%s,'TENANT_ADMIN',true)",
                         (intent.actor_id,intent.tenant_id))
            conn.execute("INSERT INTO m42230.session VALUES(%s,%s,%s,'TENANT_ADMIN',%s,false)",
                         (intent.session_id,intent.actor_id,intent.tenant_id,intent.session_expires_at))
            conn.execute("INSERT INTO m42230.document VALUES(%s,%s,%s,true)",
                         (intent.document_id,intent.tenant_id,intent.document_sha256))
            conn.execute("INSERT INTO m42230.license VALUES(%s,true)",(intent.tenant_id,))
    return a,b,intent


def submit(sample,intent=None,signatures=None,conn=None):
    a,b,base=sample
    intent=base if intent is None else intent
    sig=sign(a,b,intent) if signatures is None else signatures
    roots=(public(a),public(b))
    if conn is not None:
        return record_candidate(conn,intent,sig,roots)
    with connect() as fresh:
        return record_candidate(fresh,intent,sig,roots)


def counts(intent):
    with connect() as conn:
        return tuple(conn.execute(
            "SELECT count(*) FROM m42230."+table+" WHERE nonce=%s",
            (intent.request_id,)).fetchone()[0] for table in ("authorization","synthetic_outbox"))


def test_durable_idempotency_new_connection(sample):
    assert submit(sample)=="RECORDED_SYNTHETIC_ONLY"
    assert submit(sample)=="ALREADY_RECORDED_SYNTHETIC_ONLY"
    assert counts(sample[2])==(1,1)


def test_concurrent_identical_requests(sample):
    with ThreadPoolExecutor(max_workers=8) as pool:
        result=list(pool.map(lambda _:submit(sample),range(16)))
    assert result.count("RECORDED_SYNTHETIC_ONLY")==1
    assert result.count("ALREADY_RECORDED_SYNTHETIC_ONLY")==15
    assert counts(sample[2])==(1,1)


def test_nonce_conflict_even_with_valid_signatures(sample):
    assert submit(sample)=="RECORDED_SYNTHETIC_ONLY"
    with pytest.raises(InvitationProofDenied,match="NONCE_CONFLICT"):
        submit(sample,replace(sample[2],recipient_digest="c"*64))
    assert counts(sample[2])==(1,1)


@pytest.mark.parametrize("field,value",[
    ("actor_id",uuid4()),("tenant_id",uuid4()),("document_id",uuid4()),
    ("document_sha256","d"*64),("session_id",uuid4()),
])
def test_wrong_context_even_with_two_valid_signatures(sample,field,value):
    with pytest.raises(InvitationProofDenied):
        submit(sample,replace(sample[2],**{field:value}))
    assert counts(sample[2])==(0,0)


@pytest.mark.parametrize("sql,field",[
    ("UPDATE m42230.actor SET active=false WHERE id=%s","actor_id"),
    ("UPDATE m42230.tenant SET active=false WHERE id=%s","tenant_id"),
    ("UPDATE m42230.membership SET active=false WHERE actor=%s","actor_id"),
    ("UPDATE m42230.session SET revoked=true WHERE id=%s","session_id"),
    ("UPDATE m42230.session SET role='TENANT_MEMBER' WHERE id=%s","session_id"),
    ("UPDATE m42230.document SET published=false WHERE id=%s","document_id"),
    ("UPDATE m42230.document SET digest=repeat('e',64) WHERE id=%s","document_id"),
    ("UPDATE m42230.license SET active=false WHERE tenant=%s","tenant_id"),
])
def test_state_changed_after_signing(sample,sql,field):
    a,b,i=sample
    signatures=sign(a,b,i)
    with connect() as conn:
        conn.execute(sql,(getattr(i,field),))
    with pytest.raises(InvitationProofDenied):
        submit(sample,signatures=signatures)
    assert counts(i)==(0,0)


def test_expiry_and_signature_denial(sample):
    a,b,i=sample
    expired=replace(i,issued_at=i.issued_at-20,expires_at=i.issued_at-1)
    with pytest.raises(InvitationProofDenied):
        submit(sample,expired)
    with pytest.raises(InvitationProofDenied):
        submit(sample,signatures=(b"\0"*64,sign(a,b,i)[1]))
    assert counts(i)==(0,0)


def test_rollback_removes_both_records_and_permits_retry(sample):
    i=sample[2]
    with connect() as conn:
        with pytest.raises(RuntimeError,match="synthetic_rollback"):
            with conn.transaction():
                assert submit(sample,conn=conn)=="RECORDED_SYNTHETIC_ONLY"
                raise RuntimeError("synthetic_rollback")
    assert counts(i)==(0,0)
    assert submit(sample)=="RECORDED_SYNTHETIC_ONLY"
    assert counts(i)==(1,1)


def test_revocation_prevents_retry_after_commit(sample):
    i=sample[2]
    assert submit(sample)=="RECORDED_SYNTHETIC_ONLY"
    with connect() as conn:
        conn.execute("UPDATE m42230.session SET revoked=true WHERE id=%s",(i.session_id,))
    with pytest.raises(InvitationProofDenied):
        submit(sample)
    assert counts(i)==(1,1)


def test_gate_rejects_before_connection(monkeypatch):
    monkeypatch.setenv("CI_M42230_DISPOSABLE","0")
    monkeypatch.setattr(psycopg,"connect",lambda *a,**k:pytest.fail("connection"))
    with pytest.raises(RuntimeError,match="M42230_DISPOSABLE_ONLY"):
        connect()
