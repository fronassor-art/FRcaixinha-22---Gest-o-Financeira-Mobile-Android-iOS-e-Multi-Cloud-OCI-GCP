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

# R105C105: a separate, closed inventory. These SQL files are review artifacts;
# they never enter the historical migration catalog or an apply plan.
CANDIDATE_MANIFEST = "docs/FR_FINANCE_R105C102_CONTINUIDADE.md"
CANDIDATE_MANIFEST_SHA256 = "30a0f3c62ca25a88509a739b38607520d1f046ca4067813945420d878daad560"
CANDIDATE_VERSION = "R105C111"
# Current versioned candidate registry. The R105C102 document/hash pins below
# remain historical evidence and are checked independently.
CANDIDATE_SQL = {
    "backend/migrations/candidates/r105c100_revoke_legacy_app_read_acl.sql": "bfd5c7cccafe5230ed65ed8893548cb8d20a05bf92cb9e740d84aae79ada40f8",
    "backend/migrations/candidates/r105c102_restore_legacy_app_read_acl.sql": "1dfa99ce3296098a12fe7d993de88bc24a522273c5d004e3aaedc4c55d079b9e",
    "backend/migrations/candidates/r105c102_acl_receipt_readonly.sql": "83103601e68f2cc03f3e6ed7fee8998919df9d29eff9f45078932bb1c553eb25",
}
CANDIDATE_SQL_HISTORICAL = {
    "backend/migrations/candidates/r105c100_revoke_legacy_app_read_acl.sql": "3a80d3d6ae73ed577de8bfb625e0844135776a3b87e65f7ef49a41badf3e89f5",
    "backend/migrations/candidates/r105c102_restore_legacy_app_read_acl.sql": "99585621a154b033e73e05993007b00ac3715158ecf8295eabbd8a1c0048c7e2",
    "backend/migrations/candidates/r105c102_acl_receipt_readonly.sql": "c762682eab1d696f6f919368bca1b471d7e3f92cff758b3696c0c2ef1bb14734",
}
CANDIDATE_CLASSIFICATION = ("CANDIDATE_ONLY", "DO_NOT_APPLY", "OPERATIONAL_AUTHORIZATION_REQUIRED")

# R105C124 member-read candidates are kept in a separate registry so the
# historical three-file inventory and its frozen manifest remain unchanged.
MEMBER_CONTRACT_CANDIDATES = {
    "backend/migrations/candidates/r105c123_member_read_contracts.sql": "52e5106a1ee83de7f4ae49339c511efccec8f82b95fed50a46011a6afc13162d",
    "backend/migrations/candidates/r105c138_member_loan_read_boundary.sql": "88541d376cea1d37fdef9790309708803a287e9c1ce84bf20a4c7865b53b1930",
    "backend/migrations/candidates/r105c242_member_loan_read_operational.sql": "0e012aee7b407daf6bb8423026b1fe3a7a46f1e5ee14bd46d2228fb04d165485",
    "backend/migrations/candidates/r105c242_member_loan_read_operational_rollback.sql": "569dc86ca46d8fbe57751e55f1ddcb9c6b48515b22c328b0a74f4c41c7361d6c",
    "backend/migrations/candidates/r105c244_loan_directory_operational.sql": "2c89563177901cc650bc6d70d8c23ad6bbee3f8df2ac4656affb2629848f86f8",
    "backend/migrations/candidates/r105c244_loan_directory_operational_rollback.sql": "b88fd59ad039a855492a421d0e677902da8677f12321c15c44673246a78367d6",
}
READONLY_AUTH_CANDIDATE = "backend/migrations/candidates/r105c129_v23_readonly_auth.sql"
READONLY_AUTH_CANDIDATE_SHA256 = "cef1ea86544c9cbea21887e2107ceb36f24cf2b94457fe5600d82c99f9ed5da0"
READONLY_AUTH_OPERATIONAL_CANDIDATES = {
    "backend/migrations/candidates/r105c157_v23_readonly_auth_operational.sql": "4415aa3adbe56761fb060af5adb3d2320a7d24b4c3298da7474a66e1786e919e",
    "backend/migrations/candidates/r105c157_v23_readonly_auth_rollback.sql": "5c649bc71d9f91a3b0692ad1236c47be22de5225eceba9e4f9a29fdd4c00aab5",
}
R105C173_174_OPERATIONAL_CANDIDATES = {
    "backend/migrations/candidates/r105c173_tenant_dashboard_v23.sql": "b76fa5cb901bcc24fe2df8f910854760e0dc4e6557f4ada46155fc62136f7fc8",
    "backend/migrations/candidates/r105c173_tenant_dashboard_v23_rollback.sql": "83bdfab14716732d15d4f1387e03edda48e346dc1c5d91f0d0952dc63d4004f3",
    "backend/migrations/candidates/r105c174_quota_directory_v23.sql": "f0dcfe045793e385e5fcd4a7b60338239f9dfd77f43845e27bb9964752864eb8",
    "backend/migrations/candidates/r105c174_quota_directory_v23_rollback.sql": "a4774383577f302b683d06041b9db062126be84694c4a7136b8e6a217170e012",
}


