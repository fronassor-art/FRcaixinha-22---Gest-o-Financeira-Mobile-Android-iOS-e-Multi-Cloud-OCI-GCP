"""M42250: persistent attempt budget and append-only audit experiment.
Reuses M42240 tables and existing M40700 CI roles. No production wiring.
"""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from dataclasses import replace
from uuid import uuid4
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from app.m42539_master_approval_core import (next_attempt_budget, IssueIntent, Command,
    issuance_message, verify_issuance, ContextIntent, context_message, verify_context,
    decision_message, decision_evidence, receipt_message, verify_receipt,
    recovery_message, verify_recovery, recovered_context, recovered_issuance)
import hmac
import os
import re

import psycopg
from psycopg.conninfo import make_conninfo
import pytest

from m42240_master_approval_disposable import (
    ApprovalDenied, connect as prior_connect, attest as prior_attest,
    approve_candidate, message, sample, proofs, state, unchanged, HASHER, public,
    locked_approval_row, approval_epochs, approval_authenticators,
)
from m42230_invitation_transaction_disposable import db_now
from m42340_identity_key_ownership_disposable import check_key_ownership,lock_identities,revoke_actor_sessions_locked
from app.m42390_http_session_candidate import (
    create_master_ci_app, master_wire, master_from_wire, MASTER_PREFIX,
)
from fastapi.testclient import TestClient

LIMIT = 3
WINDOW = 60
ROLES = (
    ("m40680_auth_login", "m40680-fixture-auth-only-not-real", "m40680_auth"),
    ("m40650_ci_login", "synthetic-only-m40650-ci-not-a-real-credential", "m40650_app"),
)
DDL = """
CREATE TABLE m42240.attempt_budget(
 actor uuid PRIMARY KEY REFERENCES m42240.identity,
 window_start bigint NOT NULL, attempts integer NOT NULL CHECK(attempts>0),
 last_seen bigint NOT NULL
);
REVOKE ALL ON m42240.attempt_budget FROM PUBLIC;
CREATE TABLE m42240.receipt_budget(
 actor uuid PRIMARY KEY REFERENCES m42240.identity,
 window_start bigint NOT NULL, attempts integer NOT NULL CHECK(attempts>0),
 last_seen bigint NOT NULL
);
CREATE TABLE m42240.receipt_claim(
 master uuid NOT NULL REFERENCES m42240.identity,
 nonce uuid NOT NULL, request_id uuid NOT NULL REFERENCES m42240.request,
 proof_digest text NOT NULL CHECK(proof_digest ~ '^[0-9a-f]{64}$'),
 PRIMARY KEY(master,nonce)
);
REVOKE ALL ON m42240.receipt_budget,m42240.receipt_claim FROM PUBLIC,m40680_auth,m40650_app,m40680_auth_login,m40650_ci_login;
CREATE TRIGGER m42620_receipt_rows BEFORE UPDATE OR DELETE ON m42240.receipt_claim
 FOR EACH ROW EXECUTE FUNCTION m42240.reject_audit_mutation();
CREATE TRIGGER m42620_receipt_truncate BEFORE TRUNCATE ON m42240.receipt_claim
 FOR EACH STATEMENT EXECUTE FUNCTION m42240.reject_audit_mutation();
CREATE TABLE m42240.approval_context_claim(
 master uuid NOT NULL REFERENCES m42240.identity,
 client_nonce uuid NOT NULL,
 server_nonce uuid UNIQUE NOT NULL,
 request_id uuid NOT NULL REFERENCES m42240.request,
 context_digest text NOT NULL CHECK(context_digest ~ '^[0-9a-f]{64}$'),
 intent_digest text NOT NULL CHECK(intent_digest ~ '^[0-9a-f]{64}$'),
 issued_at bigint NOT NULL, expires bigint NOT NULL CHECK(expires>issued_at),
 PRIMARY KEY(master,client_nonce)
);
REVOKE ALL ON m42240.approval_context_claim FROM PUBLIC,m40680_auth,m40650_app,m40680_auth_login,m40650_ci_login;
CREATE TRIGGER m42610_context_rows BEFORE UPDATE OR DELETE ON m42240.approval_context_claim
 FOR EACH ROW EXECUTE FUNCTION m42240.reject_audit_mutation();
CREATE TRIGGER m42610_context_truncate BEFORE TRUNCATE ON m42240.approval_context_claim
 FOR EACH STATEMENT EXECUTE FUNCTION m42240.reject_audit_mutation();
CREATE TRIGGER m42250_audit_rows BEFORE UPDATE OR DELETE ON m42240.audit
FOR EACH ROW EXECUTE FUNCTION m42240.reject_audit_mutation();
CREATE TRIGGER m42250_audit_truncate BEFORE TRUNCATE ON m42240.audit
FOR EACH STATEMENT EXECUTE FUNCTION m42240.reject_audit_mutation();
GRANT USAGE ON SCHEMA m42240 TO m40680_auth,m40650_app;
REVOKE ALL ON ALL TABLES IN SCHEMA m42240
 FROM PUBLIC,m40680_auth,m40650_app,m40680_auth_login,m40650_ci_login;
"""


def gate():
    if os.environ.get("CI_M42250_DISPOSABLE")!="1":
        raise RuntimeError("M42250_DISPOSABLE_ONLY")


def connect():
    gate()
    return prior_connect()


def attest(conn):
    gate()
    prior_attest(conn)


def reserve_attempt(c, bearer, *, origin=None):
    """Separate committed transaction: failed proof cannot refund its budget.
    Only an actual active Master session may consume its actor's budget.
    Fixed window is a CI parameter; no production abuse policy is inferred.
    """
    message(c,"MASTER_POSSESSION")
    reserve_identity_attempt(c,bearer,origin=origin)


def reserve_identity_attempt(c,bearer,*,receipt=False,origin=None):
    # Fixed internal table choice, never supplied via HTTP. Receipt has no
    # password verification and cannot consume or extend mutation allowance.
    table="receipt_budget" if receipt else "attempt_budget"
    if type(bearer) is not str or not re.fullmatch(r"[0-9a-f]{64}",bearer):
        raise ApprovalDenied("M42250_SESSION")
    with connect() as conn:
        with conn.transaction():
            lock_identities(conn,c.master)
            row=conn.execute("""
                SELECT s.bearer_digest,s.expiry
                FROM m42240.session s JOIN m42240.identity i ON i.id=s.actor
                WHERE s.id=%s AND s.actor=%s AND s.role='MASTER'
                  AND NOT s.revoked AND i.active AND i.master AND i.email_verified
                FOR UPDATE OF s,i
            """,(c.session,c.master)).fetchone()
            now=db_now(conn)
            if (row is None or row[1]<=now or not hmac.compare_digest(
                    row[0],sha256(bearer.encode("ascii")).hexdigest())):
                raise ApprovalDenied("M42250_SESSION")
            if origin is not None:
                origin(conn,c,bearer)
            # All sessions for the same actor serialize on the identity row.
            used=conn.execute(f"""
                SELECT window_start,attempts,last_seen
                FROM m42240.{table} WHERE actor=%s FOR UPDATE
            """,(c.master,)).fetchone()
            next_row=next_attempt_budget(used,now=now,limit=LIMIT,window=WINDOW)
            if used is None:
                saved=conn.execute(f"""
                    INSERT INTO m42240.{table} VALUES(%s,%s,%s,%s)
                    RETURNING window_start,attempts,last_seen
                """,(c.master,*next_row)).fetchone()
            else:
                saved=conn.execute(f"""
                    UPDATE m42240.{table}
                    SET window_start=%s,attempts=%s,last_seen=%s
                    WHERE actor=%s AND window_start=%s AND attempts=%s AND last_seen=%s
                    RETURNING window_start,attempts,last_seen
                """,(*next_row,c.master,*used)).fetchone()
            if saved!=next_row:
                raise ApprovalDenied("M42250_BUDGET_STATE")


def submit_limited(sample,c=None,overrides=None,conn=None):
    c=sample[0] if c is None else c
    p=proofs(sample,c)
    p.update(overrides or {})
    reserve_attempt(c,p["bearer"])
    # Existing M42240 rechecks all mutable context after budget reservation.
    if conn is not None:
        attest(conn)
        return approve_candidate(conn,c,**p)
    with connect() as fresh:
        return approve_candidate(fresh,c,**p)


def count(c):
    with connect() as conn:
        row=conn.execute("SELECT attempts FROM m42240.attempt_budget WHERE actor=%s",
                         (c.master,)).fetchone()
        return row[0] if row else 0


def check_receipt(c, row, events):
    """Verify the expected command against the committed M42240 hash chain head.
    No private keys or raw bearer/password are included in the receipt.
    This is consistency checking, not an external signed audit anchor.
    """
    digest=sha256(message(c,"MASTER_POSSESSION")).hexdigest()
    expected=sha256(("FR_FINANCE_M42240_AUDIT_V1|"+c.previous_hash+"|"+digest+
                     "|"+str(c.revision+1)).encode("ascii")).hexdigest()
    return (row==("APPROVED",c.revision+1,expected)
            and events==[(c.revision+1,c.previous_hash,expected)])


@pytest.fixture(scope="module",autouse=True)
def install():
    # M42240's preceding pytest run in the SAME service created the schema.
    with connect() as conn:
        with conn.transaction():
            conn.execute(DDL)


