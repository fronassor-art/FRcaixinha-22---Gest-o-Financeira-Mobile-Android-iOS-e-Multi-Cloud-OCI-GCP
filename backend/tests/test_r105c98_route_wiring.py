from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.app import v23_transaction
from backend.app.routers import product_v23


def test_existing_read_routes_use_only_the_attested_read_executor():
    prefix = "/tenants/{tenant_id}/v23"
    manual = {prefix + "/manual-receipts", prefix + "/manual-receipts/{receipt_id}/{action}"}
    seen = set()
    for route in product_v23.router.routes:
        deps = route.dependant.dependencies
        if route.methods == {"GET"}:
            expected = [] if route.path == prefix + "/capabilities" else [product_v23.read_only_transaction]
            assert [dep.call for dep in deps] == expected, route.path
            assert all(not dep.dependencies for dep in deps), route.path
            continue

        assert route.methods == {"POST"}, route.path
        if route.path in manual:
            assert route.path not in seen, route.path
            seen.add(route.path)
            executor = product_v23.manual_receipt_transaction
            gate = product_v23.require_manual_receipt_runtime_release
        else:
            executor = product_v23.unreleased_transaction
            gate = product_v23.require_v23_runtime_release
        assert [dep.call for dep in deps] == [executor], route.path
        assert [dep.call for dep in deps[0].dependencies] == [gate], route.path
    assert seen == manual


def test_r105c337_independent_denials_before_pool(monkeypatch):
    app = FastAPI()
    app.include_router(product_v23.router)
    attempts = []

    async def forbidden_pool():
        attempts.append("pool")
        raise AssertionError("Denied requests must never acquire the financial pool")

    monkeypatch.setattr(v23_transaction, "get_db_pool", forbidden_pool)
    prefix = f"/tenants/{uuid4()}/v23"
    manual = ("/manual-receipts", f"/manual-receipts/{uuid4()}/CONFIRM")
    general = ("/policies/preview",)
    with TestClient(app) as client:
        for override, paths in (
            (None, manual + general),
            (product_v23.require_v23_runtime_release, manual),
            (product_v23.require_manual_receipt_runtime_release, general),
        ):
            app.dependency_overrides.clear()
            if override is not None:
                app.dependency_overrides[override] = lambda: None
            for path in paths:
                # The gate must deny even before body validation (422).
                response = client.post(prefix + path, json={})
                assert response.status_code == 503, path
                assert response.headers["cache-control"] == "no-store", path
                assert not attempts, path


def test_pg18_harness_reaches_real_read_transaction_without_legacy_override():
    harness = Path(__file__).with_name("m41320_product_pg18_ci.py").read_text()
    release = harness.index("responses15={}")
    pop = harness.rfind("app.dependency_overrides.pop(product_v23.read_only_transaction, None)", 0, release)
    assert pop >= 0
    assert "lambda:product_v23.V23Transaction()" not in harness[pop:release]
    assert "verify_v23_read_catalog" not in harness[pop:release]


def test_disposable_sql_fixture_uses_the_attested_search_path():
    fixture = Path(__file__).parents[1] / "tests" / "sql" / "r105c102_v23_attested_ci_only.sql"
    sql = fixture.read_text()
    assert "search_path=pg_catalog,public,pg_temp" not in sql
    assert sql.count("search_path=pg_catalog,pg_temp") == 49


def test_pg18_harness_executes_candidate_sql_and_exact_inverse():
    root = Path(__file__).parents[2]
    harness = (root / "backend/tests/m41320_product_pg18_ci.py").read_text()
    workflow = (root / ".github/workflows/validacao-atualizacao.yml").read_text()
    assert "r105c100_revoke_legacy_app_read_acl.sql" in harness
    assert "r105c102_restore_legacy_app_read_acl.sql" in harness
    assert "await owner.execute(candidate)" in harness
    assert "await owner.execute(reverse)" in harness
    assert "R105C102_REAPPLY_ACL_DRIFT" in harness
    for name in (
        "test_r105c98_route_wiring.py",
        "test_r105c98_v23_read_boundary.py",
        "test_r105c98_v23_read_transaction.py",
    ):
        assert name in workflow
