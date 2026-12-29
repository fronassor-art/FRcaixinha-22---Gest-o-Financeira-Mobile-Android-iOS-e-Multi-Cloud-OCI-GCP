"""M40600: no runtime attestation invented by a source-only sync."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from backend.scripts.frfinance_m40600_source_sync_only import classify_probe

HEALTH = {"M39800_HEALTH": "FR_FINANCE_ONLINE"}
RESTRICTED = {
    **HEALTH,
    "M39800_STATUS": "BLOCKED_NO_PROCESS_PROOF",
    "M39800_PROC": "ANDROID_PROC_RESTRICTED",
    "M39800_PROCESS_ORIGIN": "AMBIGUOUS_OR_NOT_VISIBLE",
}
ATTESTED = {
    **HEALTH,
    "M39800_STATUS": "PASS_ORIGINAL_FASTAPI_OWNER_IDENTIFIED",
    "M39800_PROCESS_ORIGIN": "ORIGINAL_FR_FINANCE_UVICORN_PROCESS",
}


def test_original_android_restriction_is_advisory_for_source_only():
    assert classify_probe(2, RESTRICTED) == "SOURCE_SYNC_ALLOWED_RUNTIME_OWNER_NOT_ATTESTED"


def test_attested_probe_does_not_attest_runtime_after_sync():
    assert classify_probe(0, ATTESTED) == "SOURCE_SYNC_ALLOWED_RUNTIME_OWNER_ATTESTED_AT_PROBE"


def test_unexpected_error_code_fails_closed():
    assert classify_probe(1, RESTRICTED).startswith("BLOCKED_")


def test_wrong_health_fails_closed():
    assert classify_probe(2, {**RESTRICTED, "M39800_HEALTH": "NOT_ATTESTED"}).startswith("BLOCKED_")


def test_unknown_proc_fails_closed():
    assert classify_probe(2, {**RESTRICTED, "M39800_PROC": "WRONG_WORKTREE"}).startswith("BLOCKED_")


def test_wrong_process_origin_fails_closed():
    assert classify_probe(2, {**RESTRICTED, "M39800_PROCESS_ORIGIN": "WRONG_WORKTREE"}).startswith("BLOCKED_")


def test_mismatched_success_fails_closed():
    assert classify_probe(0, RESTRICTED).startswith("BLOCKED_")


def test_missing_markers_fail_closed():
    assert classify_probe(0, {}).startswith("BLOCKED_")


def test_source_sync_is_only_explicit_git_fast_forward():
    s=(ROOT/"backend/scripts/frfinance_m40600_source_sync_only.py").read_text()
    for marker in ('"merge", "--ff-only", "FETCH_HEAD"', '"core.hooksPath=/dev/null"',
                   '"rev-parse", "FETCH_HEAD"', '"--untracked-files=no"',
                   '"merge-base", "--is-ancestor"', 'PYTHONDONTWRITEBYTECODE'):
        assert marker in s
    assert 'os.system(' not in s
    assert 'shell=True' not in s
    assert '"reset", "--hard"' not in s


def test_real_operations_are_never_performed():
    s=(ROOT/"backend/scripts/frfinance_m40600_source_sync_only.py").read_text()
    for marker in ("M40600_PROCESS_RESTART=NONE", "M40600_RUNTIME_RELOAD=NONE",
                   "M40600_DB_CONNECTIONS=NONE", "M40600_DB_WRITES=NONE",
                   "M40600_MIGRATIONS=NONE", "M40600_PRODUCTION=BLOCKED"):
        assert marker in s


import errno
from backend.scripts import frfinance_m40600_source_sync_only as policy


def complete_runs(target):
    pairs = [
        (name, "pull_request")
        for name in policy.ORACLE_REQUIRED_WORKFLOWS
    ]
    pairs += [
        (policy.ORACLE_MAIN_CI, "push"),
        (policy.ORACLE_POLICY_CI, "push"),
    ]
    return [
        {
            "headSha": target,
            "workflowName": name,
            "event": event,
            "status": "completed",
            "conclusion": "success",
        }
        for name, event in pairs
    ]


def test_oracle_complete_inventory():
    target = "a" * 40
    assert policy.oracle_ci_approved(
        complete_runs(target), target
    )


def test_oracle_missing_workflow():
    target = "a" * 40
    runs = complete_runs(target)
    assert not policy.oracle_ci_approved(runs[1:], target)


def test_oracle_wrong_sha_pending_and_failure():
    target = "a" * 40
    for change in (
        {"headSha": "b" * 40},
        {"status": "in_progress"},
        {"conclusion": "failure"},
        {"conclusion": "cancelled"},
        {"conclusion": "skipped"},
    ):
        runs = complete_runs(target)
        runs[0].update(change)
        assert not policy.oracle_ci_approved(runs, target)


def test_oracle_main_jobs_exact():
    target = "a" * 40
    jobs = [
        {
            "name": name,
            "status": "completed",
            "conclusion": "success",
        }
        for name in policy.ORACLE_REQUIRED_JOBS
    ]
    report = {"headSha": target, "jobs": jobs}
    assert policy.oracle_jobs_approved(report, target)
    assert not policy.oracle_jobs_approved(
        {"headSha": target, "jobs": jobs[:-1]}, target
    )
    jobs[0]["conclusion"] = "failure"
    assert not policy.oracle_jobs_approved(report, target)


def test_oracle_refused_port_not_runtime_attestation():
    assert policy.classify_oracle_port(
        errno.ECONNREFUSED
    ).endswith("RUNTIME_NOT_ATTESTED")


def test_oracle_existing_listener_requires_identity():
    assert policy.classify_oracle_port(0) == (
        "LOCAL_LISTENER_REQUIRES_IDENTITY"
    )


def test_oracle_unknown_transport_blocks():
    for code in (errno.ETIMEDOUT, errno.EACCES, errno.EHOSTUNREACH):
        assert policy.classify_oracle_port(code).startswith("BLOCKED_")


def test_oracle_unreviewed_sql_blocks(monkeypatch):
    import pytest
    monkeypatch.setattr(
        policy, "git", lambda *args: "unexpected.sql"
    )
    with pytest.raises(RuntimeError, match="SQL_INVENTORY"):
        policy.verify_oracle_sql(
            policy.ORACLE_INITIAL_HEAD, "a" * 40
        )


def test_oracle_future_sql_requires_review(monkeypatch):
    import pytest
    monkeypatch.setattr(
        policy, "git", lambda *args: "new.sql"
    )
    with pytest.raises(RuntimeError, match="NEW_SQL_REVIEW"):
        policy.verify_oracle_sql("b" * 40, "a" * 40)


def test_oracle_target_scan_precedes_merge():
    import inspect
    source = inspect.getsource(policy.sync)
    assert source.index("verify_oracle_ci(target)") < (
        source.index("target_static_sql_scan(target)")
    )
    assert source.index("target_static_sql_scan(target)") < (
        source.index('"merge", "--ff-only"')
    )


def test_oracle_target_scanner_change_blocks(monkeypatch):
    import pytest

    monkeypatch.setattr(
        policy,
        "target_source",
        lambda sha, path: sha,
    )

    with pytest.raises(
        RuntimeError,
        match="SCANNER_CHANGE"
    ):
        policy.target_static_sql_scan("a" * 40)


def test_oracle_missing_source_blocks(monkeypatch):
    import pytest
    import subprocess

    monkeypatch.setattr(
        policy.subprocess,
        "run",
        lambda *a, **kw: subprocess.CompletedProcess(
            a, 1, stdout=b"", stderr=b""
        ),
    )

    with pytest.raises(
        RuntimeError,
        match="TARGET_SOURCE"
    ):
        policy.target_source("a" * 40, "missing.py")


def test_r105c245_exact_source_pair():
    from unittest.mock import patch
    from subprocess import CompletedProcess
    from unittest import TestCase

    old = "39186d4d4f4e07f77f19b98545c0a1929720a8ed"
    pins = policy.ORACLE_R105C245_REVIEWED_SQL
    paths = sorted(pins)
    assert len(paths) == 2
    payload = {p: (ROOT / p).read_bytes() for p in paths}
    blobs = {p: pins[p]["blob"] for p in paths}
    delta = list(paths)

    def git(*args):
        if args[0] == "diff":
            return "\n".join(delta)
        assert args[0] == "rev-parse"
        return blobs[args[1].split(":", 1)[1]]

    def read(args, **kwargs):
        assert args[:2] == ["git", "show"]
        return CompletedProcess(args, 0, payload[args[2].split(":", 1)[1]])

    check = TestCase().assertRaisesRegex
    with patch.object(policy, "git", git), patch.object(policy.subprocess, "run", read):
        policy.verify_oracle_sql(old, "a" * 40)
        delta.pop()
        with check(RuntimeError, "SQL_INVENTORY"):
            policy.verify_oracle_sql(old, "a" * 40)
        delta.append(paths[1])
        payload[paths[1]] += b" "
        with check(RuntimeError, "SQL_HASH"):
            policy.verify_oracle_sql(old, "a" * 40)
        payload[paths[1]] = payload[paths[1]][:-1]
        blobs[paths[0]] = "0" * 40
        with check(RuntimeError, "SQL_HASH"):
            policy.verify_oracle_sql(old, "a" * 40)


def test_oracle_missing_push_policy_workflow_blocks():
    target = "a" * 40
    runs = [
        r for r in complete_runs(target)
        if not (r["event"] == "push" and
                r["workflowName"] == policy.ORACLE_POLICY_CI)
    ]
    assert not policy.oracle_ci_approved(runs, target)


def test_source_sync_policy_ci_is_triggered_for_every_push():
    workflow = (
        ROOT / ".github/workflows/frfinance-m40600-source-sync-policy-ci.yml"
    ).read_text()
    triggers = workflow.split("permissions:", 1)[0]
    assert "push:\n    branches: [atualizacao-ai-studio-9b46a63187]" in triggers
    assert "pull_request:" in triggers
    assert "paths:" not in triggers
    assert "paths-ignore:" not in triggers


def test_r105c264_exact_source_pair():
    from unittest.mock import patch
    from subprocess import CompletedProcess
    from unittest import TestCase

    old = "b8a882783ddc4983d0f95efd718292f3a21d39ae"
    pins = policy.ORACLE_R105C264_REVIEWED_SQL
    paths = sorted(pins)
    assert len(paths) == 2
    payload = {p: (ROOT / p).read_bytes() for p in paths}
    blobs = {p: pins[p]["blob"] for p in paths}
    delta = list(paths)

    def git(*args):
        if args[0] == "diff":
            return "\n".join(delta)
        assert args[0] == "rev-parse"
        return blobs[args[1].split(":", 1)[1]]

    def read(args, **kwargs):
        assert args[:2] == ["git", "show"]
        return CompletedProcess(args, 0, payload[args[2].split(":", 1)[1]])

    check = TestCase().assertRaisesRegex
    with patch.object(policy, "git", git), patch.object(policy.subprocess, "run", read):
        policy.verify_oracle_sql(old, "a" * 40)
        delta.pop()
        with check(RuntimeError, "SQL_INVENTORY"):
            policy.verify_oracle_sql(old, "a" * 40)
        delta.append(paths[1])
        payload[paths[1]] += b" "
        with check(RuntimeError, "SQL_HASH"):
            policy.verify_oracle_sql(old, "a" * 40)
        payload[paths[1]] = payload[paths[1]][:-1]
        blobs[paths[0]] = "0" * 40
        with check(RuntimeError, "SQL_HASH"):
            policy.verify_oracle_sql(old, "a" * 40)


def test_r105c265_reviewed_pair_includes_unchanged_forward_sql():
    paths = policy.ORACLE_R105C265_REVIEWED_SQL
    assert set(paths) == {
        "backend/migrations/candidates/r105c258_member_readonly_pilot_acl_rollback.sql",
    }
    assert paths["backend/migrations/candidates/r105c258_member_readonly_pilot_acl_rollback.sql"]["sha256"] == "c5582531caaa97714e8a74dce0fccfd7d29e2d4ce0bc49a22a170728f5fcf298"
    assert paths["backend/migrations/candidates/r105c258_member_readonly_pilot_acl_rollback.sql"]["blob"] == "755be89951fbc9a115d4746d2dd386728211520c"


def test_r105c322_prepared_manifest_pins_exact_pair():
    import hashlib
    import json
    import runpy
    import subprocess
    from unittest.mock import patch
    from unittest import TestCase

    artifacts = runpy.run_path(str(ROOT / "backend/scripts/frfinance_r105c322_manual_acl_artifacts.py"))
    pins = policy.ORACLE_R105C322_REVIEWED_SQL
    assert artifacts["candidate_pins"]() == policy.ORACLE_R105C328_REVIEWED_SQL
    manifest = (ROOT / policy.ORACLE_R105C322_MANIFEST).read_text()
    assert hashlib.sha256(manifest.encode()).hexdigest() == policy.ORACLE_R105C322_MANIFEST_SHA256
    assert json.loads(manifest)["files"] == pins
    assert json.loads(manifest)["apply_authorized"] is False
    paths = sorted(pins)
    old, target = "b"*40, "a"*40
    delta = list(paths)
    predecessor_tree = ""
    # Reconstruct the historical rejected bytes solely for exercising the old
    # source admission tests; the actual renderer must emit the repaired pair.
    content = {p: artifacts["render_candidate"](undo=p.endswith("_rollback.sql")).replace(
        "IF n <> (CASE WHEN true THEN 1 ELSE 0 END)", "IF n <> CASE WHEN true THEN 1 ELSE 0 END").replace(
        "IF n <> (CASE WHEN false THEN 1 ELSE 0 END)", "IF n <> CASE WHEN false THEN 1 ELSE 0 END").encode() for p in paths}
    assert all(hashlib.sha256(content[p]).hexdigest() == pins[p]["sha256"] for p in paths)
    blob = {p: pins[p]["blob"] for p in paths}
    manifests = {old: manifest, target: manifest}

    def git(*args):
        if args[0] == "diff":
            return "\n".join(delta)
        if args[0] == "ls-tree":
            return predecessor_tree
        assert args[0] == "rev-parse"
        return blob[args[1].split(":",1)[1]]

    def read(args, **kwargs):
        assert args[:2] == ["git", "show"]
        return subprocess.CompletedProcess(args, 0, content[args[2].split(":",1)[1]])

    check = TestCase().assertRaisesRegex
    with patch.object(policy,"git",git), patch.object(policy,"target_source",lambda ref,path: manifests[ref]), patch.object(policy.subprocess,"run",read):
        policy.verify_oracle_sql(old,target)
        manifests[old] += " "
        with check(RuntimeError,"R105C322_MANIFEST"):
            policy.verify_oracle_sql(old,target)
        manifests[old] = manifest
        manifests[target] += " "
        with check(RuntimeError,"R105C322_MANIFEST"):
            policy.verify_oracle_sql(old,target)
        manifests[target] = manifest
        predecessor_tree = paths[0]
        with check(RuntimeError,"R105C322_NOT_NEW_PAIR"):
            policy.verify_oracle_sql(old,target)
        predecessor_tree = ""
        delta.pop()
        with check(RuntimeError,"NEW_SQL_REVIEW"):
            policy.verify_oracle_sql(old,target)
        delta.append(paths[1])
        content[paths[0]] += b" "
        with check(RuntimeError,"SQL_HASH"):
            policy.verify_oracle_sql(old,target)
        content[paths[0]] = content[paths[0]][:-1]
        blob[paths[1]] = "0"*40
        with check(RuntimeError,"SQL_HASH"):
            policy.verify_oracle_sql(old,target)

def test_r105c328_replacement_requires_both_manifests_and_exact_predecessor():
    import hashlib
    import json
    import runpy
    import subprocess
    from unittest.mock import patch
    from unittest import TestCase
    artifacts = runpy.run_path(str(ROOT / "backend/scripts/frfinance_r105c322_manual_acl_artifacts.py"))
    previous, revised = policy.ORACLE_R105C322_REVIEWED_SQL, policy.ORACLE_R105C328_REVIEWED_SQL
    paths = sorted(revised)
    old, target = "b"*40, "a"*40
    original = (ROOT / policy.ORACLE_R105C322_MANIFEST).read_text()
    manifest = (ROOT / policy.ORACLE_R105C328_MANIFEST).read_text()
    assert hashlib.sha256(manifest.encode()).hexdigest() == policy.ORACLE_R105C328_MANIFEST_SHA256
    assert json.loads(manifest)["previous_files"] == previous
    assert json.loads(manifest)["files"] == revised == artifacts["candidate_pins"]()
    assert json.loads(manifest)["apply_authorized"] is False
    new = {p: artifacts["render_candidate"](undo=p.endswith("_rollback.sql")) for p in paths}
    prior = {p: new[p].replace("IF n <> (CASE WHEN true THEN 1 ELSE 0 END)", "IF n <> CASE WHEN true THEN 1 ELSE 0 END").replace("IF n <> (CASE WHEN false THEN 1 ELSE 0 END)", "IF n <> CASE WHEN false THEN 1 ELSE 0 END") for p in paths}
    manifests = {(ref, policy.ORACLE_R105C322_MANIFEST): original for ref in (old,target)}
    manifests.update({(ref, policy.ORACLE_R105C328_MANIFEST): manifest for ref in (old,target)})
    delta = list(paths)
    blobs = {(old,p):previous[p]["blob"] for p in paths}
    blobs.update({(target,p):revised[p]["blob"] for p in paths})
    def git(*args):
        if args[0] == "diff":
            return "\n".join(delta)
        if args[0] == "ls-tree":
            return "\n".join(paths)
        assert args[0] == "rev-parse"
        return blobs[tuple(args[1].split(":",1))]
    def source(ref,path):
        return manifests[(ref,path)] if (ref,path) in manifests else prior[path]
    def read(args, **kwargs):
        return subprocess.CompletedProcess(args,0,new[args[2].split(":",1)[1]].encode())
    check = TestCase().assertRaisesRegex
    with patch.object(policy,"git",git), patch.object(policy,"target_source",source), patch.object(policy.subprocess,"run",read):
        policy.verify_oracle_sql(old,target)
        for ref in (old,target):
            manifests[(ref,policy.ORACLE_R105C328_MANIFEST)] += " "
            with check(RuntimeError,"R105C328_MANIFEST"):
                policy.verify_oracle_sql(old,target)
            manifests[(ref,policy.ORACLE_R105C328_MANIFEST)] = manifest
        prior[paths[0]] += " "
        with check(RuntimeError,"R105C328_PREDECESSOR"):
            policy.verify_oracle_sql(old,target)
        prior[paths[0]] = prior[paths[0]][:-1]
        new[paths[1]] += " "
        with check(RuntimeError,"SQL_HASH"):
            policy.verify_oracle_sql(old,target)
        new[paths[1]] = new[paths[1]][:-1]
        delta.pop()
        with check(RuntimeError,"NEW_SQL_REVIEW"):
            policy.verify_oracle_sql(old,target)
