import hashlib

import pytest

from backend.app import v23_read_boundary as boundary
from backend.app.v23_sql_contract import PRODUCT_SQL
from backend.app.v23_transaction import V23_READ_STATEMENTS


def _rows(definitions):
    rows = []
    for signature, body in definitions.items():
        invoker = signature in boundary._INVOKER_FUNCTIONS
        rows.append({
            "signature": "public." + signature,
            "definition": body,
            "owner_name": "frc_ai_owner" if invoker else "frc_ai_v23_owner",
            "security_definer": not invoker,
            "function_config": ["search_path=pg_catalog, pg_temp"],
            "app_execute": signature in boundary.READ_EXECUTE,
            "public_execute": False,
            "v23_owner_execute": not invoker,
            "owner_can_login": False,
            "owner_superuser": False,
            "owner_bypassrls": False,
        })
    return rows


def test_r105c98_deployed_function_set_is_pinned_and_matches_routes():
    assert len(boundary.EXPECTED_V23_DEFINITIONS) == 49
    assert len(set(boundary.EXPECTED_V23_DEFINITIONS.values())) == 49
    assert boundary.READ_EXECUTE <= (boundary.EXPECTED_V23_DEFINITIONS.keys() | boundary.DASHBOARD_DEFINITIONS)
    route_functions = {
        signature for signature in boundary.READ_EXECUTE
        if any(f"public.{signature.split('(', 1)[0]}(" in sql for sql in PRODUCT_SQL)
    }
    assert route_functions == boundary.READ_EXECUTE
    # One form-options function has two explicit call signatures.
    assert len(V23_READ_STATEMENTS) == 16
    assert all(statement in PRODUCT_SQL for statement in V23_READ_STATEMENTS)


def test_read_catalog_attestation_accepts_exact_reviewed_metadata(monkeypatch):
    definitions = {
        "fr_v23_read_policy(text,uuid,uuid)": "reviewed read body",
        "fr_v23_actor(text,uuid,boolean)": "reviewed auth helper",
    }
    monkeypatch.setattr(boundary, "EXPECTED_V23_DEFINITIONS", {
        key: hashlib.sha256(body.encode()).hexdigest()
        for key, body in definitions.items()
    })
    monkeypatch.setattr(boundary, "READ_EXECUTE", frozenset({next(iter(definitions))}))
    monkeypatch.setattr(boundary, "_INVOKER_FUNCTIONS", frozenset())
    boundary.verify_v23_catalog_rows(_rows(definitions))


@pytest.mark.parametrize("mutation", [
    "body", "missing", "extra", "duplicate", "owner", "definer",
    "search_path", "grant", "public_grant", "owner_privilege_missing", "owner_login", "owner_superuser", "owner_bypassrls",
])
def test_read_catalog_attestation_rejects_drift_or_unsafe_metadata(monkeypatch, mutation):
    definitions = {
        "fr_v23_read_policy(text,uuid,uuid)": "reviewed read body",
        "fr_v23_actor(text,uuid,boolean)": "reviewed auth helper",
    }
    monkeypatch.setattr(boundary, "EXPECTED_V23_DEFINITIONS", {
        key: hashlib.sha256(body.encode()).hexdigest()
        for key, body in definitions.items()
    })
    monkeypatch.setattr(boundary, "READ_EXECUTE", frozenset({next(iter(definitions))}))
    monkeypatch.setattr(boundary, "_INVOKER_FUNCTIONS", frozenset())
    rows = _rows(definitions)
    if mutation == "body":
        rows[0]["definition"] += " changed"
    elif mutation == "missing":
        rows.pop()
    elif mutation == "extra":
        rows.append(dict(rows[0], signature="fr_v23_unreviewed()"))
    elif mutation == "duplicate":
        rows.append(dict(rows[0]))
    elif mutation == "owner":
        rows[0]["owner_name"] = "frc_ai_owner"
    elif mutation == "definer":
        rows[0]["security_definer"] = False
    elif mutation == "search_path":
        rows[0]["function_config"] = ["search_path=public, pg_temp"]
    elif mutation == "grant":
        rows[1]["app_execute"] = True
    elif mutation == "public_grant":
        rows[0]["public_execute"] = True
    elif mutation == "owner_privilege_missing":
        rows[0]["v23_owner_execute"] = False
    elif mutation == "owner_login":
        rows[0]["owner_can_login"] = True
    elif mutation == "owner_superuser":
        rows[0]["owner_superuser"] = True
    elif mutation == "owner_bypassrls":
        rows[0]["owner_bypassrls"] = True
    with pytest.raises(boundary.V23ReadAttestationError):
        boundary.verify_v23_catalog_rows(rows)


