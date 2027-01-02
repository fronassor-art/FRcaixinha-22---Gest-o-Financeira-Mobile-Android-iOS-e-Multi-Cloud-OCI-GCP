"""R105C67 offline security regressions; no OCI, provider, or DB access."""
import hashlib
import json
import os
from pathlib import Path
import stat

import httpx
import pytest

from app import mp_sandbox_probe as sandbox
from app.mp_sandbox_probe import (
    MP_SANDBOX_APPLICATION_ID, SandboxAttemptJournal, SandboxProbeBlocked,
    SandboxServerConfig, build_synthetic_pix_command, load_private_config,
    parse_private_config, prepare_sandbox_recovery_plan,
)
from app.oci_secret_bridge import SecretValue
from scripts.frfinance_r105c65_users_me_readonly import (
    IdentityReadBlocked, check_users_me_identity,
)

RECEIVER = "9283746501"  # synthetic fixture only
OCID = "ocid1.vaultsecret.oc1.iad.abcdefgh1234"


def values(path="/tmp/attempt.jsonl", receiver=RECEIVER):
    return {
        "MP_SANDBOX_RECEIVER_ACCOUNT_ID": receiver,
        "MP_SANDBOX_APPLICATION_ID": MP_SANDBOX_APPLICATION_ID,
        "MP_TEST_ACCESS_TOKEN_SECRET_OCID": OCID,
        "OCI_REGION": "us-ashburn-1",
        "MP_SANDBOX_CREDENTIAL_ENVIRONMENT": "TEST",
        "MP_SANDBOX_ATTEMPT_JOURNAL_PATH": path,
    }


def encoded(v):
    return "".join(f"{key}={value}\n" for key, value in v.items()).encode()


def test_private_config_parser_strict_positive_and_negative():
    valid = values()
    assert parse_private_config(encoded(valid)) == valid
    bad_inputs = [
        encoded(valid) + b"OCI_REGION=us-ashburn-1\n",  # duplicate
        encoded(valid) + b"UNKNOWN=value\n",          # unknown
        encoded(valid).replace(b"TEST\n", b"TEST;touch /tmp/x\n"),
        encoded(valid).replace(b"TEST\n", b"'TEST'\n"),
        encoded(valid).replace(b"TEST\n", b"${TOKEN}\n"),
        encoded(valid).replace(b"TEST\n", b"TEST\r\n"),
        encoded(valid)[:-1],
        encoded(valid) + b"\n",
        b"\xff" + encoded(valid),
        encoded({key: value for key, value in valid.items()
                 if key != "OCI_REGION"}),
    ]
    for raw in bad_inputs:
        with pytest.raises(SandboxProbeBlocked):
            parse_private_config(raw)
    with pytest.raises(SandboxProbeBlocked):
        SandboxServerConfig.from_server_environment(values(path="/tmp/a/../b"))


def test_private_loader_owner_pin_and_file_permissions(tmp_path, monkeypatch):
    path = tmp_path / "sandbox.conf"
    path.write_bytes(encoded(values(path=str(tmp_path / "attempt.jsonl"))))
    path.chmod(0o640)
    original_lstat = Path.lstat
    original_fstat = os.fstat
    def adjusted(info, *, mode=None, uid=0):
        fields = list(info)
        fields[stat.ST_MODE] = info.st_mode if mode is None else mode
        fields[stat.ST_UID] = uid
        return os.stat_result(fields)
    parent_fake = adjusted(original_lstat(tmp_path), mode=stat.S_IFDIR | 0o700)
    def fake_fstat(fd):
        return adjusted(original_fstat(fd), mode=stat.S_IFREG | 0o640)
    monkeypatch.setattr(Path, "lstat", lambda self: parent_fake if self == tmp_path else original_lstat(self))
    monkeypatch.setattr(sandbox.os, "fstat", fake_fstat)
    monkeypatch.setattr(sandbox, "_APPROVED_RECEIVER_SHA256", hashlib.sha256(RECEIVER.encode()).hexdigest())
    assert load_private_config(path).receiver_account_id == RECEIVER
    monkeypatch.setattr(sandbox, "_APPROVED_RECEIVER_SHA256", "0" * 64)
    with pytest.raises(SandboxProbeBlocked, match="owner-approved"):
        load_private_config(path)
    monkeypatch.setattr(sandbox, "_APPROVED_RECEIVER_SHA256", hashlib.sha256(RECEIVER.encode()).hexdigest())
    monkeypatch.setattr(sandbox.os, "fstat", lambda fd: adjusted(
        original_fstat(fd), mode=stat.S_IFREG | 0o644))
    with pytest.raises(SandboxProbeBlocked, match="custody"):
        load_private_config(path)
    monkeypatch.setattr(sandbox.os, "fstat", original_fstat)


