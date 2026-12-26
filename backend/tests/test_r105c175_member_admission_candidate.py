from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_r105c175_is_minimum_privilege_and_keeps_application_tableless():
    candidate = ROOT / "migrations" / "candidates"
    sql = (candidate / "r105c175_member_admission_capacity_v23.sql").read_text()
    rollback = (candidate / "r105c175_member_admission_capacity_v23_rollback.sql").read_text()
    for script in (sql, rollback):
        assert "DISABLE ROW LEVEL SECURITY" not in script
        assert "GRANT ALL" not in script
        assert "ALTER FUNCTION" not in script
        assert "R105C175_FUNCTION_ACL_DRIFT" in script
        assert "R105C175_QUOTA_ACL_DRIFT" in script
        assert "R105C175_ADMISSION_ACL_DRIFT" in script
        assert "R105C175_IDENTITY_BOUNDARY" in script
        assert "frfinance.m41320_ci" in script
    assert "REVOKE SELECT ON public.quotas FROM frcaixinha_app_role" in sql
    assert "GRANT SELECT ON public.quotas TO frcaixinha_app_role" in rollback
    assert "GRANT INSERT ON public.fr_v23_admission, public.contributions TO %I" in sql
    assert "REVOKE INSERT ON public.fr_v23_admission, public.contributions FROM %I" in rollback
    assert "GRANT EXECUTE ON FUNCTION public.fr_v23_admit_internal" in sql
    assert "REVOKE EXECUTE ON FUNCTION public.fr_v23_admit_internal" in rollback
    assert "REVOKE EXECUTE ON FUNCTION public.fr_v23_admit(text" in rollback
    for relation in ("admission", "contribution"):
        assert f"CREATE POLICY fr_v23_admit_{relation}_insert" in sql
        assert f"DROP POLICY fr_v23_admit_{relation}_insert" in rollback


def test_write_candidate_is_exercised_after_read_only_catalog():
    harness = (ROOT / "tests" / "m41320_product_pg18_ci.py").read_text()
    read = harness.index('print("M42915_REAL_LOGIN_14_EXECUTE_15_HTTP_GET_11_WRITE_ACL_DENIED_ANDROID_READBACK=PASS")')
    writer = harness.index("admission_candidate_applied=True")
    assert read < writer
    for marker in ("R105C175_DIRECT_QUOTA_ACL_DRIFT_ACCEPTED",
                   "R105C175_ROLLBACK_EXACT_CATALOG_AND_COUNTS",
                   "R105C175_SEPARATE_WRITER_REPLAY_SCOPE_CAPACITY"):
        assert marker in harness


def test_case_values_are_assigned_before_guard_expressions():
    candidate = ROOT / "migrations" / "candidates"
    for name in ("r105c175_member_admission_capacity_v23.sql",
                 "r105c175_member_admission_capacity_v23_rollback.sql"):
        script = (candidate / name).read_text()
        assert "expected_digest := CASE" in script
        assert "expected_grantee := CASE" in script
        assert "expected_grant_count := CASE" in script
        assert "<> CASE" not in script
        assert "<>\n         CASE" not in script
    harness = (ROOT / "tests" / "m41320_product_pg18_ci.py").read_text()
    assert 'exc.sqlstate=="P0001" and str(exc).startswith(marker)' in harness
    assert "R105C175_ROLLBACK_PRESTATE_ACCEPTED" in harness
    assert "R105C175_DUPLICATE_APPLY_ACCEPTED" in harness
