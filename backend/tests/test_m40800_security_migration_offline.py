"""M40800 supermacropacote: pure role/DSN & Git-only migration gates.

No connections to DB, no filesystem modifications, no application startup.
"""
from __future__ import annotations

import ast
from pathlib import Path
import pytest

from app.m40800_financial_dsn_guard import (
    require_financial_dsn_shape, FinancialDSNBlocked,
)
from scripts.frfinance_m40800_migration_delta_readonly import (
    needs_independent_migration_review,
)

ROOT = Path(__file__).resolve().parents[2]
DB = ROOT / "backend/app/database.py"
SCRIPT = ROOT / "backend/scripts/frfinance_m40800_migration_delta_readonly.py"
WORKFLOW = ROOT / ".github/workflows/frfinance-m40800-security-migration-preflight-ci.yml"
DOC = ROOT / "docs/FR_FINANCE_M40800_SUPERMACRO_SECURITY_MIGRATION_NO_GO.md"
FIN = "postgresql://frc_ai_app:offline-only-test-secret@127.0.0.1:5433/frcaixinha_aistudio_dev"
AUTH = "postgresql://frc_ai_auth:offline-only-test-secret@127.0.0.1:5433/frcaixinha_aistudio_dev"
VER = "postgresql://frc_ai_verifier:offline-only-test-secret@127.0.0.1:5433/frcaixinha_aistudio_dev"
LOCAL = {"FRCAIXINHA_TERMUX_LOCAL_API": "1", "ENVIRONMENT": "development",
         "AUTH_DATABASE_URL": AUTH, "AUTH_VERIFIER_DATABASE_URL": VER}


def test_exact_local_role_segregation_shape_no_db():
    assert require_financial_dsn_shape(FIN, LOCAL) == "TERMUX_DSN_SHAPE_ONLY_NOT_DB_ATTESTED"


@pytest.mark.parametrize("bad", [
    FIN.replace("frc_ai_app:", "postgres:"),
    FIN.replace("frc_ai_app:", "frc_ai_owner:"),
    FIN.replace("127.0.0.1", "localhost"),
    FIN.replace("127.0.0.1", "192.168.1.12"),
    FIN.replace(":5433/", ":5432/"),
    FIN.replace("frcaixinha_aistudio_dev", "frcaixinha_2_2"),
    FIN + "#fragment",
    FIN + "?sslmode=require",
    FIN + "?connect_timeout=0",
    FIN + "?connect_timeout=9999",
    FIN + "?options=-c%20search_path%3Dpublic",
    FIN + "?sslmode=disable&sslmode=require",
    FIN.replace("offline-only-test-secret", "offline-only-test-secret\nother"),
    "postgresql:///frcaixinha_aistudio_dev",
])
def test_local_rejects_wrong_account_cluster_and_query_options(bad):
    with pytest.raises(FinancialDSNBlocked):
        require_financial_dsn_shape(bad, LOCAL)


@pytest.mark.parametrize("name,value", [
    ("AUTH_DATABASE_URL", FIN),
    ("AUTH_DATABASE_URL", AUTH.replace("frc_ai_auth", "frc_ai_owner")),
    ("AUTH_DATABASE_URL", AUTH.replace(":5433/", ":5432/")),
    ("AUTH_VERIFIER_DATABASE_URL", AUTH),
    ("AUTH_VERIFIER_DATABASE_URL", VER.replace("frc_ai_verifier", "frc_ai_app")),
])
def test_local_rejects_unsegregated_auxiliary_credentials(name, value):
    with pytest.raises(FinancialDSNBlocked):
        require_financial_dsn_shape(FIN, {**LOCAL, name: value})


def test_nonlocal_dev_is_explicitly_unattested():
    assert require_financial_dsn_shape(FIN, {"ENVIRONMENT": "development"}) == "NONPRODUCTION_UNATTESTED"


def test_production_local_pg_denied():
    with pytest.raises(FinancialDSNBlocked):
        require_financial_dsn_shape(FIN, {"ENVIRONMENT": "production", "DATABASE_URL": FIN})


def test_production_syntax_does_not_certify_live_environment():
    url = "postgresql://frc_ai_app:offline-only-test-secret@pg.frfinance.com.br:5432/frfinance_prod?sslmode=verify-full"
    assert require_financial_dsn_shape(url, {"ENVIRONMENT": "production", "DATABASE_URL": url}) == "PRODUCTION_SHAPE_REQUIRES_EXTERNAL_REVIEW"


@pytest.mark.parametrize("path,expected", [
    ("backend/migrations/114_new.sql", True),
    ("backend/local_migrations/114_new.sql", True),
    ("backend/ci_migrations/114_new.sql", True),
    ("backend/staging_migrations/114_new.sql", True),
    ("backend/migration_catalog_ai_studio.json", True),
    ("backend/scripts/aistudio_local_migration.sh", True),
    ("backend/scripts/aistudio_db_local.sh", True),
    ("backend/scripts/aistudio_migration_inventory.py", True),
    ("backend/scripts/additional_financial.sql", True),
    ("backend/app/database.py", False),
    ("backend/app/mp_connect_http_runtime.py", False),
    ("backend/tests/test_m40800_security_migration_offline.py", False),
    ("docs/FR_FINANCE_M40800_SUPERMACRO_SECURITY_MIGRATION_NO_GO.md", False),
])
def test_migration_delta_sensitive_files(path, expected):
    assert needs_independent_migration_review(path) is expected


