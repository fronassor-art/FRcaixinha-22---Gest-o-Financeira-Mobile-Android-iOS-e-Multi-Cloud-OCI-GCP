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


def staging_env():
    # Exercise the existing staging gate rather than inventing a parallel
    # profile. All credentials below are synthetic and distinct.
    from backend.app.staging_auth_gate import _REQUIRED
    env = {**ENV, **_REQUIRED, "APP_URL": "https://api.frfinance.com.br",
           "AUTH_SECRET": "synthetic-auth-signing-key-0123456789",
           "AUTH_RATE_LIMIT_HMAC_KEY": "synthetic-rate-limit-key-9876543210"}
    for key, role in (("DATABASE_URL", "frc_ai_app"),
                      ("AUTH_DATABASE_URL", "frc_ai_auth"),
                      ("AUTH_VERIFIER_DATABASE_URL", "frc_ai_verifier")):
        env[key] = ("postgresql://" + role + ":fixture-password-" + role
                    + "@127.0.0.1:5433/frcaixinha_aistudio_dev?sslmode=verify-full")
    return env


def test_staging_auth_and_member_pilot_use_same_disabled_flags():
    from backend.app.staging_auth_gate import require_staging_auth
    env = staging_env()
    auth = require_staging_auth(env, env["DATABASE_URL"])
    assert auth.auth_dsn == env["AUTH_DATABASE_URL"]
    assert auth.verifier_dsn == env["AUTH_VERIFIER_DATABASE_URL"]
    assert pilot_request_allowed("POST", "/api/v1/auth/login", env)
    assert pilot_request_allowed("GET", T + "/dashboard", env)
    assert not pilot_request_allowed("POST", T + "/loans/request", env)
    assert not pilot_request_allowed("POST", "/api/v1/webhooks/orders", env)


@pytest.mark.parametrize("name,value", [
    ("FR_FINANCE_PIX_REAL", "1"),
    ("FR_FINANCE_PIX_REAL", "ON"),
    ("FR_FINANCE_PIX_REAL", "OFF"),
    ("FR_FINANCE_REAL_USER_ACTIVATION", "1"),
    ("FR_FINANCE_REAL_USER_ACTIVATION", "ON"),
    ("FR_FINANCE_REAL_USER_ACTIVATION", "OFF"),
    ("FR_FINANCE_REAL_USER_ACTIVATION", None),
    ("PIX_REAL", "0"),
    ("FR_FINANCE_REAL_PAYMENTS", "0"),
])
def test_staging_pilot_rejects_noncanonical_financial_flags(name, value):
    from backend.app.staging_auth_gate import StagingAuthBlocked, require_staging_auth
    env = staging_env()
    if value is None:
        env.pop(name)
    else:
        env[name] = value
    with pytest.raises(StagingAuthBlocked):
        require_staging_auth(env, env["DATABASE_URL"])
    assert not pilot_request_allowed("POST", "/api/v1/auth/login", env)
    assert not pilot_request_allowed("GET", T + "/dashboard", env)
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


def _r105c353_permit_data(tenant, **changes):
    import json
    from uuid import uuid4
    obj = {
        "release": "R105C353", "host": "fr-finance-a1-always-free",
        "scope": "MANUAL_HOMOLOGATION_ONLY",
        "permit_id": str(uuid4()), "tenant_id": str(tenant),
        "actions": ["RECORD", "CONFIRM", "CONTEST", "REVERSE"],
        "not_before": 1000, "expires_at": 1100,
    }
    obj.update(changes)
    return json.dumps(obj).encode("ascii")