R105C175_OPERATIONAL_CANDIDATES = {
    "backend/migrations/candidates/r105c175_member_admission_capacity_v23.sql": "21a56b7bde68706359f0687e0e7e0d9c90e39170b007fc754fbd7c44baf30c4e",
    "backend/migrations/candidates/r105c175_member_admission_capacity_v23_rollback.sql": "6d23912786f399fd9add1284a625af7ed4607d79735a2e2ddba5331976ad571c",
}

R105C208_CI_ONLY_CANDIDATES = {'backend/migrations/candidates/r105c208_member_obligations_ci_only.sql': '36b810f61d1a59d8cb86f9704c60e59c5f97713b8c7a7ba3b59585d3d3feb027', 'backend/migrations/candidates/r105c208_member_obligations_ci_only_rollback.sql': 'a8551900bd09e446e8ba0338acf415a2e6bf6ad463916f89b33e37f1c9358efa'}
R105C208_OPERATIONAL_CANDIDATES = {'backend/migrations/candidates/r105c208_member_obligations_operational.sql': '97decc035be4d59bbfed6fc5aa965d5904f4b7b1754689e283f7236c78bd828b', 'backend/migrations/candidates/r105c208_member_obligations_operational_rollback.sql': '39fe1e65b136c7c4c3202df09e4f78318360046e51db3a180a3ac7c6e39e51d8'}
R105C231_OPERATIONAL_CANDIDATES = {
    "backend/migrations/candidates/r105c231_authenticated_previews_operational.sql": "ad030dc2eb23b143f319f807177c119cc0b53e83d07944e10603ca8ba52bc2bc",
    "backend/migrations/candidates/r105c231_authenticated_previews_operational_rollback.sql": "846b16f4104d011d7bf7c74b228cd66a710fc2f3c28854825ec2801bdace1c75",
}
R105C238_OWNER_ACL_CANDIDATES = {
    "backend/migrations/candidates/r105c238_owner_read_columns.sql": "07c0ebb9415a701b7e5895978361c264fa6bd429ab9b03b9c471f64fd728b260",
    "backend/migrations/candidates/r105c238_owner_read_columns_rollback.sql": "41d08b98fac47ad6b4e97bfd6fa98daa3a6002d8444a0493f0d5ecc642ce4f3a",
}


R105C258_PILOT_ACL_CANDIDATES = {
    "backend/migrations/candidates/r105c258_member_readonly_pilot_acl.sql": "c8d06bf3d1221c94757db8aa6ee1662f34de8efa8523c0303ee7a9ebc2bec350",
    "backend/migrations/candidates/r105c258_member_readonly_pilot_acl_rollback.sql": "c5582531caaa97714e8a74dce0fccfd7d29e2d4ce0bc49a22a170728f5fcf298",
}