def test_catalog_signature_normalization_accepts_oidvectortypes_spacing():
    assert boundary.normalize_signature("public.fr_v23_read_policy(text, uuid, uuid)") == \
        "fr_v23_read_policy(text,uuid,uuid)"


def _relation_rows():
    return [{
        "schema_name": "public", "relation_name": name, "relkind": "r",
        "owner_name": "frc_ai_owner", "rls": True, "force_rls": True,
        "app_table_privileges": [], "app_column_privilege": False,
        "public_privilege": False, "v23_owner_select": True,
        "v23_owner_select_policy": True,
        "v23_owner_no_restrictive_filter": True,
    } for name in boundary.EXPECTED_V23_READ_RELATIONS]


def test_relation_boundary_accepts_exact_read_custody():
    rows = _relation_rows()
    boundary.verify_v23_relation_rows(rows, boundary.EXPECTED_V23_READ_RELATIONS)


@pytest.mark.parametrize("field,value", [
    ("app_table_privileges", ["SELECT"]),
    ("app_table_privileges", ["UPDATE"]),
    ("app_column_privilege", True),
    ("public_privilege", True),
    ("rls", False),
    ("force_rls", False),
    ("owner_name", "frc_ai_v23_owner"),
    ("v23_owner_select", False),
    ("v23_owner_select_policy", False),
    ("v23_owner_no_restrictive_filter", False),
])
def test_relation_boundary_rejects_effective_acl_or_rls_drift(field, value):
    rows = _relation_rows()
    rows[0][field] = value
    with pytest.raises(boundary.V23ReadAttestationError):
        boundary.verify_v23_relation_rows(rows, boundary.EXPECTED_V23_READ_RELATIONS)


def test_relation_boundary_rejects_missing_relation_and_unpinned_dependency():
    rows = _relation_rows()
    rows.pop()
    with pytest.raises(boundary.V23ReadAttestationError):
        boundary.verify_v23_relation_rows(rows, boundary.EXPECTED_V23_READ_RELATIONS)
    with pytest.raises(boundary.V23ReadAttestationError):
        boundary.verify_v23_relation_rows(_relation_rows(),
            boundary.EXPECTED_V23_READ_RELATIONS | {"unexpected_relation"})


def test_static_dependency_scan_rejects_guc_and_unqualified_relation_refs():
    definitions = [{"signature": signature, "definition": "SELECT 1"}
                   for signature in (set(boundary.EXPECTED_V23_DEFINITIONS) | set(boundary.DASHBOARD_DEFINITIONS))]
    root = next(x for x in definitions if x["signature"] == next(iter(boundary.READ_EXECUTE)))
    root["definition"] = "SELECT current_setting('app.tenant_id')"
    with pytest.raises(boundary.V23ReadAttestationError):
        boundary._read_relation_references(definitions, boundary.EXPECTED_V23_READ_RELATIONS)
    root["definition"] = "SELECT * FROM public.special_credit_audit"
    with pytest.raises(boundary.V23ReadAttestationError):
        boundary._read_relation_references(definitions, boundary.EXPECTED_V23_READ_RELATIONS | {"special_credit_audit"})


def _digest_rows():
    return [{
        "signature": signature,
        "definition": "reviewed " + signature,
        "schema_name": "public",
        "owner_name": "frc_ai_owner",
        "security_definer": False,
        "function_config": [],
        "app_execute": True,
        "public_execute": True,
        "extension_name": "pgcrypto",
        "language_name": "c",
    } for signature in boundary.EXPECTED_PGCRYPTO_DIGEST]


