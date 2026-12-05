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
    from app.m40840_financial_sql_release_no_go import require_nonproduction_financial_sql
    lines=(ROOT/ROOT_RELATIVE/TEMPLATES[2]).read_text().splitlines()
    env=dict(line.split("=",1) for line in lines if line and not line.startswith("#"))
    assert require_nonproduction_financial_sql(env)=="NONPRODUCTION_ONLY_NO_SQL_TRUST_ATTESTATION"
    assert env["FRCAIXINHA_TEST_AUTH"]==env["FRCAIXINHA_TERMUX_LOCAL_API"]==env["FRCAIXINHA_CI_ISOLATED"]=="0"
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
    (TEMPLATES[2],"ENVIRONMENT=staging","ENVIRONMENT=production"),
    (TEMPLATES[2],"PIX_REAL=OFF","PIX_REAL=ON"),
    (TEMPLATES[2],"PAGAMENTOS_REAIS=OFF","PAGAMENTOS_REAIS=ON"),
    (TEMPLATES[2],"ATIVACAO_REAL=OFF","ATIVACAO_REAL=ON"),
    (TEMPLATES[2],"FRCAIXINHA_TERMUX_LOCAL_API=0","FRCAIXINHA_TERMUX_LOCAL_API=1"),
    (TEMPLATES[2],"FRCAIXINHA_TEST_AUTH=0","FRCAIXINHA_TEST_AUTH=1"),
    (TEMPLATES[2],"FRCAIXINHA_CI_ISOLATED=0","FRCAIXINHA_CI_ISOLATED=1"),
    (TEMPLATES[2],"AI_STUDIO_M2040_CI_EVIDENCE_READS=0","AI_STUDIO_M2040_CI_EVIDENCE_READS=1"),
    (TEMPLATES[2],"FR_FINANCE_ACCESS_MAIL_ENABLE=OFF","FR_FINANCE_ACCESS_MAIL_ENABLE=ON"),
    (TEMPLATES[2],"FR_FINANCE_ACCESS_MAIL_WORKER=OFF","FR_FINANCE_ACCESS_MAIL_WORKER=ON"),
    (TEMPLATES[2],"FRC_MP_ACCEPT_LIVE_NOTIFICATIONS=0","FRC_MP_ACCEPT_LIVE_NOTIFICATIONS=1"),
    (TEMPLATES[2],"FR_FINANCE_PIX_REAL=0","FR_FINANCE_PIX_REAL=1"),
    (TEMPLATES[2],"FR_FINANCE_REAL_PAYMENTS=OFF","FR_FINANCE_REAL_PAYMENTS=ON"),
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
    (TEMPLATES[1],'Cache-Control "no-store"'),
    (TEMPLATES[1],"handle @private_health"),
    (TEMPLATES[1],"respond 404"),
    (TEMPLATES[2],"ENVIRONMENT=staging"),
    (TEMPLATES[2],"PIX_REAL=OFF"),
    (TEMPLATES[2],"PAGAMENTOS_REAIS=OFF"),
    (TEMPLATES[2],"ATIVACAO_REAL=OFF"),
    (TEMPLATES[2],"FRCAIXINHA_TERMUX_LOCAL_API=0"),
    (TEMPLATES[2],"FRCAIXINHA_TEST_AUTH=0"),
    (TEMPLATES[2],"FRCAIXINHA_CI_ISOLATED=0"),
    (TEMPLATES[2],"AI_STUDIO_M2040_CI_EVIDENCE_READS=0"),
    (TEMPLATES[2],"FR_FINANCE_ACCESS_MAIL_ENABLE=OFF"),
    (TEMPLATES[2],"FR_FINANCE_ACCESS_MAIL_WORKER=OFF"),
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


def test_m42000_proxy_only_private_exact_health():
    text=(ROOT/ROOT_RELATIVE/TEMPLATES[1]).read_text()
    assert "path /api/health" in text
    assert "/api/v1/" not in text
    assert "handle /api/*" not in text
    assert "/api/health/*" not in text
    assert "handle @private_health" in text
    assert "respond 404" in text
    assert "bind 127.0.0.1" in text
    assert "remote_ip 127.0.0.1" in text
    assert "method GET" in text
    assert "expression {http.request.uri} == '/api/health'" in text
    assert "tls internal" in text and "auto_https disable_redirects" in text