R105C322_MANUAL_OWNER_CANDIDATES = {
    "backend/migrations/candidates/r105c322_manual_receipt_owner_acl.sql": "e6d7bf0b6d8e89ff9309878413c41ebd990fca725ffa9afeaab7c106a3ef09b7",
    "backend/migrations/candidates/r105c322_manual_receipt_owner_acl_rollback.sql": "0232671f759d89b28a4ec6b2c87e8971d466be316d6bda2d0c7dd0026c562ab2"
}

R105C328_MANUAL_OWNER_CANDIDATES = {
    "backend/migrations/candidates/r105c322_manual_receipt_owner_acl.sql": "be2dd10c9fdfba16d0ab59df139db8da5520baac68a19fec9e1e99c73810510f",
    "backend/migrations/candidates/r105c322_manual_receipt_owner_acl_rollback.sql": "bc1ee92ac86bfb6c369d9be6bc91284b88d88dd1cce3683b7a14438a0e3d2199"
}

def r105c322_owner_acl_inventory(root=ROOT, tracked=None):
    """Absent pair is valid in the reviewed predecessor; partial pair is not."""
    expected = set(R105C322_MANUAL_OWNER_CANDIDATES)
    present = expected.intersection(tracked) if tracked is not None else {p for p in expected if (Path(root)/p).is_file()}
    if present and present != expected:
        raise PlanDenied("M42540_R105C322_CANDIDATE_SET")
    if not present:
        return []
    raw_files = {path: (Path(root)/path).read_bytes() for path in present}
    digests = {path: sha256(raw).hexdigest() for path, raw in raw_files.items()}
    if digests == R105C322_MANUAL_OWNER_CANDIDATES:
        superseded = True
    elif digests == R105C328_MANUAL_OWNER_CANDIDATES:
        superseded = False
    else:
        raise PlanDenied("M42540_R105C322_CANDIDATE_HASH")
    rows = []
    for path in sorted(present):
        blob = blob_sha(raw_files[path])
        if tracked is not None and tracked[path] != blob:
            raise PlanDenied("M42540_R105C322_CANDIDATE_HASH")
        rows.append({"version":"R105C322_MANUAL_OWNER_ACL" if superseded else "R105C328_MANUAL_OWNER_ACL","path":path,"git_blob":blob,
            "sha256":digests[path],"classification":"CANDIDATE_ONLY",
            "execution_scope":"ORACLE_OPERATIONAL_GUARDED",
            "application":"DO_NOT_APPLY" if superseded else "OWNER_AUTHORIZATION_REQUIRED",
            "prerequisite":"SUPERSEDED_PLPGSQL_SYNTAX_ERROR" if superseded else "READ_BOUNDARY_AND_RESTORE_PROOF_NO_APP_EXECUTE",
            "apply_authorized":False})
    return rows

def member_contract_inventory(root=ROOT, tracked=None):
    """Classify source-only member contracts without making them applicable."""
    rows = []
    for path in MEMBER_CONTRACT_CANDIDATES:
        if tracked is not None and path not in tracked:
            continue  # Unpublished source cannot appear in a HEAD-bound plan.
        file = Path(root) / path
        raw = file.read_bytes()
        if sha256(raw).hexdigest() != MEMBER_CONTRACT_CANDIDATES[path]:
            raise PlanDenied("M42540_MEMBER_CONTRACT_HASH")
        if tracked is not None and tracked.get(path) != blob_sha(raw):
            raise PlanDenied("M42540_MEMBER_CONTRACT_UNTRACKED")
        rows.append({"path": path, "sha256": sha256(raw).hexdigest(),
                     "classification": CANDIDATE_CLASSIFICATION[0],
                     "application": CANDIDATE_CLASSIFICATION[1],
                     "prerequisite": CANDIDATE_CLASSIFICATION[2],
                     "apply_authorized": False})
    return rows


