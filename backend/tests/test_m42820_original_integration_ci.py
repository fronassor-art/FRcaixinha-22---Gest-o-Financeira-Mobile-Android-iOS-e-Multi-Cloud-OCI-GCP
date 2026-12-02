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
