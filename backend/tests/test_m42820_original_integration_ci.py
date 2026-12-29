import ast
from pathlib import Path
from uuid import uuid4
import pytest
from fastapi import HTTPException
from app import v23_transaction
from app.v23_sql_contract import PRODUCT_SQL
from backend.scripts import frfinance_m42820_original_schema_review as review

ROOT = Path(__file__).resolve().parents[2]


def test_exact_product_sql_contract_and_no_internal_calls():
    tree = ast.parse((ROOT / "backend/app/routers/product_v23.py").read_text())
    calls = [n.args[0].value for n in ast.walk(tree)
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
             and n.func.attr == "fetchrow"]
    dashboard_sql = "SELECT public.fr_v23_dashboard($1,$2)::text AS payload"
    assert len(calls) == len(set(calls)) == 26
    quota_sql = "SELECT public.fr_v23_quota_directory($1,$2)::text AS payload"
    contracts_sql = "SELECT public.fr_v23_own_contracts($1,$2)::text AS payload"
    assert set(calls) == set(PRODUCT_SQL) - {dashboard_sql, quota_sql, contracts_sql}
    assert all(PRODUCT_SQL[q] == 2 for q in (dashboard_sql, quota_sql, contracts_sql))
    dashboard_reader = (ROOT / "backend/app/v23_dashboard_read.py").read_text()
    quota_reader = (ROOT / "backend/app/v23_quota_read.py").read_text()
    contracts_reader = (ROOT / "backend/app/v23_own_contracts_read.py").read_text()
    assert dashboard_sql in dashboard_reader and quota_sql in quota_reader and contracts_sql in contracts_reader
    assert all("fr_v23_admit_internal(" not in q and "fr_v23_actor(" not in q
               for q in PRODUCT_SQL)


@pytest.mark.asyncio
async def test_reject_unregistered_sql_and_bad_binding_before_pool(monkeypatch):
    async def forbidden():
        raise AssertionError("pool acquired for denied SQL")
    monkeypatch.setattr(v23_transaction, "get_db_pool", forbidden)
    good = next(iter(PRODUCT_SQL))
    for q, args in [
        ("SELECT public.fr_v23_admit_internal($1,$2,$3,$4,$5)", ("a"*64, uuid4(), uuid4(), None, 1)),
        (good+"; SELECT 1", ("a"*64, uuid4())),
        (good, ("a"*64, uuid4())),
        (good, ("short", uuid4(), *([None]*(PRODUCT_SQL[good]-2)))),
        (good, ("a"*64, str(uuid4()), *([None]*(PRODUCT_SQL[good]-2)))),
    ]:
        executor = v23_transaction.V23Transaction()
        with pytest.raises(HTTPException) as exc:
            await executor.fetchrow(q, *args)
        assert exc.value.status_code == 503
        with pytest.raises(HTTPException):
            await executor.fetchrow(q, *args)


def test_review_draft_reuses_exact_source_and_never_grants_or_commits():
    raw = (ROOT / review.SOURCE).read_bytes()
    draft = review.build_draft(raw)
    result = review.report(raw)
    assert (result["tables"], result["functions"]) == (20,49)
    assert "M42820_REVIEW_ONLY_NOT_AUTHORIZED" in draft.split("CREATE TABLE",1)[0]
    assert draft.endswith("ROLLBACK;\n") and "COMMIT;" not in draft
    assert "frcaixinha_pg18_" not in draft
    assert "GRANT EXECUTE" not in draft
    assert "DROP EXPRESSION IF EXISTS" not in draft
    assert "M42820_SQL112_CATALOG_REVIEW_REQUIRED" in draft
    assert result["migration_authorized"] is False
    assert result["runtime_execute_grants"] == 0
    assert result == review.report(raw)
    with pytest.raises(review.DraftDenied):
        review.build_draft(raw+b" ")