def readonly_auth_inventory(root=ROOT, tracked=None):
    file = Path(root) / READONLY_AUTH_CANDIDATE
    raw = file.read_bytes()
    if sha256(raw).hexdigest() != READONLY_AUTH_CANDIDATE_SHA256:
        raise PlanDenied("M42540_READONLY_AUTH_HASH")
    return {"version": "R105C129", "path": READONLY_AUTH_CANDIDATE, "git_blob": tracked.get(READONLY_AUTH_CANDIDATE) if tracked else None, "sha256": READONLY_AUTH_CANDIDATE_SHA256, "classification": CANDIDATE_CLASSIFICATION[0], "application": CANDIDATE_CLASSIFICATION[1], "prerequisite": CANDIDATE_CLASSIFICATION[2], "apply_authorized": False}

def readonly_auth_operational_inventory(root=ROOT, tracked=None):
    rows = []
    expected_paths = set(READONLY_AUTH_OPERATIONAL_CANDIDATES)
    present = expected_paths.intersection(tracked) if tracked is not None else expected_paths
    if tracked is not None and present and present != expected_paths:
        raise PlanDenied("M42540_R105C157_CANDIDATE_SET")
    for path, expected in sorted(READONLY_AUTH_OPERATIONAL_CANDIDATES.items()):
        if tracked is not None and path not in tracked:
            continue  # The candidate package is not part of this immutable HEAD.
        file = Path(root) / path
        raw = file.read_bytes()
        if sha256(raw).hexdigest() != expected:
            raise PlanDenied("M42540_R105C157_HASH")
        if tracked is not None and tracked[path] != blob_sha(raw):
            raise PlanDenied("M42540_R105C157_UNTRACKED")
        rows.append({"version": "R105C157", "path": path,
                     "git_blob": tracked.get(path) if tracked is not None else None,
                     "sha256": expected,
                     "classification": CANDIDATE_CLASSIFICATION[0],
                     "application": CANDIDATE_CLASSIFICATION[1],
                     "prerequisite": CANDIDATE_CLASSIFICATION[2],
                     "apply_authorized": False})
    return rows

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
              CANDIDATE_MANIFEST, *("backend/" + x for x in FAMILIES))
    result = {}
    for item in raw.split(b"\0"):
        if not item:
            continue
        meta, path_bytes = item.split(b"\t", 1)
        mode, kind, digest = meta.decode("ascii").split()
        path = path_bytes.decode("utf-8")
        if path not in (CATALOG, CANDIDATE_MANIFEST) and not path.endswith(".sql"):
            continue
        allowed = (path in (CATALOG, CANDIDATE_MANIFEST)
                   or SQL_PATH.fullmatch(path) is not None or path in CANDIDATE_SQL or path in MEMBER_CONTRACT_CANDIDATES or path == READONLY_AUTH_CANDIDATE or path in READONLY_AUTH_OPERATIONAL_CANDIDATES or path in R105C173_174_OPERATIONAL_CANDIDATES or path in R105C175_OPERATIONAL_CANDIDATES or path in R105C208_CI_ONLY_CANDIDATES or path in R105C208_OPERATIONAL_CANDIDATES or path in R105C231_OPERATIONAL_CANDIDATES or path in R105C238_OWNER_ACL_CANDIDATES or path in R105C258_PILOT_ACL_CANDIDATES or path in R105C322_MANUAL_OWNER_CANDIDATES)
        if (mode != "100644" or kind != "blob" or not SHA.fullmatch(digest)
                or path in result or not allowed):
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