@pytest.mark.parametrize("mode,accepted", [
    ("absent", True), (False, True), (None, False), (True, False),
    (0, False), ("false", False), ([], False), ({}, False),
])
def test_live_mode_contract_exact_boolean_false_or_absent(mode, accepted):
    cfg = SandboxServerConfig.from_server_environment(values())
    payload = {"user_id": RECEIVER, "integration_data": {"application_id": MP_SANDBOX_APPLICATION_ID}}
    if mode != "absent":
        payload["live_mode"] = mode
    if accepted:
        sandbox._validate_sandbox_order_response(payload=payload, config=cfg)
    else:
        with pytest.raises(SandboxProbeBlocked):
            sandbox._validate_sandbox_order_response(payload=payload, config=cfg)


@pytest.mark.asyncio
async def test_injected_transport_must_be_exact_mock_transport():
    cfg = SandboxServerConfig.from_server_environment(values())
    with pytest.raises(IdentityReadBlocked, match="SIMULATED_TRANSPORT_REQUIRED"):
        await check_users_me_identity(config=cfg, token=SecretValue("synthetic"),
                                      transport=httpx.AsyncHTTPTransport())
    class DerivedMock(httpx.MockTransport):
        pass
    with pytest.raises(IdentityReadBlocked, match="SIMULATED_TRANSPORT_REQUIRED"):
        await check_users_me_identity(config=cfg, token=SecretValue("synthetic"),
                                      transport=DerivedMock(lambda request: httpx.Response(200)))


def test_journal_schema_sequence_transition_and_permissions(tmp_path):
    path = tmp_path / "attempt.jsonl"
    journal = SandboxAttemptJournal(path)
    command = build_synthetic_pix_command(receiver_account_id=RECEIVER)
    journal.reserve_once(command)
    first = json.loads(path.read_text())
    first["seq"] = 2
    first["hash"] = journal._event_hash(first)
    path.write_text(json.dumps(first) + "\n")
    with pytest.raises(SandboxProbeBlocked, match="corrupt"):
        journal.inspect_readonly()
    path.write_text(json.dumps({**first, "seq": 1, "extra": 1}) + "\n")
    with pytest.raises(SandboxProbeBlocked, match="corrupt"):
        journal.inspect_readonly()
    path.chmod(0o644)
    with pytest.raises(SandboxProbeBlocked, match="custody"):
        journal.inspect_readonly()
    path.chmod(0o600)
    path.unlink()
    path.symlink_to(tmp_path / "target")
    with pytest.raises(SandboxProbeBlocked):
        journal.inspect_readonly()


def test_journal_rejects_hash_consistent_invalid_transition(tmp_path):
    path = tmp_path / "attempt.jsonl"
    journal = SandboxAttemptJournal(path)
    journal.reserve_once(build_synthetic_pix_command(receiver_account_id=RECEIVER))
    first = json.loads(path.read_text())
    second = {"state": "ACKNOWLEDGED", "seq": 2, "prev_hash": first["hash"]}
    second["hash"] = journal._event_hash(second)
    path.write_text(json.dumps(first) + "\n" + json.dumps(second) + "\n")
    with pytest.raises(SandboxProbeBlocked, match="corrupt"):
        journal.inspect_readonly()


def test_partial_write_fails_closed_and_short_write_can_complete(tmp_path, monkeypatch):
    path = tmp_path / "partial.jsonl"
    journal = SandboxAttemptJournal(path)
    command = build_synthetic_pix_command(receiver_account_id=RECEIVER)
    original = os.write
    count = 0
    def broken(fd, data):
        nonlocal count
        count += 1
        if count == 1:
            return original(fd, data[:5])
        raise OSError("synthetic disk failure")
    with monkeypatch.context() as patch:
        patch.setattr(sandbox.os, "write", broken)
        with pytest.raises(SandboxProbeBlocked, match="I/O failure"):
            journal.reserve_once(command)
    with pytest.raises(SandboxProbeBlocked, match="corrupt"):
        journal.inspect_readonly()
    second = SandboxAttemptJournal(tmp_path / "short.jsonl")
    count = 0
    def short(fd, data):
        nonlocal count
        count += 1
        return original(fd, data[:5] if count == 1 else data)
    with monkeypatch.context() as patch:
        patch.setattr(sandbox.os, "write", short)
        assert second.reserve_once(command) == "RESERVED"
    assert second.inspect_readonly()["state"] == "RESERVED"


def test_fsync_failure_does_not_authorize_replay(tmp_path, monkeypatch):
    journal = SandboxAttemptJournal(tmp_path / "sync.jsonl")
    command = build_synthetic_pix_command(receiver_account_id=RECEIVER)
    original = os.fsync
    count = 0
    def broken(fd):
        nonlocal count
        count += 1
        if count == 2:
            raise OSError("synthetic fsync failure")
        return original(fd)
    with monkeypatch.context() as patch:
        patch.setattr(sandbox.os, "fsync", broken)
        with pytest.raises(SandboxProbeBlocked, match="I/O failure"):
            journal.reserve_once(command)
    with pytest.raises(SandboxProbeBlocked, match="replay blocked"):
        journal.reserve_once(command)