def test_transitive_pgcrypto_helper_requires_exact_extension_metadata(monkeypatch):
    rows = _digest_rows()
    monkeypatch.setattr(boundary, "EXPECTED_PGCRYPTO_DIGEST", {
        row["signature"]: hashlib.sha256(row["definition"].encode()).hexdigest()
        for row in rows
    })
    boundary.verify_pgcrypto_digest_rows(rows)
    for field, value in (
        ("definition", "changed"),
        ("owner_name", "frc_ai_app"),
        ("security_definer", True),
        ("function_config", ["search_path=public"]),
        ("app_execute", False),
        ("public_execute", False),
        ("extension_name", None),
        ("language_name", "plpgsql"),
    ):
        changed = [dict(row) for row in rows]
        changed[0][field] = value
        with pytest.raises(boundary.V23ReadAttestationError):
            boundary.verify_pgcrypto_digest_rows(changed)


def test_static_dependency_scan_rejects_unreviewed_public_callable():
    definitions = [{"signature": signature, "definition": "SELECT 1"}
                   for signature in (set(boundary.EXPECTED_V23_DEFINITIONS) | set(boundary.DASHBOARD_DEFINITIONS))]
    root = next(x for x in definitions if x["signature"] == next(iter(boundary.READ_EXECUTE)))
    root["definition"] = "SELECT public.rls_is_master()"
    with pytest.raises(boundary.V23ReadAttestationError):
        boundary._read_relation_references(definitions, boundary.EXPECTED_V23_READ_RELATIONS)

def test_disposable_pg18_ci_accepts_only_two_explicit_invoker_owner_grants(monkeypatch):
    definitions = {
        "fr_v23_admit_internal(uuid,uuid,uuid,uuid,date,integer)": "admit helper",
        "fr_v23_capacity_usage(uuid)": "capacity helper",
        "fr_v23_read_policy(text,uuid,uuid)": "read function",
        "fr_v23_approval_source_version()": "source helper",
    }
    monkeypatch.setattr(boundary, "EXPECTED_V23_DEFINITIONS", {
        key: hashlib.sha256(body.encode()).hexdigest() for key, body in definitions.items()
    })
    monkeypatch.setattr(boundary, "READ_EXECUTE", frozenset({"fr_v23_read_policy(text,uuid,uuid)"}))
    monkeypatch.setattr(boundary, "_INVOKER_FUNCTIONS", frozenset({
        "fr_v23_admit_internal(uuid,uuid,uuid,uuid,date,integer)",
        "fr_v23_capacity_usage(uuid)",
        "fr_v23_approval_source_version()",
    }))
    rows = _rows(definitions)
    rows[2]["owner_name"] = boundary._CI_OWNER_NAME
    for row in rows:
        if row["signature"].removeprefix("public.") in boundary._CI_OWNER_EXECUTE:
            row["v23_owner_execute"] = True
    boundary.verify_v23_catalog_rows(
        rows, owner_name=boundary._CI_OWNER_NAME, disposable_ci=True
    )
    with pytest.raises(boundary.V23ReadAttestationError):
        boundary.verify_v23_catalog_rows(rows)
    rows[3]["v23_owner_execute"] = True
    with pytest.raises(boundary.V23ReadAttestationError):
        boundary.verify_v23_catalog_rows(
            rows, owner_name=boundary._CI_OWNER_NAME, disposable_ci=True
        )
    with pytest.raises(boundary.V23ReadAttestationError):
        boundary.verify_v23_catalog_rows(
            rows, owner_name="unexpected_ci_owner", disposable_ci=True
        )