def candidate_inventory(root, tracked):
    """Attest only the three reviewed candidate blobs and their frozen manifest."""
    paths = {path for path in tracked if path.startswith("backend/migrations/candidates/") and path not in MEMBER_CONTRACT_CANDIDATES and path != READONLY_AUTH_CANDIDATE and path not in READONLY_AUTH_OPERATIONAL_CANDIDATES and path not in R105C173_174_OPERATIONAL_CANDIDATES and path not in R105C175_OPERATIONAL_CANDIDATES and path not in R105C208_CI_ONLY_CANDIDATES and path not in R105C208_OPERATIONAL_CANDIDATES and path not in R105C231_OPERATIONAL_CANDIDATES and path not in R105C238_OWNER_ACL_CANDIDATES and path not in R105C258_PILOT_ACL_CANDIDATES and path not in R105C322_MANUAL_OWNER_CANDIDATES}
    if paths != set(CANDIDATE_SQL) :
        raise PlanDenied("M42540_CANDIDATE_SET")
    manifest = source_bytes(root, CANDIDATE_MANIFEST, tracked[CANDIDATE_MANIFEST])
    if sha256(manifest).hexdigest() != CANDIDATE_MANIFEST_SHA256:
        raise PlanDenied("M42540_CANDIDATE_MANIFEST")
    try:
        text = manifest.decode("utf-8")
    except UnicodeDecodeError:
        raise PlanDenied("M42540_CANDIDATE_MANIFEST") from None
    for path, historical in sorted(CANDIDATE_SQL_HISTORICAL.items()):
        if text.count(f"| {path} | {historical} |") != 1:
            raise PlanDenied("M42540_HISTORICAL_CANDIDATE_MANIFEST")
    rows = []
    for path, expected in sorted(CANDIDATE_SQL.items()):
        content = source_bytes(root, path, tracked[path])
        if sha256(content).hexdigest() != expected:
            raise PlanDenied("M42540_CANDIDATE_HASH")
        rows.append({"version": CANDIDATE_VERSION, "path": path, "git_blob": tracked[path], "sha256": expected,
                     "classification": CANDIDATE_CLASSIFICATION[0],
                     "application": CANDIDATE_CLASSIFICATION[1],
                     "prerequisite": CANDIDATE_CLASSIFICATION[2],
                     "apply_authorized": False})
    return rows


def r105c173_174_inventory(root=ROOT, tracked=None):
    rows=[]
    expected=set(R105C173_174_OPERATIONAL_CANDIDATES)
    present=expected.intersection(tracked) if tracked is not None else expected
    if tracked is not None and present != expected:
        raise PlanDenied("M42540_R105C173_174_CANDIDATE_SET")
    for path, digest in sorted(R105C173_174_OPERATIONAL_CANDIDATES.items()):
        raw=(Path(root)/path).read_bytes()
        if sha256(raw).hexdigest()!=digest:
            raise PlanDenied("M42540_R105C173_174_HASH")
        blob=blob_sha(raw)
        if tracked is not None and tracked.get(path)!=blob:
            raise PlanDenied("M42540_R105C173_174_UNTRACKED")
        rows.append({"version":"R105C173_174","path":path,"git_blob":blob,
            "sha256":digest,"classification":CANDIDATE_CLASSIFICATION[0],
            "application":CANDIDATE_CLASSIFICATION[1],
            "prerequisite":CANDIDATE_CLASSIFICATION[2],"apply_authorized":False})
    return rows



def r105c208_ci_inventory(root=ROOT, tracked=None):
    """Closed CI-only inventory; never an operational apply plan."""
    expected = set(R105C208_CI_ONLY_CANDIDATES)
    if tracked is not None and not expected <= set(tracked):
        raise PlanDenied("M42540_R105C208_CANDIDATE_SET")

    rows = []
    for path, digest in sorted(
        R105C208_CI_ONLY_CANDIDATES.items()
    ):
        file = Path(root) / path
        if not file.is_file():
            raise PlanDenied("M42540_R105C208_MISSING")

        raw = file.read_bytes()
        if sha256(raw).hexdigest() != digest:
            raise PlanDenied("M42540_R105C208_HASH")

        blob = blob_sha(raw)
        if tracked is not None and tracked.get(path) != blob:
            raise PlanDenied("M42540_R105C208_UNTRACKED")

        rows.append({
            "version": "R105C208",
            "path": path,
            "git_blob": blob,
            "sha256": digest,
            "classification": "CANDIDATE_ONLY",
            "execution_scope": "DISPOSABLE_CI_ONLY",
            "application": "DO_NOT_APPLY",
            "prerequisite": "OPERATIONAL_APPLICATION_PROHIBITED",
            "apply_authorized": False,
        })

    return rows


