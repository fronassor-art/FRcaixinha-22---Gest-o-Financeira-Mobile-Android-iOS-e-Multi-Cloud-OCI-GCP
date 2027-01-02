"""R105C372: review-only noncommercial authorization candidate.

No I/O, DB connection, signature/permit issuance, runtime integration or
executor. A caller must independently establish trusted custody and the
transactional facts before a future executor can use this decision contract.
A digest is a content binding, NOT proof of authority by itself.
"""
import datetime as dt
import hashlib
import hmac
import json
from uuid import UUID

RELEASE = "R105C372"
MAX_SECONDS = 7200
ACTIONS = {
    "DRAFT": ("ACTIVATE_DRAFT",),
    "CYCLE": ("ACCEPT_CONTRACT_B", "OPEN_MANUAL_CYCLE"),
    "ADMISSION": ("INVITE_CYCLE_MEMBER", "ACCEPT_POLICY", "ADMIT_MEMBER"),
}
POLICY = {"mode": "MANUAL", "quota_cents": 15000, "admin_bps": 1500,
          "member_bps": 8500, "late_days": 90, "late_competences": 3,
          "quotas": 1}
FLAGS = {"production": "BLOCKED", "pix": "OFF", "payments": "OFF",
         "activation_real": "OFF", "communications": "OFF"}

class Denied(ValueError):
    pass

def need(condition):
    if not condition:
        raise Denied("HOMOLOGATION_SCOPE_DENIED")

def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True,
                      separators=(",", ":"), allow_nan=False)

def digest(value):
    return hashlib.sha256(canonical(value).encode("ascii")).hexdigest()

def fields(value, keys):
    need(type(value) is dict and set(value) == set(keys.split()))

def uuid(value):
    need(type(value) is str)
    try:
        parsed = UUID(value)
    except ValueError:
        raise Denied("HOMOLOGATION_SCOPE_DENIED") from None
    need(parsed.int != 0 and str(parsed) == value)
    return value

def sha(value):
    need(type(value) is str and len(value) == 64
         and all(c in "0123456789abcdef" for c in value))
    return value

def identical(a, b):
    return canonical(a) == canonical(b)

def validate(scope):
    fields(scope, "release stage permit official tenant admin reviewer member cycle "
           "invitation acceptance membership contract_b contract_b_sha256 calendar policy_hash "
           "baseline_sha256 draft_sha256 not_before expires_at policy actions")
    need(scope["release"] == RELEASE and scope["stage"] in ACTIONS)
    stage = scope["stage"]
    ids = [uuid(scope[k]) for k in ("permit", "official", "tenant", "admin", "reviewer", "invitation", "acceptance")]
    if stage == "ADMISSION":
        ids.extend(uuid(scope[k]) for k in ("member", "cycle", "membership"))
        sha(scope["policy_hash"])
    else:
        need(scope["member"] is None and scope["cycle"] is None and scope["membership"] is None and scope["policy_hash"] is None)
    if stage == "DRAFT":
        need(scope["contract_b"] is None and scope["contract_b_sha256"] is None
             and scope["calendar"] is None)
    else:
        ids.append(uuid(scope["contract_b"]))
        sha(scope["contract_b_sha256"])
        fields(scope["calendar"], "start first_due last_due closing")
        year = dt.date.fromisoformat(scope["calendar"]["start"]).year
        need(2027 <= year <= 2099 and identical(scope["calendar"], {
            "start": f"{year}-01-10", "first_due": f"{year}-01-10",
            "last_due": f"{year}-12-10", "closing": f"{year}-12-20"}))
    need(len(ids) == len(set(ids)))
    sha(scope["baseline_sha256"])
    sha(scope["draft_sha256"])
    start, end = scope["not_before"], scope["expires_at"]
    need(type(start) is int and type(end) is int and 0 <= start < end
         and end-start <= MAX_SECONDS)
    need(identical(scope["policy"], POLICY))
    actions = scope["actions"]
    need(type(actions) is list and len(actions) == len(ACTIONS[stage]))
    for action, name in zip(actions, ACTIONS[stage]):
        fields(action, "name request_id payload_sha256")
        need(action["name"] == name)
        ids.append(uuid(action["request_id"]))
        sha(action["payload_sha256"])
    need(len(ids) == len(set(ids)))
    return scope