def test_failed_proofs_consume_budget_and_block_valid_retry(sample):
    for _ in range(LIMIT):
        with pytest.raises(ApprovalDenied,match="M42240_CREDENTIALS"):
            submit_limited(sample,overrides={"password":"incorrect"})
    assert count(sample[0])==LIMIT
    with pytest.raises(ApprovalDenied,match="M42250_RATE_LIMIT"):
        submit_limited(sample)
    unchanged(sample[0])


def test_invalid_bearer_cannot_consume_another_actor_budget(sample):
    for _ in range(5):
        with pytest.raises(ApprovalDenied,match="M42250_SESSION"):
            submit_limited(sample,overrides={"bearer":"0"*64})
    assert count(sample[0])==0
    assert submit_limited(sample)=="APPROVED_SYNTHETIC_ONLY"


def test_concurrent_failed_attempts_bounded(sample):
    def attempt(_):
        try:
            submit_limited(sample,overrides={"password":"incorrect"})
        except ApprovalDenied as exc:
            return str(exc)
        return "UNEXPECTED"
    with ThreadPoolExecutor(max_workers=8) as pool:
        results=list(pool.map(attempt,range(12)))
    assert results.count("M42240_CREDENTIALS")==LIMIT
    assert results.count("M42250_RATE_LIMIT")==12-LIMIT
    assert count(sample[0])==LIMIT
    unchanged(sample[0])


def test_budget_survives_business_rollback(sample):
    c=sample[0]
    with connect() as conn:
        with pytest.raises(RuntimeError,match="synthetic_rollback"):
            with conn.transaction():
                assert submit_limited(sample,conn=conn)=="APPROVED_SYNTHETIC_ONLY"
                raise RuntimeError("synthetic_rollback")
    unchanged(c)
    assert count(c)==1
    assert submit_limited(sample)=="APPROVED_SYNTHETIC_ONLY"
    assert count(c)==2


def test_window_reset_and_clock_regression(sample):
    c=sample[0]
    reserve_attempt(c,sample[3])
    with connect() as conn:
        now=db_now(conn)
        conn.execute("UPDATE m42240.attempt_budget SET window_start=%s,last_seen=%s,attempts=%s WHERE actor=%s",
                     (now-WINDOW-1,now-WINDOW-1,LIMIT,c.master))
    reserve_attempt(c,sample[3])
    assert count(c)==1
    with connect() as conn:
        conn.execute("UPDATE m42240.attempt_budget SET last_seen=%s WHERE actor=%s",
                     (db_now(conn)+3600,c.master))
    with pytest.raises(ApprovalDenied,match="M42250_CLOCK"):
        reserve_attempt(c,sample[3])
    assert count(c)==1


def test_revoked_session_cannot_reserve(sample):
    c=sample[0]
    with connect() as conn:
        conn.execute("UPDATE m42240.session SET revoked=true WHERE id=%s",(c.session,))
    with pytest.raises(ApprovalDenied,match="M42250_SESSION"):
        reserve_attempt(c,sample[3])
    assert count(c)==0


@pytest.mark.parametrize("sql",[
    "UPDATE m42240.audit SET event_hash=repeat('f',64)",
    "DELETE FROM m42240.audit",
    "TRUNCATE m42240.audit",
])
def test_audit_append_only_normal_sql(sample,sql):
    c=sample[0]
    assert submit_limited(sample)=="APPROVED_SYNTHETIC_ONLY"
    before=state(c)
    with connect() as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege,match="M42250_AUDIT_APPEND_ONLY"):
            conn.execute(sql)
    assert state(c)==before
    assert check_receipt(c,*before)


def test_receipt_detects_inconsistent_head_and_event(sample):
    c=sample[0]
    assert submit_limited(sample)=="APPROVED_SYNTHETIC_ONLY"
    row,events=state(c)
    assert check_receipt(c,row,events)
    assert not check_receipt(c,(row[0],row[1],"f"*64),events)
    assert not check_receipt(c,row,[(1,events[0][1],"e"*64)])
    assert not check_receipt(c,row,[])