def test_r105c353_permit_document_strict_scope_and_lifetime():
    from uuid import uuid4, UUID
    from backend.app import v23_manual_release as m
    tenant = uuid4()
    data = _r105c353_permit_data(tenant)
    permit = m.parse_permit(data, now=1050)
    permit.require_scope(tenant,"RECORD")
    permit.require_scope(tenant,"REVERSE")
    for args in ((uuid4(),"RECORD"),(tenant,"PIX"),(tenant,"ADMIT")):
        with pytest.raises(m.ManualReleaseDenied):
            permit.require_scope(*args)
    for changed in (
        {"scope":"PRODUCTION"}, {"release":"R105C352"}, {"host":"other"},
        {"actions":[]}, {"actions":["RECORD","RECORD"]}, {"actions":["PAY"]},
        {"tenant_id":str(UUID(int=0))}, {"tenant_id":"invalid"},
        {"not_before":True}, {"expires_at":11000}, {"expires_at":1050},
        {"not_before":1051}, {"extra":1},
    ):
        with pytest.raises(m.ManualReleaseDenied):
            m.parse_permit(_r105c353_permit_data(tenant,**changed),now=1050)
    duplicate = data[:-1] + b', "scope":"MANUAL_HOMOLOGATION_ONLY"}'
    with pytest.raises(m.ManualReleaseDenied):
        m.parse_permit(duplicate,now=1050)
    with pytest.raises(m.ManualReleaseDenied):
        m.parse_permit(data,now=1100)


def test_r105c353_permit_requires_staging_host_and_disabled_flags(monkeypatch):
    from backend.app import v23_manual_release as m
    env = staging_env()
    env["FRFINANCE_V23_READ_EXECUTE_PROFILE"]="R105C342_SUCCESSOR"
    monkeypatch.setattr(m.os,"geteuid",lambda:1000)
    monkeypatch.setattr(m.socket,"gethostname",lambda:"fr-finance-a1-always-free")
    m._environment(env)
    for changed in (
        {"ENVIRONMENT":"production"},
        {"FRFINANCE_V23_READ_EXECUTE_PROFILE":"R105C342_TRANSITION"},
        {"PIX_REAL":"ON"}, {"FR_FINANCE_REAL_USER_ACTIVATION":"1"},
        {"FRCAIXINHA_TEST_AUTH":"1"}, {"FRCAIXINHA_CI_ISOLATED":"1"},
        {"FRFINANCE_MEMBER_READONLY_PILOT":"0"}, {"GITHUB_ACTIONS":"true"},
        {"DATABASE_URL":env["DATABASE_URL"].replace("verify-full","disable")},
    ):
        with pytest.raises(m.ManualReleaseDenied):
            m._environment(dict(env,**changed))
    monkeypatch.setattr(m.os,"geteuid",lambda:0)
    with pytest.raises(m.ManualReleaseDenied):
        m._environment(env)


def test_r105c353_root_metadata_rejects_writable_and_nonregular_entries():
    import stat
    from types import SimpleNamespace
    from backend.app import v23_manual_release as m
    def entry(mode=stat.S_IFREG|0o644,uid=0,nlink=1):
        return SimpleNamespace(st_mode=mode,st_uid=uid,st_nlink=nlink)
    m._trusted_metadata(entry(),directory=False)
    m._trusted_metadata(entry(stat.S_IFDIR|0o755),directory=True)
    for row in (
        entry(uid=1000),entry(nlink=2),entry(stat.S_IFREG|0o666),
        entry(stat.S_IFIFO|0o644),entry(stat.S_IFLNK|0o777),
    ):
        with pytest.raises(m.ManualReleaseDenied):
            m._trusted_metadata(row,directory=False)
    with pytest.raises(m.ManualReleaseDenied):
        m._trusted_metadata(entry(stat.S_IFDIR|0o775),directory=True)


