"""M3200: exact OCI disaster-recovery thresholds, fail-closed review only."""
from dataclasses import replace
from datetime import datetime,timedelta,timezone

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.oci_recovery_policy import (
    OciOperationalEvidence, assess_oci_evidence,
    CONTRACT, MAX_BACKUP_AGE, MAX_WAL_AGE, MAX_RESTORE_AGE,
)

NOW=datetime(2026,11,4,20,0,tzinfo=timezone.utc)


def good():
    return OciOperationalEvidence(
        environment="HOMOLOGACAO",
        oci_server_deployed=True,
        database_exists=True,
        database_private_network=True,
        tls_verified=True,
        iam_least_privilege=True,
        vault_secret_isolation=True,
        backup_encrypted=True,
        backup_external_copy=True,
        last_full_backup_at=NOW-timedelta(hours=2),
        wal_archiving_supported=True,
        wal_archiving_enabled=True,
        last_wal_archive_at=NOW-timedelta(minutes=3),
        retention_days=35,
        last_disposable_restore_at=NOW-timedelta(days=7),
        measured_rpo_minutes=60,
        measured_rto_minutes=480,
        incident_alerting_enabled=True,
        reconciliation_after_restore_tested=True,
        owner_cost_reviewed=True,
        evidence_external_attestation_ref="CI-EXTERNAL-PROOF-ONLY",
    )


def test_full_evidence_passes_manual_review_not_activation():
    r=assess_oci_evidence(good(),now=NOW)
    assert r.eligible_for_manual_review
    assert r.checks_total==18
    assert r.checks_passed==18
    assert not r.failures
    assert r.oci_provisioning_executed is False
    assert r.terraform_apply_authorized is False
    assert r.financial_activation_authorized is False
    assert r.bank_reconciled is False
    assert r.ledger_written is False


@pytest.mark.parametrize("change,expected",[
    ({"environment":"PRODUCAO"},"ENVIRONMENT_HOMOLOGACAO"),
    ({"oci_server_deployed":False},"OCI_DEPLOYED"),
    ({"database_exists":False},"POSTGRESQL_PROVISIONED"),
    ({"database_private_network":False},"DB_PRIVATE_NETWORK"),
    ({"tls_verified":False},"TLS_VERIFIED"),
    ({"iam_least_privilege":False},"IAM_LEAST_PRIVILEGE"),
    ({"vault_secret_isolation":False},"VAULT_TENANT_ISOLATION"),
    ({"backup_encrypted":False},"DAILY_BACKUP_ENCRYPTED"),
    ({"backup_external_copy":False},"BACKUP_COPY_OUTSIDE_PRIMARY"),
    ({"wal_archiving_supported":False},"WAL_ARCHIVE_15_MINUTES"),
    ({"wal_archiving_enabled":False},"WAL_ARCHIVE_15_MINUTES"),
    ({"retention_days":34},"RETENTION_35_DAYS"),
    ({"retention_days":True},"RETENTION_35_DAYS"),
    ({"measured_rpo_minutes":61},"RPO_60_MINUTES"),
    ({"measured_rpo_minutes":-1},"RPO_60_MINUTES"),
    ({"measured_rto_minutes":481},"RTO_480_MINUTES"),
    ({"measured_rto_minutes":True},"RTO_480_MINUTES"),
    ({"incident_alerting_enabled":False},"INCIDENT_ALERTS"),
    ({"reconciliation_after_restore_tested":False},"POST_RESTORE_RECONCILIATION"),
    ({"owner_cost_reviewed":False},"OWNER_COST_REVIEW"),
    ({"evidence_external_attestation_ref":""},"EXTERNAL_ATTESTATION"),
    ({"evidence_external_attestation_ref":"../../../secret"},"EXTERNAL_ATTESTATION"),
])
def test_missing_compliance_rejected(change,expected):
    r=assess_oci_evidence(replace(good(),**change),now=NOW)
    assert expected in r.failures
    assert not r.eligible_for_manual_review
    assert not r.financial_activation_authorized


@pytest.mark.parametrize("key,age,expected",[
    ("last_full_backup_at",timedelta(hours=24,seconds=1),"DAILY_BACKUP_ENCRYPTED"),
    ("last_wal_archive_at",timedelta(minutes=15,seconds=1),"WAL_ARCHIVE_15_MINUTES"),
    ("last_disposable_restore_at",timedelta(days=90,seconds=1),"RESTORE_90_DAYS"),
    ("last_full_backup_at",timedelta(days=-1),"DAILY_BACKUP_ENCRYPTED"),
    ("last_wal_archive_at",timedelta(days=-1),"WAL_ARCHIVE_15_MINUTES"),
    ("last_disposable_restore_at",timedelta(days=-1),"RESTORE_90_DAYS"),
])
def test_ages_strict(key,age,expected):
    r=assess_oci_evidence(replace(good(),**{key:NOW-age}),now=NOW)
    assert expected in r.failures
    assert not r.eligible_for_manual_review


def test_boundaries_are_inclusive():
    d=replace(good(),
        last_full_backup_at=NOW-MAX_BACKUP_AGE,
        last_wal_archive_at=NOW-MAX_WAL_AGE,
        last_disposable_restore_at=NOW-MAX_RESTORE_AGE,
    )
    r=assess_oci_evidence(d,now=NOW)
    assert r.eligible_for_manual_review


def test_no_evidence_cannot_fake_oci_deployment():
    d=replace(good(),
        oci_server_deployed=False,
        last_full_backup_at=None,
        last_wal_archive_at=None,
        last_disposable_restore_at=None,
    )
    r=assess_oci_evidence(d,now=NOW)
    assert "OCI_DEPLOYED" in r.failures
    assert "DAILY_BACKUP_ENCRYPTED" in r.failures
    assert "WAL_ARCHIVE_15_MINUTES" in r.failures
    assert "RESTORE_90_DAYS" in r.failures


