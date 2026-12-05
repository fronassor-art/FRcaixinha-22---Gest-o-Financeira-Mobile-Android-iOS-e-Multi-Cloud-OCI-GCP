"""M22000 production auth OCI guard; synthetic credentials only."""
import pytest
from fastapi import HTTPException
from app.production_auth_gate import require_production_auth, ProductionAuthBlocked
from app.dependencies import auth_database_url, auth_verifier_database_url


def safe_env():
    host="db.frfinance.internal:5432/frfinance_prod?sslmode=verify-full"
    return dict(
        ENVIRONMENT="production",FR_FINANCE_AUTH_PRODUCTION_GATE="OCI_STAGING_REVIEWED",
        APP_URL="https://app.frfinance.com.br",AUTH_SECRET="s"*48,
        AUTH_RATE_LIMIT_HMAC_KEY="h"*48,
        AUTH_DATABASE_URL="postgresql://frc_ai_auth:"+("a"*24)+"@"+host,
        AUTH_VERIFIER_DATABASE_URL="postgresql://frc_ai_verifier:"+("v"*24)+"@"+host,
        DATABASE_URL="postgresql://frc_ai_app:"+("p"*24)+"@"+host)


def test_prod_is_blocked_by_default(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT","production")
    monkeypatch.delenv("FR_FINANCE_AUTH_PRODUCTION_GATE",raising=False)
    with pytest.raises(HTTPException) as e:
        auth_database_url()
    assert e.value.status_code==503


def test_synthetic_production_configuration_is_not_e2e_proof(monkeypatch):
    env=safe_env()
    for k,v in env.items():
        monkeypatch.setenv(k,v)
    cfg=require_production_auth(env)
    assert "redacted" in repr(cfg)
    assert "operationally_unverified" in repr(cfg)
    assert auth_database_url()==env["AUTH_DATABASE_URL"]
    assert auth_verifier_database_url()==env["AUTH_VERIFIER_DATABASE_URL"]
    from app.routers.auth import get_auth_status
    result=get_auth_status()
    assert result.status=="PRODUCTION_CONFIGURED_UNVERIFIED"
    assert result.requires_authentication


@pytest.mark.parametrize("bad",[
    {"ENVIRONMENT":"development"},
    {"FR_FINANCE_AUTH_PRODUCTION_GATE":"YES"},
    {"FRCAIXINHA_TERMUX_LOCAL_API":"1"},
    {"FRCAIXINHA_TEST_AUTH":"1"},
    {"APP_URL":"http://localhost:3000"},
    {"AUTH_SECRET":"short"},
    {"AUTH_RATE_LIMIT_HMAC_KEY":"short"},
    {"AUTH_RATE_LIMIT_HMAC_KEY":"s"*48},
    {"AUTH_DATABASE_URL":"postgresql://postgres:12345678901234567890@db.frfinance.internal:5432/frfinance_prod?sslmode=verify-full"},
    {"AUTH_DATABASE_URL":"postgresql://frc_ai_auth:12345678901234567890@127.0.0.1:5432/frfinance_prod?sslmode=verify-full"},
    {"AUTH_DATABASE_URL":"postgresql://frc_ai_auth:12345678901234567890@db.frfinance.internal:5433/frfinance_prod?sslmode=verify-full"},
    {"AUTH_DATABASE_URL":"postgresql://frc_ai_auth:12345678901234567890@db.frfinance.internal:5432/frfinance_dev?sslmode=verify-full"},
    {"AUTH_DATABASE_URL":"postgresql://frc_ai_auth:12345678901234567890@db.frfinance.internal:5432/frfinance_prod?sslmode=require"},
    {"AUTH_VERIFIER_DATABASE_URL":"postgresql://frc_ai_auth:12345678901234567890@db.frfinance.internal:5432/frfinance_prod?sslmode=verify-full"},
    {"DATABASE_URL":"postgresql://frc_ai_owner:12345678901234567890@db.frfinance.internal:5432/frfinance_prod?sslmode=verify-full"},
])
def test_unsafe_configuration_denied(bad):
    data=safe_env()
    data.update(bad)
    with pytest.raises(ProductionAuthBlocked):
        require_production_auth(data)


def test_cross_database_auth_denied():
    data=safe_env()
    data["AUTH_VERIFIER_DATABASE_URL"]=data["AUTH_VERIFIER_DATABASE_URL"].replace(
        "db.frfinance.internal","other.frfinance.internal")
    with pytest.raises(ProductionAuthBlocked):
        require_production_auth(data)


# M40958 — production-auth configuration remains only a syntax check.
@pytest.mark.parametrize("host", [
    "db.frfinance.internal,other.frfinance.internal",
    "db.frfinance.internal.",
    "db%2efrfinance.internal",
    "db._frfinance.internal",
    "-db.frfinance.internal",
    "db.localhost",
    "127.000.000.001",
])
def test_m40958_rejects_ambiguous_or_local_dns(host):
    env = safe_env()
    for name in ("AUTH_DATABASE_URL", "AUTH_VERIFIER_DATABASE_URL", "DATABASE_URL"):
        env[name] = env[name].replace("db.frfinance.internal", host)
    with pytest.raises(ProductionAuthBlocked):
        require_production_auth(env)


@pytest.mark.parametrize("password", ["%61"*6, "%00"+"a"*24, "%FF"+"a"*24,
                                       "%ZZ"+"a"*24, "%20"*24, "a"*24+"@extra"])
def test_m40958_invalid_decoded_password_is_denied(password):
    env = safe_env()
    env["AUTH_DATABASE_URL"] = env["AUTH_DATABASE_URL"].replace("a"*24, password)
    with pytest.raises(ProductionAuthBlocked) as err:
        require_production_auth(env)
    assert password not in str(err.value)


@pytest.mark.parametrize("field,password", [
    ("AUTH_VERIFIER_DATABASE_URL", "a"*24),
    ("AUTH_VERIFIER_DATABASE_URL", "%61"*24),
    ("DATABASE_URL", "v"*24),
    ("DATABASE_URL", "%73"*48),
    ("AUTH_DATABASE_URL", "h"*48),
])
def test_m40958_reused_secrets_across_roles_or_signers_denied(field, password):
    env = safe_env()
    prior = {"AUTH_VERIFIER_DATABASE_URL": "v"*24,
             "DATABASE_URL": "p"*24, "AUTH_DATABASE_URL": "a"*24}[field]
    env[field] = env[field].replace(prior, password)
    with pytest.raises(ProductionAuthBlocked) as err:
        require_production_auth(env)
    assert password not in str(err.value)


@pytest.mark.parametrize("value", [None, 3, " "*48, "\x00"+"s"*48, "\ud800"*48])
def test_m40958_invalid_signing_key_fails_closed(value):
    env = safe_env()
    env["AUTH_SECRET"] = value
    with pytest.raises(ProductionAuthBlocked):
        require_production_auth(env)


def test_m40958_valid_encoded_distinct_password_is_syntax_only():
    env = safe_env()
    env["AUTH_DATABASE_URL"] = env["AUTH_DATABASE_URL"].replace("a"*24, "%61"*24)
    config = require_production_auth(env)
    assert config.auth_dsn == env["AUTH_DATABASE_URL"]
    assert "%61" not in repr(config)
    assert "operationally_unverified" in repr(config)


# M40959 — strict shared URI subset and canonical public origin.
@pytest.mark.parametrize("old,new", [
    ("sslmode=verify-full", "sslmode=%76erify-full"),
    ("sslmode=verify-full", "%73slmode=verify-full"),
    ("sslmode=verify-full", "sslmode=verify-full&"),
    ("sslmode=verify-full", "sslmode=verify-full;"),
    (":5432/", ":05432/"),
    ("a"*24, "a"*24 + ":reserved"),
    ("a"*24, "a"*24 + "+reserved"),
    ("a"*24, "a"*24 + "\\reserved"),
    ("a"*24, "a"*24 + "é"),
    ("a"*24, "a"*24 + "\ud800"),
])
def test_m40959_noncanonical_dsn_rejected(old, new):
    env = safe_env()
    env["AUTH_DATABASE_URL"] = env["AUTH_DATABASE_URL"].replace(old, new)
    with pytest.raises(ProductionAuthBlocked) as err:
        require_production_auth(env)
    assert str(err.value) == "UNSAFE_OR_INCOMPLETE_PRODUCTION_DSN"


@pytest.mark.parametrize("suffix", ["%3A", "%2B", "%5C", "%C3%A9", "%40"])
def test_m40959_encoded_password_accepted_as_syntax_only(suffix):
    env = safe_env()
    env["AUTH_DATABASE_URL"] = env["AUTH_DATABASE_URL"].replace("a"*24, "a"*24 + suffix)
    assert require_production_auth(env).auth_dsn == env["AUTH_DATABASE_URL"]


@pytest.mark.parametrize("origin", [
    "https://app.frfinance.com.br?",
    "https://app.frfinance.com.br#",
    "https://app.frfinance.com.br:",
    "https://app.frfinance.com.br:0443",
    "https://app.frfinance.com.br/\t",
    "https://app.\tfrfinance.com.br",
    "https://app.frfinancé.com.br",
    "https://app." + "a"*64 + ".com.br",
    "https://app.frfinance.com.br/?",
])
def test_m40959_ambiguous_origin_denied(origin):
    env = safe_env()
    env["APP_URL"] = origin
    with pytest.raises(ProductionAuthBlocked, match="OCI_PRODUCTION_GATE_NOT_APPROVED"):
        require_production_auth(env)


@pytest.mark.parametrize("suffix", ["", "/", ":443", ":443/"])
def test_m40959_canonical_origin_syntax_only(suffix):
    env = safe_env()
    env["APP_URL"] += suffix
    assert require_production_auth(env).auth_dsn == env["AUTH_DATABASE_URL"]


@pytest.mark.parametrize("flag", ["FRCAIXINHA_TEST_AUTH", "FRCAIXINHA_TERMUX_LOCAL_API"])
@pytest.mark.parametrize("value", ["true", "yes", " 1", "False", None])
def test_m40959_noncanonical_test_flags_fail_closed(flag, value):
    env = safe_env()
    env[flag] = value
    with pytest.raises(ProductionAuthBlocked, match="OCI_PRODUCTION_GATE_NOT_APPROVED"):
        require_production_auth(env)


@pytest.mark.parametrize("flag", ["FRCAIXINHA_TEST_AUTH", "FRCAIXINHA_TERMUX_LOCAL_API"])
@pytest.mark.parametrize("value", ["", "0"])
def test_m40959_explicit_disabled_test_flags(flag, value):
    env = safe_env()
    env[flag] = value
    assert require_production_auth(env).auth_dsn == env["AUTH_DATABASE_URL"]


# M40960 — the shared CORS origin gate also rejects browser IPv4 aliases
# and parser normalization ambiguity. All inputs are synthetic.
@pytest.mark.parametrize("origin", [
    "https://127.0.0.01",
    "https://127.1",
    "https://0x7f.0.0.1",
    "https://127.0.0.0x1",
    "https://0177.0.0.1",
    "https://example.123",
    "https://app.frfinance.com.br:",
    "https://app.frfinance.com.br:0443",
    "https://app.frfinance.com.br?",
    "https://app.frfinance.com.br/#",
    "https://app.\tfrfinance.com.br",
    "https://app.frfinance.com.br/\n",
    "https://app.frfinance.com.br/\\",
    "https://app.frfinancé.com.br",
    "https://app." + "a"*64 + ".com.br",
])
def test_m40960_shared_origin_and_production_auth_fail_closed(origin):
    from app.config import safe_public_https_origin, cors_origins_for
    assert safe_public_https_origin(origin) is None
    env = safe_env()
    env["APP_URL"] = origin
    assert cors_origins_for(env) == []
    with pytest.raises(ProductionAuthBlocked, match="OCI_PRODUCTION_GATE_NOT_APPROVED"):
        require_production_auth(env)


@pytest.mark.parametrize("origin,expected", [
    ("https://app.frfinance.com.br", "https://app.frfinance.com.br"),
    ("https://app.frfinance.com.br/", "https://app.frfinance.com.br"),
    ("https://app.frfinance.com.br:443/", "https://app.frfinance.com.br"),
    ("https://APP.FRFINANCE.COM.BR", "https://app.frfinance.com.br"),
    ("https://app.xn--p1ai", "https://app.xn--p1ai"),
])
def test_m40960_shared_origin_normalization(origin, expected):
    from app.config import safe_public_https_origin, cors_origins_for
    assert safe_public_https_origin(origin) == expected
    assert cors_origins_for({"ENVIRONMENT": "production", "APP_URL": origin}) == [expected]


# M18-H2: existing staging auth, never a production or CI-test override.
from app.staging_auth_gate import require_staging_auth, StagingAuthBlocked, _REQUIRED


def stage_env():
    env = dict(_REQUIRED)
    env.update(
        AUTH_SECRET="s"*48, AUTH_RATE_LIMIT_HMAC_KEY="h"*48,
        APP_URL="",
    )
    for name, role, password in (
        ("DATABASE_URL", "frc_ai_app", "p"*24),
        ("AUTH_DATABASE_URL", "frc_ai_auth", "a"*24),
        ("AUTH_VERIFIER_DATABASE_URL", "frc_ai_verifier", "v"*24),
    ):
        env[name] = f"postgresql://{role}:{password}@127.0.0.1:5433/frcaixinha_aistudio_dev?sslmode=verify-full"
    return env


def stage_install(monkeypatch, env):
    from app.config import settings
    for key in set(stage_env()) | {"FR_FINANCE_AUTH_PRODUCTION_GATE", "AI_STUDIO_IN_APP_NOTIFICATIONS"}:
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(settings, "DATABASE_URL", env.get("DATABASE_URL", ""))


def test_m18h2_stage_status_and_two_dependencies(monkeypatch):
    from app.routers.auth import get_auth_status
    from app.config import cors_origins_for
    env = stage_env()
    stage_install(monkeypatch, env)
    config = require_staging_auth(env, env["DATABASE_URL"])
    assert config.auth_dsn == auth_database_url() == env["AUTH_DATABASE_URL"]
    assert config.verifier_dsn == auth_verifier_database_url() == env["AUTH_VERIFIER_DATABASE_URL"]
    assert "redacted" in repr(config)
    assert env["AUTH_DATABASE_URL"] not in repr(config)
    status = get_auth_status()
    assert status.configured and status.requires_authentication
    assert status.status == "STAGING_CONFIGURED_UNVERIFIED"
    assert cors_origins_for(env) == []
    env["APP_URL"] = "https://stage.frfinance.com.br"
    assert cors_origins_for(env) == ["https://stage.frfinance.com.br", "https://localhost"]
    assert require_staging_auth(env, env["DATABASE_URL"]).auth_dsn == env["AUTH_DATABASE_URL"]


@pytest.mark.parametrize("flag", sorted(_REQUIRED))
@pytest.mark.parametrize("missing", [True, False])
def test_m18h2_each_required_field_fails_closed(flag, missing):
    env = stage_env()
    if missing:
        del env[flag]
    else:
        env[flag] = "INVALID"
    with pytest.raises(StagingAuthBlocked):
        require_staging_auth(env, env["DATABASE_URL"])


@pytest.mark.parametrize("field,old,new", [
    ("DATABASE_URL", "frc_ai_app", "frc_ai_owner"),
    ("AUTH_DATABASE_URL", "frc_ai_auth", "frc_ai_app"),
    ("AUTH_VERIFIER_DATABASE_URL", "frc_ai_verifier", "frc_ai_auth"),
    ("AUTH_DATABASE_URL", "127.0.0.1", "localhost"),
    ("AUTH_DATABASE_URL", "127.0.0.1", "127.0.0.1,127.0.0.2"),
    ("AUTH_DATABASE_URL", "127.0.0.1", "168.138.139.62"),
    ("AUTH_DATABASE_URL", ":5433/", ":5432/"),
    ("AUTH_DATABASE_URL", "frcaixinha_aistudio_dev", "frfinance_prod"),
    ("AUTH_DATABASE_URL", "verify-full", "require"),
    ("AUTH_DATABASE_URL", "verify-full", "verify-full&host=other"),
    ("AUTH_DATABASE_URL", "verify-full", "verify-full#x"),
    ("AUTH_DATABASE_URL", "a"*24, "%61"*24+"%00"),
    ("AUTH_DATABASE_URL", "a"*24, "%FF"*24),
    ("AUTH_DATABASE_URL", "a"*24, "short"),
    ("AUTH_DATABASE_URL", "a"*24, "%76"*24),
    ("AUTH_DATABASE_URL", "a"*24, "%73"*48),
])
def test_m18h2_unsafe_dsn_rejected_without_echo(field, old, new):
    env = stage_env()
    env[field] = env[field].replace(old, new)
    with pytest.raises(StagingAuthBlocked) as err:
        require_staging_auth(env, env["DATABASE_URL"])
    assert env[field] not in str(err.value)


@pytest.mark.parametrize("field,value", [
    ("AUTH_SECRET", "short"),
    ("AUTH_RATE_LIMIT_HMAC_KEY", "s"*48),
    ("APP_URL", "http://localhost"),
    ("FR_FINANCE_AUTH_PRODUCTION_GATE", "OCI_STAGING_REVIEWED"),
    ("AI_STUDIO_IN_APP_NOTIFICATIONS", "YES"),
])
def test_m18h2_invalid_signing_or_mixed_profile(field, value):
    env = stage_env()
    env[field] = value
    with pytest.raises(StagingAuthBlocked):
        require_staging_auth(env, env["DATABASE_URL"])


@pytest.mark.parametrize("mutation", [
    {"FR_FINANCE_STAGING_AUTH_GATE": ""},
    {"FRCAIXINHA_TEST_AUTH": "1"},
    {"PIX_REAL": "ON"},
    {"AUTH_VERIFIER_DATABASE_URL": ""},
])
def test_m18h2_no_staging_fallback_to_test_auth(monkeypatch, mutation):
    from app.routers.auth import get_auth_status
    env = stage_env()
    env.update(mutation)
    stage_install(monkeypatch, env)
    assert not get_auth_status().configured
    assert get_auth_status().status == "BLOCKED_STAGING_AUTH"
    for resolver in (auth_database_url, auth_verifier_database_url):
        with pytest.raises(HTTPException) as err:
            resolver()
        assert err.value.status_code == 503


def test_m18h2_stale_imported_app_dsn_denied(monkeypatch):
    from app.config import settings
    from app.routers.auth import get_auth_status
    env = stage_env()
    stage_install(monkeypatch, env)
    monkeypatch.setattr(settings, "DATABASE_URL", "")
    assert not get_auth_status().configured
    with pytest.raises(HTTPException) as err:
        auth_database_url()
    assert err.value.status_code == 503


def test_m18h2_not_production_authorization():
    from app.m40840_financial_sql_release_no_go import (
        require_nonproduction_financial_sql, FinancialSQLReleaseBlocked,
    )
    from app.m40930_master_write_no_go import require_unreleased_master_write
    env = stage_env()
    with pytest.raises(ProductionAuthBlocked):
        require_production_auth(env)
    with pytest.raises(FinancialSQLReleaseBlocked):
        require_nonproduction_financial_sql({**env, "ENVIRONMENT": "production"})
    with pytest.raises(HTTPException) as err:
        require_unreleased_master_write()
    assert err.value.status_code == 503


@pytest.mark.asyncio
async def test_m18h2_blocked_login_never_connects(monkeypatch):
    from app.routers import auth
    from app.models import LoginRequest
    from fastapi import Response
    env = stage_env()
    env["FR_FINANCE_STAGING_AUTH_GATE"] = ""
    stage_install(monkeypatch, env)
    monkeypatch.setattr(auth, "check_rate_limit", lambda _: (False, 0))
    async def forbidden(*args, **kwargs):
        pytest.fail("blocked staging must not connect to PostgreSQL")
    monkeypatch.setattr(auth.asyncpg, "connect", forbidden)
    with pytest.raises(HTTPException) as err:
        await auth.login(LoginRequest(username_or_email="fixture@example.invalid",
                                      password="fixture-only-password"), Response())
    assert err.value.status_code == 503