def r105c208_operational_inventory(root=ROOT, tracked=None):
    rows = []
    for path, digest in sorted(R105C208_OPERATIONAL_CANDIDATES.items()):
        if tracked is not None and path not in tracked:
            continue
        file = Path(root) / path
        if not file.is_file() or sha256(file.read_bytes()).hexdigest() != digest:
            raise PlanDenied('M42540_R105C208_OPERATIONAL_HASH')
        raw = file.read_bytes(); blob = blob_sha(raw)
        if tracked is not None and tracked.get(path) != blob:
            raise PlanDenied('M42540_R105C208_OPERATIONAL_UNTRACKED')
        rows.append({'version':'R105C208_OPERATIONAL','path':path,'git_blob':blob,'sha256':digest,'classification':'CANDIDATE_ONLY','execution_scope':'ORACLE_OPERATIONAL_GUARDED','application':'OWNER_AUTHORIZATION_REQUIRED','prerequisite':'RUNTIME_AND_BACKUP_ATTESTATION','apply_authorized':False})
    return rows


def r105c231_operational_inventory(root=ROOT, tracked=None):
    rows = []
    for path, digest in sorted(R105C231_OPERATIONAL_CANDIDATES.items()):
        if tracked is not None and path not in tracked:
            continue
        file = Path(root) / path
        if not file.is_file() or sha256(file.read_bytes()).hexdigest() != digest:
            raise PlanDenied("M42540_R105C231_OPERATIONAL_HASH")
        raw = file.read_bytes()
        blob = blob_sha(raw)
        if tracked is not None and tracked.get(path) != blob:
            raise PlanDenied("M42540_R105C231_OPERATIONAL_UNTRACKED")
        rows.append({
            "version": "R105C231_OPERATIONAL", "path": path,
            "git_blob": blob, "sha256": digest,
            "classification": "CANDIDATE_ONLY",
            "execution_scope": "ORACLE_OPERATIONAL_GUARDED",
            "application": "OWNER_AUTHORIZATION_REQUIRED",
            "prerequisite": "RUNTIME_AND_ACL_CUTOVER_ATTESTATION",
            "apply_authorized": False,
        })
    return rows

def r105c238_owner_acl_inventory(root=ROOT, tracked=None):
    expected = set(R105C238_OWNER_ACL_CANDIDATES)
    if tracked is not None and not expected <= set(tracked):
        raise PlanDenied("M42540_R105C238_CANDIDATE_SET")
    rows = []
    for path, digest in sorted(R105C238_OWNER_ACL_CANDIDATES.items()):
        file = Path(root) / path
        if not file.is_file() or sha256(file.read_bytes()).hexdigest() != digest:
            raise PlanDenied("M42540_R105C238_CANDIDATE_HASH")
        blob = blob_sha(file.read_bytes())
        if tracked is not None and tracked.get(path) != blob:
            raise PlanDenied("M42540_R105C238_CANDIDATE_UNTRACKED")
        rows.append({
            "version": "R105C238_OWNER_ACL", "path": path,
            "git_blob": blob, "sha256": digest,
            "classification": "CANDIDATE_ONLY",
            "execution_scope": "ORACLE_OPERATIONAL_GUARDED",
            "application": "OWNER_AUTHORIZATION_REQUIRED",
            "prerequisite": "CONSUMER_CUTOVER_AND_BACKUP_ATTESTATION",
            "apply_authorized": False,
        })
    return rows