def test_oracle_catalog_rejects_ci_only_invoker_owner_grant(monkeypatch):
    signature = "fr_v23_approval_source_version()"
    definition = "reviewed Oracle invoker helper"
    monkeypatch.setattr(boundary, "EXPECTED_V23_DEFINITIONS", {signature: hashlib.sha256(definition.encode()).hexdigest()})
    monkeypatch.setattr(boundary, "READ_EXECUTE", frozenset())
    monkeypatch.setattr(boundary, "_INVOKER_FUNCTIONS", frozenset({signature}))
    rows = _rows({signature: definition})
    boundary.verify_v23_catalog_rows(rows)
    rows[0]["v23_owner_execute"] = True
    with pytest.raises(boundary.V23ReadAttestationError):
        boundary.verify_v23_catalog_rows(rows)


def test_relation_boundary_orders_null_and_column_keys_without_type_error():
    rows = _relation_rows()
    rows.extend([
        {**rows[0], "relation_name": "fixture_extra_null_column"},
        {**rows[0], "relation_name": "fixture_extra_named_column"},
    ])
    boundary.verify_v23_relation_rows(rows, boundary.EXPECTED_V23_READ_RELATIONS)


def test_relation_boundary_rejects_expected_relation_with_missing_rls():
    rows = _relation_rows()
    rows[0]["rls"] = False
    with pytest.raises(boundary.V23ReadAttestationError):
        boundary.verify_v23_relation_rows(rows, boundary.EXPECTED_V23_READ_RELATIONS)


def _r105c129_predecessor_body_from_rollback():
    from pathlib import Path
    text = Path("backend/migrations/candidates/r105c157_v23_readonly_auth_rollback.sql").read_text()
    start = text.index("CREATE OR REPLACE FUNCTION public.fr_v23_actor(")
    end = text.index("$function$;", start) + len("$function$;")
    return text[start:end]


def _r105c129_attestation_rows(monkeypatch, actor_body, *, owner_name="frc_ai_v23_owner", disposable_ci=False):
    definitions = {"fr_v23_read_policy(text,uuid,uuid)": "reviewed read body", boundary._R105C129_ACTOR_SIGNATURE: actor_body}
    monkeypatch.setattr(boundary, "EXPECTED_V23_DEFINITIONS", {
        "fr_v23_read_policy(text,uuid,uuid)": hashlib.sha256(b"reviewed read body").hexdigest(),
        boundary._R105C129_ACTOR_SIGNATURE: hashlib.sha256(actor_body.encode("utf-8")).hexdigest(),
    })
    monkeypatch.setattr(boundary, "READ_EXECUTE", frozenset({"fr_v23_read_policy(text,uuid,uuid)"}))
    monkeypatch.setattr(boundary, "_INVOKER_FUNCTIONS", frozenset())
    rows = _rows(definitions)
    if disposable_ci:
        for row in rows:
            row["owner_name"] = owner_name
    return rows


def test_r105c129_pg_get_functiondef_digest_is_pinned_separately_from_raw_ddl():
    body = _r105c129_actor_body_from_fixture()
    raw_migration_ddl_sha256 = hashlib.sha256(body.encode("utf-8")).hexdigest()
    expected_pg_get_functiondef_sha256 = "a2e1b0e63ede8d93c15df7be99d6af9de397e665cb41325891b94a24bc383d61"
    assert raw_migration_ddl_sha256 == "ac8e10b54224f89ea45f7caa6bad36117b421756249da0600a433a56cbada721"
    assert raw_migration_ddl_sha256 != expected_pg_get_functiondef_sha256
    assert boundary.EXPECTED_R105C129_ACTOR_SOURCE_SHA256 == expected_pg_get_functiondef_sha256
    assert boundary.EXPECTED_R105C129_ACTOR_OPERATIONAL_SHA256 == expected_pg_get_functiondef_sha256
    assert "d6269f4732fce1b70857fbef299070f7650e537da35d3dd182892e45812b9695" not in {
        boundary.EXPECTED_R105C129_ACTOR_SOURCE_SHA256, boundary.EXPECTED_R105C129_ACTOR_OPERATIONAL_SHA256
    }
    assert boundary.EXPECTED_V23_DEFINITIONS[boundary._R105C129_ACTOR_SIGNATURE] == (
        "f714bbf0a96e356162c49d11c35da847ed62015c402263548b0724160d60fc8c"
    )