def test_recovery_plan_reads_reference_and_date_window_without_write(tmp_path):
    path = tmp_path / "attempt.jsonl"
    cfg = SandboxServerConfig.from_server_environment(values(path=str(path)))
    journal = SandboxAttemptJournal(path)
    command = build_synthetic_pix_command(receiver_account_id=RECEIVER)
    journal.reserve_once(command)
    journal.transition("DISPATCHING")
    journal.transition("UNCERTAIN")
    before = path.stat().st_mtime_ns
    plan = prepare_sandbox_recovery_plan(
        config=cfg, journal=journal, external_reference=command.external_reference,
        start_date="2026-12-01", end_date="2026-12-17")
    assert plan.journal_state == "UNCERTAIN"
    assert plan.post_allowed is False and plan.financial_effect is False
    assert path.stat().st_mtime_ns == before
    with pytest.raises(SandboxProbeBlocked, match="reference"):
        prepare_sandbox_recovery_plan(config=cfg, journal=journal,
            external_reference="other", start_date="2026-12-01", end_date="2026-12-17")
    with pytest.raises(SandboxProbeBlocked, match="date"):
        prepare_sandbox_recovery_plan(config=cfg, journal=journal,
            external_reference=command.external_reference,
            start_date="2026-01-01", end_date="2026-12-17")
    with pytest.raises(SandboxProbeBlocked, match="replay blocked"):
        journal.reserve_once(command)


def test_journal_rejects_insecure_lock_and_directory(tmp_path):
    path = tmp_path / "attempt.jsonl"
    journal = SandboxAttemptJournal(path)
    journal.lock_path.write_text("")
    journal.lock_path.chmod(0o644)
    with pytest.raises(SandboxProbeBlocked, match="custody"):
        journal.reserve_once(build_synthetic_pix_command(receiver_account_id=RECEIVER))
    journal.lock_path.chmod(0o600)
    tmp_path.chmod(0o755)
    with pytest.raises(SandboxProbeBlocked, match="directory custody"):
        SandboxAttemptJournal(path)
    tmp_path.chmod(0o700)


def test_recovery_missing_journal_does_not_create_lock(tmp_path):
    path = tmp_path / "missing.jsonl"
    cfg = SandboxServerConfig.from_server_environment(values(path=str(path)))
    journal = SandboxAttemptJournal(path)
    command = build_synthetic_pix_command(receiver_account_id=RECEIVER)
    with pytest.raises(SandboxProbeBlocked, match="absent"):
        prepare_sandbox_recovery_plan(
            config=cfg, journal=journal,
            external_reference=command.external_reference,
            start_date="2026-12-01", end_date="2026-12-17")
    assert not path.exists()
    assert not journal.lock_path.exists()


def test_old_authorization_marker_cannot_reach_vault(monkeypatch, capsys):
    from scripts import frfinance_r105c65_users_me_readonly as executor
    cfg = SandboxServerConfig.from_server_environment(values())
    monkeypatch.setattr(executor, "load_private_config", lambda: cfg)
    monkeypatch.setattr(executor, "vault_test_token_in_memory",
                        lambda **kwargs: (_ for _ in ()).throw(AssertionError("vault reached")))
    assert executor.main(["--execute-readonly", "--authorization",
                          "AUTORIZO_R105C65_USERS_ME_READONLY_" + RECEIVER]) == 2
    assert "SPECIFIC_AUTHORIZATION_REQUIRED" in capsys.readouterr().out


def test_directory_fsync_failure_blocks_replay_after_record(tmp_path, monkeypatch):
    journal = SandboxAttemptJournal(tmp_path / "directory-sync.jsonl")
    command = build_synthetic_pix_command(receiver_account_id=RECEIVER)
    original = os.fsync
    count = 0
    def broken(fd):
        nonlocal count
        count += 1
        if count == 3:  # lock directory, journal file, journal directory
            raise OSError("synthetic directory fsync failure")
        return original(fd)
    with monkeypatch.context() as patch:
        patch.setattr(sandbox.os, "fsync", broken)
        with pytest.raises(SandboxProbeBlocked, match="I/O failure"):
            journal.reserve_once(command)
    assert count == 3
    with pytest.raises(SandboxProbeBlocked, match="replay blocked"):
        journal.reserve_once(command)


def test_journal_rejects_multiple_hard_links(tmp_path, monkeypatch):
    path = tmp_path / "linked.jsonl"
    journal = SandboxAttemptJournal(path)
    journal.reserve_once(build_synthetic_pix_command(receiver_account_id=RECEIVER))
    original = os.fstat
    def two_links(fd):
        fields = list(original(fd))
        fields[stat.ST_NLINK] = 2
        return os.stat_result(fields)
    with monkeypatch.context() as patch:
        patch.setattr(sandbox.os, "fstat", two_links)
        with pytest.raises(SandboxProbeBlocked, match="custody"):
            journal.inspect_readonly()
