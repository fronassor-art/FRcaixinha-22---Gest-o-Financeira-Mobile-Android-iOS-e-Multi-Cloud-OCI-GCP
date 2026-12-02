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
    assert len(calls) == len(set(calls)) == 26
    assert set(calls) == set(PRODUCT_SQL)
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
async def test_m42852_original_contract_and_saas_readback_scope():
    from app.routers import tenants
    from app.dependencies import AuthenticatedSession
    actor, tenant, other = uuid4(), uuid4(), uuid4()

    class Readback:
        def __init__(self):
            self.calls = []
        async def fetch(self, query, *args):
            self.calls.append((query, args))
            return []

    def principal(role, scope):
        return AuthenticatedSession(str(actor), role, str(scope) if scope else None,
                                    "ci@example.invalid", "CI", role == "MASTER")

    for role in ("TENANT_ADMIN", "TENANT_MEMBER"):
        conn = Readback()
        response = await tenants.own_contracts_in_tenant(str(tenant), principal(role, tenant), conn)
        assert response == {"source": "POSTGRESQL_RLS", "tenant_id": str(tenant), "contracts": []}
        query, args = conn.calls[0]
        assert args == (actor, tenant, role)
        assert "a.user_id=$1" in query and "a.tenant_id=$2" in query
        assert "($3::text='TENANT_ADMIN' AND a.tenant_id IS NULL" in query
        assert "d.document_kind=a.document_kind" in query
        assert "a.accepted_at>=d.published_at" in query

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


# M42854: transaction-level acknowledgement, rollback, no implicit retry.
@pytest.mark.asyncio
async def test_m42854_financial_acknowledgement_before_commit(monkeypatch):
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
        def __init__(self, result, *, lost_commit=False):
            self.result = result
            self.lost_commit = lost_commit
            self.calls = self.commits = self.rollbacks = 0
            self.open = False
        def acquire(self):
            return Context(self)
        def transaction(self, **kwargs):
            assert kwargs == {"isolation": "read_committed"}
            return Context(self, True)
        async def fetchval(self, query):
            assert self.open and "rolbypassrls" in query
            return True
        async def fetchrow(self, query, *args):
            assert self.open
            self.calls += 1
            await asyncio.sleep(0)
            return self.result
    day = date(2027, 1, 10)
    record_args = (token, tenant, request, actor, 15000, "DINHEIRO", day, "CI-REF", "CI-EVIDENCE")
    receipt_row = dict(receipt_id=receipt, contribution_id=actor, cycle_id=cycle,
                       amount_cents=15000, method="DINHEIRO", occurred=day, state="PENDING",
                       origin="MANUAL", bank_reconciled=False)
    cases = [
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
            conn = Connection(row)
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
            assert conn.calls == 1
    # Concurrent use of one request executor must not issue a second SQL call.
    conn = Connection({"receipt_id": receipt})
    executor = v23_transaction.V23Transaction()
    outcomes = await asyncio.gather(executor.fetchrow(sql["record"], *record_args),
                                    executor.fetchrow(sql["record"], *record_args),
                                    return_exceptions=True)
    assert sum(isinstance(x, HTTPException) for x in outcomes) == 1
    assert (conn.calls,conn.commits,conn.rollbacks) == (1,1,0)
    # A lost response after commit remains ambiguous; no rollback claim or retry.
    conn = Connection({"receipt_id": receipt}, lost_commit=True)
    executor = v23_transaction.V23Transaction()
    with pytest.raises(TimeoutError):
        await executor.fetchrow(sql["record"], *record_args)
    with pytest.raises(HTTPException):
        await executor.fetchrow(sql["record"], *record_args)
    assert (conn.calls,conn.commits,conn.rollbacks) == (1,1,0)