def test_m42851_catalog_review_preserves_existing_keys_and_orders_replacements():
    from backend.scripts import frfinance_m42851_catalog_compatibility as compat
    raw = (ROOT / review.SOURCE).read_bytes()
    draft = compat.compatibility_review(raw)
    old = review.build_draft(raw)
    assert "ALTER TABLE public.cycles ADD UNIQUE(id,tenant_id);" in old
    assert "ALTER TABLE public.cycles ADD UNIQUE(id,tenant_id);" not in draft
    assert "cycles_id_tenant_uq" in draft
    assert draft.index("ADD UNIQUE(tenant_id,cycle_id,membership_id,competence)") < draft.index("DROP CONSTRAINT uq_membership_competence")
    assert draft.index("CREATE UNIQUE INDEX fr_v23_initial_preparation_unique") < draft.index("DROP CONSTRAINT saas_subscription_preparation_tenant_id_admin_user_id_contr_key")
    assert "DROP EXPRESSION IF EXISTS" not in draft
    assert "M42820_REVIEW_ONLY_NOT_AUTHORIZED" in draft.split("CREATE TABLE", 1)[0]
    assert draft.endswith("ROLLBACK;\n")
    result = compat.report(raw)
    assert result["migration_authorized"] is False
    assert result["observed"]["owner_superuser"] is True
    assert result["observed"]["v23_tables"] == result["observed"]["v23_functions"] == 0
    assert result == compat.report(raw)
    assert review.report(raw)["review_draft_sha256"] == compat.CATALOG_DRAFT_SHA
    with pytest.raises(review.DraftDenied):
        compat.compatibility_review(raw+b" ")


@pytest.mark.asyncio
async def test_m42852_original_contract_and_saas_readback_scope(monkeypatch):
    from app.routers import tenants
    from app.dependencies import AuthenticatedSession
    actor, tenant, other = uuid4(), uuid4(), uuid4()

    from fastapi import Request, Response
    class Readback:
        def __init__(self): self.calls = []
        async def fetchrow(self, query, *args):
            self.calls.append((query, args))
            return {"payload": '{"source":"POSTGRESQL_RLS","tenant_id":"'+str(tenant)+'","contracts":[]}'}
        async def fetch(self, query, *args):
            self.calls.append((query, args)); return []

    def principal(role, scope):
        return AuthenticatedSession(str(actor), role, str(scope) if scope else None,
                                    "ci@example.invalid", "CI", role == "MASTER")

    for role in ("TENANT_ADMIN", "TENANT_MEMBER"):
        conn = Readback()
        async def read_tx(): return conn
        monkeypatch.setattr(tenants, "read_only_transaction", read_tx, raising=False)
        monkeypatch.setattr("app.routers.product_v23.read_only_transaction", read_tx)
        req = Request({"type":"http","method":"GET","headers":[(b"authorization",b"Bearer "+b"a"*48)],"scheme":"https","server":("test",443),"path":"/"})
        response = await tenants.own_contracts_in_tenant(str(tenant), req, Response(), principal(role, tenant))
        assert response == {"source": "POSTGRESQL_RLS", "tenant_id": str(tenant), "contracts": []}
        query, args = conn.calls[0]
        assert args == ("a"*48, tenant)
        assert "fr_v23_own_contracts" in query

    conn = Readback()
    admin = principal("TENANT_ADMIN", tenant)
    await tenants.tenant_license_preparation(str(tenant), admin, conn)
    await tenants.tenant_saas_payment_status(str(tenant), admin, conn)
    assert len(conn.calls) == 3
    assert all(args == (tenant, actor) for _, args in conn.calls)
    assert all("admin_user_id=$2" in q for q, _ in conn.calls)
    assert "pi.preparation_id=sp.id" in conn.calls[2][0]
    assert "pi.tenant_id=e.tenant_id" in conn.calls[2][0]
    assert "sp.tenant_id=e.tenant_id" in conn.calls[2][0]
    assert "sp.plan_tier=e.plan_tier" in conn.calls[2][0]

    for role, scope in (("MASTER", None), ("TENANT_MEMBER", tenant), ("TENANT_ADMIN", other)):
        conn = Readback()
        for endpoint in (tenants.tenant_license_preparation, tenants.tenant_saas_payment_status):
            with pytest.raises(HTTPException) as exc:
                await endpoint(str(tenant), principal(role, scope), conn)
            assert exc.value.status_code == 403
        assert not conn.calls


