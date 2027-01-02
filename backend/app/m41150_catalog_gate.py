"""R105C97 read-only catalog validator for SQL-boundary preparation.

This module consumes a private, read-only PostgreSQL catalog export. It emits
only aggregate evidence and reason codes. A structurally valid catalog is not
an authorization to install a SQL boundary: function source, ACL/search_path
proof and issuer custody must also be independently available.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from typing import Any

MAX_CATALOG_BYTES = 2_000_000
DATABASE_NAME = "frcaixinha_aistudio_dev"
REQUIRED_ROOT_KEYS = frozenset({
    "constraints", "database", "functions", "memberships", "policies",
    "read_only", "relations", "roles", "schemas", "session_user",
})
APPLICATION_ROLES = frozenset({"frc_ai_app", "frc_ai_auth", "frc_ai_verifier"})
ADMIN_ROLE = "frc_ai_owner"
APP_GROUP = "frcaixinha_app_role"
REQUIRED_ATTESTATION_FUNCTIONS = frozenset({
    "m41050.current_claims_v4",
    "m41050.read_target_challenge",
})


class CatalogRejected(ValueError):
    """Constant error without serialized catalog values."""


@dataclass(frozen=True)
class CatalogGateResult:
    catalog_sha256: str
    catalog_structure: str
    sql_boundary_candidate: str
    reasons: tuple[str, ...]
    roles: int
    relations: int
    rls_relations: int
    force_rls_relations: int
    policies: int
    guc_policies: int
    guc_policy_relations: int

    def sanitized_dict(self) -> dict[str, Any]:
        """Return only aggregate counts, a file digest and fixed reason codes."""
        return {
            "catalog_sha256": self.catalog_sha256,
            "catalog_structure": self.catalog_structure,
            "sql_boundary_candidate": self.sql_boundary_candidate,
            "reasons": list(self.reasons),
            "roles": self.roles,
            "relations": self.relations,
            "rls_relations": self.rls_relations,
            "force_rls_relations": self.force_rls_relations,
            "policies": self.policies,
            "guc_policies": self.guc_policies,
            "guc_policy_relations": self.guc_policy_relations,
        }


def _unique_object(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise CatalogRejected("DUPLICATE_JSON_KEY")
        out[key] = value
    return out


def _decode_catalog(raw: bytes) -> dict[str, Any]:
    if type(raw) is not bytes or not 0 < len(raw) <= MAX_CATALOG_BYTES:
        raise CatalogRejected("CATALOG_SIZE_INVALID")
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
    except CatalogRejected:
        raise
    except (UnicodeError, ValueError, TypeError):
        raise CatalogRejected("CATALOG_JSON_INVALID") from None
    if type(value) is not dict or set(value) != REQUIRED_ROOT_KEYS:
        raise CatalogRejected("CATALOG_SCHEMA_INVALID")
    if (value.get("database") != DATABASE_NAME or value.get("read_only") != "on"
            or type(value.get("session_user")) is not str):
        raise CatalogRejected("CATALOG_TARGET_OR_MODE_INVALID")
    for key in ("roles", "schemas", "policies", "functions", "relations",
                "constraints", "memberships"):
        if type(value.get(key)) is not list:
            raise CatalogRejected("CATALOG_SECTION_INVALID")
    return value


def _role_index(catalog: dict[str, Any]) -> dict[str, dict[str, Any]]:
    roles = catalog["roles"]
    if any(type(item) is not dict or type(item.get("name")) is not str for item in roles):
        raise CatalogRejected("ROLE_ENTRY_INVALID")
    index = {item["name"]: item for item in roles}
    if len(index) != len(roles):
        raise CatalogRejected("DUPLICATE_ROLE")
    if not APPLICATION_ROLES | {ADMIN_ROLE} <= index.keys():
        raise CatalogRejected("REQUIRED_ROLE_MISSING")
    return index


def _role_reasons(catalog: dict[str, Any]) -> list[str]:
    roles = _role_index(catalog)
    reasons: list[str] = []
    for name in APPLICATION_ROLES:
        role = roles[name]
        if (role.get("superuser") is not False or role.get("bypassrls") is not False):
            reasons.append("APPLICATION_ROLE_PRIVILEGE_DRIFT")
    members = catalog["memberships"]
    if any(type(row) is not dict for row in members):
        raise CatalogRejected("ROLE_MEMBERSHIP_ENTRY_INVALID")
    app_memberships = [row for row in members if row.get("member") == "frc_ai_app"]
    if len(app_memberships) != 1 or app_memberships[0].get("role") != APP_GROUP:
        reasons.append("APPLICATION_ROLE_MEMBERSHIP_DRIFT")
    if any(row.get("role") == ADMIN_ROLE for row in members):
        reasons.append("ADMIN_ROLE_INHERITED_BY_OTHER_ROLE")
    if any(row.get("member") == ADMIN_ROLE and row.get("role") in {APP_GROUP, "frcaixinha_auth_role", "frcaixinha_verifier_role"} for row in members):
        reasons.append("ADMIN_ROLE_MEMBER_OF_APPLICATION_GROUP")
    return reasons


def _catalog_summary(catalog: dict[str, Any], digest: str) -> CatalogGateResult:
    roles = _role_index(catalog)
    relations = catalog["relations"]
    policies = catalog["policies"]
    functions = catalog["functions"]
    if any(type(item) is not dict for item in relations + policies + functions):
        raise CatalogRejected("CATALOG_OBJECT_ENTRY_INVALID")

    rls_relations = [item for item in relations if item.get("rls") is True]
    forced = [item for item in rls_relations if item.get("force_rls") is True]
    guc_policies = [
        item for item in policies
        if "app.current_" in ((item.get("qual") or "") + (item.get("with_check") or ""))
    ]
    guc_relation_count = len({
        (item.get("schemaname"), item.get("tablename")) for item in guc_policies
    })
    reasons = _role_reasons(catalog)

    # The exported function inventory has no bodies or proconfig/search_path
    # metadata. The catalog also confirms the M41050/M41630 functions are
    # absent; neither a migration nor FastAPI provider can be safely inferred.
    function_names = {item.get("schema", "public") + "." + item.get("name", "")
                      for item in functions}
    if not REQUIRED_ATTESTATION_FUNCTIONS <= function_names:
        reasons.append("ATTESTATION_SQL_FUNCTIONS_ABSENT")
    if any("definition" not in item or "proconfig" not in item for item in functions):
        reasons.append("FUNCTION_BODY_AND_SECURITY_CONFIG_NOT_EXPORTED")

    structure_ok = (
        len(roles) == 8 and len(relations) == 76 and len(rls_relations) == 74
        and len(forced) == 74 and len(policies) == 112
        and len(guc_policies) == 73 and guc_relation_count == 37
        and "ADMIN_ROLE_INHERITED_BY_OTHER_ROLE" not in reasons
        and "ADMIN_ROLE_MEMBER_OF_APPLICATION_GROUP" not in reasons
        and not any(code.endswith("DRIFT") or code.endswith("ENABLED")
                    or code.endswith("INVALID") for code in reasons)
    )
    if len(guc_policies) != 0:
        reasons.append("LEGACY_GUC_POLICIES_REQUIRE_REPLACEMENT")
    reasons = sorted(set(reasons))
    candidate_ready = not reasons
    return CatalogGateResult(
        catalog_sha256=digest,
        catalog_structure="VALID" if structure_ok else "REJECTED",
        sql_boundary_candidate="READY_FOR_REVIEW" if candidate_ready else "BLOCKED",
        reasons=tuple(reasons),
        roles=len(roles), relations=len(relations),
        rls_relations=len(rls_relations), force_rls_relations=len(forced),
        policies=len(policies), guc_policies=len(guc_policies),
        guc_policy_relations=guc_relation_count,
    )


def validate_catalog_bytes(raw: bytes, *, expected_sha256: str | None = None) -> CatalogGateResult:
    digest = hashlib.sha256(raw).hexdigest()
    if expected_sha256 is not None and (
        type(expected_sha256) is not str or len(expected_sha256) != 64
        or any(char not in "0123456789abcdef" for char in expected_sha256)
        or digest != expected_sha256
    ):
        raise CatalogRejected("CATALOG_SHA256_MISMATCH")
    catalog = _decode_catalog(raw)
    return _catalog_summary(catalog, digest)


def validate_catalog_file(path: str | Path, *, expected_sha256: str | None = None) -> CatalogGateResult:
    try:
        raw = Path(path).read_bytes()
    except OSError:
        raise CatalogRejected("CATALOG_UNAVAILABLE") from None
    return validate_catalog_bytes(raw, expected_sha256=expected_sha256)