def test_r105c129_raw_ddl_and_old_successor_pin_are_rejected(monkeypatch):
    body = _r105c129_actor_body_from_fixture()
    definitions = {"fr_v23_read_policy(text,uuid,uuid)": "reviewed read body", boundary._R105C129_ACTOR_SIGNATURE: body}
    monkeypatch.setattr(boundary, "EXPECTED_V23_DEFINITIONS", {
        "fr_v23_read_policy(text,uuid,uuid)": hashlib.sha256(b"reviewed read body").hexdigest(),
        boundary._R105C129_ACTOR_SIGNATURE: "f714bbf0a96e356162c49d11c35da847ed62015c402263548b0724160d60fc8c",
    })
    monkeypatch.setattr(boundary, "READ_EXECUTE", frozenset({"fr_v23_read_policy(text,uuid,uuid)"}))
    monkeypatch.setattr(boundary, "_INVOKER_FUNCTIONS", frozenset())
    with pytest.raises(boundary.V23ReadAttestationError):
        boundary.verify_v23_catalog_rows(_rows(definitions), owner_name="frc_ai_v23_owner", disposable_ci=False)



def test_r105c129_raw_ddl_is_not_misrepresented_as_pg_get_functiondef():
    # M42800 supplies pg_get_functiondef() rows from PostgreSQL 18 and runs the
    # actual verifier; this source-blob fixture intentionally is not that value.
    body = _r105c129_actor_body_from_fixture()
    assert hashlib.sha256(body.encode("utf-8")).hexdigest() != boundary.EXPECTED_R105C129_ACTOR_OPERATIONAL_SHA256


@pytest.mark.parametrize("mutation", ["altered_body", "wrong_owner", "wrong_ci_owner", "crossed_operational_to_ci", "crossed_ci_to_operational", "public_execute", "owner_execute_missing"] )
def test_r105c129_rejects_predecessor_profile_owner_and_acl_drift(monkeypatch, mutation):
    body = _r105c129_predecessor_body_from_rollback()
    assert boundary.EXPECTED_V23_DEFINITIONS[boundary._R105C129_ACTOR_SIGNATURE] == "f714bbf0a96e356162c49d11c35da847ed62015c402263548b0724160d60fc8c"
    rows = _r105c129_attestation_rows(monkeypatch, body)
    actor = next(row for row in rows if row["signature"].endswith(boundary._R105C129_ACTOR_SIGNATURE))
    owner_name, disposable_ci = "frc_ai_v23_owner", False
    if mutation == "altered_body":
        actor["definition"] += " -- altered"
    elif mutation == "wrong_owner":
        actor["owner_name"] = "frc_ai_owner"
    elif mutation == "wrong_ci_owner":
        owner_name, disposable_ci = boundary._CI_OWNER_NAME, True
    elif mutation == "crossed_operational_to_ci":
        owner_name, disposable_ci = "frc_ai_v23_owner", True
    elif mutation == "crossed_ci_to_operational":
        owner_name = "frc_ai_v23_owner"
        for row in rows:
            row["owner_name"] = boundary._CI_OWNER_NAME
    elif mutation == "public_execute":
        actor["public_execute"] = True
    elif mutation == "owner_execute_missing":
        actor["v23_owner_execute"] = False
    with pytest.raises(boundary.V23ReadAttestationError):
        boundary.verify_v23_catalog_rows(rows, owner_name=owner_name, disposable_ci=disposable_ci)


def _r105c129_actor_body_from_fixture():
    from pathlib import Path
    text = Path("backend/migrations/candidates/r105c157_v23_readonly_auth_operational.sql").read_text()
    start = text.index("CREATE OR REPLACE FUNCTION public.fr_v23_actor(")
    end = text.index("$function$;", start) + len("$function$;")
    return text[start:end]