def r105c258_pilot_acl_inventory(root=ROOT, tracked=None):
    expected = set(R105C258_PILOT_ACL_CANDIDATES)
    if tracked is not None and not expected <= set(tracked):
        raise PlanDenied("M42540_R105C258_CANDIDATE_SET")
    rows = []
    for path, digest in sorted(R105C258_PILOT_ACL_CANDIDATES.items()):
        file = Path(root) / path
        if not file.is_file() or sha256(file.read_bytes()).hexdigest() != digest:
            raise PlanDenied("M42540_R105C258_CANDIDATE_HASH")
        blob = blob_sha(file.read_bytes())
        if tracked is not None and tracked.get(path) != blob:
            raise PlanDenied("M42540_R105C258_CANDIDATE_UNTRACKED")
        rows.append({
            "version": "R105C258_PILOT_ACL", "path": path,
            "git_blob": blob, "sha256": digest,
            "classification": "CANDIDATE_ONLY",
            "execution_scope": "ORACLE_OPERATIONAL_GUARDED",
            "application": "OWNER_AUTHORIZATION_REQUIRED",
            "prerequisite": "PILOT_HTTP_CONTAINMENT_ISOLATED_REHEARSAL_AND_BACKUP",
            "apply_authorized": False,
        })
    return rows


def r105c175_inventory(root=ROOT, tracked=None):
    rows=[]
    expected=set(R105C175_OPERATIONAL_CANDIDATES)
    present=expected.intersection(tracked) if tracked is not None else expected
    if tracked is not None and present != expected:
        raise PlanDenied("M42540_R105C175_CANDIDATE_SET")
    for path, digest in sorted(R105C175_OPERATIONAL_CANDIDATES.items()):
        raw=(Path(root)/path).read_bytes()
        if sha256(raw).hexdigest()!=digest:
            raise PlanDenied("M42540_R105C175_HASH")
        blob=blob_sha(raw)
        if tracked is not None and tracked.get(path)!=blob:
            raise PlanDenied("M42540_R105C175_UNTRACKED")
        rows.append({"version":"R105C175","path":path,"git_blob":blob,
            "sha256":digest,"classification":CANDIDATE_CLASSIFICATION[0],
            "application":CANDIDATE_CLASSIFICATION[1],
            "prerequisite":CANDIDATE_CLASSIFICATION[2],"apply_authorized":False})
    return rows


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
    candidates = candidate_inventory(root, tracked)
    operational_candidates = r105c173_174_inventory(root, tracked) + r105c175_inventory(root, tracked) + r105c208_operational_inventory(root, tracked) + r105c231_operational_inventory(root, tracked) + r105c238_owner_acl_inventory(root, tracked) + r105c258_pilot_acl_inventory(root, tracked) + r105c322_owner_acl_inventory(root, tracked)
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
    historical_paths = set(tracked) - {CATALOG, CANDIDATE_MANIFEST} - set(CANDIDATE_SQL) - set(MEMBER_CONTRACT_CANDIDATES) - {READONLY_AUTH_CANDIDATE} - set(READONLY_AUTH_OPERATIONAL_CANDIDATES) - set(R105C173_174_OPERATIONAL_CANDIDATES) - set(R105C175_OPERATIONAL_CANDIDATES) - set(R105C208_CI_ONLY_CANDIDATES) - set(R105C208_OPERATIONAL_CANDIDATES) - set(R105C231_OPERATIONAL_CANDIDATES) - set(R105C238_OWNER_ACL_CANDIDATES) - set(R105C258_PILOT_ACL_CANDIDATES) - set(R105C322_MANUAL_OWNER_CANDIDATES)
    if paths != historical_paths or not (set(PAIR) | HISTORICAL) <= ids:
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
        "candidate_sql": candidates,
        "operational_candidates": operational_candidates,
        "ci_only_candidates": r105c208_ci_inventory(root, tracked),
        "member_contract_candidates": member_contract_inventory(root, tracked),
        "readonly_auth_candidate": readonly_auth_inventory(root, tracked),
        "readonly_auth_operational_candidates": readonly_auth_operational_inventory(root, tracked),
        "candidate_version": CANDIDATE_VERSION,
        "candidate_manifest_sha256": CANDIDATE_MANIFEST_SHA256,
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
