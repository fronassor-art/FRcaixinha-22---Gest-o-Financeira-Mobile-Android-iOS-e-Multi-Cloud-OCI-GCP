#!/usr/bin/env python3
"""M42540: source-only schema inventory for the release dossier.

No DB connection, migration executor, artifact installer, deployment or
authorization. Source completeness is not schema parity or release approval.
"""
from __future__ import annotations

import argparse
from collections import Counter
from hashlib import sha1, sha256
import json
from pathlib import Path
import re
import subprocess

from backend.scripts import aistudio_migration_inventory as inventory
from backend.scripts.frfinance_m40800_migration_delta_readonly import verify

ROOT = Path(__file__).resolve().parents[2]
CATALOG = "backend/migration_catalog_ai_studio.json"
FAMILIES = ("migrations", "local_migrations", "ci_migrations", "staging_migrations")
SQL_PATH = re.compile(r"backend/(migrations|local_migrations|ci_migrations|staging_migrations)/([0-9]{3})_[a-zA-Z0-9_-]+[.]sql\Z")
SHA = re.compile(r"[0-9a-f]{40}\Z")
HISTORICAL = frozenset(("migrations:031", "migrations:110", "migrations:111"))
PAIR = {
    "migrations:112": "10da8aaef7beb3d6559a14d064be53e1aae5a01f",
    "migrations:113": "33c94b871602a8ad93f86bd7a724a8638124ff0f",
}


class PlanDenied(ValueError):
    pass


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], timeout=30)


def blob_sha(raw):
    return sha1(b"blob " + str(len(raw)).encode("ascii") + b"\0" + raw).hexdigest()


def action(entry):
    """Conservative independent classification, never an apply allowlist."""
    ident = entry["id"]
    kind = entry["classification"]
    path = entry["source_path"]
    m = SQL_PATH.fullmatch(path)
    if m is None or ident != m[1] + ":" + m[2]:
        raise PlanDenied("M42540_PATH")
    family, number = m[1], int(m[2])
    prohibited = family in ("ci_migrations", "staging_migrations") or (
        family == "migrations" and number in (28, 29, 30))
    if entry["do_not_apply_source_to_termux"] is not prohibited:
        raise PlanDenied("M42540_CLASSIFICATION")
    if prohibited:
        return "NEVER_APPLY_LOCAL_SOURCE"
    if ident in HISTORICAL:
        return "HISTORICAL_NO_REAPPLY_REATTEST"
    if ident in PAIR:
        if entry["source_blob_sha"] != PAIR[ident]:
            raise PlanDenied("M42540_SQL112_113_CHANGED")
        return "PAIR_REVIEW_ONLY_SQL113_GUC_NO_GO"
    if kind == "BASELINE_LOCAL":
        return "BASELINE_REATTEST_NO_REPLAY"
    if kind == "LOCAL_CANDIDATE_REQUIRES_PROOF":
        return "LOCAL_CATALOG_ATTESTATION_REQUIRED"
    raise PlanDenied("M42540_CLASSIFICATION")


def tracked_blobs(root, target):
    raw = git(root, "ls-tree", "-rz", "--full-tree", target, "--", CATALOG,
              *("backend/" + x for x in FAMILIES))
    result = {}
    for item in raw.split(b"\0"):
        if not item:
            continue
        meta, path_bytes = item.split(b"\t", 1)
        mode, kind, digest = meta.decode("ascii").split()
        path = path_bytes.decode("utf-8")
        if path != CATALOG and not path.endswith(".sql"):
            continue
        if (mode != "100644" or kind != "blob" or not SHA.fullmatch(digest)
                or path in result or (path != CATALOG and not SQL_PATH.fullmatch(path))):
            raise PlanDenied("M42540_TREE")
        result[path] = digest
    return result


def source_bytes(root, path, expected):
    file = root / path
    if any(p.is_symlink() for p in (file, *file.parents) if p != root.parent):
        raise PlanDenied("M42540_SYMLINK")
    raw = file.read_bytes()
    if blob_sha(raw) != expected:
        raise PlanDenied("M42540_SOURCE_DRIFT")
    return raw


