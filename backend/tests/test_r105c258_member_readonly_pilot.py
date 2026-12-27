"""R105C258: consultation-only perimeter is not a release authorization."""
from pathlib import Path
import pytest
from backend.app.member_readonly_pilot import pilot_active, pilot_request_allowed

T = "/api/v1/tenants/01234567-89ab-cdef-0123-456789abcdef"
ENV = {
    "FRFINANCE_MEMBER_READONLY_PILOT": "1",
    "FRFINANCE_MEMBER_READ_CONTRACTS": "1",
    "PRODUCTION": "BLOCKED",
    "ENVIRONMENT": "sandbox-development",
    "PIX_REAL": "OFF", "PAGAMENTOS_REAIS": "OFF", "ATIVACAO_REAL": "OFF",
    "FR_FINANCE_PIX_REAL": "OFF", "FR_FINANCE_REAL_PAYMENTS": "OFF",
    "FR_FINANCE_REAL_USER_ACTIVATION": "OFF",
}

@pytest.mark.parametrize("method,path", [
    ("GET", T + "/dashboard"), ("GET", T + "/quotas"),
    ("GET", T + "/my-contracts"), ("GET", T + "/contributions/v23"),
    ("GET", T + "/cycles/2027/member-obligations/me"),
    ("GET", T + "/cycles/2027/member-risk/me"), ("GET", T + "/loans"),
    ("POST", T + "/loans/simulate"), ("GET", "/api/v1/auth/me"),
    ("POST", "/api/v1/auth/login"), ("POST", "/api/v1/auth/logout"),
    ("POST", "/api/v1/auth/switch-context"), ("GET", "/api/health"),
])
def test_consultation_paths(method, path):
    assert pilot_request_allowed(method, path, ENV)

@pytest.mark.parametrize("method,path", [
    ("POST", T + "/loans/request"), ("POST", T + "/loans/simulate/extra"),
    ("POST", T + "/loans/123/approve"), ("POST", T + "/v23/cycles"),
    ("POST", T + "/v23/manual-receipts"), ("GET", T + "/contributions"),
    ("GET", T + "/members"), ("POST", T + "/cycle-contribution-price/opening"),
    ("POST", "/api/v1/invitations/preflight/saas-capacity"),
    ("POST", "/api/v1/auth/forgot-password"), ("POST", "/api/v1/auth/reset-password"),
    ("POST", T + "/financial-automation/contributions/x/pix"),
    ("GET", "/api/v1/master/tenant-registry"), ("POST", T + "/dashboard"),
    ("GET", "/api/v1/tenants/not-a-uuid/dashboard"), ("GET", T + "/loans/../dashboard"),
    ("DELETE", T + "/loans"), ("POST", "/api/v1/webhooks/orders"),
])
def test_nonpilot_paths_are_contained(method, path):
    assert not pilot_request_allowed(method, path, ENV)

@pytest.mark.parametrize("name,value", [
    ("FRFINANCE_MEMBER_READONLY_PILOT", "yes"),
    ("FRFINANCE_MEMBER_READ_CONTRACTS", "0"),
    ("PRODUCTION", "ACTIVE"), ("ENVIRONMENT", "production"),
    ("FRCAIXINHA_TEST_AUTH", "1"), ("PIX_REAL", "ON"),
    ("FR_FINANCE_REAL_PAYMENTS", "ON"), ("ATIVACAO_REAL", None),
])
def test_bad_configuration_fails_closed(name, value):
    env = dict(ENV)
    if value is None:
        env.pop(name, None)
    else:
        env[name] = value
    assert pilot_active(env)
    assert not pilot_request_allowed("GET", T + "/dashboard", env)
    assert not pilot_request_allowed("POST", "/api/v1/auth/login", env)
    assert pilot_request_allowed("GET", "/api/health", env)

def test_default_does_not_change_predecessor():
    assert not pilot_active({})
    assert pilot_request_allowed("POST", T + "/loans/request", {})

def test_http_and_legacy_pool_wiring():
    root = Path(__file__).resolve().parents[2]
    main = (root / "backend/app/main.py").read_text()
    db = (root / "backend/app/database.py").read_text()
    assert main.index("elif not pilot_request_allowed(") < main.index("response = await call_next(request)")
    route = db[db.index("async def get_rls_db_connection("):]
    assert route.index("if pilot_active(os.environ):") < route.index("pool = await get_db_pool()")

def test_acl_pair_is_pinned_and_read_only_in_scope():
    import hashlib
    root = Path(__file__).resolve().parents[2]
    paths = (
        ("backend/migrations/candidates/r105c258_member_readonly_pilot_acl.sql", "c8d06bf3d1221c94757db8aa6ee1662f34de8efa8523c0303ee7a9ebc2bec350"),
        ("backend/migrations/candidates/r105c258_member_readonly_pilot_acl_rollback.sql", "c5582531caaa97714e8a74dce0fccfd7d29e2d4ce0bc49a22a170728f5fcf298"),
    )
    contents = []
    for path, digest in paths:
        raw = (root / path).read_bytes()
        assert hashlib.sha256(raw).hexdigest() == digest
        sql = raw.decode()
        assert sql.count("<> (CASE WHEN undo THEN 1 ELSE 0 END)")==2
        assert "<> CASE WHEN undo THEN 1 ELSE 0 END" not in sql
        assert "R105C258_ADMISSION_MUST_REMAIN_DISABLED" in sql
        assert "R105C258_REMAINING_APP_ACL" in sql
        assert "R105C258_SUCCESSORS_PRESENT" in sql
        assert "GRANT INSERT" not in sql
        assert "GRANT EXECUTE" not in sql
        assert "CREATE ROLE" not in sql
        assert sql.rstrip().endswith("COMMIT;")
        contents.append(sql)
    assert "undo constant boolean := false" in contents[0]
    assert "undo constant boolean := true" in contents[1]
    assert "GRANT SELECT (id,tenant_id,cycle_id,membership_id,competence,due_date,amount_due,amount_paid,payment_status,paid_at) ON public.contributions TO frc_ai_v23_owner" in contents[1]
    assert "GRANT SELECT (membership_id,cycle_id,acceptance_id,joined) ON public.fr_v23_admission TO frc_ai_v23_owner" in contents[1]
