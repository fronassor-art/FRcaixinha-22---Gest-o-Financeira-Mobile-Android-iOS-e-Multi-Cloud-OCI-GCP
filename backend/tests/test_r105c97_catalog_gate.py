from __future__ import annotations

import hashlib
import json

import pytest

from app.m41150_catalog_gate import CatalogRejected, validate_catalog_bytes


def catalog_fixture():
    roles = [
        {"name": name, "login": True, "superuser": False, "bypassrls": False}
        for name in ("frc_ai_app", "frc_ai_auth", "frc_ai_verifier")
    ] + [
        {"name": "frc_ai_owner", "login": True, "superuser": True,
         "bypassrls": True},
        {"name": "frcaixinha_app_role", "login": False, "superuser": False,
         "bypassrls": False},
        {"name": "frcaixinha_auth_role", "login": False, "superuser": False,
         "bypassrls": False},
        {"name": "frcaixinha_verifier_role", "login": False, "superuser": False,
         "bypassrls": False},
        {"name": "frc_ai_v23_owner", "login": False, "superuser": False,
         "bypassrls": False},
    ]
    policies = [
        {"schemaname": "public", "tablename": f"table_{i % 37}",
         "qual": "current_setting('app.current_user_id', true)",
         "with_check": None}
        for i in range(73)
    ] + [
        {"schemaname": "public", "tablename": f"other_{i}",
         "qual": "true", "with_check": None}
        for i in range(39)
    ]
    return {
        "constraints": [], "database": "frcaixinha_aistudio_dev",
        "functions": [{"schema": "public", "name": "rls_is_master",
                       "arguments": "p_user_id uuid", "owner": "frc_ai_owner",
                       "security_definer": True, "acl": ""}],
        "memberships": [{"role": "frcaixinha_app_role", "member": "frc_ai_app"}],
        "policies": policies, "read_only": "on",
        "relations": [
            {"schema": "public", "name": f"table_{i}", "rls": i < 74,
             "force_rls": i < 74} for i in range(76)
        ],
        "roles": roles,
        "schemas": [{"name": "public", "owner": "pg_database_owner", "acl": ""}],
        "session_user": "frc_ai_verifier",
    }


def test_valid_catalog_is_sanitized_but_not_mistaken_for_sql_readiness():
    raw = json.dumps(catalog_fixture(), separators=(",", ":")).encode()
    result = validate_catalog_bytes(raw, expected_sha256=hashlib.sha256(raw).hexdigest())
    summary = result.sanitized_dict()
    assert summary["catalog_structure"] == "VALID"
    assert summary["sql_boundary_candidate"] == "BLOCKED"
    assert "ATTESTATION_SQL_FUNCTIONS_ABSENT" in summary["reasons"]
    assert "FUNCTION_BODY_AND_SECURITY_CONFIG_NOT_EXPORTED" in summary["reasons"]
    assert "database" not in summary and "session_user" not in summary


def test_catalog_checksum_mismatch_is_rejected():
    raw = json.dumps(catalog_fixture()).encode()
    with pytest.raises(CatalogRejected, match="CATALOG_SHA256_MISMATCH"):
        validate_catalog_bytes(raw, expected_sha256="0" * 64)


def test_duplicate_json_keys_and_non_readonly_mode_are_rejected():
    with pytest.raises(CatalogRejected, match="DUPLICATE_JSON_KEY"):
        validate_catalog_bytes(b'{"database":"x","database":"y"}')
    value = catalog_fixture()
    value["read_only"] = "off"
    with pytest.raises(CatalogRejected, match="CATALOG_TARGET_OR_MODE_INVALID"):
        validate_catalog_bytes(json.dumps(value).encode())


def test_superuser_or_bypass_application_role_is_rejected_from_structure():
    value = catalog_fixture()
    value["roles"][0]["bypassrls"] = True
    result = validate_catalog_bytes(json.dumps(value).encode())
    assert result.catalog_structure == "REJECTED"
    assert "APPLICATION_ROLE_PRIVILEGE_DRIFT" in result.reasons


def test_admin_owner_cannot_be_inherited_by_application_role():
    value = catalog_fixture()
    value["memberships"].append({"role": "frc_ai_owner", "member": "frc_ai_app"})
    value["memberships"].append({"role": "frcaixinha_app_role", "member": "frc_ai_owner"})
    result = validate_catalog_bytes(json.dumps(value).encode())
    assert result.catalog_structure == "REJECTED"
    assert "ADMIN_ROLE_INHERITED_BY_OTHER_ROLE" in result.reasons


def test_legacy_guc_policies_are_explicit_blocker_and_counted_by_table():
    value = catalog_fixture()
    value["policies"] = [
        {"schemaname": "public", "tablename": "quotas", "qual":
         "tenant_id=current_setting('app.current_tenant_id',true)", "with_check": None},
        {"schemaname": "public", "tablename": "quotas", "qual": None,
         "with_check": "current_setting('app.current_role',true)='TENANT_ADMIN'"},
    ] + [{"schemaname": "public", "tablename": f"other_{i}",
          "qual": "true", "with_check": None} for i in range(110)]
    result = validate_catalog_bytes(json.dumps(value).encode())
    assert result.guc_policies == 2
    assert result.guc_policy_relations == 1
    assert "LEGACY_GUC_POLICIES_REQUIRE_REPLACEMENT" in result.reasons
