"""R105C105: frozen historical fixture and closed candidate inventory."""
from hashlib import sha1, sha256
from pathlib import Path
import json
import subprocess

import pytest

from backend.scripts import aistudio_migration_inventory as inventory
from backend.scripts import frfinance_m40800_migration_delta_readonly as delta
from backend.scripts import frfinance_m42540_release_schema_plan as plan
from backend.scripts import frfinance_m42820_original_schema_review as review
from backend.scripts import frfinance_m42871_existing_dependency_bundle as bundle


ROOT = Path(__file__).resolve().parents[2]
OLD = ROOT / "backend/tests/sql/m41320_v23_candidate_ci_only.sql"
NEW = ROOT / "backend/tests/sql/r105c102_v23_attested_ci_only.sql"
OLD_BLOB = "243d7fd1ae841f85f9531118855741956151ad75"
NEW_BLOB = "df3e7af3b3ec21b3e4f4d0902e81c16dde5dc6c4"


def blob(raw):
    return sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()


def test_historical_fixture_and_review_pins_are_unchanged():
    original, attested = OLD.read_bytes(), NEW.read_bytes()
    assert blob(original) == review.BLOB == bundle.BLOB == OLD_BLOB
    assert blob(attested) == NEW_BLOB
    source_plan = json.loads((ROOT / "docs/FR_FINANCE_M42810_V23_MIGRATION_SOURCE_PLAN.json").read_text())
    assert source_plan["source"] == {"path": "backend/tests/sql/m41320_v23_candidate_ci_only.sql",
                                     "git_blob_sha": OLD_BLOB, "line_count": 1569}
    assert original != attested
    assert review.build_draft(original).startswith("-- M42820: REVIEW DRAFT")
    assert bundle.build_body(original, bundle.CI_ROLES)
    with pytest.raises(review.DraftDenied, match="M42820_PINNED_SQL_CHANGED"):
        review.build_draft(attested)
    workflow = (ROOT / ".github/workflows/validacao-atualizacao.yml").read_text()
    assert workflow.count('Path("backend/tests/sql/m41320_v23_candidate_ci_only.sql")') == 1
    assert f'hexdigest()=="{OLD_BLOB}"' in workflow
    assert "-f backend/tests/sql/r105c102_v23_attested_ci_only.sql" in workflow
    assert sha256(original).hexdigest() == "70502c69d1e387994e0c4e16e0b83505a86b0f3d3ce713ec771724b7c110e3ab"
    assert sha256(attested).hexdigest() == "48f6007b5fe0836fd5f73154ab5566c33e3008aed0b1fe3af30ecad2e7e809f2"


def test_only_three_candidate_sql_are_classified_without_historical_registry_change():
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    tracked = plan.tracked_blobs(ROOT, head)
    tree_blobs = dict(tracked)
    for path in plan.CANDIDATE_SQL:
        tracked[path] = plan.blob_sha((ROOT / path).read_bytes())
    rows = plan.candidate_inventory(ROOT, tracked)
    assert len(rows) == 3
    assert {r["path"] for r in rows} == set(plan.CANDIDATE_SQL)
    for row in rows:
        assert row["version"] == "R105C111"
        assert row["classification"] == "CANDIDATE_ONLY"
        assert row["application"] == "DO_NOT_APPLY"
        assert row["prerequisite"] == "OPERATIONAL_AUTHORIZATION_REQUIRED"
        assert row["apply_authorized"] is False
        assert delta.needs_independent_migration_review(row["path"])
    operational = plan.r105c173_174_inventory(ROOT, tree_blobs)
    assert len(operational) == 4
    assert {row["path"] for row in operational} == set(plan.R105C173_174_OPERATIONAL_CANDIDATES)
    assert all(row["apply_authorized"] is False for row in operational)
    historical = {entry["source_path"] for entry in json.loads(inventory.CATALOG.read_text())["entries"]}
    assert not historical.intersection(plan.CANDIDATE_SQL)
    if all(tree_blobs[path] == tracked[path] for path in plan.CANDIDATE_SQL):
        dossier = plan.build_plan(head)
        assert dossier["candidate_sql"] == rows
        assert dossier["operational_candidates"] == (operational + plan.r105c175_inventory(ROOT, tree_blobs) + plan.r105c208_operational_inventory(ROOT, tree_blobs) + plan.r105c231_operational_inventory(ROOT, tree_blobs) + plan.r105c238_owner_acl_inventory(ROOT, tree_blobs))
        assert dossier["production"] == "BLOCKED"
        assert dossier["migrations_authorized"] is False
    else:
        with pytest.raises(plan.PlanDenied, match="M42540_SOURCE_DRIFT"):
            plan.build_plan(head)



def test_sql110_113_historical_blobs_remain_exact():
    expected = {
        "migrations:110": "a785e05bf20ae37c3bccf96ca2f8b2ff3604b35d",
        "migrations:111": "1fbe349b7d785eb3e5bc7852f84cd01f2b465ae1",
        "migrations:112": "10da8aaef7beb3d6559a14d064be53e1aae5a01f",
        "migrations:113": "33c94b871602a8ad93f86bd7a724a8638124ff0f",
    }
    entries = json.loads(inventory.CATALOG.read_text())["entries"]
    selected = {entry["id"]: entry for entry in entries if entry["id"] in expected}
    assert set(selected) == set(expected)
    for ident, pinned in expected.items():
        entry = selected[ident]
        assert entry["source_blob_sha"] == pinned
        assert blob((ROOT / entry["source_path"]).read_bytes()) == pinned


