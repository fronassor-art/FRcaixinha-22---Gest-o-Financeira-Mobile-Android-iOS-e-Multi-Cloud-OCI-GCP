from pathlib import Path
ROOT = Path(__file__).parents[1]
HISTORICAL = ROOT / "tests/sql/r105c102_v23_attested_ci_only.sql"
UPDATED = ROOT / "tests/sql/r105c129_v23_readonly_ci_only.sql"
CANDIDATE = ROOT / "migrations/candidates/r105c129_v23_readonly_auth.sql"
def _actor_block(sql):
    marker = "CREATE FUNCTION public.fr_v23_actor(" if "CREATE FUNCTION public.fr_v23_actor(" in sql else "CREATE OR REPLACE FUNCTION public.fr_v23_actor("
    start = sql.index(marker); end = sql.index("END $$;", start) + len("END $$;")
    return sql[start:end]
def test_r105c129_preserves_historical_lock_and_adds_readonly_branch():
    old, new = HISTORICAL.read_text(), UPDATED.read_text()
    assert "FOR SHARE OF s,u,t,m;" in _actor_block(old)
    block = _actor_block(new)
    assert "current_setting('transaction_read_only')='on'" in block
    assert "FOR SHARE OF s,u,t,m;" in block
    assert old != new
def test_r105c129_candidate_is_strictly_classified_and_replaces_actor():
    sql = CANDIDATE.read_text()
    assert all(x in sql for x in ("CANDIDATE_ONLY", "DO_NOT_APPLY", "OPERATIONAL_AUTHORIZATION_REQUIRED"))
    assert "CREATE OR REPLACE FUNCTION public.fr_v23_actor" in sql
    assert "SECURITY DEFINER SET search_path=pg_catalog,pg_temp" in sql
    assert "current_setting('transaction_read_only')='on'" in sql
    assert "FOR SHARE OF s,u,t,m;" in sql
