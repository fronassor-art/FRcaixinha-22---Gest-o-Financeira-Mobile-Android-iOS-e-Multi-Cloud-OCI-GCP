"""R105C258: explicit operator-selected consultation-only HTTP perimeter.

This containment never authorizes SQL, authentication, production or financial
writes. Existing route/session/catalog checks remain mandatory.
"""
import re

_MODE = "FRFINANCE_MEMBER_READONLY_PILOT"
_FLAGS = (
    "PIX_REAL", "PAGAMENTOS_REAIS", "ATIVACAO_REAL",
    "FR_FINANCE_REAL_PAYMENTS",
)
# Staging authentication requires these two legacy binary indicators to be
# exactly "0", while the original consultation-only development profile
# uses "OFF". Both are disabled encodings; never accept an enabled value.
_BINARY_FLAGS = ("FR_FINANCE_PIX_REAL", "FR_FINANCE_REAL_USER_ACTIVATION")
_UUID = r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"
_YEAR = r"[0-9]{4}"
_AUTH_GET = frozenset(("/status", "/me", "/contexts", "/sessions"))
_AUTH_POST = frozenset(("/login", "/logout", "/logout-all", "/switch-context"))
_TENANT_GET = tuple(re.compile(p) for p in (
    r"/(?:dashboard|my-contracts|quotas|contributions/v23|loans)",
    r"/contributions/annual-preview/(?:me|admin)",
    r"/cycles/" + _YEAR + r"/(?:member-obligations|member-risk)/me",
    r"/cycles/" + _YEAR + r"/(?:member-obligations|member-risk)/members/" + _UUID,
    r"/cycles/" + _YEAR + r"/financial-integrity/preview",
    r"/financial-automation/capabilities",
    r"/financial-automation/contributions/" + _UUID + r"/quote",
    r"/financial-automation/loans/" + _UUID + r"/installments/" + _UUID + r"/quote",
    r"/financial-automation/loans/" + _UUID + r"/disbursement-preview",
    r"/v23/(?:capabilities|cycles|form-options)",
    r"/v23/cycles/" + _UUID + r"/(?:policy|financial-summary|my-contributions|workspace|form-options|closing-basis|expenses|reserves)",
    r"/v23/cycles/" + _UUID + r"/members/" + _UUID + r"/(?:contribution-position|capital-days-scenario|reconciliation-position|exit-request)",
    r"/v23/manual-receipts/" + _UUID,
))
_TENANT = re.compile(r"/api/v1/tenants/" + _UUID + r"(/.*)")


def pilot_active(env):
    # Unknown nonempty values are contained rather than interpreted as OFF.
    return env.get(_MODE) not in (None, "", "0")


def pilot_configured(env):
    return (
        env.get(_MODE) == "1"
        and env.get("FRFINANCE_MEMBER_READ_CONTRACTS") == "1"
        and env.get("PRODUCTION") == "BLOCKED"
        and env.get("ENVIRONMENT") in ("sandbox-development", "staging", "development")
        and env.get("FRCAIXINHA_TEST_AUTH") in (None, "", "0", "OFF")
        and all(env.get(name) == "OFF" for name in _FLAGS)
        and all(env.get(name) == ("0" if env.get("ENVIRONMENT") == "staging" else "OFF")
                for name in _BINARY_FLAGS)
    )


def pilot_request_allowed(method, path, env):
    if not pilot_active(env):
        return True
    # The public status endpoint is not an authorization/attestation.
    if method in ("GET", "HEAD") and path == "/api/health":
        return True
    if not pilot_configured(env):
        return False
    if path.startswith("/api/v1/auth/"):
        tail = path[len("/api/v1/auth"):]
        return ((method == "GET" and tail in _AUTH_GET)
                or (method == "POST" and (tail in _AUTH_POST
                    or re.fullmatch(r"/sessions/" + _UUID + r"/revoke", tail) is not None)))
    match = _TENANT.fullmatch(path)
    if match is None:
        return False
    tail = match.group(1)
    if method == "POST":
        return tail == "/loans/simulate"
    return method == "GET" and any(p.fullmatch(tail) for p in _TENANT_GET)