def test_m42000_proxy_broadening_rejected(tmp_path):
    copied=fixture_repo(tmp_path)
    rewrite(copied,TEMPLATES[1],"path /api/health",
            "path /api/*")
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


# M42020 — process evidence is synthetic, not a runtime authorization.
from copy import deepcopy
from app.oci_staging_process_evidence import ProcessEvidenceBlocked, review_process_observations


def _process_fixture():
    reference = dict(host_fingerprint="a"*64, boot_id="12345678-1234-1234-1234-123456789abc",
                     source_sha="b"*40, release_digest="c"*64, exe_digest="d"*64,
                     exe_path="/usr/bin/python3.12", uid=1001, gid=1001,
                     argv0="/opt/fr-finance/venv/bin/python")
    sample = dict(reference, pid=4102, main_pid=4102, start_ticks=9001,
                  uid_set=[1001]*4, gid_set=[1001]*4, groups=[1001],
                  cwd="/opt/fr-finance/current/backend",
                  cgroup="/system.slice/fr-finance-staging-api.service",
                  argv=[reference["argv0"], "/opt/fr-finance/venv/bin/uvicorn", "app.main:app",
                        "--host", "127.0.0.1", "--port", "8000", "--workers", "1"],
                  netns=8001, no_new_privs=True, cap_effective=0, cap_permitted=0, cap_ambient=0,
                  listeners=[dict(protocol="tcp", address="127.0.0.1", port=8000,
                                  pid=4102, inode=5001, netns=8001)])
    return dict(reference=reference, before=sample, after=deepcopy(sample),
                unit_snapshot=_UNIT_SHOW.replace("pid=0", "pid=4102"), unit_fragment=_unit_fragment())


def test_m42020_consistency_never_authorizes():
    result = review_process_observations(**_process_fixture())
    assert result.sample_count == 2 and result.snapshot_consistent
    assert not result.live_attested and not result.production_authorized and not result.deployment_authorized


@pytest.mark.parametrize("key,value", [
    ("pid", 4103), ("main_pid", 4103), ("pid", True),
    ("uid_set", [0]*4), ("gid_set", [0]*4), ("groups", [1001,27]),
    ("uid_set", [1001,0,1001,1001]), ("groups", [True]), ("cwd", "/tmp"),
    ("cgroup", "/user.slice/fake"), ("argv", ["/tmp/fake"]), ("no_new_privs", False),
    ("cap_effective", 1), ("cap_permitted", 1), ("cap_ambient", True),
    ("source_sha", "f"*40), ("release_digest", "f"*64), ("exe_digest", "f"*64),
    ("host_fingerprint", "f"*64), ("boot_id", "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"),
    ("start_ticks", 0), ("netns", 0), ("listeners", []),
])
def test_m42020_rejects_inconsistent_process(key,value):
    d = _process_fixture()
    for name in ("before","after"):
        d[name][key] = value
    with pytest.raises(ProcessEvidenceBlocked):
        review_process_observations(**d)


@pytest.mark.parametrize("key,value", [
    ("protocol","udp"), ("address","0.0.0.0"), ("address","::"), ("port",5433),
    ("port","8000"), ("pid",4103), ("inode",0), ("netns",8002),
])
def test_m42020_rejects_listener_mismatch(key,value):
    d = _process_fixture()
    for name in ("before","after"):
        d[name]["listeners"][0][key] = value
    with pytest.raises(ProcessEvidenceBlocked):
        review_process_observations(**d)


@pytest.mark.parametrize("key,value", [("start_ticks",9002), ("netns",8002), ("groups",[])])
def test_m42020_rejects_observation_change(key,value):
    d = _process_fixture()
    d["after"][key] = value
    if key == "netns":
        d["after"]["listeners"][0]["netns"] = value
    with pytest.raises(ProcessEvidenceBlocked, match="OBSERVATION_CHANGED"):
        review_process_observations(**d)