def review(scope, *, approved_digest, facts, request, now):
    """Return review-only decision; never grant a role or change tenant state.

    Facts must come from a trusted future adapter in the same locked
    transaction, NOT from an HTTP request. History is an ordered sequence
    of completed, independently verified steps of this permit.
    """
    try:
        validate(scope)
        need(hmac.compare_digest(sha(approved_digest), digest(scope)))
        need(type(now) is int and scope["not_before"] <= now < scope["expires_at"])
        fields(facts, "official tenant admin reviewer member cycle baseline_sha256 draft_sha256 "
                "invitation acceptance membership contract_b contract_b_sha256 calendar policy_hash "
               "flags revoked canonical_identity_proof commercial_rows official_unchanged "
               "tenant_state admin_contract_b member_contract_b member_verified "
               "cycle_count cycle_mode invite_verified consent_verified completed "
               "synthetic_identities external_links member_count existing_obligations")
        for key in ("official", "tenant", "admin", "reviewer", "member", "cycle",
                    "baseline_sha256", "draft_sha256", "invitation", "acceptance", "membership",
                    "contract_b", "contract_b_sha256", "calendar", "policy_hash"):
            need(facts[key] == scope[key])
        need(identical(facts["flags"], FLAGS) and facts["revoked"] is False
             and facts["canonical_identity_proof"] is True
             and facts["official_unchanged"] is True
             and facts["synthetic_identities"] is True
             and all(type(facts[key]) is int and facts[key] == 0 for key in
                     ("commercial_rows", "external_links", "existing_obligations"))
             and type(facts["member_count"]) is int
             and facts["member_count"] == (2 if scope["stage"] == "ADMISSION" else 1))
        for key in ("admin_contract_b", "member_contract_b", "member_verified", "invite_verified", "consent_verified"):
            need(type(facts[key]) is bool)
        stage = scope["stage"]
        if stage == "DRAFT":
            need(facts["tenant_state"] == "RASCUNHO_INATIVO"
                 and type(facts["cycle_count"]) is int and facts["cycle_count"] == 0
                 and facts["cycle_mode"] is None)
        elif stage == "CYCLE":
            need(facts["tenant_state"] == "ATIVO"
                 and type(facts["cycle_count"]) is int and facts["cycle_count"] == 0
                 and facts["cycle_mode"] is None)
        else:
            need(facts["tenant_state"] == "ATIVO"
                 and type(facts["cycle_count"]) is int and facts["cycle_count"] == 1
                 and facts["cycle_mode"] == "MANUAL" and facts["admin_contract_b"] is True
                 and facts["member_contract_b"] is True and facts["member_verified"] is True)
        fields(request, "tenant actor name request_id payload")
        need(request["tenant"] == scope["tenant"])
        completed = facts["completed"]
        actions = scope["actions"]
        need(type(completed) is list and len(completed) < len(actions)
             and identical(completed, actions[:len(completed)]))
        expected = actions[len(completed)]
        need(request["name"] == expected["name"]
             and request["request_id"] == expected["request_id"]
             and hmac.compare_digest(digest(request["payload"]), expected["payload_sha256"]))
        name = expected["name"]
        need(request["actor"] == (scope["member"] if name == "ACCEPT_POLICY" else scope["admin"]))
        if name == "OPEN_MANUAL_CYCLE":
            need(facts["admin_contract_b"] is True
                 and identical(request["payload"], {"policy": POLICY, "calendar": scope["calendar"],
                    "contract_b": scope["contract_b"], "contract_b_sha256": scope["contract_b_sha256"]}))
        elif name in ("INVITE_CYCLE_MEMBER", "ACCEPT_POLICY", "ADMIT_MEMBER"):
            if name != "INVITE_CYCLE_MEMBER":
                need(facts["invite_verified"] is True)
            if name == "ADMIT_MEMBER":
                need(facts["consent_verified"] is True)
            need(identical(request["payload"], {"cycle": scope["cycle"],
                    "member": scope["member"], "membership": scope["membership"], "quotas": 1,
                    "joined": scope["calendar"]["first_due"], "policy_hash": scope["policy_hash"],
                    "contract_b": scope["contract_b"], "contract_b_sha256": scope["contract_b_sha256"]}))
        elif name == "ACCEPT_CONTRACT_B":
            need(identical(request["payload"], {"contract_b": scope["contract_b"],
                    "contract_b_sha256": scope["contract_b_sha256"]}))
        elif name == "ACTIVATE_DRAFT":
            need(identical(request["payload"], {}))
        else:
            raise Denied("HOMOLOGATION_SCOPE_DENIED")
        return {"status": "REVIEW_ONLY_MATCH", "release": RELEASE,
                "action": name, "permit": scope["permit"],
                "request_id": expected["request_id"], "scope_sha256": digest(scope),
                "runtime_authorized": False, "commercial_license": "UNCHANGED"}
    except (ValueError, TypeError, KeyError, UnicodeError, RecursionError):
        raise Denied("HOMOLOGATION_SCOPE_DENIED") from None
