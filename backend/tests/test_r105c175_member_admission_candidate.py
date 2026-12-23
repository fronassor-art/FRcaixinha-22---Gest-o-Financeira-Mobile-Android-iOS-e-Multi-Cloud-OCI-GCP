from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_r105c175_is_minimum_privilege_and_keeps_application_tableless():
    sql = (ROOT / "migrations" / "candidates" /
           "r105c175_member_admission_capacity_v23.sql").read_text()
    rollback = (ROOT / "migrations" / "candidates" /
                "r105c175_member_admission_capacity_v23_rollback.sql").read_text()
    assert "DISABLE ROW LEVEL SECURITY" not in sql
    assert "GRANT ALL" not in sql
    assert "GRANT INSERT" not in sql.split("TO frcaixinha", 1)[-1]
    assert "frcaixinha_pg18_app" not in sql.split("CREATE POLICY", 1)[-1]
    assert "GRANT SELECT, INSERT ON public.fr_v23_admission, public.contributions" in sql
    assert "fr_v23_admit_admission_insert" in sql
    assert "fr_v23_admit_contribution_insert" in sql
    assert "REVOKE INSERT ON public.fr_v23_admission, public.contributions" in rollback
    assert "ALTER FUNCTION public.fr_v23_admit(text,uuid,uuid,uuid,date,integer) OWNER TO" in rollback