@pytest.mark.parametrize("drift", ["missing", "extra", "blob", "manifest"])
def test_candidate_inventory_fails_closed_on_drift(drift):
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    tracked = plan.tracked_blobs(ROOT, head)
    if drift == "missing":
        tracked.pop(next(iter(plan.CANDIDATE_SQL)))
    elif drift == "extra":
        tracked["backend/migrations/candidates/unreviewed.sql"] = "a" * 40
    elif drift == "blob":
        tracked[next(iter(plan.CANDIDATE_SQL))] = "a" * 40
    else:
        tracked[plan.CANDIDATE_MANIFEST] = "a" * 40
    with pytest.raises(plan.PlanDenied):
        plan.candidate_inventory(ROOT, tracked)


def test_unexpected_tracked_sql_path_is_rejected_before_catalog_read(monkeypatch):
    unexpected = (b"100644 blob " + b"a" * 40
                  + b"\tbackend/migrations/candidates/unreviewed.sql\0")
    monkeypatch.setattr(plan, "git", lambda *_args: unexpected)
    with pytest.raises(plan.PlanDenied, match="M42540_TREE"):
        plan.tracked_blobs(ROOT, "0" * 40)


@pytest.mark.parametrize("drift", ["missing", "blob", "hash"])
def test_r105c175_candidate_inventory(drift, monkeypatch):
    head = subprocess.check_output(
        ["git", "rev-parse", "HEAD"],
        cwd=ROOT, text=True
    ).strip()
    tracked = plan.tracked_blobs(ROOT, head)
    rows = plan.r105c175_inventory(ROOT, tracked)
    assert len(rows) == 2
    assert all(
        row["classification"] == "CANDIDATE_ONLY"
        and row["application"] == "DO_NOT_APPLY"
        and row["apply_authorized"] is False
        for row in rows
    )
    path = next(iter(plan.R105C175_OPERATIONAL_CANDIDATES))
    if drift == "missing":
        tracked.pop(path)
    elif drift == "blob":
        tracked[path] = "a" * 40
    else:
        monkeypatch.setitem(
            plan.R105C175_OPERATIONAL_CANDIDATES,
            path, "0" * 64
        )
    with pytest.raises(plan.PlanDenied):
        plan.r105c175_inventory(ROOT, tracked)



def test_r105c231_operational_inventory_is_hash_pinned_and_not_authorized():
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    tracked = plan.tracked_blobs(ROOT, head)
    rows = plan.r105c231_operational_inventory(ROOT, tracked)
    assert {row["path"] for row in rows} == set(plan.R105C231_OPERATIONAL_CANDIDATES)
    assert all(row["apply_authorized"] is False for row in rows)
    assert all(row["application"] == "OWNER_AUTHORIZATION_REQUIRED" for row in rows)
    assert all(row["execution_scope"] == "ORACLE_OPERATIONAL_GUARDED" for row in rows)

def test_r105c208_closed_ci_inventory():
    head = subprocess.check_output(
        ["git", "rev-parse", "HEAD"],
        cwd=ROOT, text=True
    ).strip()

    tracked = plan.tracked_blobs(ROOT, head)
    rows = plan.r105c208_ci_inventory(ROOT, tracked)

    assert len(rows) == 2
    assert {r["path"] for r in rows} == set(
        plan.R105C208_CI_ONLY_CANDIDATES
    )

    for row in rows:
        assert row["classification"] == "CANDIDATE_ONLY"
        assert row["execution_scope"] == "DISPOSABLE_CI_ONLY"
        assert row["application"] == "DO_NOT_APPLY"
        assert row["apply_authorized"] is False

    dossier = plan.build_plan(head)
    assert dossier["ci_only_candidates"] == rows

    operational = {
        r["path"] for r in dossier["operational_candidates"]
    }
    assert not operational.intersection(
        plan.R105C208_CI_ONLY_CANDIDATES
    )
    assert dossier["production"] == "BLOCKED"
    assert dossier["migrations_authorized"] is False


@pytest.mark.parametrize("drift", ["missing", "blob", "hash"])
def test_r105c208_inventory_rejects_drift(drift, monkeypatch):
    head = subprocess.check_output(
        ["git", "rev-parse", "HEAD"],
        cwd=ROOT, text=True
    ).strip()

    tracked = plan.tracked_blobs(ROOT, head)
    path = next(iter(plan.R105C208_CI_ONLY_CANDIDATES))

    if drift == "missing":
        tracked.pop(path)
    elif drift == "blob":
        tracked[path] = "0" * 40
    else:
        monkeypatch.setitem(
            plan.R105C208_CI_ONLY_CANDIDATES,
            path, "0" * 64
        )

    with pytest.raises(plan.PlanDenied, match="M42540_R105C208"):
        plan.r105c208_ci_inventory(ROOT, tracked)


@pytest.mark.parametrize("drift", ["missing", "blob", "hash"])
def test_r105c238_owner_acl_closed_inventory(drift, monkeypatch):
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    tracked = plan.tracked_blobs(ROOT, head)
    rows = plan.r105c238_owner_acl_inventory(ROOT, tracked)
    assert len(rows) == 2
    assert all(row["apply_authorized"] is False for row in rows)
    assert all(row["application"] == "OWNER_AUTHORIZATION_REQUIRED" for row in rows)
    path = next(iter(plan.R105C238_OWNER_ACL_CANDIDATES))
    if drift == "missing":
        tracked.pop(path)
    elif drift == "blob":
        tracked[path] = "a" * 40
    else:
        monkeypatch.setitem(plan.R105C238_OWNER_ACL_CANDIDATES, path, "0" * 64)
    with pytest.raises(plan.PlanDenied, match="M42540_R105C238"):
        plan.r105c238_owner_acl_inventory(ROOT, tracked)