def test_r105c173_dashboard_definition_is_source_pinned_and_metadata_attested(monkeypatch):
    dashboard = boundary.DASHBOARD_SIGNATURE
    definitions = {
        "fr_v23_actor(text,uuid,boolean)": "reviewed actor",
        dashboard: "CREATE FUNCTION dashboard SECURITY DEFINER",
    }
    monkeypatch.setattr(boundary, "EXPECTED_V23_DEFINITIONS", {
        "fr_v23_actor(text,uuid,boolean)": hashlib.sha256(b"reviewed actor").hexdigest(),
    })
    monkeypatch.setattr(boundary, "READ_EXECUTE", frozenset({dashboard}))
    monkeypatch.setattr(boundary, "_INVOKER_FUNCTIONS", frozenset())
    rows = _rows(definitions)
    dashboard_row = next(row for row in rows if row["signature"].endswith(dashboard))
    dashboard_row["source"] = boundary.DASHBOARD_PROSRC
    dashboard_row["language_name"] = "plpgsql"
    with pytest.raises(boundary.V23ReadAttestationError):
        boundary.verify_v23_catalog_rows(rows)
    dashboard_row["source"] += "\n-- drift"
    with pytest.raises(boundary.V23ReadAttestationError):
        boundary.verify_v23_catalog_rows(rows)


def test_r105c173_c174_pg18_function_definition_digests_are_fixed():
    assert boundary.EXPECTED_R105C173_DASHBOARD_DEFINITION_SHA256 == "311ac8cd7aa719376cf71fe69070311461f0697a811fd9efd99552625a8926b5"
    assert boundary.EXPECTED_R105C174_QUOTA_DEFINITION_SHA256 == "3b9c214333e7e0a17ff11bf099265703b1330c1367c246f003a6da1bbee18805"
    assert boundary.EXPECTED_R105C174_CONTRACTS_DEFINITION_SHA256 == "25c9248c38c2f142e9338dce820c52c9e05bb4853704adb739e6c4fa2b91d4bd"


def test_r105c173_quota_acl_profile_allows_select_only():
    rows = _relation_rows()
    quota = dict(_relation_rows()[0], relation_name="quotas")
    rows.append(quota)
    quota["app_table_privileges"] = ["SELECT"]
    quota["app_column_privilege"] = False
    expected = boundary.EXPECTED_V23_READ_RELATIONS | {"quotas"}
    assert boundary.verify_v23_relation_rows(rows, expected, expected_relations=expected) is None
    quota["app_table_privileges"] = ["SELECT"]
    quota["app_column_privilege"] = True
    with pytest.raises(boundary.V23ReadAttestationError):
        boundary.verify_v23_relation_rows(rows, expected, expected_relations=expected)
    quota["app_column_privilege"] = False
    quota["app_table_privileges"] = ["SELECT", "UPDATE"]
    with pytest.raises(boundary.V23ReadAttestationError):
        boundary.verify_v23_relation_rows(rows, expected, expected_relations=expected)