def test_source_actual_pool_calls_gate_before_driver():
    source = DB.read_text(encoding="utf-8")
    assert source.index("require_financial_dsn_shape(settings.DATABASE_URL, os.environ)") < source.index("import asyncpg")
    assert "require_production_auth(os.environ)" in source
    assert "M40800_FINANCIAL_DSN_BLOCKED" in source
    ast.parse(source)
    ast.parse(SCRIPT.read_text(encoding="utf-8"))


def test_readonly_migration_tool_has_no_db_or_mutations():
    source = SCRIPT.read_text(encoding="utf-8")
    for blocked in ("psycopg", "asyncpg", "psql", "pg_dump", "git push",
                    "subprocess.run([\"psql\"", "pg_ctl"):
        assert blocked not in source
    assert '"diff", "--name-only", old, target' in source
    assert '"merge-base", "--is-ancestor", old, target' in source
    assert "M40800_MIGRATIONS=NONE" in source


def test_ci_and_docs_preserve_all_no_go_boundaries():
    yml = WORKFLOW.read_text(encoding="utf-8")
    doc = DOC.read_text(encoding="utf-8")
    for s in ("PIX_REAL: 'OFF'", "PAGAMENTOS_REAIS: 'OFF'",
              "ATIVACAO_REAL: 'OFF'", "test_m40800_security_migration_offline.py",
              "contents: read"):
        assert s in yml
    for s in ("M40570", "M40730", "GUC", "NO-GO", "PRODUCTION=BLOCKED",
              "MIGRATIONS=NONE"):
        assert s in doc


def test_m42540_release_plan_exact_source_and_no_execution(capsys):
    import hashlib
    import json
    import subprocess
    from backend.scripts import frfinance_m42540_release_schema_plan as plan
    head = subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True).strip()
    dossier = plan.build_plan(head)
    again = plan.build_plan(head)
    assert dossier == again
    assert dossier["source_sha"] == head
    assert dossier["production"] == "BLOCKED"
    assert dossier["database_accessed"] is dossier["migrations_authorized"] is False
    rows = {r["id"]: r for r in dossier["sql"]}
    catalog = json.loads((ROOT / plan.CATALOG).read_text())
    assert len(rows) == len(catalog["entries"])
    assert all(r["local_application_verified_now"] is False and r["apply_authorized"] is False for r in rows.values())
    for item in catalog["entries"]:
        row = rows[item["id"]]
        assert row["git_blob"] == item["source_blob_sha"]
        assert row["sha256"] == hashlib.sha256((ROOT / row["path"]).read_bytes()).hexdigest()
        if item["do_not_apply_source_to_termux"]:
            assert row["disposition"] == "NEVER_APPLY_LOCAL_SOURCE"
    for i in ("031", "110", "111"):
        assert rows["migrations:"+i]["disposition"] == "HISTORICAL_NO_REAPPLY_REATTEST"
    for i in ("112", "113"):
        assert rows["migrations:"+i]["disposition"] == "PAIR_REVIEW_ONLY_SQL113_GUC_NO_GO"
    digest = dossier.pop("plan_sha256")
    assert digest == hashlib.sha256(json.dumps(dossier, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")).hexdigest()
    assert "M19200_REGISTRY_HASHES=PASS" in capsys.readouterr().out


@pytest.mark.parametrize("mode", ["path", "classification", "hash", "unknown"])
def test_m42540_fail_closed_classification(mode):
    import json
    from backend.scripts import frfinance_m42540_release_schema_plan as plan
    entries = json.loads((ROOT / plan.CATALOG).read_text())["entries"]
    e = dict(next(x for x in entries if x["id"] == "migrations:112"))
    if mode == "path":
        e["source_path"] = "../112.sql"
    elif mode == "classification":
        e["do_not_apply_source_to_termux"] = True
    elif mode == "hash":
        e["source_blob_sha"] = "a"*40
    else:
        e["id"] = "migrations:114"
        e["source_path"] = "backend/migrations/114_unreviewed.sql"
        e["classification"] = "APPROVED"
    with pytest.raises(plan.PlanDenied):
        plan.action(e)


def test_m42540_wrong_sha_and_changed_bytes_denied(tmp_path):
    from backend.scripts import frfinance_m42540_release_schema_plan as plan
    with pytest.raises(plan.PlanDenied, match="M42540_TARGET"):
        plan.build_plan("0"*40)
    p = tmp_path / "file.sql"
    p.write_bytes(b"test")
    with pytest.raises(plan.PlanDenied, match="M42540_SOURCE_DRIFT"):
        plan.source_bytes(tmp_path, "file.sql", "a"*40)
    link = tmp_path / "link.sql"
    link.symlink_to(p)
    with pytest.raises(plan.PlanDenied, match="M42540_SYMLINK"):
        plan.source_bytes(tmp_path, "link.sql", plan.blob_sha(b"test"))
