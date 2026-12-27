"""R105C208 source-only candidate security checks."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "migrations" / "candidates"

FORWARD = (
    BASE / "r105c208_member_obligations_ci_only.sql"
).read_text()

ROLLBACK = (
    BASE / "r105c208_member_obligations_ci_only_rollback.sql"
).read_text()


def test_disposable_identity_boundary():
    for sql in (FORWARD, ROLLBACK):
        assert "current_database()<>'frcaixinha_ci'" in sql
        assert "session_user<>'postgres'" in sql
        assert "current_user<>'postgres'" in sql
        assert "DISPOSABLE_ONLY" in sql
        assert "NOT BETWEEN 180000 AND 189999" in sql
        assert sql.rstrip().endswith("COMMIT;")


def test_authenticated_member_scope():
    assert "public.fr_v23_actor(p_token,p_tenant,false)" in FORWARD
    assert "r='TENANT_MEMBER' AND p_member IS NOT NULL" in FORWARD
    assert "r='TENANT_ADMIN' AND p_member IS NULL" in FORWARD
    assert "x.user_id=a" in FORWARD
    assert "x.status='ATIVA'" in FORWARD
    assert "x.start_date,x.end_date" in FORWARD
    assert "'cycle_start',cycle_start,'cycle_end',cycle_end" in FORWARD
    assert "x.id=p_member" in FORWARD
    assert "ambiguous membership" in FORWARD
    assert "SELECT x.id INTO STRICT m" in FORWARD


def test_no_silent_truncation():
    assert FORWARD.count("LIMIT 501") == 3
    for name in ("cr", "lr", "ir"):
        assert f"jsonb_array_length({name})>500" in FORWARD
    assert "annual contract mismatch" not in FORWARD
    assert "extract(year FROM x.due_date)" not in FORWARD
    assert "FROM public.fr_v23_admission ad" in FORWARD
    assert "ad.cycle_id=c AND ad.membership_id=m" in FORWARD


def test_exact_decimal_transport():
    for field in (
        "amount_due", "amount_paid",
        "principal_due", "interest_due", "total_due",
        "paid_principal", "paid_interest",
        "paid_mora", "paid_fine",
    ):
        assert f"{field}::text AS {field}" in FORWARD


def test_no_runtime_grants_or_financial_mutation():
    assert "SECURITY DEFINER" in FORWARD
    assert "SET search_path=pg_catalog,pg_temp" in FORWARD
    assert "FROM PUBLIC;" in FORWARD
    assert "GRANT EXECUTE" not in FORWARD
    assert "GRANT SELECT" not in FORWARD
    assert "INSERT INTO" not in FORWARD
    assert "UPDATE public." not in FORWARD
    assert "DELETE FROM" not in FORWARD
    assert "CASCADE" not in ROLLBACK


def test_rollback_targets_only_new_function():
    assert ROLLBACK.count("DROP FUNCTION") == 1
    assert "DROP FUNCTION public.fr_v23_member_obligations(" in ROLLBACK
    assert "R105C208_ROLLBACK_PRESTATE" in ROLLBACK

OPERATIONAL = (BASE / "r105c208_member_obligations_operational.sql").read_text()
OPERATIONAL_ROLLBACK = (BASE / "r105c208_member_obligations_operational_rollback.sql").read_text()


def test_operational_variant_has_distinct_guard_and_contract():
    assert "frcaixinha_aistudio_dev" in OPERATIONAL
    assert "session_user<>'frc_ai_owner'" in OPERATIONAL
    assert "current_setting('port')::integer<>5433" in OPERATIONAL
    assert "R105C208_OPERATIONAL_IDENTITY_BOUNDARY" in OPERATIONAL
    assert "frc_ai_v23_owner" in OPERATIONAL
    assert "GRANT EXECUTE" in OPERATIONAL
    assert "frcaixinha_ci" not in OPERATIONAL
    assert "DISPOSABLE_ONLY" not in OPERATIONAL
    assert "R105C208_OPERATIONAL_POSTFLIGHT" in OPERATIONAL
    assert "R105C208_OPERATIONAL_COLUMN_ACL_PRESTATE" in OPERATIONAL
    assert "R105C208_OPERATIONAL_COLUMN_ACL_POSTFLIGHT" in OPERATIONAL
    assert "has_column_privilege('frc_ai_v23_owner'" in OPERATIONAL
    assert "has_column_privilege('frc_ai_app'" in OPERATIONAL
    for relation in ("sessions", "cycles", "memberships", "fr_v23_admission",
                     "contributions", "loans", "loan_installments"):
        assert "('" + relation + "','" in OPERATIONAL
    assert OPERATIONAL.rstrip().endswith("COMMIT;")


def test_operational_variant_preserves_ci_candidate_and_exact_inverse():
    assert OPERATIONAL != FORWARD
    assert "r105c208_member_obligations_ci_only" not in OPERATIONAL
    assert OPERATIONAL_ROLLBACK.count("DROP FUNCTION") == 1
    assert "R105C208_OPERATIONAL_ROLLBACK_PRESTATE" in OPERATIONAL_ROLLBACK
    assert "REVOKE ALL ON FUNCTION" in OPERATIONAL_ROLLBACK
    assert OPERATIONAL_ROLLBACK.rstrip().endswith("COMMIT;")


R238_FORWARD = (BASE / "r105c238_owner_read_columns.sql").read_text()
R238_REVERSE = (BASE / "r105c238_owner_read_columns_rollback.sql").read_text()


def test_r105c238_reconciles_only_missing_owner_columns():
    assert "GRANT SELECT (%I) ON public.%I TO frc_ai_v23_owner" in R238_FORWARD
    assert "REVOKE SELECT (%I) ON public.%I FROM frc_ai_v23_owner" in R238_REVERSE
    assert "REVOKE SELECT" not in R238_FORWARD
    assert "GRANT SELECT" not in R238_REVERSE
    assert "CREATE POLICY" in R238_FORWARD and "DROP POLICY" in R238_REVERSE
    matrix = lambda sql: sql.split("FROM (VALUES", 1)[1].split("AS matrix", 1)[0]
    assert matrix(R238_FORWARD) == matrix(R238_REVERSE)
    assert "('loan_installments',ARRAY[" in matrix(R238_FORWARD)
    assert "('contributions',ARRAY['paid_at']" in matrix(R238_FORWARD)
    assert "('policies'," not in matrix(R238_FORWARD)
    for sql in (R238_FORWARD, R238_REVERSE):
        assert "R105C238_IDENTITY_BOUNDARY" in sql
        assert "R105C238_COLUMN_PRESTATE" in sql
        assert "R105C238_COLUMN_POSTSTATE" in sql
        assert "R105C238_DEPENDENT_PROJECTION_PRESENT" in sql
        assert "R105C238_RESTRICTIVE_POLICY" in sql
        assert "frfinance.m41320_ci',true) IS NOT NULL" in sql
        assert "inet_server_addr() IS NOT NULL" in sql
        assert "TO frc_ai_app" not in sql and "FROM frc_ai_app" not in sql
        assert "TO frcaixinha_app_role" not in sql and "FROM frcaixinha_app_role" not in sql
        assert "INSERT INTO" not in sql and "UPDATE public." not in sql
        assert sql.rstrip().endswith("COMMIT;")


def test_r105c242_reuses_existing_loan_projection_without_cutover():
    previous = (BASE / "r105c138_member_loan_read_boundary.sql").read_text()
    apply = (BASE / "r105c242_member_loan_read_operational.sql").read_text()
    undo = (BASE / "r105c242_member_loan_read_operational_rollback.sql").read_text()
    def body(sql):
        return sql.split("CREATE FUNCTION public.fr_v23_member_loan_simulation_inputs(", 1)[1].split("END $function$;", 1)[0]
    assert body(apply) == body(previous)
    assert "R105C138_POLICY_CONSUMER_CUTOVER_PENDING" in previous
    for sql in (apply, undo):
        assert "R105C242_CONSUMER_CUTOVER_PENDING" in sql
        assert "R105C242_OWNER_READ_PRESTATE" in sql
        assert "R105C242_FUNCTION_ATTESTATION" in sql
        assert "frfinance.m41320_ci',true) IS NOT NULL" in sql
        assert "inet_server_addr() IS NOT NULL" in sql
        assert "GRANT SELECT" not in sql and "REVOKE SELECT" not in sql
        assert "CREATE POLICY" not in sql and "DROP POLICY" not in sql
        assert "93f99c7130b8cd12596552718b70464cac9f7df222b428e824050087bc651f8a" in sql
        assert sql.rstrip().endswith("COMMIT;")
    assert apply.index("R105C242_CONSUMER_CUTOVER_PENDING") < apply.index("CREATE FUNCTION public.")
    assert undo.count("DROP FUNCTION public.") == 1
    assert undo.index("R105C242_FUNCTION_ATTESTATION") < undo.index("DROP FUNCTION public.")
