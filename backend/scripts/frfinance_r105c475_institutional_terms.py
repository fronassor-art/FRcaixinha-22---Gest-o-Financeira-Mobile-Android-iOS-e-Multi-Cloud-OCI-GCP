"""R105C475: approved institutional term parameters, source-only.

Pure deterministic preparation: no DB, I/O, clock, provider or authorization.
The timestamp must be obtained by the approved issuer in its transaction;
calling this helper never creates a concession or proves identity.
"""
from datetime import datetime, timezone
from hashlib import sha256
import json
from zoneinfo import ZoneInfo

ZONE = ZoneInfo("America/Belem")
PLAN = "INTERMEDIARIO"
MEMBERS = 50
QUOTAS = 50
WINDOW_START = datetime(2027, 1, 1, tzinfo=ZONE)
WINDOW_END = datetime(2028, 1, 1, tzinfo=ZONE)
DECISION_ID = "R105C475"
# Only the owner's approved parameters, not a signature or a grant token.
def decision_parameters():
    return {
        "decision_id": DECISION_ID,
        "scope": "SINGLE_OFFICIAL_OWNER_TENANT",
        "plan": PLAN,
        "members_limit": MEMBERS,
        "quotas_limit": QUOTAS,
        "window_start": WINDOW_START.isoformat(),
        "window_end_exclusive": WINDOW_END.isoformat(),
        "effective_start": "ACTUAL_RECORDED_CONCESSION_INSTANT",
        "automatic_renewal": False,
        "commercial_payment_required": False,
    }


def decision_digest():
    return sha256(json.dumps(decision_parameters(), sort_keys=True, separators=(",", ":"),
                             ensure_ascii=True).encode("ascii")).hexdigest()


def prepare_terms(*, recorded_at, plan, members_limit, quotas_limit, status):
    """Return exact proposed term, or fail closed; does not authenticate issuer.

    Catalog parameters must match the selected active plan exactly. The
    timestamp is a candidate server observation, never trusted client input.
    The output is not executable authority and must not be used to bypass
    transaction-bound scope, evidence, revocation or commercial exclusion.
    """
    if type(recorded_at) is not datetime or recorded_at.utcoffset() is None:
        raise ValueError("R105C475_TIMESTAMP_REQUIRED")
    if (type(plan) is not str or plan != PLAN or type(status) is not str
            or status != "ACTIVE" or type(members_limit) is not int
            or type(quotas_limit) is not int
            or (members_limit, quotas_limit) != (MEMBERS, QUOTAS)):
        raise ValueError("R105C475_PLAN_CATALOG_MISMATCH")
    actual = recorded_at.astimezone(timezone.utc)
    if not WINDOW_START <= actual < WINDOW_END:
        raise ValueError("R105C475_OUTSIDE_APPROVED_WINDOW")
    return {
        **decision_parameters(),
        "decision_sha256": decision_digest(),
        "valid_from": actual.isoformat(),
        "valid_until": WINDOW_END.astimezone(timezone.utc).isoformat(),
        "concession_authorized": False,
        "production_authorized": False,
    }
