"""R105C366: offline provisioning preflight bound to the R105C365 baseline.

No SQL execution, HTTP calls, credentials, release switch or write executor.
"""
import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys

from backend.scripts import frfinance_r105c360_fixture_plan as plan

SOURCE_HEAD = "dd69af19ab25244462334bcbe9c808131fa36be4"
FILES = ("draft.json", "inventory.json", "review.json", "manifest.json")
MANIFEST_FIELDS = ("checkpoint", "source_head", "captured_at_utc", "draft_sha256",
                   "inventory_sha256", "official_fingerprint_tables", "scope")


def private_read(folder, name):
    # Open relative to the already opened directory; reject links and nonfiles.
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        plan.require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
                     and info.st_mode & 0o077 == 0 and info.st_nlink == 1,
                     "BASELINE_PRIVATE_FILE")
        data = stream.read(262145)
        plan.require(len(data) <= 262144, "BASELINE_FILE_SIZE")
        return data


def decode(data):
    return json.loads(data, object_pairs_hook=plan.no_duplicates)


def load_baseline(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        plan.require(info.st_uid == os.getuid() and info.st_mode & 0o077 == 0,
                     "BASELINE_PRIVATE_DIRECTORY")
        checksums = private_read(fd, "SHA256SUMS").decode("ascii").splitlines()
        expected = {}
        for line in checksums:
            found = re.fullmatch(r"([0-9a-f]{64})  ([a-z.]+)", line)
            plan.require(found is not None, "CHECKSUM_FORMAT")
            sha, name = found.groups()
            plan.require(name in FILES and name not in expected, "CHECKSUM_FILE_SET")
            expected[name] = sha
        plan.require(set(expected) == set(FILES), "CHECKSUM_FILE_SET")
        data = {}
        for name in FILES:
            raw = private_read(fd, name)
            plan.require(hashlib.sha256(raw).hexdigest() == expected[name],
                         "BASELINE_CHECKSUM")
            data[name] = decode(raw)
    finally:
        os.close(fd)

    draft, inventory, review, manifest = (data[name] for name in FILES)
    plan.keys(manifest, MANIFEST_FIELDS)
    plan.require(manifest["checkpoint"] == "R105C365"
                 and manifest["source_head"] == SOURCE_HEAD
                 and manifest["scope"] == "READ_ONLY_BASELINE"
                 and type(manifest["official_fingerprint_tables"]) is int
                 and manifest["official_fingerprint_tables"] == len(plan.TABLES),
                 "BASELINE_MANIFEST_SCOPE")
    timestamp = dt.datetime.fromisoformat(manifest["captured_at_utc"])
    plan.require(timestamp.utcoffset() == dt.timedelta(0)
                 and timestamp <= dt.datetime.now(dt.timezone.utc), "BASELINE_TIME")
    expected_review = plan.review(draft, inventory)
    plan.require(plan.canonical(review) == plan.canonical(expected_review),
                 "BASELINE_REVIEW_BINDING")
    plan.require(manifest["draft_sha256"] == plan.digest(draft)
                 and manifest["inventory_sha256"] == plan.digest(inventory),
                 "BASELINE_MANIFEST_BINDING")
    return draft, inventory, manifest


def review_candidate(draft, baseline, current):
    """Compare two independently collected inventories; never authorize writes."""
    plan.review(draft, baseline)
    plan.review(draft, current)
    plan.compare_official(baseline["official_fingerprints"],
                          current["official_fingerprints"])
    # Includes identity, count, collisions and exact EXECUTE list in addition
    # to the official fingerprints. Ordering of the signature list is fixed
    # by the original inventory SQL.
    plan.require(plan.digest(current) == plan.digest(baseline), "INVENTORY_DRIFT")
    return {
        "checkpoint": "R105C366", "status": "PREFLIGHT_REVIEW_READY",
        "draft_sha256": plan.digest(draft), "baseline_sha256": plan.digest(baseline),
        "provisioning": "BLOCKED", "authorization": "NONE",
        "runtime_executor": "ABSENT", "test_license_path": "NOT_APPROVED",
        "candidate_steps": [
            {"operation": "INVITE_ADMIN", "gate": "REVIEWED_EXECUTOR_AND_MASTER_AUTHORITY"},
            {"operation": "REGISTER_ADMIN", "gate": "SYNTHETIC_IDENTITY_PROOFS_AND_TENANT_READBACK"},
            {"operation": "LICENSE", "gate": "APPROVED_NONPAYMENT_TEST_LICENSE_PATH"},
            {"operation": "ACCEPT_B", "gate": "SCOPED_CONTRACT_AND_ACCEPTANCE"},
            {"operation": "CYCLE", "gate": "REVIEWED_CYCLE_EXECUTE_AND_POLICY"},
            {"operation": "INVITE_MEMBER", "gate": "SCOPED_INVITATION_WITHOUT_DELIVERY"},
            {"operation": "REGISTER_MEMBER", "gate": "SYNTHETIC_IDENTITY_AND_CONSENT"},
            {"operation": "ADMIT", "gate": "REVIEWED_ADMISSION_EXECUTE_AND_OBLIGATIONS"},
        ],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", required=True)
    parser.add_argument("--fresh-inventory")
    args = parser.parse_args(argv)
    try:
        draft, inventory, _ = load_baseline(Path(args.baseline))
        print("BASELINE_PRIVATE_FILES=PASS")
        print("BASELINE_CONTENT_BINDING=PASS")
        if args.fresh_inventory:
            result = review_candidate(draft, inventory, plan.read_json(args.fresh_inventory))
            print("OFFICIAL_SCOPED_FINGERPRINTS_MATCH=PASS")
            print("CANDIDATE_REVIEW=" + result["status"])
        else:
            print("FRESH_INVENTORY=NOT_ATTESTED")
        print("PROVISIONING=BLOCKED")
        print("AUTHORIZATION=NONE")
        print("R105C366=OFFLINE_PREFLIGHT_PASS")
        return 0
    except (ValueError, OSError, TypeError, RecursionError) as exc:
        print("R105C366=BLOCKED:" + (str(exc) if type(exc) is plan.Blocked
                                      else type(exc).__name__), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