@pytest.mark.parametrize("login,password,role",ROLES)
def test_existing_real_ci_login_cannot_read_or_modify_master_records(login,password,role):
    gate()
    # Validate configured target using the same strict disposable connection
    # before constructing the existing non-superuser CI login DSN.
    with connect() as owner:
        assert owner.info.dbname=="fr_m40700_disposable_ci"
    dsn=make_conninfo(os.environ["CI_M40700_DATABASE_URL"],user=login,password=password)
    with psycopg.connect(dsn,autocommit=True,connect_timeout=5) as conn:
        assert conn.execute("SELECT current_database(),session_user,current_user").fetchone()==(
            "fr_m40700_disposable_ci",login,login)
        conn.execute("SET ROLE "+role)
        assert conn.execute("SELECT rolsuper,rolbypassrls,rolcreaterole FROM pg_roles WHERE rolname=current_user").fetchone()==(False,False,False)
        for table in ("identity","session","tenant","document","request","audit","attempt_budget","approval_issuance","approval_context_claim","receipt_budget","receipt_claim"):
            for privilege in ("SELECT","INSERT","UPDATE","DELETE","TRUNCATE"):
                assert conn.execute("SELECT has_table_privilege(current_user,%s,%s)",
                                    ("m42240."+table,privilege)).fetchone()==(False,)
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute("SELECT * FROM m42240."+table)
        for sql in ("UPDATE m42240.request SET state='APPROVED'",
                    "DELETE FROM m42240.audit","TRUNCATE m42240.audit",
                    "ALTER TABLE m42240.audit DISABLE TRIGGER ALL",
                    "SET ROLE m40650_owner"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(sql)


def test_gate_before_connection(monkeypatch):
    monkeypatch.setenv("CI_M42250_DISPOSABLE","0")
    with pytest.raises(RuntimeError,match="M42250_DISPOSABLE_ONLY"):
        connect()


def test_m42570_unverified_master_cannot_charge_or_approve(sample):
    c=sample[0]
    with connect() as conn:
        conn.execute("UPDATE m42240.identity SET email_verified=false WHERE id=%s",(c.master,))
    with pytest.raises(ApprovalDenied,match="M42250_SESSION"):
        submit_limited(sample)
    assert count(c)==0
    unchanged(c)


def test_m42570_revocation_between_budget_and_approval(sample):
    c=sample[0]
    reserve_attempt(c,sample[3])
    with connect() as conn:
        conn.execute("UPDATE m42240.identity SET email_verified=false WHERE id=%s",(c.master,))
        with pytest.raises(ApprovalDenied,match="M42240_CONTEXT"):
            approve_candidate(conn,c,**proofs(sample))
    assert count(c)==1
    unchanged(c)


@pytest.mark.parametrize("mode",["inverted","over_limit","expired_last"])
def test_m42570_corrupt_budget_never_resets(sample,mode):
    c=sample[0]
    reserve_attempt(c,sample[3])
    with connect() as conn:
        now=db_now(conn)
        bad={"inverted":(now-10,1,now-20),
             "over_limit":(now-120,LIMIT+1,now-120),
             "expired_last":(now-120,1,now-60)}[mode]
        conn.execute("UPDATE m42240.attempt_budget SET window_start=%s,attempts=%s,last_seen=%s WHERE actor=%s",(*bad,c.master))
    with pytest.raises(ApprovalDenied,match="M42250_BUDGET_STATE"):
        reserve_attempt(c,sample[3])
    with connect() as conn:
        assert conn.execute("SELECT window_start,attempts,last_seen FROM m42240.attempt_budget WHERE actor=%s",(c.master,)).fetchone()==bad
    unchanged(c)


def test_m42570_budget_shared_between_master_sessions(sample):
    c=sample[0]
    other=replace(c,session=uuid4())
    bearer="a"*64
    with connect() as conn:
        conn.execute("INSERT INTO m42240.session VALUES(%s,%s,%s,'MASTER',%s,false)",
                     (other.session,c.master,sha256(bearer.encode("ascii")).hexdigest(),db_now(conn)+180))
    reserve_attempt(c,sample[3])
    for _ in range(LIMIT-1):
        reserve_attempt(other,bearer)
    with pytest.raises(ApprovalDenied,match="M42250_RATE_LIMIT"):
        reserve_attempt(c,sample[3])
    assert count(c)==LIMIT
    unchanged(c)


@pytest.mark.parametrize("used,now",[
    ((0,True,1),2), ((0,0,1),2), ((0,1,60),61),
    ((2,1,1),3), ((0,4,1),61), (None,True),
])
def test_m42570_budget_strict_types_and_state(used,now):
    with pytest.raises(ApprovalDenied,match="M42250_BUDGET_STATE"):
        next_attempt_budget(used,now=now,limit=LIMIT,window=WINDOW)


def test_m42570_budget_exact_boundary():
    assert next_attempt_budget((100,LIMIT,159),now=160,limit=LIMIT,window=WINDOW)==(160,1,160)
    with pytest.raises(ApprovalDenied,match="M42250_RATE_LIMIT"):
        next_attempt_budget((100,LIMIT,159),now=159,limit=LIMIT,window=WINDOW)


def test_m42580_stale_proof_after_reactivation_consumes_budget(sample):
    c=sample[0]
    with connect() as conn:
        conn.execute("UPDATE m42240.identity SET active=false WHERE id=%s",(c.master,))
        conn.execute("UPDATE m42240.identity SET active=true WHERE id=%s",(c.master,))
    with pytest.raises(ApprovalDenied,match="M42580_CONTEXT_EPOCH"):
        submit_limited(sample)
    assert count(c)==1
    unchanged(c)


def issue_approval(intent, *, bearer, password, signature, require_context=False, origin=None):
    """Server-derived challenge, same persistent Master attempt budget.
    Only the CI fixture; one issuance per request, no expiry renewal.
    """
    issuance_message(intent,bearer)
    reserve_identity_attempt(intent,bearer,origin=origin)
    with connect() as conn:
        with conn.transaction():
            row=locked_approval_row(conn,intent)
            if origin is not None:
                origin(conn,intent,bearer)
            now=db_now(conn)
            intent_digest=verify_issuance(intent,row,now=now,bearer=bearer,password=password,
                                          signature=signature,verify_password=HASHER.verify)
            check_key_ownership(conn,((row[12],intent.master),(row[13],intent.reviewer)),(),ApprovalDenied)
            claim=conn.execute("""SELECT master,request_id,intent_digest,issued_at,expires
                FROM m42240.approval_context_claim WHERE server_nonce=%s FOR UPDATE""",(intent.nonce,)).fetchone()
            if claim is None:
                if require_context:
                    raise ApprovalDenied("M42610_CONTEXT_REQUIRED")
            elif (claim[:3]!=(intent.master,intent.request,intent_digest)
                  or not claim[3]<=now<claim[4] or claim[4]!=intent.expires):
                raise ApprovalDenied("M42610_CONTEXT_CLAIM")
            if conn.execute("SELECT 1 FROM m42240.approval_issuance WHERE request_id=%s",
                            (intent.request,)).fetchone():
                raise ApprovalDenied("M42600_ALREADY_ISSUED")
            issued=db_now(conn)
            expires=min(issued+90,row[5],row[10],intent.expires)
            if issued<now or issued>=expires:
                raise ApprovalDenied("M42600_EXPIRY")
            challenge=uuid4()
            if conn.execute("""UPDATE m42240.request SET challenge=%s,expires=%s
                WHERE id=%s AND revision=%s AND state='MASTER_REVIEW' AND challenge=%s
                RETURNING challenge""",(challenge,expires,intent.request,row[4],row[3])).fetchone()!=(challenge,):
                raise ApprovalDenied("M42600_CAS")
            c=Command(intent.request,intent.session,intent.master,intent.reviewer,intent.candidate,
                      row[0],row[2],challenge,row[4],expires,row[6],row[7],row[8],
                      (1,)*7,row[15])
            c=replace(c,epochs=approval_epochs(conn,c))
            digest=sha256(message(c,"MASTER_POSSESSION")).hexdigest()
            if conn.execute("""INSERT INTO m42240.approval_issuance
                (request_id,challenge,master,nonce,command_digest,intent_digest,issued_at,expires)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING challenge""",
                (c.request,c.challenge,c.master,intent.nonce,digest,intent_digest,issued,expires)).fetchone()!=(challenge,):
                raise ApprovalDenied("M42600_REPLAY")
            if origin is not None:
                origin(conn,intent,bearer)
            after=db_now(conn)
            if not issued<=after<expires:
                raise ApprovalDenied("M42600_EXPIRY")
    return c


def redeem_approval(c, *, bearer, password, possession, review, origin=None):
    reserve_attempt(c,bearer,origin=origin)
    with connect() as conn:
        return approve_candidate(conn,c,bearer=bearer,password=password,possession=possession,
                                 review=review,require_issued=True,origin=origin)


@pytest.fixture
def issuance_sample(sample):
    c=sample[0]
    with connect() as conn:
        for actor in (c.master,c.reviewer):
            conn.execute("INSERT INTO m42240.authenticator_state VALUES(%s,0,%s)",
                         (actor,public(Ed25519PrivateKey.generate())))
        context=approval_authenticators(conn,c)
    intent=IssueIntent(c.request,c.session,c.master,c.reviewer,c.candidate,uuid4(),
                      c.expires,c.epochs,context)
    return sample,intent


def issue_args(data,intent=None):
    sample,original=data
    intent=original if intent is None else intent
    return dict(bearer=sample[3],password=sample[4],
                signature=sample[1].sign(issuance_message(intent,sample[3])))


def issuance_row(c):
    with connect() as conn:
        return conn.execute("SELECT challenge,command_digest FROM m42240.approval_issuance WHERE request_id=%s",
                            (c.request,)).fetchone()


def test_m42600_issue_redeem_atomic_and_replay(issuance_sample):
    sample,intent=issuance_sample
    c=issue_approval(intent,**issue_args(issuance_sample))
    assert c.challenge!=sample[0].challenge and c.epochs[-1]==intent.epochs[-1]+1
    assert issuance_row(c)==(c.challenge,sha256(message(c,"MASTER_POSSESSION")).hexdigest())
    unchanged(c)
    assert redeem_approval(c,**proofs(sample,c))=="APPROVED_SYNTHETIC_ONLY"
    row,events=state(c)
    assert check_receipt(c,row,events)
    with pytest.raises(ApprovalDenied):
        redeem_approval(c,**proofs(sample,c))
    assert state(c)==(row,events) and count(c)==3


@pytest.mark.parametrize("factor",["bearer","password","signature"])
def test_m42600_issue_authentication(issuance_sample,factor):
    sample,intent=issuance_sample
    args=issue_args(issuance_sample)
    args[factor]={"bearer":"0"*64,"password":"incorrect","signature":b"\0"*64}[factor]
    with pytest.raises(ApprovalDenied):
        issue_approval(intent,**args)
    assert issuance_row(sample[0]) is None
    assert count(sample[0])==(0 if factor=="bearer" else 1)
    unchanged(sample[0])


@pytest.mark.parametrize("field",["request","session","candidate","reviewer","nonce","epochs","authenticator_context"])
def test_m42600_signed_intent_tamper(issuance_sample,field):
    sample,intent=issuance_sample
    value=uuid4() if field not in ("epochs","authenticator_context") else (
        (2,)*7 if field=="epochs" else (2,0,2,0))
    with pytest.raises(ApprovalDenied):
        issue_approval(replace(intent,**{field:value}),**issue_args(issuance_sample))
    assert issuance_row(sample[0]) is None
    unchanged(sample[0])


def test_m42600_no_issuance_no_redemption(issuance_sample):
    sample,intent=issuance_sample
    c=replace(sample[0],authenticator_context=intent.authenticator_context)
    with pytest.raises(ApprovalDenied,match="M42600_ISSUANCE_REQUIRED"):
        redeem_approval(c,**proofs(sample,c))
    unchanged(c)
    assert count(c)==1


def test_m42600_issue_replay_cannot_replace(issuance_sample):
    sample,intent=issuance_sample
    c=issue_approval(intent,**issue_args(issuance_sample))
    before=issuance_row(c)
    with pytest.raises(ApprovalDenied):
        issue_approval(intent,**issue_args(issuance_sample))
    fresh=replace(intent,nonce=uuid4(),epochs=c.epochs)
    with pytest.raises(ApprovalDenied,match="M42600_ALREADY_ISSUED"):
        issue_approval(fresh,**issue_args(issuance_sample,fresh))
    assert issuance_row(c)==before and count(c)==3
    unchanged(c)


@pytest.mark.parametrize("phase",["issue","redeem"])
def test_m42600_generation_restore_denied(issuance_sample,phase):
    sample,intent=issuance_sample
    if phase=="redeem":
        c=issue_approval(intent,**issue_args(issuance_sample))
    with connect() as conn:
        conn.execute("UPDATE m42240.authenticator_state SET generation=1 WHERE actor=%s",(intent.reviewer,))
        conn.execute("UPDATE m42240.authenticator_state SET generation=0 WHERE actor=%s",(intent.reviewer,))
    with pytest.raises(ApprovalDenied):
        if phase=="issue": issue_approval(intent,**issue_args(issuance_sample))
        else: redeem_approval(c,**proofs(sample,c))
    unchanged(sample[0])


def test_m42600_concurrent_issue_one_winner(issuance_sample):
    sample,intent=issuance_sample
    def work(_):
        try: return issue_approval(intent,**issue_args(issuance_sample))
        except ApprovalDenied: return None
    with ThreadPoolExecutor(max_workers=3) as pool:
        results=list(pool.map(work,range(3)))
    winners=[c for c in results if c is not None]
    assert len(winners)==1 and count(sample[0])==3
    assert issuance_row(winners[0])[0]==winners[0].challenge
    unchanged(sample[0])


def test_m42600_issue_expiry_rolls_back(issuance_sample,monkeypatch):
    sample,intent=issuance_sample
    times=iter((intent.expires-90,intent.expires-89,intent.expires-88,intent.expires))
    monkeypatch.setitem(globals(),"db_now",lambda _:next(times))
    with pytest.raises(ApprovalDenied,match="M42600_EXPIRY"):
        issue_approval(intent,**issue_args(issuance_sample))
    assert issuance_row(sample[0]) is None and count(sample[0])==1
    with connect() as conn:
        assert conn.execute("SELECT challenge,expires FROM m42240.request WHERE id=%s",
                            (intent.request,)).fetchone()==(sample[0].challenge,sample[0].expires)
    unchanged(sample[0])


@pytest.mark.parametrize("mutation",["UPDATE","DELETE","TRUNCATE"])
def test_m42600_issuance_append_only(issuance_sample,mutation):
    sample,intent=issuance_sample
    c=issue_approval(intent,**issue_args(issuance_sample))
    before=issuance_row(c)
    sql={"UPDATE":"UPDATE m42240.approval_issuance SET command_digest=repeat('f',64)",
         "DELETE":"DELETE FROM m42240.approval_issuance",
         "TRUNCATE":"TRUNCATE m42240.approval_issuance"}[mutation]
    with connect() as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege,match="M42250_AUDIT_APPEND_ONLY"):
            with conn.transaction(): conn.execute(sql)
    assert issuance_row(c)==before
    assert redeem_approval(c,**proofs(sample,c))=="APPROVED_SYNTHETIC_ONLY"