def test_health_is_inert_no_real_oci_or_database():
    with TestClient(app) as c:
        d=c.get("/api/health/features/m3200").json()
    assert d["contract"]==CONTRACT
    assert d["workstream"]=="AI_STUDIO"
    assert d["backup_recovery_policy_in_code"] is True
    assert d["oci_staging_deployed"] is False
    assert d["financial_closing_authorized"] is False
    assert d["real_payments_enabled"] is False


# M42050: exercise the actual writer with synthetic executables, never a DB.
def _m42050_backup_fixture(tmp_path, monkeypatch):
    import os
    from pathlib import Path
    bindir=tmp_path/"fake-bin"
    bindir.mkdir()
    pg=bindir/"pg_dump"
    pg.write_text("""#!/bin/sh
if [ -n "$MOCK_BARRIER" ]; then
  touch "$MOCK_BARRIER/$$" || exit 91
  tries=0
  while :; do
    set -- "$MOCK_BARRIER"/*
    [ "$#" -ge 4 ] && break
    tries=$((tries + 1))
    [ "$tries" -lt 300 ] || exit 92
    sleep 0.02
  done
fi
printf 'SYNTHETIC-DUMP-%s' "$$"
exit "${MOCK_DUMP_EXIT:-0}"
""")
    enc=bindir/"age"
    enc.write_text("""#!/bin/sh
[ "$1" = --recipient ] && [ "$3" = --output ] || exit 99
if [ "$MOCK_EMPTY" = 1 ]; then
  cat >/dev/null
  : > "$4"
else
  { printf 'SYNTHETIC-ENCRYPTED:'; cat; } > "$4"
fi
exit "${MOCK_AGE_EXIT:-0}"
""")
    pg.chmod(0o700)
    enc.chmod(0o700)
    root=Path(__file__).resolve().parents[2]
    script=root/"backend/scripts/backup_age.sh"
    output=tmp_path/"backup.age"
    env={**os.environ,"PATH":str(bindir)+os.pathsep+os.environ["PATH"],
         "PGDATABASE":"ci-no-connection","AGE_RECIPIENT":"synthetic",
         "BACKUP_OUTPUT":str(output),"MOCK_DUMP_EXIT":"0",
         "MOCK_AGE_EXIT":"0","MOCK_EMPTY":"0","MOCK_BARRIER":""}
    return script,output,env


def _m42050_run(script,env):
    import subprocess
    return subprocess.run(["bash",str(script)],env=env,capture_output=True,
                          text=True,timeout=10,check=False)


def _m42050_no_temp(output):
    assert not list(output.parent.glob(".frfinance-backup.*"))


def test_m42050_encrypted_publication_preserves_foreign_partial(tmp_path,monkeypatch):
    script,out,env=_m42050_backup_fixture(tmp_path,monkeypatch)
    partial=out.with_suffix(".age.partial")
    partial.write_bytes(b"foreign")
    result=_m42050_run(script,env)
    assert result.returncode==0, result.stderr
    assert out.read_bytes().startswith(b"SYNTHETIC-ENCRYPTED:SYNTHETIC-DUMP-")
    assert out.stat().st_mode & 0o777 == 0o600
    assert partial.read_bytes()==b"foreign"
    _m42050_no_temp(out)


@pytest.mark.parametrize("change",[
    {"MOCK_DUMP_EXIT":"7"},{"MOCK_AGE_EXIT":"8"},{"MOCK_EMPTY":"1"},
])
def test_m42050_partial_or_empty_pipeline_never_publishes(tmp_path,monkeypatch,change):
    script,out,env=_m42050_backup_fixture(tmp_path,monkeypatch)
    result=_m42050_run(script,{**env,**change})
    assert result.returncode!=0
    assert not out.exists()
    assert "Backup age criado" not in result.stdout
    _m42050_no_temp(out)


@pytest.mark.parametrize("kind",["file","directory","dangling_symlink"])
def test_m42050_existing_destination_never_replaced(tmp_path,monkeypatch,kind):
    script,out,env=_m42050_backup_fixture(tmp_path,monkeypatch)
    missing=tmp_path/"missing"
    if kind=="file":
        out.write_bytes(b"original")
    elif kind=="directory":
        out.mkdir()
    else:
        out.symlink_to(missing)
    result=_m42050_run(script,env)
    assert result.returncode!=0
    assert "Backup age criado" not in result.stdout
    if kind=="file":
        assert out.read_bytes()==b"original"
    elif kind=="directory":
        assert out.is_dir() and not list(out.iterdir())
    else:
        assert out.is_symlink() and not missing.exists()
    _m42050_no_temp(out)


def test_m42050_concurrent_same_target_has_exactly_one_success(tmp_path,monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    script,out,env=_m42050_backup_fixture(tmp_path,monkeypatch)
    barrier=tmp_path/"barrier"
    barrier.mkdir()
    env["MOCK_BARRIER"]=str(barrier)
    with ThreadPoolExecutor(max_workers=4) as pool:
        results=list(pool.map(lambda _: _m42050_run(script,env),range(4)))
    assert len(list(barrier.iterdir()))==4
    assert sum(r.returncode==0 for r in results)==1
    assert sum("Backup age criado" in r.stdout for r in results)==1
    assert out.read_bytes().startswith(b"SYNTHETIC-ENCRYPTED:SYNTHETIC-DUMP-")
    _m42050_no_temp(out)
