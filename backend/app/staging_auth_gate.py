"""M18-H2: configuration-only gate for the existing isolated OCI staging auth.
No DB/network access, no production approval, no change to session validation.
"""
from collections.abc import Mapping
import re
from urllib.parse import unquote
from .production_auth_gate import (
    ProductionAuthConfig, _strict_public_origin, _valid_secret,
)


class StagingAuthBlocked(RuntimeError):
    """Fixed error messages; never include credentials."""


_REQUIRED = {
    "ENVIRONMENT": "staging",
    "FR_FINANCE_STAGING_AUTH_GATE": "OCI_INTERNAL_REVIEWED",
    "PIX_REAL": "OFF",
    "PAGAMENTOS_REAIS": "OFF",
    "ATIVACAO_REAL": "OFF",
    "FRCAIXINHA_TEST_AUTH": "0",
    "FRCAIXINHA_TERMUX_LOCAL_API": "0",
    "FRCAIXINHA_CI_ISOLATED": "0",
    "AI_STUDIO_M2040_CI_EVIDENCE_READS": "0",
    "FR_FINANCE_ACCESS_MAIL_ENABLE": "OFF",
    "FR_FINANCE_ACCESS_MAIL_WORKER": "OFF",
    "FR_FINANCE_PIX_REAL": "0",
    "FR_FINANCE_REAL_PAYMENTS": "OFF",
    "FR_FINANCE_REAL_USER_ACTIVATION": "0",
    "FR_FINANCE_REAL_MAIL": "0",
    "FRC_MP_OCI_STAGING_ENABLED": "0",
    "FRC_MP_ACCEPT_LIVE_NOTIFICATIONS": "0",
}
_ROLES = (
    ("DATABASE_URL", "frc_ai_app"),
    ("AUTH_DATABASE_URL", "frc_ai_auth"),
    ("AUTH_VERIFIER_DATABASE_URL", "frc_ai_verifier"),
)


def _password(dsn: object, role: str) -> str:
    # Literal single IPv4 loopback target, canonical port and database,
    # no aliases, extra query parameters, fallback hosts or TLS downgrade.
    pattern = (
        r"postgresql://" + re.escape(role)
        + r":((?:[A-Za-z0-9._~-]|%[0-9a-fA-F]{2})+)"
        + r"@127\.0\.0\.1:5433/frcaixinha_aistudio_dev\?sslmode=verify-full"
    )
    try:
        if type(dsn) is not str or len(dsn) > 4096:
            raise ValueError()
        match = re.fullmatch(pattern, dsn)
        if match is None:
            raise ValueError()
        password = unquote(match[1], encoding="utf-8", errors="strict")
        if (len(password) < 16 or not password.strip()
                or any(ord(c) < 32 or ord(c) == 127 for c in password)):
            raise ValueError()
        return password
    except (ValueError, TypeError, UnicodeError):
        raise StagingAuthBlocked("M18H2_UNSAFE_STAGING_DSN") from None


def require_staging_auth(env: Mapping[str, str], loaded_app_dsn: str) -> ProductionAuthConfig:
    """Only a config precondition; not proof of DB, service, TLS or custody.

    The marker defaults absent; never set it merely because CI is green.
    Existing credential/proof/session code and financial gates stay in force.
    """
    if (not isinstance(env, Mapping)
            or any(env.get(k) != v for k, v in _REQUIRED.items())
            or env.get("FR_FINANCE_AUTH_PRODUCTION_GATE", "") != ""
            or env.get("AI_STUDIO_IN_APP_NOTIFICATIONS", "") not in ("", "NO")
            or loaded_app_dsn != env.get("DATABASE_URL")
            or (env.get("APP_URL", "") != ""
                and not _strict_public_origin(env.get("APP_URL")))):
        raise StagingAuthBlocked("M18H2_STAGING_AUTH_NOT_CONFIGURED")
    signing = env.get("AUTH_SECRET", "")
    rate_key = env.get("AUTH_RATE_LIMIT_HMAC_KEY", "")
    if not _valid_secret(signing) or not _valid_secret(rate_key):
        raise StagingAuthBlocked("M18H2_STAGING_KEYS_INVALID")
    passwords = [_password(env.get(name), role) for name, role in _ROLES]
    if len(set(passwords + [signing, rate_key])) != 5:
        raise StagingAuthBlocked("M18H2_STAGING_KEYS_NOT_SEGREGATED")
    return ProductionAuthConfig(
        auth_dsn=env["AUTH_DATABASE_URL"],
        verifier_dsn=env["AUTH_VERIFIER_DATABASE_URL"],
    )