def obtain_approval_context(intent,*,bearer,password,signature,origin=None):
    """Authenticated, budgeted context read and append-only nonce claim in CI."""
    context_message(intent,bearer)
    reserve_identity_attempt(intent,bearer,origin=origin)
    with connect() as conn:
        with conn.transaction():
            row=locked_approval_row(conn,intent)
            if origin is not None:
                origin(conn,intent,bearer)
            now=db_now(conn)
            digest=verify_context(intent,row,now=now,bearer=bearer,password=password,
                                  signature=signature,verify_password=HASHER.verify)
            check_key_ownership(conn,((row[12],intent.master),(row[13],intent.reviewer)),(),ApprovalDenied)
            issued=db_now(conn)
            expires=min(issued+90,row[5],row[10],intent.expires)
            if not now<=issued<expires:
                raise ApprovalDenied("M42610_EXPIRY")
            result=IssueIntent(intent.request,intent.session,intent.master,intent.reviewer,
                               intent.candidate,uuid4(),expires,row[14],row[15])
            intent_digest=sha256(issuance_message(result,bearer)).hexdigest()
            if conn.execute("""INSERT INTO m42240.approval_context_claim
                (master,client_nonce,server_nonce,request_id,context_digest,intent_digest,issued_at,expires)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING server_nonce""",
                (intent.master,intent.nonce,result.nonce,intent.request,digest,intent_digest,issued,expires)
            ).fetchone()!=(result.nonce,):
                raise ApprovalDenied("M42610_CONTEXT_REPLAY")
            if origin is not None:
                origin(conn,intent,bearer)
            if not issued<=db_now(conn)<expires:
                raise ApprovalDenied("M42610_EXPIRY")
    return result


def issue_from_context(intent,**proof):
    return issue_approval(intent,require_context=True,**proof)


@pytest.fixture
def master_http():
    with TestClient(create_master_ci_app(context=obtain_approval_context,issue=issue_from_context,
                                        redeem=redeem_approval,receipt=recover_receipt,
                                        revoke=revoke_pending,recover=recover_pending,history=recover_historical),base_url="https://testserver") as client:
        yield client


def context_body(data,alter=None):
    sample,intent=data
    c=ContextIntent(intent.request,intent.session,intent.master,intent.reviewer,
                    intent.candidate,intent.nonce,intent.expires)
    c=c if alter is None else alter
    return {"intent":master_wire(c),"password":sample[4],
            "signature":sample[1].sign(context_message(c,sample[3])).hex()}


def master_header(data):
    return {"Authorization":"Bearer "+data[0][3]}


def context_claim_count(c):
    with connect() as conn:
        return conn.execute("SELECT count(*) FROM m42240.approval_context_claim WHERE request_id=%s",
                            (c.request,)).fetchone()[0]


def http_context(client,data):
    result=client.post(MASTER_PREFIX+"/context",json=context_body(data),headers=master_header(data))
    assert result.status_code==201 and result.headers["cache-control"]=="no-store"
    assert set(result.json())=={"intent","mode"} and result.json()["mode"]=="SYNTHETIC_ONLY"
    return master_from_wire(result.json()["intent"],IssueIntent,data[0][3])


def http_issue_body(data,intent):
    p=issue_args(data,intent)
    return {"intent":master_wire(intent),"password":p["password"],"signature":p["signature"].hex()}


def http_issue(client,data,intent):
    result=client.post(MASTER_PREFIX+"/issue",json=http_issue_body(data,intent),headers=master_header(data))
    assert result.status_code==201 and result.headers["cache-control"]=="no-store"
    assert set(result.json())=={"command","mode"}
    return master_from_wire(result.json()["command"],Command,data[0][3])


def http_redeem_body(data,c):
    p=proofs(data[0],c)
    return {"command":master_wire(c),"password":p["password"],
            "possession":p["possession"].hex(),"review":p["review"].hex()}


def http_denied(result,status=401):
    assert result.status_code==status and result.headers["cache-control"]=="no-store"
    assert result.json()=={"error":{400:"invalid_request",401:"denied",503:"unavailable"}[status]}


def test_m42610_http_full_flow(master_http,issuance_sample):
    data=issuance_sample
    c0=data[0][0]
    intent=http_context(master_http,data)
    assert intent.nonce!=data[1].nonce and context_claim_count(c0)==1
    assert intent.epochs==c0.epochs and count(c0)==1
    c=http_issue(master_http,data,intent)
    assert count(c)==2 and issuance_row(c)[0]==c.challenge
    unchanged(c)
    body=http_redeem_body(data,c)
    result=master_http.post(MASTER_PREFIX+"/redeem",json=body,headers=master_header(data))
    assert result.status_code==200 and result.json()=={"status":"APPROVED_SYNTHETIC_ONLY","mode":"SYNTHETIC_ONLY"}
    assert count(c)==3 and check_receipt(c,*state(c))
    http_denied(master_http.post(MASTER_PREFIX+"/redeem",json=body,headers=master_header(data)))
    assert check_receipt(c,*state(c))


@pytest.mark.parametrize("factor",["bearer","password","signature","candidate","reviewer"])
def test_m42610_http_context_denial(master_http,issuance_sample,factor):
    data=issuance_sample
    body=context_body(data); headers=master_header(data)
    if factor=="bearer": headers={"Authorization":"Bearer "+"0"*64}
    elif factor=="password": body["password"]="invalid"
    elif factor=="signature": body["signature"]="0"*128
    else: body["intent"][factor]=str(uuid4())
    http_denied(master_http.post(MASTER_PREFIX+"/context",json=body,headers=headers))
    c=data[0][0]
    assert context_claim_count(c)==0 and issuance_row(c) is None
    assert count(c)==(0 if factor=="bearer" else 1)
    unchanged(c)


@pytest.mark.parametrize("mode",["extra","missing","bool","uuid","duplicate","oversize","query","cookie","origin","encoding","auth_missing"])
def test_m42610_http_reject_malformed(master_http,issuance_sample,mode):
    import json
    data=issuance_sample
    body=context_body(data); headers=master_header(data)
    headers["Content-Type"]="application/json"
    path=MASTER_PREFIX+"/context"
    if mode=="extra": body["role"]="MASTER"
    elif mode=="missing": body.pop("signature")
    elif mode=="bool": body["intent"]["expires"]=True
    elif mode=="uuid": body["intent"]["master"]="not-uuid"
    elif mode=="query": path+="?debug=1"
    elif mode=="cookie": headers["Cookie"]="session=synthetic"
    elif mode=="origin": headers["Origin"]="https://example.invalid"
    elif mode=="encoding": headers["Content-Encoding"]="gzip"
    elif mode=="auth_missing": headers.pop("Authorization")
    raw=json.dumps(body)
    if mode=="duplicate": raw=raw[:-1]+',"password":"duplicate"}'
    elif mode=="oversize": raw+=" "*5000
    result=master_http.post(path,content=raw,headers=headers)
    http_denied(result,401 if mode=="auth_missing" else 400)
    c=data[0][0]
    assert count(c)==0 and context_claim_count(c)==0
    unchanged(c)


def test_m42610_context_replay_and_unsigned_renewal(master_http,issuance_sample):
    data=issuance_sample
    intent=http_context(master_http,data)
    http_denied(master_http.post(MASTER_PREFIX+"/context",json=context_body(data),headers=master_header(data)))
    forged=replace(intent,nonce=uuid4())
    http_denied(master_http.post(MASTER_PREFIX+"/issue",json=http_issue_body(data,forged),headers=master_header(data)))
    c=data[0][0]
    assert context_claim_count(c)==1 and issuance_row(c) is None and count(c)==3
    unchanged(c)


@pytest.mark.parametrize("mode",["no_context","changed_context","revoked_session","reviewer_epoch"])
def test_m42610_issue_requires_valid_claim(master_http,issuance_sample,mode):
    data=issuance_sample
    intent=data[1] if mode=="no_context" else http_context(master_http,data)
    if mode=="changed_context": intent=replace(intent,expires=intent.expires-1)
    elif mode=="revoked_session":
        with connect() as conn: conn.execute("UPDATE m42240.session SET revoked=true WHERE id=%s",(intent.session,))
    elif mode=="reviewer_epoch":
        with connect() as conn:
            conn.execute("UPDATE m42240.authenticator_state SET generation=1 WHERE actor=%s",(intent.reviewer,))
    http_denied(master_http.post(MASTER_PREFIX+"/issue",json=http_issue_body(data,intent),headers=master_header(data)))
    assert issuance_row(data[0][0]) is None
    unchanged(data[0][0])