def test_r105c353_real_flock_and_revocation_with_disposable_paths(tmp_path,monkeypatch):
    import os
    import fcntl
    from uuid import uuid4
    from backend.app import v23_manual_release as m
    # Exercise real kernel locks and file identity. Replace only the custodian
    # UID and environment checks for this disposable non-Oracle fixture.
    tenant = uuid4()
    env = staging_env()
    directory = tmp_path / m._DIR
    directory.mkdir(mode=0o755)
    lock = directory / m._LOCK
    lock.touch(mode=0o644)
    lock.chmod(0o644)
    permit_path = directory / m._PERMIT
    permit_path.write_bytes(_r105c353_permit_data(tenant))
    permit_path.chmod(0o644)
    monkeypatch.setattr(m,"_PARENT",str(tmp_path))
    monkeypatch.setattr(m,"_environment",lambda _:None)
    monkeypatch.setattr(m.time,"time",lambda:1050)
    original_metadata = m._trusted_metadata
    def fixture_metadata(st,*,directory):
        from types import SimpleNamespace
        original_metadata(SimpleNamespace(st_uid=0,st_mode=st.st_mode,st_nlink=st.st_nlink),
                          directory=directory)
    monkeypatch.setattr(m,"_trusted_metadata",fixture_metadata)
    # pytest temporary parents may grant group read, never write for the
    # checked directory itself.
    tmp_path.chmod(0o700)
    first = m.peek_manual_release(env)
    with m.hold_manual_release(env,tenant=tenant,action="RECORD",expected=first) as lease:
        lease.recheck(env,tenant,"RECORD")
        monkeypatch.setattr(m.time,"time",lambda:1100)
        with pytest.raises(m.ManualReleaseDenied):
            lease.recheck(env,tenant,"RECORD")
        monkeypatch.setattr(m.time,"time",lambda:1050)
        fd = os.open(lock,os.O_RDONLY)
        try:
            with pytest.raises(BlockingIOError):
                fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        finally:
            os.close(fd)
    fd = os.open(lock,os.O_RDONLY)
    try:
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        with pytest.raises(m.ManualReleaseDenied):
            m.peek_manual_release(env)
        permit_path.unlink()
    finally:
        os.close(fd)
    with pytest.raises(m.ManualReleaseDenied):
        m.peek_manual_release(env)
    permit_path.symlink_to(lock)
    with pytest.raises(m.ManualReleaseDenied):
        m.peek_manual_release(env)
    permit_path.unlink()
    permit_path.write_bytes(_r105c353_permit_data(tenant))
    permit_path.chmod(0o666)
    with pytest.raises(m.ManualReleaseDenied):
        m.peek_manual_release(env)
    permit_path.chmod(0o644)
    with pytest.raises(m.ManualReleaseDenied):
        with m.hold_manual_release(env,tenant=tenant,action="RECORD",expected=first):
            pass


def test_r105c353_only_manual_routes_may_use_scoped_host_permit(monkeypatch):
    from contextlib import contextmanager
    from uuid import UUID,uuid4
    from backend.app import v23_manual_release as m
    tenant = UUID(T.rsplit("/",1)[-1])
    permit = m.parse_permit(_r105c353_permit_data(tenant),now=1050)
    env = staging_env()
    env["FRFINANCE_V23_READ_EXECUTE_PROFILE"]="R105C342_SUCCESSOR"
    @contextmanager
    def hold(candidate,*,tenant,action):
        permit.require_scope(tenant,action)
        yield None
    monkeypatch.setattr(m,"hold_manual_release",hold)
    assert pilot_request_allowed("POST",T+"/v23/manual-receipts",env)
    for action in ("CONFIRM","CONTEST","REVERSE"):
        assert pilot_request_allowed("POST",T+"/v23/manual-receipts/"+str(uuid4())+"/"+action,env)
    for suffix in ("/v23/cycles","/v23/manual-receipts/extra","/v23/manual-receipts/"+str(uuid4())+"/PAY",
                   "/financial-automation/contributions/x/pix","/loans/request"):
        assert not pilot_request_allowed("POST",T+suffix,env)
    assert not pilot_request_allowed("POST","/api/v1/tenants/"+str(uuid4())+"/v23/manual-receipts",env)
    assert not pilot_request_allowed("POST","/api/v1/master/tenant-registry",env)
    assert pilot_request_allowed("GET",T+"/dashboard",env)


