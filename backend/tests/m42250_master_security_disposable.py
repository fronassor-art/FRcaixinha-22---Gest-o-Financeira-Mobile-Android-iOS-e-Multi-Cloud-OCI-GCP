"""M42250: persistent attempt budget and append-only audit experiment.
Reuses M42240 tables and existing M40700 CI roles. No production wiring.
"""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from dataclasses import replace
from uuid import uuid4
from app.m42539_master_approval_core import next_attempt_budget
import hmac
import os
import re

import psycopg
from psycopg.conninfo import make_conninfo
import pytest

from m42240_master_approval_disposable import (
    ApprovalDenied, connect as prior_connect, attest as prior_attest,
    approve_candidate, message, sample, proofs, state, unchanged,
)
from m42230_invitation_transaction_disposable import db_now
from m42340_identity_key_ownership_disposable import check_key_ownership,lock_identities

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


def reserve_attempt(c, bearer):
    """Separate committed transaction: failed proof cannot refund its budget.
    Only an actual active Master session may consume its actor's budget.
    Fixed window is a CI parameter; no production abuse policy is inferred.
    """
    if type(bearer) is not str or not re.fullmatch(r"[0-9a-f]{64}",bearer):
        raise ApprovalDenied("M42250_SESSION")
    message(c,"MASTER_POSSESSION")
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
            # All sessions for the same actor serialize on the identity row.
            used=conn.execute("""
                SELECT window_start,attempts,last_seen
                FROM m42240.attempt_budget WHERE actor=%s FOR UPDATE
            """,(c.master,)).fetchone()
            next_row=next_attempt_budget(used,now=now,limit=LIMIT,window=WINDOW)
            if used is None:
                saved=conn.execute("""
                    INSERT INTO m42240.attempt_budget VALUES(%s,%s,%s,%s)
                    RETURNING window_start,attempts,last_seen
                """,(c.master,*next_row)).fetchone()
            else:
                saved=conn.execute("""
                    UPDATE m42240.attempt_budget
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
        for table in ("identity","session","tenant","document","request","audit","attempt_budget"):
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