def test_r105c342_read_profile_requires_explicit_exact_manual_successor(monkeypatch):
    from backend.app import v23_manual_boundary as manual, v23_previews_read as previews
    # Synthetic bodies isolate ACL selection; all original pin/metadata checks
    # remain exercised by the existing tests and PG18 disposable harness.
    signatures = manual.ORACLE_PREDECESSOR_EXECUTE | manual.ORACLE_MANUAL_EXECUTE
    definitions = {sig:"reviewed body "+sig for sig in signatures}
    hashes = {sig:hashlib.sha256(body.encode()).hexdigest() for sig,body in definitions.items()}
    monkeypatch.setattr(boundary,"EXPECTED_V23_DEFINITIONS",hashes)
    monkeypatch.setattr(boundary,"EXPECTED_R105C138_DEFINITIONS",{boundary.R105C138_READ_EXECUTE:hashes[boundary.R105C138_READ_EXECUTE]})
    monkeypatch.setattr(boundary,"_INVOKER_FUNCTIONS",frozenset())
    for name,sig in (
        ("EXPECTED_R105C173_DASHBOARD_SOURCE_SHA256",boundary.DASHBOARD_SIGNATURE),
        ("EXPECTED_R105C173_DASHBOARD_DEFINITION_SHA256",boundary.DASHBOARD_SIGNATURE),
        ("EXPECTED_R105C174_QUOTA_SOURCE_SHA256",boundary.QUOTA_DIRECTORY_SIGNATURE),
        ("EXPECTED_R105C174_QUOTA_DEFINITION_SHA256",boundary.QUOTA_DIRECTORY_SIGNATURE),
        ("EXPECTED_R105C174_CONTRACTS_SOURCE_SHA256",boundary.OWN_CONTRACTS_SIGNATURE),
        ("EXPECTED_R105C174_CONTRACTS_DEFINITION_SHA256",boundary.OWN_CONTRACTS_SIGNATURE),
        ("R105C215_SOURCE_SHA256",boundary.R105C215_SIGNATURE),
        ("R105C215_DEFINITION_SHA256",boundary.R105C215_SIGNATURE),
        ("R105C231_MEMBER_DEFINITION_SHA256",boundary.R105C231_MEMBER_SIGNATURE),
        ("R105C231_INTEGRITY_DEFINITION_SHA256",boundary.R105C231_INTEGRITY_SIGNATURE),
        ("R105C244_SOURCE_SHA256",boundary.R105C244_SIGNATURE),
        ("R105C244_DEFINITION_SHA256",boundary.R105C244_SIGNATURE),
    ):
        monkeypatch.setattr(boundary,name,hashes[sig])
    monkeypatch.setattr(previews,"EXPECTED_MEMBER_SOURCE_SHA256",hashes[boundary.R105C231_MEMBER_SIGNATURE])
    monkeypatch.setattr(previews,"EXPECTED_INTEGRITY_SOURCE_SHA256",hashes[boundary.R105C231_INTEGRITY_SIGNATURE])
    rows = _rows(definitions)
    for row in rows:
        sig = boundary.normalize_signature(row["signature"])
        row.update(source=definitions[sig],language_name="plpgsql",
                   app_execute=sig in manual.ORACLE_PREDECESSOR_EXECUTE)
    boundary.verify_v23_catalog_rows(rows)
    with pytest.raises(boundary.V23ReadAttestationError):
        boundary.verify_v23_catalog_rows(rows,manual_successor=True)
    successor = [dict(row,app_execute=True) for row in rows]
    with pytest.raises(boundary.V23ReadAttestationError):
        boundary.verify_v23_catalog_rows(successor)
    boundary.verify_v23_catalog_rows(successor,manual_successor=True)
    boundary.verify_v23_catalog_rows(rows,manual_transition=True)
    boundary.verify_v23_catalog_rows(successor,manual_transition=True)
    for kwargs in (
        {"manual_transition": "true"},
        {"manual_transition": True, "manual_successor": True},
        {"manual_transition": True, "disposable_ci": True},
        {"manual_transition": True, "owner_name": "other"},
    ):
        with pytest.raises(boundary.V23ReadAttestationError):
            boundary.verify_v23_catalog_rows(successor, **kwargs)
    for sig in manual.ORACLE_MANUAL_EXECUTE | {next(iter(manual.ORACLE_PREDECESSOR_EXECUTE))}:
        denied = [dict(row,app_execute=False) if boundary.normalize_signature(row["signature"])==sig else row
                  for row in successor]
        with pytest.raises(boundary.V23ReadAttestationError):
            boundary.verify_v23_catalog_rows(denied,manual_successor=True)
        with pytest.raises(boundary.V23ReadAttestationError):
            boundary.verify_v23_catalog_rows(denied,manual_transition=True)
    for field,value in (("definition","changed"),("public_execute",True),("owner_name","other")):
        denied = [dict(row,**{field:value}) if boundary.normalize_signature(row["signature"]) in manual.ORACLE_MANUAL_EXECUTE else row
                  for row in successor]
        with pytest.raises(boundary.V23ReadAttestationError):
            boundary.verify_v23_catalog_rows(denied,manual_successor=True)
        with pytest.raises(boundary.V23ReadAttestationError):
            boundary.verify_v23_catalog_rows(denied,manual_transition=True)
    with pytest.raises(boundary.V23ReadAttestationError):
        boundary.verify_v23_catalog_rows(successor,manual_successor="true")