# R105C387: operator-only identity path is centrally contained, not a bypass.
def test_r105c386_identity_probe_central_pilot():
    from backend.app.member_readonly_pilot import IDENTITY_ROUTE, IDENTITY_ENABLE
    env = staging_env()
    assert not pilot_request_allowed("POST", IDENTITY_ROUTE, env)
    assert not pilot_request_allowed("POST", IDENTITY_ROUTE, {})
    env[IDENTITY_ENABLE] = "1"
    assert pilot_request_allowed("POST", IDENTITY_ROUTE, env)
    for method, path in (("GET", IDENTITY_ROUTE), ("POST", IDENTITY_ROUTE+"/extra"),
                         ("POST", T+"/loans/request"), ("POST", T+"/v23/cycles"),
                         ("POST", "/api/v1/webhooks/orders")):
        assert not pilot_request_allowed(method, path, env)
    for k,v in (("FRFINANCE_MEMBER_READONLY_PILOT","0"),
                ("FRFINANCE_MEMBER_READ_CONTRACTS","0"), ("PIX_REAL","ON"),
                ("ENVIRONMENT","production"), ("FRCAIXINHA_TEST_AUTH","1")):
        assert not pilot_request_allowed("POST", IDENTITY_ROUTE, {**env,k:v})


# R105C460: the registered-position route deployed by R105C457 must reach
# the existing authenticated read handler even with the staging pilot active.
_RECEIVABLE = T + "/cycles/2027/member-obligations/me/receivables/"
_OBLIGATION = "23456789-abcd-ef01-2345-6789abcdef01"

@pytest.mark.parametrize("kind", ["CONTRIBUTION", "LOAN_INSTALLMENT"])
def test_registered_receivable_admitted_only_as_get(kind):
    path = _RECEIVABLE + kind + "/" + _OBLIGATION + "/position"
    for env in (ENV, staging_env()):
        assert pilot_request_allowed("GET", path, env)
        for method in ("POST", "PUT", "PATCH", "DELETE", "HEAD"):
            assert not pilot_request_allowed(method, path, env)
        for name, value in (
            ("PIX_REAL", "ON"), ("PAGAMENTOS_REAIS", "ON"),
            ("ATIVACAO_REAL", "ON"), ("PRODUCTION", "ACTIVE"),
            ("FRFINANCE_MEMBER_READ_CONTRACTS", "0"),
        ):
            assert not pilot_request_allowed("GET", path, {**env, name: value})

@pytest.mark.parametrize("path", [
    _RECEIVABLE + "OTHER/" + _OBLIGATION + "/position",
    _RECEIVABLE + "contribution/" + _OBLIGATION + "/position",
    _RECEIVABLE + "CONTRIBUTION/invalid/position",
    _RECEIVABLE + "CONTRIBUTION/" + _OBLIGATION + "/position/extra",
    _RECEIVABLE + "CONTRIBUTION/" + _OBLIGATION + "/checkout",
    _RECEIVABLE.replace("/me/", "/members/" + _OBLIGATION + "/")
        + "CONTRIBUTION/" + _OBLIGATION + "/position",
    _RECEIVABLE.replace("/2027/", "/invalid/")
        + "CONTRIBUTION/" + _OBLIGATION + "/position",
])
def test_registered_receivable_no_wildcard(path):
    assert not pilot_request_allowed("GET", path, staging_env())

def test_registered_position_does_not_release_payment_operations():
    env = staging_env()
    for path in (
        T + "/financial-automation/contributions/" + _OBLIGATION + "/pix",
        T + "/financial-automation/loans/" + _OBLIGATION
            + "/installments/" + _OBLIGATION + "/pix",
        T + "/v23/manual-receipts",
        T + "/financial-automation/loans/" + _OBLIGATION + "/payout",
        "/api/v1/webhooks/orders",
    ):
        assert not pilot_request_allowed("POST", path, env)
