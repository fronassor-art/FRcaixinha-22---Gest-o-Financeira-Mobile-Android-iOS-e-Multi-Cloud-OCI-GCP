"""M37323-M37330: inert, read-only OCI bootstrap templates & contract tests."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import shutil
import sys
from dataclasses import replace

import pytest

from app.oci_staging_bootstrap_plan import (
    BootstrapPlanBlocked,ROOT_RELATIVE,TEMPLATES,
    _CRITICAL_BLOCKERS,inspect_plan_only,
)

ROOT=Path(__file__).resolve().parents[2]


def fixture_repo(tmp_path):
    target=tmp_path/ROOT_RELATIVE
    target.mkdir(parents=True)
    source=ROOT/ROOT_RELATIVE
    for filename in TEMPLATES:
        shutil.copyfile(source/filename,target/filename)
    return tmp_path


def rewrite(root,filename,old,new):
    path=root/ROOT_RELATIVE/filename
    text=path.read_text()
    assert old in text
    path.write_text(text.replace(old,new))


def test_existing_deploy_templates_are_inert_and_secure():
    result=inspect_plan_only(ROOT)
    assert result.checked_templates==3
    assert len(result.content_sha256)==64
    assert result.files_read_only
    assert result.existing_vcn_reuse_only
    assert result.backend_loopback_only
    assert result.internet_https_requires_future_approval
    assert result.blocked_gates==_CRITICAL_BLOCKERS
    for flag in ("cloud_mutations","sql_applied","deployment_authorized",
                 "paid_resource_authorized","production_auth_authorized",
                 "user_activation_authorized","real_pix_authorized"):
        assert getattr(result,flag) is False


def test_checksum_deterministic_with_identical_repo_files(tmp_path):
    copied=fixture_repo(tmp_path)
    assert inspect_plan_only(ROOT).content_sha256==inspect_plan_only(copied).content_sha256


def test_missing_template_fails_closed(tmp_path):
    copied=fixture_repo(tmp_path)
    (copied/ROOT_RELATIVE/TEMPLATES[0]).unlink()
    with pytest.raises(BootstrapPlanBlocked,match="TEMPLATE_MISSING"):
        inspect_plan_only(copied)


def test_symlink_not_accepted(tmp_path):
    copied=fixture_repo(tmp_path)
    link=copied/ROOT_RELATIVE/TEMPLATES[0]
    link.unlink()
    link.symlink_to(ROOT/ROOT_RELATIVE/TEMPLATES[0])
    with pytest.raises(BootstrapPlanBlocked,match="SYMLINK"):
        inspect_plan_only(copied)


@pytest.mark.parametrize("filename,old,new",[
    (TEMPLATES[0],"--host 127.0.0.1","--host 0.0.0.0"),
    (TEMPLATES[0],"--port 8000","--port 5432"),
    (TEMPLATES[0],"--port 8000","--port 5433"),
    (TEMPLATES[1],"reverse_proxy 127.0.0.1:8000","reverse_proxy 0.0.0.0:8000"),
    (TEMPLATES[2],"ENVIRONMENT=homologation","ENVIRONMENT=production"),
    (TEMPLATES[2],"FRC_MP_ACCEPT_LIVE_NOTIFICATIONS=0","FRC_MP_ACCEPT_LIVE_NOTIFICATIONS=1"),
    (TEMPLATES[2],"FR_FINANCE_PIX_REAL=0","FR_FINANCE_PIX_REAL=1"),
    (TEMPLATES[2],"FRC_MP_OCI_STAGING_ENABLED=0","FRC_MP_OCI_STAGING_ENABLED=1"),
    (TEMPLATES[2],"FR_FINANCE_REAL_USER_ACTIVATION=0","FR_FINANCE_REAL_USER_ACTIVATION=1"),
    (TEMPLATES[2],"FR_FINANCE_REAL_MAIL=0","FR_FINANCE_REAL_MAIL=1"),
])
def test_unsafe_bind_or_activation_remains_blocked(tmp_path,filename,old,new):
    copied=fixture_repo(tmp_path)
    rewrite(copied,filename,old,new)
    with pytest.raises(BootstrapPlanBlocked):
        inspect_plan_only(copied)


@pytest.mark.parametrize("filename,required",[
    (TEMPLATES[0],"NoNewPrivileges=true"),
    (TEMPLATES[0],"ConditionPathExists=/etc/fr-finance/explicitly-reviewed-staging-deploy"),
    (TEMPLATES[0],"EnvironmentFile=/run/fr-finance/runtime.env"),
    (TEMPLATES[0],"ProtectSystem=strict"),
    (TEMPLATES[0],"ProtectHome=true"),
    (TEMPLATES[1],"Strict-Transport-Security"),
    (TEMPLATES[1],"handle @public_api"),
    (TEMPLATES[1],"respond 404"),
    (TEMPLATES[2],"ENVIRONMENT=homologation"),
])
def test_missing_safety_prerequisite_fails_closed(tmp_path,filename,required):
    copied=fixture_repo(tmp_path)
    rewrite(copied,filename,required,"UNSET")
    with pytest.raises(BootstrapPlanBlocked,match="SECURITY_REQUIREMENT_MISSING"):
        inspect_plan_only(copied)


def test_proxy_duplicate_backend_not_allowed(tmp_path):
    copied=fixture_repo(tmp_path)
    path=copied/ROOT_RELATIVE/TEMPLATES[1]
    path.write_text(path.read_text()+"\nreverse_proxy 127.0.0.1:8000\n")
    with pytest.raises(BootstrapPlanBlocked,match="PROXY_SCOPE_INVALID"):
        inspect_plan_only(copied)


def test_proxy_multiple_host_placeholders_not_allowed(tmp_path):
    copied=fixture_repo(tmp_path)
    path=copied/ROOT_RELATIVE/TEMPLATES[1]
    path.write_text(path.read_text()+"\n# {$FR_FINANCE_API_FQDN}\n")
    with pytest.raises(BootstrapPlanBlocked,match="HOST_PLACEHOLDER_INVALID"):
        inspect_plan_only(copied)


def test_duplicate_runtime_flag_not_allowed(tmp_path):
    copied=fixture_repo(tmp_path)
    path=copied/ROOT_RELATIVE/TEMPLATES[2]
    path.write_text(path.read_text()+"\nENVIRONMENT=homologation\n")
    with pytest.raises(BootstrapPlanBlocked,match="RUNTIME_FLAGS_NOT_DISABLED"):
        inspect_plan_only(copied)


def test_private_material_not_stored_in_templates():
    for filename in TEMPLATES:
        body=(ROOT/ROOT_RELATIVE/filename).read_text()
        for forbidden in (
            "BEGIN PRIVATE KEY","sk_live_","APP_SECRET=",
            "AUTH_SECRET=","DATABASE_URL=","postgresql://",
            "oci compute instance launch","terraform apply",
            "oci kms management vault create",
        ):
            assert forbidden not in body
    # The design is a proposal; it has no runnable Terraform or IAM changes.
    assert not list((ROOT/ROOT_RELATIVE).glob("*.tf"))


def test_plan_only_script_reports_no_deployment(capsys):
    path=ROOT/"backend/scripts/aistudio_oci_staging_bootstrap_plan_only.py"
    spec=importlib.util.spec_from_file_location("m37330_bootstrap",path)
    mod=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.main()==0
    output=capsys.readouterr().out
    assert "M37330_BOOTSTRAP=PLAN_ONLY_PASS" in output
    assert "M37330_TEMPLATES=3" in output
    assert "M37330_EXECUTABLE_DEPLOYMENT=NO" in output
    assert "OCI_DEPLOYMENT_AUTHORIZED=NO" in output
    assert "PIX_REAL=OFF" in output
    assert "REAL_USER_ACTIVATION=OFF" in output


def test_source_is_offline_no_mutating_external_calls():
    paths=[
        ROOT/"backend/app/oci_staging_bootstrap_plan.py",
        ROOT/"backend/scripts/aistudio_oci_staging_bootstrap_plan_only.py",
    ]
    combined="\n".join(path.read_text() for path in paths)
    for operation in ("subprocess.","os.system(","requests.","httpx.",
                      "oci.core.","oci.key_management.",
                      "create_vault(","create_instance(","psycopg.connect(",
                      "asyncpg.connect("):
        assert operation not in combined


# M42000 regression: all old required tokens may remain present while later
# directives or comments change the effective configuration.
@pytest.mark.parametrize("filename,suffix",[
    (TEMPLATES[0],"\n[Service]\nUser=root\n"),
    (TEMPLATES[0],"\n[Service]\nNoNewPrivileges=false\n"),
    (TEMPLATES[0],"\n[Service]\nExecStartPre=/usr/bin/true\n"),
    (TEMPLATES[0],"\n[Service]\nEnvironmentFile=/tmp/other.env\n"),
    (TEMPLATES[0],"\n[Service]\nExecStart=\nExecStart=/usr/bin/true\n"),
    (TEMPLATES[1],"\n:8080 { respond 200 }\n"),
    (TEMPLATES[1],"\nimport extra.caddy\n"),
    (TEMPLATES[2],"\n# unreviewed comment\n"),
])
def test_m42000_unreviewed_bytes_blocked(tmp_path,filename,suffix):
    copied=fixture_repo(tmp_path)
    path=copied/ROOT_RELATIVE/filename
    path.write_text(path.read_text()+suffix)
    with pytest.raises(BootstrapPlanBlocked,match="TEMPLATE_UNREVIEWED_BYTES"):
        inspect_plan_only(copied)


def test_m42000_commented_required_directive_is_not_accepted(tmp_path):
    copied=fixture_repo(tmp_path)
    rewrite(copied,TEMPLATES[0],"NoNewPrivileges=true","# NoNewPrivileges=true")
    with pytest.raises(BootstrapPlanBlocked,match="TEMPLATE_UNREVIEWED_BYTES"):
        inspect_plan_only(copied)


def test_m42000_proxy_only_business_api_and_exact_health():
    text=(ROOT/ROOT_RELATIVE/TEMPLATES[1]).read_text()
    assert "@public_api path /api/health /api/v1/*" in text
    assert "handle /api/*" not in text
    assert "/api/health/*" not in text
    assert "handle @public_api" in text
    assert "respond 404" in text


def test_m42000_proxy_broadening_rejected(tmp_path):
    copied=fixture_repo(tmp_path)
    rewrite(copied,TEMPLATES[1],"@public_api path /api/health /api/v1/*",
            "@public_api path /api/*")
    with pytest.raises(BootstrapPlanBlocked):
        inspect_plan_only(copied)


@pytest.mark.parametrize("part",["infra","infra/oci",ROOT_RELATIVE])
def test_m42000_parent_directory_symlink_rejected(tmp_path,part):
    copied=fixture_repo(tmp_path)
    folder=copied/part
    moved=tmp_path/"moved"
    folder.rename(moved)
    folder.symlink_to(moved,target_is_directory=True)
    with pytest.raises(BootstrapPlanBlocked,match="DIRECTORY_SYMLINK"):
        inspect_plan_only(copied)


# M42010: synthetic systemctl observations, never live host attestation.
from app.oci_staging_unit_evidence import (
    OBSERVATION_PROPERTIES, UnitEvidenceBlocked, review_unit_snapshot,
)

_UNIT_SHOW = """Id=fr-finance-staging-api.service
LoadState=loaded
FragmentPath=/etc/systemd/system/fr-finance-staging-api.service
DropInPaths=
NeedDaemonReload=no
Transient=no
Type=simple
User=frfinance
Group=frfinance
DynamicUser=no
SupplementaryGroups=
WorkingDirectory=/opt/fr-finance/current/backend
RootDirectory=
RootImage=
EnvironmentFiles=/run/fr-finance/runtime.env (ignore_errors=no)
ExecCondition=
ExecStartPre=
ExecStartPost=
ExecReload=
ExecStop=
ExecStopPost=
Restart=on-failure
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
UMask=0077
CapabilityBoundingSet=
AmbientCapabilities=
RestrictSUIDSGID=yes
LockPersonality=yes
PAMName=
RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6
ExecStart={ path=/opt/fr-finance/venv/bin/uvicorn ; argv[]=/opt/fr-finance/venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1 ; ignore_errors=no ; start_time=[n/a] ; stop_time=[n/a] ; pid=0 ; code=(null) ; status=0/0 }
"""


def _unit_fragment():
    return (ROOT/ROOT_RELATIVE/TEMPLATES[0]).read_bytes()


def test_m42010_consistency_never_authorizes_or_attests():
    result = review_unit_snapshot(_UNIT_SHOW, _unit_fragment())
    assert result.snapshot_consistent
    assert result.compared_properties == len(OBSERVATION_PROPERTIES)
    assert len(result.pending_evidence) == 6
    assert not result.live_attested
    assert not result.deployment_authorized
    assert not result.production_authorized
    # Property order is not significant.
    assert result == review_unit_snapshot(
        "\n".join(reversed(_UNIT_SHOW.splitlines())), _unit_fragment())


@pytest.mark.parametrize("old,new", [
    ("LoadState=loaded", "LoadState=not-found"),
    ("FragmentPath=/etc/systemd/system/", "FragmentPath=/tmp/"),
    ("DropInPaths=\n", "DropInPaths=/tmp/override.conf\n"),
    ("NeedDaemonReload=no", "NeedDaemonReload=yes"),
    ("Transient=no", "Transient=yes"),
    ("Type=simple", "Type=oneshot"),
    ("User=frfinance", "User=root"),
    ("Group=frfinance", "Group=root"),
    ("DynamicUser=no", "DynamicUser=yes"),
    ("SupplementaryGroups=\n", "SupplementaryGroups=sudo\n"),
    ("WorkingDirectory=/opt/fr-finance/current/backend", "WorkingDirectory=/tmp"),
    ("RootDirectory=\n", "RootDirectory=/tmp\n"),
    ("RootImage=\n", "RootImage=/tmp/image\n"),
    ("ignore_errors=no)", "ignore_errors=yes)"),
    ("runtime.env (ignore_errors=no)", "runtime.env (ignore_errors=no) /tmp/other (ignore_errors=no)"),
    ("ExecCondition=\n", "ExecCondition=/usr/bin/true\n"),
    ("ExecStartPre=\n", "ExecStartPre=/usr/bin/true\n"),
    ("ExecStartPost=\n", "ExecStartPost=/usr/bin/true\n"),
    ("ExecReload=\n", "ExecReload=/usr/bin/true\n"),
    ("ExecStop=\n", "ExecStop=/usr/bin/true\n"),
    ("ExecStopPost=\n", "ExecStopPost=/usr/bin/true\n"),
    ("Restart=on-failure", "Restart=always"),
    ("NoNewPrivileges=yes", "NoNewPrivileges=no"),
    ("ProtectSystem=strict", "ProtectSystem=no"),
    ("ProtectHome=yes", "ProtectHome=no"),
    ("PrivateTmp=yes", "PrivateTmp=no"),
    ("UMask=0077", "UMask=0000"),
    ("CapabilityBoundingSet=\n", "CapabilityBoundingSet=cap_sys_admin\n"),
    ("AmbientCapabilities=\n", "AmbientCapabilities=cap_net_admin\n"),
    ("RestrictSUIDSGID=yes", "RestrictSUIDSGID=no"),
    ("LockPersonality=yes", "LockPersonality=no"),
    ("PAMName=\n", "PAMName=login\n"),
    ("AF_UNIX AF_INET AF_INET6", "AF_UNIX AF_INET AF_PACKET"),
    ("AF_UNIX AF_INET AF_INET6", "~AF_UNIX AF_INET AF_INET6"),
    ("--host 127.0.0.1", "--host 0.0.0.0"),
    ("--port 8000", "--port 5433"),
    ("--workers 1", "--workers 2"),
    ("ignore_errors=no ;", "ignore_errors=yes ;"),
    ("status=0/0 }", "status=0/0 } { path=/usr/bin/true }"),
    ("path=/opt/fr-finance/venv/bin/uvicorn", "path=/tmp/uvicorn"),
])
def test_m42010_effective_unit_mismatch_rejected(old,new):
    assert old in _UNIT_SHOW
    with pytest.raises(UnitEvidenceBlocked, match="UNIT_"):
        review_unit_snapshot(_UNIT_SHOW.replace(old,new), _unit_fragment())


@pytest.mark.parametrize("snapshot", [
    "",
    _UNIT_SHOW + "User=frfinance\n",
    _UNIT_SHOW.replace("User=frfinance\n",""),
    _UNIT_SHOW + "Environment=SECRET_EXAMPLE\n",
    _UNIT_SHOW + "\x00",
    _UNIT_SHOW + "\r",
    _UNIT_SHOW + "x"*20_001,
    _UNIT_SHOW.replace("User=frfinance","User=frfinance\t"),
])
def test_m42010_malformed_or_secret_bearing_observation_rejected(snapshot):
    with pytest.raises(UnitEvidenceBlocked) as error:
        review_unit_snapshot(snapshot, _unit_fragment())
    assert "SECRET_EXAMPLE" not in str(error.value)


def test_m42010_fragment_drift_rejected_even_if_snapshot_looks_valid():
    with pytest.raises(UnitEvidenceBlocked, match="FRAGMENT_UNREVIEWED"):
        review_unit_snapshot(_UNIT_SHOW, _unit_fragment()+b"\n# drift\n")