@pytest.mark.parametrize("factor",["review","possession","password","command"])
def test_m42610_redeem_requires_both_signatures(master_http,issuance_sample,factor):
    data=issuance_sample
    c=http_issue(master_http,data,http_context(master_http,data))
    body=http_redeem_body(data,c)
    if factor=="password": body["password"]="invalid"
    elif factor=="command": body["command"]["document_hash"]="f"*64
    else: body[factor]="0"*128
    http_denied(master_http.post(MASTER_PREFIX+"/redeem",json=body,headers=master_header(data)))
    assert count(c)==3
    unchanged(c)


def test_m42610_concurrent_http_redeem(master_http,issuance_sample):
    from threading import Barrier
    data=issuance_sample
    c=http_issue(master_http,data,http_context(master_http,data))
    body=http_redeem_body(data,c)
    barrier=Barrier(3,timeout=10)
    def attempt(_):
        barrier.wait()
        return master_http.post(MASTER_PREFIX+"/redeem",json=body,headers=master_header(data)).status_code
    with ThreadPoolExecutor(max_workers=3) as pool:
        assert sorted(pool.map(attempt,range(3)))==[200,401,401]
    assert count(c)==3 and check_receipt(c,*state(c))


@pytest.mark.parametrize("op",["UPDATE","DELETE","TRUNCATE"])
def test_m42610_context_append_only(master_http,issuance_sample,op):
    data=issuance_sample
    http_context(master_http,data)
    sql={"UPDATE":"UPDATE m42240.approval_context_claim SET intent_digest=repeat('f',64)",
         "DELETE":"DELETE FROM m42240.approval_context_claim",
         "TRUNCATE":"TRUNCATE m42240.approval_context_claim"}[op]
    with connect() as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege,match="M42250_AUDIT_APPEND_ONLY"):
            with conn.transaction(): conn.execute(sql)
    assert context_claim_count(data[0][0])==1


@pytest.mark.parametrize("path",["/openapi.json","/docs","/redoc","/ci/m42610/activate","/ci/m42610/financial","/ci/m42610/context/"])
def test_m42610_no_operational_routes(master_http,path):
    result=master_http.post(path,json={})
    assert result.status_code==404 and result.headers["cache-control"]=="no-store"


@pytest.mark.parametrize("flag",["PIX_REAL","PAGAMENTOS_REAIS","ATIVACAO_REAL","CI_M42250_DISPOSABLE"])
def test_m42610_gate_closed(master_http,monkeypatch,flag):
    monkeypatch.setenv(flag,"ON" if flag.endswith("_REAL") else "0")
    http_denied(master_http.post(MASTER_PREFIX+"/context",json={}),503)
    with pytest.raises(RuntimeError):
        create_master_ci_app(context=obtain_approval_context,issue=issue_from_context,redeem=redeem_approval)


def test_m42610_context_expiry_rolls_back(issuance_sample,monkeypatch):
    data=issuance_sample
    body=context_body(data)
    c=master_from_wire(body["intent"],ContextIntent,data[0][3])
    times=iter((c.expires-90,c.expires-89,c.expires-88,c.expires))
    monkeypatch.setitem(globals(),"db_now",lambda _:next(times))
    with pytest.raises(ApprovalDenied,match="M42610_EXPIRY"):
        obtain_approval_context(c,bearer=data[0][3],password=body["password"],
                                signature=bytes.fromhex(body["signature"]))
    assert count(c)==1 and context_claim_count(c)==0
    unchanged(c)


def revoke_pending(c,*,bearer,password,possession,review,origin=None):
    reserve_attempt(c,bearer,origin=origin)
    with connect() as conn:
        return approve_candidate(conn,c,bearer=bearer,password=password,possession=possession,
                                 review=review,require_issued=True,decision="REVOKED",origin=origin)


def recover_receipt(c,*,nonce,expires,bearer,signature,origin=None):
    payload=receipt_message(c,nonce,expires,bearer)
    reserve_identity_attempt(c,bearer,receipt=True,origin=origin)
    with connect() as conn:
        with conn.transaction():
            # Same lock order as mutation. Only terminal decision evidence;
            # no state change, no re-execution, no historical access grant.
            lock_identities(conn,c.master,c.reviewer,c.candidate)
            current=conn.execute("SELECT state FROM m42240.request WHERE id=%s FOR UPDATE",
                                 (c.request,)).fetchone()
            if current not in (("APPROVED",),("REVOKED",)):
                raise ApprovalDenied("M42620_NOT_COMMITTED")
            decision=current[0]
            row=locked_approval_row(conn,c,expected_state=decision)
            if origin is not None:
                origin(conn,c,bearer)
            event=conn.execute("""SELECT revision,challenge,actor,reviewer,command_digest,previous_hash,event_hash
               FROM m42240.audit WHERE request_id=%s AND revision=%s FOR UPDATE""",
               (c.request,c.revision+1)).fetchone()
            issuance=conn.execute("""SELECT challenge,master,command_digest,expires
               FROM m42240.approval_issuance WHERE request_id=%s FOR UPDATE""",(c.request,)).fetchone()
            now=db_now(conn)
            evidence=verify_receipt(c,row,event,issuance,decision=decision,nonce=nonce,expires=expires,
                                    now=now,bearer=bearer,signature=signature)
            check_key_ownership(conn,((row[12],c.master),(row[13],c.reviewer)),(),ApprovalDenied)
            if conn.execute("""INSERT INTO m42240.receipt_claim(master,nonce,request_id,proof_digest)
                VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING nonce""",
                (c.master,nonce,c.request,sha256(payload).hexdigest())).fetchone()!=(nonce,):
                raise ApprovalDenied("M42620_RECEIPT_REPLAY")
            if origin is not None:
                origin(conn,c,bearer)
            if not now<=db_now(conn)<min(expires,row[10]):
                raise ApprovalDenied("M42620_RECEIPT_EXPIRY")
    return evidence


def receipt_body(data,c,nonce=None,expires=None):
    nonce=uuid4() if nonce is None else nonce
    if expires is None:
        with connect() as conn: expires=db_now(conn)+60
    payload=receipt_message(c,nonce,expires,data[0][3])
    return {"command":master_wire(c),"nonce":str(nonce),"expires":expires,
            "signature":data[0][1].sign(payload).hex()}


def revoke_body(data,c):
    body=http_redeem_body(data,c)
    body["possession"]=data[0][1].sign(decision_message(c,"MASTER_POSSESSION","REVOKED")).hex()
    body["review"]=data[0][2].sign(decision_message(c,"INDEPENDENT_REVIEW","REVOKED")).hex()
    return body


@pytest.mark.parametrize("decision",["APPROVED","REVOKED"])
def test_m42620_lost_response_recovered_without_mutation(master_http,issuance_sample,decision):
    data=issuance_sample
    c=http_issue(master_http,data,http_context(master_http,data))
    path="/redeem" if decision=="APPROVED" else "/revoke"
    body=http_redeem_body(data,c) if decision=="APPROVED" else revoke_body(data,c)
    result=master_http.post(MASTER_PREFIX+path,json=body,headers=master_header(data))
    assert result.status_code==200 and result.json()["status"]==decision+"_SYNTHETIC_ONLY"
    before=state(c)
    assert before[0][0]==decision and count(c)==3
    digest,event_hash=decision_evidence(c,decision)
    first=receipt_body(data,c)
    result=master_http.post(MASTER_PREFIX+"/receipt",json=first,headers=master_header(data))
    assert result.status_code==200 and result.headers["cache-control"]=="no-store"
    assert result.json()=={"receipt":{"request":str(c.request),"challenge":str(c.challenge),
        "decision":decision,"revision":c.revision+1,"command_digest":digest,"event_hash":event_hash},
        "mode":"SYNTHETIC_ONLY"}
    http_denied(master_http.post(MASTER_PREFIX+"/receipt",json=first,headers=master_header(data)))
    second=master_http.post(MASTER_PREFIX+"/receipt",json=receipt_body(data,c),headers=master_header(data))
    assert second.status_code==200 and second.json()==result.json()
    http_denied(master_http.post(MASTER_PREFIX+path,json=body,headers=master_header(data)))
    assert state(c)==before and count(c)==3


@pytest.mark.parametrize("factor",["bearer","signature","document","session","nonce","expired","revoked","epoch","authenticator"])
def test_m42620_receipt_fails_closed(master_http,issuance_sample,factor):
    data=issuance_sample
    c=http_issue(master_http,data,http_context(master_http,data))
    assert master_http.post(MASTER_PREFIX+"/redeem",json=http_redeem_body(data,c),
                            headers=master_header(data)).status_code==200
    before=state(c)
    body=receipt_body(data,c); headers=master_header(data)
    if factor=="bearer": headers={"Authorization":"Bearer "+"0"*64}
    elif factor=="signature": body["signature"]="0"*128
    elif factor=="document": body["command"]["document_hash"]="f"*64
    elif factor=="session": body["command"]["session"]=str(uuid4())
    elif factor=="nonce": body["nonce"]=str(uuid4())
    elif factor=="expired": body=receipt_body(data,c,expires=1)
    elif factor=="revoked":
        with connect() as conn:
            conn.execute("UPDATE m42240.session SET revoked=true WHERE id=%s",(c.session,))
    elif factor=="epoch":
        with connect() as conn:
            conn.execute("UPDATE m42240.tenant SET active=false WHERE id=%s",(c.tenant,))
            conn.execute("UPDATE m42240.tenant SET active=true WHERE id=%s",(c.tenant,))
    else:
        with connect() as conn:
            conn.execute("UPDATE m42240.authenticator_state SET generation=1 WHERE actor=%s",(c.master,))
    http_denied(master_http.post(MASTER_PREFIX+"/receipt",json=body,headers=headers))
    assert state(c)==before and count(c)==3