def _m42914_ci_binding(monkeypatch):
    dsn = "postgresql://frcaixinha_pg18_app:ci-test-only@127.0.0.1:5432/frcaixinha_ci"
    env = dict(DATABASE_URL=dsn, ENVIRONMENT="development", GITHUB_ACTIONS="true",
               FRCAIXINHA_CI_ISOLATED="1", FRCAIXINHA_TERMUX_LOCAL_API="0",
               PIX_REAL="OFF", PAGAMENTOS_REAIS="OFF", ATIVACAO_REAL="OFF")
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(v23_transaction.settings, "DATABASE_URL", dsn)
    return dsn, env


def test_m42914_exact_runtime_binding(monkeypatch):
    dsn, env = _m42914_ci_binding(monkeypatch)
    binding = v23_transaction._executor_binding
    assert binding(dsn, env) == ("frcaixinha_pg18_app", "frcaixinha_ci", 5432, False)
    local_dsn = "postgresql://frc_ai_app:test-only@127.0.0.1:5433/frcaixinha_aistudio_dev"
    local = dict(env, DATABASE_URL=local_dsn, ENVIRONMENT="homologation",
                 GITHUB_ACTIONS="false", FRCAIXINHA_CI_ISOLATED="0",
                 FRCAIXINHA_TERMUX_LOCAL_API="1")
    assert binding(local_dsn, local) == ("frc_ai_app", "frcaixinha_aistudio_dev", 5433, True)
    rejected = [
        (dsn, dict(env, ENVIRONMENT="production")),
        (dsn, dict(env, GITHUB_ACTIONS="false")),
        (dsn, dict(env, FRCAIXINHA_CI_ISOLATED="0")),
        (dsn, dict(env, PIX_REAL="ON")),
        (dsn, dict(env, PAGAMENTOS_REAIS="ON")),
        (dsn, dict(env, ATIVACAO_REAL="ON")),
        (dsn, dict(env, DATABASE_URL=local_dsn)),
        (local_dsn, dict(local, FRCAIXINHA_CI_ISOLATED="1")),
        (local_dsn, dict(local, ENVIRONMENT="production")),
        (local_dsn, dict(local, FRCAIXINHA_TERMUX_LOCAL_API="0")),
    ]
    for bad in (dsn.replace("frcaixinha_pg18_app", "postgres"),
                dsn.replace("frcaixinha_ci", "other_ci"),
                dsn.replace(":5432/", ":5433/"),
                dsn.replace("127.0.0.1", "192.0.2.1")):
        rejected.append((bad, dict(env, DATABASE_URL=bad)))
    for bad, e in rejected:
        with pytest.raises(HTTPException) as exc:
            binding(bad, e)
        assert exc.value.status_code == 503