def test_m42020_rejects_socket_replacement():
    d = _process_fixture()
    d["after"]["listeners"][0]["inode"] += 1
    with pytest.raises(ProcessEvidenceBlocked, match="OBSERVATION_CHANGED"):
        review_process_observations(**d)


@pytest.mark.parametrize("key,value", [
    ("uid",0), ("gid",True), ("exe_path","/tmp/python"), ("argv0","/tmp/python"), ("source_sha","latest"),
])
def test_m42020_rejects_bad_reference(key,value):
    d = _process_fixture()
    d["reference"][key] = value
    with pytest.raises(ProcessEvidenceBlocked):
        review_process_observations(**d)


def test_m42020_stopped_unit_and_unreviewed_fragment():
    d = _process_fixture()
    d["unit_snapshot"] = _UNIT_SHOW
    with pytest.raises(ProcessEvidenceBlocked, match="UNIT_NOT_RUNNING"):
        review_process_observations(**d)
    d = _process_fixture()
    d["unit_fragment"] += b"\n# unexpected\n"
    with pytest.raises(UnitEvidenceBlocked, match="FRAGMENT_UNREVIEWED"):
        review_process_observations(**d)


def test_m42020_unknown_or_missing_field_no_secret_echo():
    d = _process_fixture()
    d["before"]["Environment"] = "SECRET_EXAMPLE"
    with pytest.raises(ProcessEvidenceBlocked) as error:
        review_process_observations(**d)
    assert "SECRET_EXAMPLE" not in str(error.value)
    d = _process_fixture()
    del d["after"]["start_ticks"]
    with pytest.raises(ProcessEvidenceBlocked, match="FIELDS"):
        review_process_observations(**d)


# M18-15 — static regressions, not an executed Caddy/TLS or public route test.
@pytest.mark.parametrize("old,new", [
    ("bind 127.0.0.1", "bind 0.0.0.0"),
    ("remote_ip 127.0.0.1", "remote_ip 0.0.0.0/0"),
    ("method GET", "method GET POST OPTIONS"),
    ("path /api/health", "path /api/health /api/v1/*"),
    ("path /api/health", "path /api/health/*"),
    ("expression {http.request.uri} == '/api/health'", "expression true"),
    ("tls internal", "tls on_demand"),
    ("auto_https disable_redirects", "auto_https off"),
    ("admin off", "admin :2019"),
    ("skip_install_trust", "# removed"),
    ("protocols h1 h2", "protocols h1 h2 h3"),
    ("header_up -Authorization", "header_up Authorization {http.request.header.Authorization}"),
    ("header_up -Cookie", "header_up Cookie {http.request.header.Cookie}"),
    ("header_up -Origin", "header_up Origin *"),
    ("header_down -Set-Cookie", "header_down Set-Cookie example"),
    ("header_down -Access-Control-Allow-Origin", "header_down Access-Control-Allow-Origin *"),
    ("header_down -Access-Control-Allow-Credentials", "header_down Access-Control-Allow-Credentials true"),
    ("respond 404", "reverse_proxy 127.0.0.1:8000"),
    (":8443 {", ":443 {"),
])
def test_m18_15_rejects_proxy_scope_and_transport_drift(tmp_path, old, new):
    copied = fixture_repo(tmp_path)
    rewrite(copied, TEMPLATES[1], old, new)
    with pytest.raises(BootstrapPlanBlocked):
        inspect_plan_only(copied)


def test_m18_15_template_no_public_or_auth_approval():
    result = inspect_plan_only(ROOT)
    sample = (ROOT/ROOT_RELATIVE/TEMPLATES[2]).read_text()
    assert "FR_FINANCE_REAL_PAYMENTS=OFF" in sample
    assert "APP_URL=" not in sample
    assert "FR_FINANCE_STAGING_AUTH_GATE=" not in sample
    assert "FR_FINANCE_AUTH_PRODUCTION_GATE=" not in sample
    assert not result.deployment_authorized
    assert not result.production_auth_authorized
    assert not result.user_activation_authorized
    assert not result.real_pix_authorized