def build_plan(target, root=ROOT):
    root = Path(root).resolve()
    if not SHA.fullmatch(target) or git(root, "rev-parse", "HEAD").decode().strip() != target:
        raise PlanDenied("M42540_TARGET")
    # Existing registry verifies location, classification, source SHA and
    # exact inventory (including SQL present on disk but not in registry).
    if root != inventory.ROOT:
        raise PlanDenied("M42540_ROOT")
    manifest = inventory.repo_check()
    tracked = tracked_blobs(root, target)
    raw = source_bytes(root, CATALOG, tracked[CATALOG])
    if json.loads(raw) != manifest or manifest["not_authority_to_deploy"] is not True:
        raise PlanDenied("M42540_CATALOG")
    rows, ids, paths = [], set(), set()
    for entry in manifest["entries"]:
        ident, path = entry["id"], entry["source_path"]
        if ident in ids or path in paths or tracked.get(path) != entry["source_blob_sha"]:
            raise PlanDenied("M42540_REGISTRY_DRIFT")
        ids.add(ident)
        paths.add(path)
        content = source_bytes(root, path, tracked[path])
        rows.append({"id": ident, "path": path,
                     "git_blob": tracked[path], "sha256": sha256(content).hexdigest(),
                     "classification": entry["classification"], "disposition": action(entry),
                     "local_equivalent_required": entry["requires_local_equivalent_before_use"],
                     "inspection_object": entry["inspect_object"],
                     "local_application_verified_now": False,
                     "apply_authorized": False})
    if paths != set(tracked) - {CATALOG} or not (set(PAIR) | HISTORICAL) <= ids:
        raise PlanDenied("M42540_INVENTORY")
    if git(root, "rev-parse", "HEAD").decode().strip() != target:
        raise PlanDenied("M42540_HEAD_CHANGED")
    rows.sort(key=lambda row: row["id"])
    body = {
        "schema": "FR_FINANCE_M42540_RELEASE_SCHEMA_PLAN_V1",
        "source_sha": target, "catalog_sha256": sha256(raw).hexdigest(),
        "inventory_counts": dict(sorted(Counter(row["disposition"] for row in rows).items())),
        "local_equivalents_to_review": sum(row["local_equivalent_required"] for row in rows),
        "sql": rows,
        "sql112_113": {
            "sequence": ["migrations:112", "migrations:113"],
            "state": "UNKNOWN_REQUIRE_M40540_AND_M39068_READONLY",
            "if_both_present": "NO_REAPPLY_VERIFY_PROVENANCE_AND_ACL",
            "if_both_absent": "REVIEW_REVISED_PAIR_NOT_AUTHORIZED",
            "if_partial_or_drift": "STOP_RECONCILE_NO_REAPPLY",
            "security": "M40570_M40870_M40900_NO_GO",
        },
        "required_before_apply": [
            "ORIGINAL_PG18_IDENTITY_AND_CATALOG_READONLY",
            "REVIEW_EXACT_SQL_HASHES_DEPENDENCIES_ACL_RLS_AND_IMPACT",
            "RESOLVE_GUC_AND_INDEPENDENT_AUTHORITY_BLOCKERS",
            "ENCRYPTED_BACKUP_AND_INDEPENDENT_RESTORE_PROOF",
            "APPROVED_TRANSACTION_AND_ROLLBACK_PLAN",
            "SEPARATE_OPERATOR_AUTHORIZATION",
            "POST_APPLY_CATALOG_AND_ADVERSARIAL_VERIFICATION",
        ],
        "android": {
            "debug_ci_not_release": True,
            "release": "BLOCKED_M21700_M42100",
            "required": ["ATTESTED_SCHEMA_AND_RUNTIME_SHA", "APPROVED_HTTPS_ORIGIN",
                         "DEDICATED_RELEASE_KEY_AND_PACKAGE_APPROVAL",
                         "EXACT_APK_SHA256_CERT_VERSION_AND_PHYSICAL_TESTS",
                         "MATRIX_AND_INDEPENDENT_ACCEPTANCE"],
        },
        "database_accessed": False, "migrations_authorized": False,
        "real_flags": {"PIX_REAL": "OFF", "PAGAMENTOS_REAIS": "OFF", "ATIVACAO_REAL": "OFF"},
        "production": "BLOCKED",
    }
    body["plan_sha256"] = sha256(json.dumps(body, sort_keys=True, separators=(",", ":"),
                                          ensure_ascii=True).encode("ascii")).hexdigest()
    return body


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expected-head", required=True)
    args = parser.parse_args()
    try:
        # Same native Termux, branch, origin, clean tracked tree checks as M40800.
        verify(args.expected_head, args.expected_head)
        plan = build_plan(args.expected_head)
        verify(args.expected_head, args.expected_head)
        print(json.dumps(plan, ensure_ascii=True, sort_keys=True))
        print("M42540_PLAN=SOURCE_INVENTORY_ONLY_NO_GO")
        return 0
    except (ValueError, KeyError, OSError, subprocess.SubprocessError):
        print("M42540_PLAN=DENIED")
        return 2
    finally:
        print("M42540_DB_CONNECTIONS=NONE")
        print("M42540_MIGRATIONS=NONE")
        print("M42540_PRODUCTION=BLOCKED")


if __name__ == "__main__":
    raise SystemExit(main())