# M42854: transaction-level acknowledgement, rollback, no implicit retry.
@pytest.mark.asyncio
async def test_m42854_financial_acknowledgement_before_commit(monkeypatch):
    _m42914_ci_binding(monkeypatch)
    import asyncio
    from datetime import date
    from uuid import UUID
    actor, tenant, request, receipt, cycle = (uuid4() for _ in range(5))
    token = "a"*64
    sql = {q.split("fr_v23_", 1)[1].split("(", 1)[0]: q for q in PRODUCT_SQL}
    class Context:
        def __init__(self, connection, transaction=False):
            self.connection = connection
            self.transaction = transaction
        async def __aenter__(self):
            if self.transaction:
                self.connection.open = True
            return self.connection
        async def __aexit__(self, exc_type, exc, tb):
            if self.transaction:
                self.connection.open = False
                if exc_type is not None:
                    self.connection.rollbacks += 1
                else:
                    self.connection.commits += 1
                    if self.connection.lost_commit:
                        raise TimeoutError("private commit outcome")
    class Connection:
        def __init__(self, result, *, readback=None, lost_commit=False, identity=True):
            self.result = result
            self.readback = readback
            self.queries = []
            self.identity = identity
            self.lost_commit = lost_commit
            self.calls = self.commits = self.rollbacks = 0
            self.open = False
        def acquire(self):
            return Context(self)
        def transaction(self, **kwargs):
            assert kwargs == {"isolation": "read_committed"}
            return Context(self, True)
        async def fetchval(self, query, *args):
            assert self.open and "rolbypassrls" in query
            assert query == v23_transaction._EXECUTOR_IDENTITY
            assert args == ("frcaixinha_pg18_app", "frcaixinha_ci", 5432, False)
            return self.identity
        async def fetchrow(self, query, *args):
            assert self.open
            self.calls += 1
            self.queries.append((query, args))
            await asyncio.sleep(0)
            if self.calls == 2:
                assert query == v23_transaction._FINANCIAL_RECEIPT
                assert args == (token, tenant, receipt)
                return self.readback
            return self.result
    day = date(2027, 1, 10)
    record_args = (token, tenant, request, actor, 15000, "DINHEIRO", day, "CI-REF", "CI-EVIDENCE")
    receipt_row = dict(receipt_id=receipt, contribution_id=actor, cycle_id=cycle,
                       amount_cents=15000, method="DINHEIRO", occurred=day, state="PENDING",
                       origin="MANUAL", bank_reconciled=False)
    policy_args = (token,tenant,request,day,day,day,day,15000,1500,90,3,"MANUAL",actor)
    cases = [
        ("preview", policy_args, {"policy_hash":"a"*64},
         [None, {"policy_hash":"A"*64},{"policy_hash":"g"*64},{"policy_hash":"a"*63},
          {"policy_hash":"a"*64,"accepted":True},{"policy_hash":True}]),
        ("cycle", (*policy_args,"a"*64), {"cycle_id":cycle},
         [None,{"cycle_id":UUID(int=0)},{"cycle_id":str(cycle)},{"cycle_id":cycle,"accepted":True}]),
        ("accept_policy", (token,tenant,cycle,"a"*64,day,1), {"consent_id":receipt},
         [None,{"consent_id":str(receipt)},{"consent_id":UUID(int=0)},{"consent_id":receipt,"active":True}]),
        ("invite", (token,tenant,cycle,actor,day,1,day), {"invitation_id":receipt},
         [None,{"invitation_id":False},{"invitation_id":UUID(int=0)},{"invitation_id":receipt,"delivered":True}]),
        ("exit_request", (token,tenant,cycle,actor,request,"a"*64), {"request_id":receipt},
         [None,{"request_id":str(receipt)},{"request_id":UUID(int=0)},{"request_id":receipt,"payout_authorized":True}]),
        ("revoke_invite", (token,tenant,cycle,receipt), {"state":"REVOKED"},
         [None,{"state":"ACTIVE"},{"state":"ACCEPTED"},{"state":True},{"state":"REVOKED","delivered":True}]),
        ("record", record_args, {"receipt_id": receipt},
         [None, {"receipt_id": UUID(int=0)}, {"receipt_id": str(receipt)},
          {"receipt_id": receipt, "bank_reconciled": True}]),
        ("admit", (token,tenant,cycle,actor,day,1), {"obligations": 12},
         [{"obligations": True},{"obligations":0},{"obligations":121}]),
        ("expense_event", (token,tenant,cycle,request,"RECORD",None,100,day,"CI-REF","CI-EVIDENCE"),
         {"event_id": receipt}, [{"event_id": None},{"event_id": receipt,"payout_authorized":True}]),
        ("reserve_event", (token,tenant,cycle,request,"HOLD",100,None,"CI reason"),
         {"event_id": receipt}, [{"event_id": 123},{"event_id": UUID(int=0)}]),
        ("review", (token,tenant,receipt,"CONFIRM",request,day,"CI-EVIDENCE"),
         {"state":"REVERSED"}, [{"state":"PENDING"},{"state":"PAID"},{"state":True}]),
        ("review", (token,tenant,receipt,"CONTEST",request,day,"CI-EVIDENCE"),
         {"state":"CONTESTED"}, [{"state":"CONFIRMED"},{"state":"PENDING"}]),
        ("review", (token,tenant,receipt,"REVERSE",request,day,"CI-EVIDENCE"),
         {"state":"REVERSED"}, [{"state":"CONTESTED"},{"state":"CONFIRMED"}]),
        ("receipt", (token,tenant,receipt), receipt_row,
         [{**receipt_row,"receipt_id":uuid4()},{**receipt_row,"bank_reconciled":True},
          {**receipt_row,"amount_cents":True},{**receipt_row,"origin":"MERCADO_PAGO"}]),
    ]
    for name, args, valid, invalid in cases:
        for row in [valid,*invalid]:
            readback = {**receipt_row, "state": valid["state"]} if name == "review" else receipt_row
            conn = Connection(row, readback=readback)
            async def pool():
                return conn
            monkeypatch.setattr(v23_transaction, "get_db_pool", pool)
            executor = v23_transaction.V23Transaction()
            if row is valid:
                assert await executor.fetchrow(sql[name], *args) == row
                assert (conn.commits,conn.rollbacks) == (1,0)
            else:
                with pytest.raises(HTTPException) as exc:
                    await executor.fetchrow(sql[name], *args)
                assert exc.value.status_code == 503
                assert (conn.commits,conn.rollbacks) == (0,1)
            with pytest.raises(HTTPException):
                await executor.fetchrow(sql[name], *args)
            assert conn.calls == (2 if row is valid and name in ("record", "review") else 1)
    # A syntactically valid write ACK must roll back on inconsistent readback.
    for invalid_readback in (None, {**receipt_row,"receipt_id":uuid4()},
                             {**receipt_row,"contribution_id":uuid4()},
                             {**receipt_row,"amount_cents":14999},
                             {**receipt_row,"method":"PIX_EXTERNO"},
                             {**receipt_row,"occurred":date(2027,1,11)},
                             {**receipt_row,"bank_reconciled":True}):
        conn = Connection({"receipt_id":receipt}, readback=invalid_readback)
        with pytest.raises(HTTPException) as exc:
            await v23_transaction.V23Transaction().fetchrow(sql["record"], *record_args)
        assert exc.value.status_code == 503
        assert (conn.calls,conn.commits,conn.rollbacks) == (2,0,1)
    # A review state must be corroborated by the same receipt projection.
    conn = Connection({"state":"CONFIRMED"}, readback=receipt_row)
    with pytest.raises(HTTPException) as exc:
        await v23_transaction.V23Transaction().fetchrow(sql["review"], token,tenant,receipt,"CONFIRM",request,day,"CI-EVIDENCE")
    assert exc.value.status_code == 503
    assert (conn.calls,conn.commits,conn.rollbacks) == (2,0,1)
    # Concurrent use of one request executor must not issue a second SQL call.
    conn = Connection({"receipt_id": receipt}, readback=receipt_row)
    executor = v23_transaction.V23Transaction()
    outcomes = await asyncio.gather(executor.fetchrow(sql["record"], *record_args),
                                    executor.fetchrow(sql["record"], *record_args),
                                    return_exceptions=True)
    assert sum(isinstance(x, HTTPException) for x in outcomes) == 1
    assert (conn.calls,conn.commits,conn.rollbacks) == (2,1,0)
    # A lost response after commit remains ambiguous; no rollback claim or retry.
    conn = Connection({"receipt_id": receipt}, readback=receipt_row, lost_commit=True)
    executor = v23_transaction.V23Transaction()
    with pytest.raises(TimeoutError):
        await executor.fetchrow(sql["record"], *record_args)
    with pytest.raises(HTTPException):
        await executor.fetchrow(sql["record"], *record_args)
    assert (conn.calls,conn.commits,conn.rollbacks) == (2,1,0)

    # M42914: reject mismatched/missing server identity before any product SQL.
    for identity in (False, None):
        conn = Connection({"receipt_id": receipt}, identity=identity)
        with pytest.raises(HTTPException) as exc:
            await v23_transaction.V23Transaction().fetchrow(sql["record"], *record_args)
        assert exc.value.status_code == 503
        assert (conn.calls,conn.commits,conn.rollbacks) == (0,0,1)
    # Invalid configuration must not even acquire a pool.
    monkeypatch.setenv("PIX_REAL", "ON")
    async def forbidden_pool():
        raise AssertionError("pool acquired for blocked runtime")
    monkeypatch.setattr(v23_transaction, "get_db_pool", forbidden_pool)
    with pytest.raises(HTTPException) as exc:
        await v23_transaction.V23Transaction().fetchrow(sql["record"], *record_args)
    assert exc.value.status_code == 503