def test_m42620_receipt_not_committed(master_http,issuance_sample):
    data=issuance_sample
    c=http_issue(master_http,data,http_context(master_http,data))
    http_denied(master_http.post(MASTER_PREFIX+"/receipt",json=receipt_body(data,c),headers=master_header(data)))
    unchanged(c)
    assert count(c)==2


@pytest.mark.parametrize("mode",["approve_as_revoke","revoke_as_approve","missing_review","wrong_password"])
def test_m42620_revocation_domain_separation(master_http,issuance_sample,mode):
    data=issuance_sample
    c=http_issue(master_http,data,http_context(master_http,data))
    body=revoke_body(data,c); path="/revoke"
    if mode=="approve_as_revoke": body=http_redeem_body(data,c)
    elif mode=="revoke_as_approve": path="/redeem"
    elif mode=="missing_review": body["review"]="0"*128
    else: body["password"]="invalid"
    http_denied(master_http.post(MASTER_PREFIX+path,json=body,headers=master_header(data)))
    unchanged(c)
    assert count(c)==3


def test_m42620_concurrent_approve_or_revoke(master_http,issuance_sample):
    from threading import Barrier
    data=issuance_sample
    c=http_issue(master_http,data,http_context(master_http,data))
    barrier=Barrier(2,timeout=10)
    def run(which):
        body=http_redeem_body(data,c) if which=="/redeem" else revoke_body(data,c)
        barrier.wait()
        return master_http.post(MASTER_PREFIX+which,json=body,headers=master_header(data)).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(run,("/redeem","/revoke")))==[200,401]
    row,events=state(c)
    assert row[0] in ("APPROVED","REVOKED") and row[1]==1 and len(events)==1
    assert row[2]==decision_evidence(c,row[0])[1] and count(c)==3


def test_m42620_receipt_concurrent_nonce(master_http,issuance_sample):
    from threading import Barrier
    data=issuance_sample
    c=http_issue(master_http,data,http_context(master_http,data))
    assert master_http.post(MASTER_PREFIX+"/redeem",json=http_redeem_body(data,c),
                            headers=master_header(data)).status_code==200
    before=state(c)
    body=receipt_body(data,c)
    barrier=Barrier(3,timeout=10)
    def run(_):
        barrier.wait()
        return master_http.post(MASTER_PREFIX+"/receipt",json=body,headers=master_header(data)).status_code
    with ThreadPoolExecutor(max_workers=3) as pool:
        assert sorted(pool.map(run,range(3)))==[200,401,401]
    assert state(c)==before and count(c)==3
    http_denied(master_http.post(MASTER_PREFIX+"/receipt",json=receipt_body(data,c),headers=master_header(data)))


@pytest.mark.parametrize("mode",["UPDATE","DELETE","TRUNCATE"])
def test_m42620_receipt_claim_append_only(master_http,issuance_sample,mode):
    data=issuance_sample
    c=http_issue(master_http,data,http_context(master_http,data))
    assert master_http.post(MASTER_PREFIX+"/redeem",json=http_redeem_body(data,c),
                            headers=master_header(data)).status_code==200
    assert master_http.post(MASTER_PREFIX+"/receipt",json=receipt_body(data,c),headers=master_header(data)).status_code==200
    sql={"UPDATE":"UPDATE m42240.receipt_claim SET proof_digest=repeat('f',64)",
         "DELETE":"DELETE FROM m42240.receipt_claim","TRUNCATE":"TRUNCATE m42240.receipt_claim"}[mode]
    with connect() as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege,match="M42250_AUDIT_APPEND_ONLY"):
            with conn.transaction(): conn.execute(sql)
    assert check_receipt(c,*state(c))


def recover_pending(intent,*,nonce,expires,bearer,signature,origin=None):
    recovery_message(intent,nonce,expires,bearer)
    # Share the existing read budget and nonce ledger with terminal receipts.
    reserve_identity_attempt(intent,bearer,receipt=True,origin=origin)
    with connect() as conn:
        with conn.transaction():
            row=locked_approval_row(conn,intent)
            if origin is not None:
                origin(conn,intent,bearer)
            now=db_now(conn)
            digest=verify_recovery(intent,row,nonce=nonce,expires=expires,now=now,
                                   bearer=bearer,signature=signature)
            check_key_ownership(conn,((row[12],intent.master),(row[13],intent.reviewer)),(),ApprovalDenied)
            issuance=conn.execute("""SELECT challenge,master,nonce,command_digest,intent_digest,issued_at,expires
                FROM m42240.approval_issuance WHERE request_id=%s FOR UPDATE""",(intent.request,)).fetchone()
            if type(intent) is ContextIntent:
                if issuance is not None:
                    raise ApprovalDenied("M42630_CONTEXT_CONSUMED")
                claim=conn.execute("""SELECT request_id,server_nonce,context_digest,intent_digest,issued_at,expires
                    FROM m42240.approval_context_claim WHERE master=%s AND client_nonce=%s FOR UPDATE""",
                    (intent.master,intent.nonce)).fetchone()
                result=recovered_context(intent,row,claim,now=now,bearer=bearer)
            else:
                # Require an authenticated context claim, not a historical
                # fixture-only issuance path.
                claim=conn.execute("""SELECT master,request_id,intent_digest,issued_at,expires
                    FROM m42240.approval_context_claim WHERE server_nonce=%s FOR UPDATE""",(intent.nonce,)).fetchone()
                original=sha256(issuance_message(intent,bearer)).hexdigest()
                if (claim is None or claim[:3]!=(intent.master,intent.request,original)
                        or not claim[3]<=now<claim[4]==intent.expires):
                    raise ApprovalDenied("M42630_CONTEXT_CLAIM")
                result=recovered_issuance(intent,row,issuance,now=now,bearer=bearer)
            if conn.execute("""INSERT INTO m42240.receipt_claim(master,nonce,request_id,proof_digest)
                VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING nonce""",
                (intent.master,nonce,intent.request,digest)).fetchone()!=(nonce,):
                raise ApprovalDenied("M42630_RECOVERY_REPLAY")
            if origin is not None:
                origin(conn,intent,bearer)
            if not now<=db_now(conn)<min(expires,result.expires,row[10]):
                raise ApprovalDenied("M42630_RECOVERY_EXPIRY")
    return result


def original_context(data):
    intent=data[1]
    return ContextIntent(intent.request,intent.session,intent.master,intent.reviewer,
                         intent.candidate,intent.nonce,intent.expires)


def pending_recovery_body(data,intent,nonce=None,expires=None):
    nonce=uuid4() if nonce is None else nonce
    if expires is None:
        with connect() as conn: expires=db_now(conn)+60
    return {"intent":master_wire(intent),"nonce":str(nonce),"expires":expires,
            "signature":data[0][1].sign(recovery_message(intent,nonce,expires,data[0][3])).hex()}


def recover_http(client,data,intent,body=None):
    path="/recover-context" if type(intent) is ContextIntent else "/recover-issue"
    return client.post(MASTER_PREFIX+path,json=pending_recovery_body(data,intent) if body is None else body,
                       headers=master_header(data))


def test_m42630_lost_both_responses(master_http,issuance_sample):
    data=issuance_sample
    base=data[0][0]
    original=original_context(data)
    context_response=master_http.post(MASTER_PREFIX+"/context",json=context_body(data),headers=master_header(data))
    assert context_response.status_code==201
    # Recover from the original signed request only, not the returned nonce.
    context_recovery=recover_http(master_http,data,original)
    assert context_recovery.status_code==200 and context_recovery.json()==context_response.json()
    assert context_recovery.headers["cache-control"]=="no-store"
    intent=master_from_wire(context_recovery.json()["intent"],IssueIntent,data[0][3])
    assert count(base)==1 and context_claim_count(base)==1 and issuance_row(base) is None
    issue_response=master_http.post(MASTER_PREFIX+"/issue",json=http_issue_body(data,intent),headers=master_header(data))
    assert issue_response.status_code==201
    before=issuance_row(base)
    issued=recover_http(master_http,data,intent)
    assert issued.status_code==200 and issued.json()==issue_response.json()
    c=master_from_wire(issued.json()["command"],Command,data[0][3])
    assert count(base)==2 and issuance_row(base)==before and context_claim_count(base)==1
    unchanged(c)
    assert master_http.post(MASTER_PREFIX+"/redeem",json=http_redeem_body(data,c),headers=master_header(data)).status_code==200
    assert count(c)==3 and check_receipt(c,*state(c))
    # No pending proof after terminal decision.
    http_denied(recover_http(master_http,data,intent))


