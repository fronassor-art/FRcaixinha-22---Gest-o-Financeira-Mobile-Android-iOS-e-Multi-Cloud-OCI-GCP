from pathlib import Path

from backend.app.routers import product_v23


def test_existing_read_routes_use_only_the_attested_read_executor():
    for route in product_v23.router.routes:
        if route.path.endswith("/capabilities"):
            continue
        dependencies = {item.call for item in route.dependant.dependencies}
        if "GET" in route.methods:
            assert product_v23.read_only_transaction in dependencies, route.path
            assert product_v23.unreleased_transaction not in dependencies, route.path
        elif "POST" in route.methods:
            assert product_v23.unreleased_transaction in dependencies, route.path
            assert product_v23.read_only_transaction not in dependencies, route.path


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