@pytest.mark.parametrize("stage",["context","issue"])
@pytest.mark.parametrize("change",["tenant_restore","master_restore","reviewer_generation","revoked_session","expired"])
def test_m42630_stale_context_denied(master_http,issuance_sample,stage,change):
    data=issuance_sample
    intent=http_context(master_http,data)
    if stage=="issue":
        http_issue(master_http,data,intent)
        original=intent
    else:
        original=original_context(data)
    c=data[0][0]
    before=issuance_row(c)
    body=pending_recovery_body(data,original)
    with connect() as conn:
        if change=="tenant_restore":
            conn.execute("UPDATE m42240.tenant SET active=false WHERE id=%s",(c.tenant,))
            conn.execute("UPDATE m42240.tenant SET active=true WHERE id=%s",(c.tenant,))
        elif change=="master_restore":
            conn.execute("UPDATE m42240.identity SET active=false WHERE id=%s",(c.master,))
            conn.execute("UPDATE m42240.identity SET active=true WHERE id=%s",(c.master,))
        elif change=="reviewer_generation":
            conn.execute("UPDATE m42240.authenticator_state SET generation=1 WHERE actor=%s",(c.reviewer,))
            conn.execute("UPDATE m42240.authenticator_state SET generation=0 WHERE actor=%s",(c.reviewer,))
        elif change=="revoked_session":
            conn.execute("UPDATE m42240.session SET revoked=true WHERE id=%s",(c.session,))
        else:
            body=pending_recovery_body(data,original,expires=1)
    http_denied(recover_http(master_http,data,original,body))
    assert issuance_row(c)==before and context_claim_count(c)==1
    assert count(c)==(1 if stage=="context" else 2)
    unchanged(c)


@pytest.mark.parametrize("stage",["context","issue"])
def test_m42630_recovery_requires_existing_record(master_http,issuance_sample,stage):
    data=issuance_sample
    original=original_context(data) if stage=="context" else http_context(master_http,data)
    http_denied(recover_http(master_http,data,original))
    c=data[0][0]
    assert issuance_row(c) is None and count(c)==(0 if stage=="context" else 1)
    unchanged(c)


def test_m42630_context_cannot_be_recovered_after_issue(master_http,issuance_sample):
    data=issuance_sample
    c=http_issue(master_http,data,http_context(master_http,data))
    http_denied(recover_http(master_http,data,original_context(data)))
    assert issuance_row(c)[0]==c.challenge and count(c)==2
    unchanged(c)


@pytest.mark.parametrize("change",["signature","original","nonce","bearer","wrong_stage"])
def test_m42630_recovery_proof_scope(master_http,issuance_sample,change):
    data=issuance_sample
    intent=http_context(master_http,data)
    c=http_issue(master_http,data,intent)
    body=pending_recovery_body(data,intent); headers=master_header(data)
    path="/recover-issue"
    if change=="signature": body["signature"]="0"*128
    elif change=="original": body["intent"]["nonce"]=str(uuid4())
    elif change=="nonce": body["nonce"]=str(uuid4())
    elif change=="bearer": headers={"Authorization":"Bearer "+"0"*64}
    else: path="/recover-context"
    http_denied(master_http.post(MASTER_PREFIX+path,json=body,headers=headers),400 if change=="wrong_stage" else 401)
    assert issuance_row(c)[0]==c.challenge and count(c)==2
    unchanged(c)


def test_m42630_recovery_nonce_shared_across_stages(master_http,issuance_sample):
    data=issuance_sample
    intent=http_context(master_http,data)
    nonce=uuid4()
    first=pending_recovery_body(data,original_context(data),nonce=nonce)
    assert recover_http(master_http,data,original_context(data),first).status_code==200
    c=http_issue(master_http,data,intent)
    second=pending_recovery_body(data,intent,nonce=nonce)
    http_denied(recover_http(master_http,data,intent,second))
    assert recover_http(master_http,data,intent).status_code==200
    assert count(c)==2 and issuance_row(c)[0]==c.challenge
    unchanged(c)


def test_m42630_concurrent_recovery_only_one_claim(master_http,issuance_sample):
    from threading import Barrier
    data=issuance_sample
    intent=http_context(master_http,data)
    c=http_issue(master_http,data,intent)
    before=issuance_row(c)
    body=pending_recovery_body(data,intent)
    barrier=Barrier(3,timeout=10)
    def run(_):
        barrier.wait()
        return recover_http(master_http,data,intent,body).status_code
    with ThreadPoolExecutor(max_workers=3) as pool:
        assert sorted(pool.map(run,range(3)))==[200,401,401]
    assert issuance_row(c)==before and count(c)==2 and context_claim_count(c)==1
    unchanged(c)


@pytest.mark.parametrize("stage",["context","issue"])
def test_m42630_recovery_does_not_extend_validity(master_http,issuance_sample,stage):
    data=issuance_sample
    intent=http_context(master_http,data)
    c=http_issue(master_http,data,intent) if stage=="issue" else None
    original=intent if c else original_context(data)
    original_expiry=c.expires if c else intent.expires
    result=recover_http(master_http,data,original)
    assert result.status_code==200
    assert result.json()["command" if c else "intent"]["expires"]==original_expiry
    with connect() as conn:
        if c:
            assert conn.execute("SELECT expires FROM m42240.approval_issuance WHERE request_id=%s",
                                (c.request,)).fetchone()==(original_expiry,)
        else:
            assert conn.execute("SELECT expires FROM m42240.approval_context_claim WHERE request_id=%s",
                                (intent.request,)).fetchone()==(original_expiry,)


# M42640: trusted disposable executor only; no production route or migration.
from app.m42539_master_approval_core import historical_receipt_message, verify_historical_receipt


def recover_historical(c,*,session,nonce,expires,bearer,password,signature,origin=None):
    historical_receipt_message(c,session,nonce,expires,bearer)
    current=replace(c,session=session)
    reserve_identity_attempt(current,bearer,receipt=True,origin=origin)
    with connect() as conn:
        with conn.transaction():
            lock_identities(conn,c.master,c.reviewer,c.candidate)
            old=conn.execute("""SELECT actor,role,revoked,expiry FROM m42240.session
                WHERE id=%s FOR UPDATE""",(c.session,)).fetchone()
            now=db_now(conn)
            if (old is None or old[:2]!=(c.master,"MASTER")
                    or not (old[2] or old[3]<=now)):
                raise ApprovalDenied("M42640_OLD_SESSION")
            status=conn.execute("SELECT state FROM m42240.request WHERE id=%s FOR UPDATE",
                                (c.request,)).fetchone()
            if status not in (("APPROVED",),("REVOKED",)):
                raise ApprovalDenied("M42640_NOT_TERMINAL")
            row=locked_approval_row(conn,current,expected_state=status[0])
            if origin is not None:
                origin(conn,current,bearer)
                origin(conn,c,None,historical=True)
            event=conn.execute("""SELECT revision,challenge,actor,reviewer,command_digest,previous_hash,event_hash
                FROM m42240.audit WHERE request_id=%s AND revision=%s FOR UPDATE""",
                (c.request,c.revision+1)).fetchone()
            issuance=conn.execute("""SELECT challenge,master,command_digest,expires
                FROM m42240.approval_issuance WHERE request_id=%s FOR UPDATE""",(c.request,)).fetchone()
            evidence,digest=verify_historical_receipt(c,row,event,issuance,decision=status[0],
                session=session,nonce=nonce,expires=expires,now=now,bearer=bearer,password=password,
                signature=signature,verify_password=HASHER.verify)
            check_key_ownership(conn,((row[12],c.master),(row[13],c.reviewer)),(),ApprovalDenied)
            if conn.execute("""INSERT INTO m42240.receipt_claim(master,nonce,request_id,proof_digest)
                VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING nonce""",
                (c.master,nonce,c.request,digest)).fetchone()!=(nonce,):
                raise ApprovalDenied("M42640_HISTORY_REPLAY")
            if origin is not None:
                origin(conn,current,bearer)
                origin(conn,c,None,historical=True)
            if not now<=db_now(conn)<min(expires,row[10]):
                raise ApprovalDenied("M42640_HISTORY_EXPIRY")
    return evidence


def m42640_session(c,actor=None):
    from secrets import token_hex
    session,bearer=uuid4(),token_hex(32)
    with connect() as conn:
        with conn.transaction():
            lock_identities(conn,c.master if actor is None else actor)
            conn.execute("INSERT INTO m42240.session VALUES(%s,%s,%s,'MASTER',%s,false)",
                         (session,c.master if actor is None else actor,sha256(bearer.encode()).hexdigest(),db_now(conn)+180))
    return session,bearer


def m42640_history_args(data,c,session,bearer,nonce=None):
    nonce=uuid4() if nonce is None else nonce
    with connect() as conn: expires=db_now(conn)+60
    return dict(session=session,nonce=nonce,expires=expires,bearer=bearer,password=data[0][4],
        signature=data[0][1].sign(historical_receipt_message(c,session,nonce,expires,bearer)))


@pytest.mark.parametrize("decision",["APPROVED","REVOKED"])
def test_m42640_terminal_history_new_session(master_http,issuance_sample,decision):
    data=issuance_sample
    c=http_issue(master_http,data,http_context(master_http,data))
    path="/redeem" if decision=="APPROVED" else "/revoke"
    body=http_redeem_body(data,c) if decision=="APPROVED" else revoke_body(data,c)
    assert master_http.post(MASTER_PREFIX+path,json=body,headers=master_header(data)).status_code==200
    before=state(c)
    with connect() as conn:
        conn.execute("UPDATE m42240.session SET revoked=true WHERE id=%s",(c.session,))
    session,bearer=m42640_session(c)
    args=m42640_history_args(data,c,session,bearer)
    receipt=recover_historical(c,**args)
    assert receipt["decision"]==decision and set(receipt)=={"request","challenge","decision","revision","command_digest","event_hash"}
    with pytest.raises(ApprovalDenied,match="M42640_HISTORY_REPLAY"):
        recover_historical(c,**args)
    assert recover_historical(c,**m42640_history_args(data,c,session,bearer))==receipt
    assert state(c)==before and count(c)==3


@pytest.mark.parametrize("change",["old_active","password","signature","bearer","credential_epoch",
                                  "authenticator_epoch","tenant_epoch","original_command","pending","other_actor"])
def test_m42640_history_denies_invalid_context(master_http,issuance_sample,change):
    data=issuance_sample
    c=http_issue(master_http,data,http_context(master_http,data))
    if change!="pending":
        assert master_http.post(MASTER_PREFIX+"/redeem",json=http_redeem_body(data,c),
                                headers=master_header(data)).status_code==200
    before=state(c)
    with connect() as conn:
        if change!="old_active":
            conn.execute("UPDATE m42240.session SET revoked=true WHERE id=%s",(c.session,))
        if change=="credential_epoch":
            conn.execute("UPDATE m42240.identity SET password_hash=%s WHERE id=%s",
                         (HASHER.hash(data[0][4]),c.master))
        elif change=="authenticator_epoch":
            conn.execute("UPDATE m42240.authenticator_state SET generation=generation+1 WHERE actor=%s",(c.master,))
        elif change=="tenant_epoch":
            conn.execute("UPDATE m42240.tenant SET active=false WHERE id=%s",(c.tenant,))
            conn.execute("UPDATE m42240.tenant SET active=true WHERE id=%s",(c.tenant,))
    session,bearer=m42640_session(c,c.reviewer if change=="other_actor" else None)
    original=replace(c,document_hash="f"*64) if change=="original_command" else c
    args=m42640_history_args(data,original,session,bearer)
    if change=="password": args["password"]="invalid"
    elif change=="signature": args["signature"]=bytes(64)
    elif change=="bearer": args["bearer"]="0"*64
    with pytest.raises(ApprovalDenied):
        recover_historical(original,**args)
    assert state(c)==before
    with connect() as conn:
        assert conn.execute("SELECT count(*) FROM m42240.receipt_claim WHERE request_id=%s",(c.request,)).fetchone()==(0,)


@pytest.mark.parametrize("change",["password","authenticator"])
def test_m42640_credential_change_revokes_all_actor_sessions(master_http,issuance_sample,change):
    data=issuance_sample
    c=http_issue(master_http,data,http_context(master_http,data))
    other,bearer=m42640_session(c)
    unrelated,_=m42640_session(c,c.reviewer)
    with connect() as conn:
        with conn.transaction():
            lock_identities(conn,c.master)
            if change=="password":
                conn.execute("UPDATE m42240.identity SET password_hash=%s WHERE id=%s",
                             (HASHER.hash("synthetic-new-password"),c.master))
            else:
                conn.execute("UPDATE m42240.authenticator_state SET generation=generation+1 WHERE actor=%s",(c.master,))
            assert set(revoke_actor_sessions_locked(conn,c.master))=={(c.session,),(other,)}
            assert revoke_actor_sessions_locked(conn,c.master)==[]
    with connect() as conn:
        assert conn.execute("SELECT revoked FROM m42240.session WHERE id=%s",(unrelated,)).fetchone()==(False,)
    for session,token in ((c.session,data[0][3]),(other,bearer)):
        with pytest.raises(ApprovalDenied):
            reserve_identity_attempt(replace(c,session=session),token)
    http_denied(master_http.post(MASTER_PREFIX+"/redeem",json=http_redeem_body(data,c),headers=master_header(data)))
    unchanged(c)


def test_m42640_revocation_rollback_preserves_sessions(sample):
    c=sample[0]
    other,_=m42640_session(c)
    with connect() as conn:
        with pytest.raises(RuntimeError,match="synthetic rollback"):
            with conn.transaction():
                assert set(revoke_actor_sessions_locked(conn,c.master))=={(c.session,),(other,)}
                raise RuntimeError("synthetic rollback")
        assert conn.execute("SELECT count(*) FROM m42240.session WHERE actor=%s AND NOT revoked",
                            (c.master,)).fetchone()==(2,)
    unchanged(c)


def test_m42640_history_concurrent_nonce(master_http,issuance_sample):
    from threading import Barrier
    data=issuance_sample
    c=http_issue(master_http,data,http_context(master_http,data))
    assert master_http.post(MASTER_PREFIX+"/redeem",json=http_redeem_body(data,c),
                            headers=master_header(data)).status_code==200
    before=state(c)
    with connect() as conn:
        conn.execute("UPDATE m42240.session SET revoked=true WHERE id=%s",(c.session,))
    session,bearer=m42640_session(c)
    args=m42640_history_args(data,c,session,bearer)
    barrier=Barrier(3,timeout=10)
    def attempt(_):
        barrier.wait()
        try:
            recover_historical(c,**args)
            return True
        except ApprovalDenied:
            return False
    with ThreadPoolExecutor(max_workers=3) as pool:
        assert sorted(pool.map(attempt,range(3)))==[False,False,True]
    assert state(c)==before


# M42650: actual bounded HTTP adapter for terminal historical evidence only.
def m42650_history_http(client,data,c,session,bearer,*,change=None):
    args=m42640_history_args(data,c,session,bearer)
    body={"command":master_wire(c),"session":str(session),"nonce":str(args["nonce"]),
          "expires":args["expires"],"password":args["password"],"signature":args["signature"].hex()}
    headers={"Authorization":"Bearer "+bearer}
    if change=="password": body["password"]="wrong"
    elif change=="signature": body["signature"]="0"*128
    elif change=="bearer": headers["Authorization"]="Bearer "+"0"*64
    elif change=="extra": body["role"]="MASTER"
    elif change=="same_session": body["session"]=str(c.session)
    elif change=="expires_bool": body["expires"]=True
    return client.post(MASTER_PREFIX+"/history",json=body,headers=headers),body,headers


@pytest.mark.parametrize("decision",["APPROVED","REVOKED"])
def test_m42650_history_http_terminal(master_http,issuance_sample,decision):
    data=issuance_sample
    c=http_issue(master_http,data,http_context(master_http,data))
    path="/redeem" if decision=="APPROVED" else "/revoke"
    body=http_redeem_body(data,c) if decision=="APPROVED" else revoke_body(data,c)
    assert master_http.post(MASTER_PREFIX+path,json=body,headers=master_header(data)).status_code==200
    before=state(c)
    with connect() as conn:
        with conn.transaction():
            revoke_actor_sessions_locked(conn,c.master)
    session,bearer=m42640_session(c)
    result,body,headers=m42650_history_http(master_http,data,c,session,bearer)
    assert result.status_code==200 and result.headers["cache-control"]=="no-store"
    assert set(result.json())=={"receipt","mode"} and result.json()["mode"]=="SYNTHETIC_ONLY"
    assert result.json()["receipt"]["decision"]==decision
    assert set(result.json()["receipt"])=={"request","challenge","decision","revision","command_digest","event_hash"}
    http_denied(master_http.post(MASTER_PREFIX+"/history",json=body,headers=headers))
    http_denied(master_http.post(MASTER_PREFIX+"/redeem",json=http_redeem_body(data,c),headers=headers))
    assert state(c)==before and count(c)==3


@pytest.mark.parametrize("change,status",[("password",401),("signature",401),("bearer",401),
    ("extra",400),("same_session",400),("expires_bool",400),("pending",401),("other_actor",401)])
def test_m42650_history_http_denial(master_http,issuance_sample,change,status):
    data=issuance_sample
    c=http_issue(master_http,data,http_context(master_http,data))
    if change!="pending":
        assert master_http.post(MASTER_PREFIX+"/redeem",json=http_redeem_body(data,c),
                                headers=master_header(data)).status_code==200
    before=state(c)
    with connect() as conn:
        with conn.transaction():
            revoke_actor_sessions_locked(conn,c.master)
    session,bearer=m42640_session(c,c.reviewer if change=="other_actor" else None)
    result,_,_=m42650_history_http(master_http,data,c,session,bearer,change=change)
    http_denied(result,status)
    assert state(c)==before
    with connect() as conn:
        assert conn.execute("SELECT count(*) FROM m42240.receipt_claim WHERE request_id=%s",(c.request,)).fetchone()==(0,)


def test_m42650_revocation_requires_transaction(sample):
    from psycopg.pq import TransactionStatus
    with connect() as conn:
        assert conn.info.transaction_status==TransactionStatus.IDLE
        with pytest.raises(RuntimeError,match="M42650_TRANSACTION_REQUIRED"):
            revoke_actor_sessions_locked(conn,sample[0].master)
    unchanged(sample[0])
