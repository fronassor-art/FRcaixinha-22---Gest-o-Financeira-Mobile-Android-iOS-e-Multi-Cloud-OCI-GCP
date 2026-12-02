"""M37318-M37322: actual OCI operational blockers stay fail-closed."""
from __future__ import annotations

from dataclasses import replace
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import sys

import pytest

from app.oci_staging_live_inventory import OCIInventorySummary
from app.oci_existing_network_audit import NetworkReport
from app.oci_staging_operational_readiness import (
    ReleaseReadinessBlocked,assess_staging_readiness,
)

ROOT=Path(__file__).resolve().parents[2]
TEN="ocid1.tenancy.oc1.."+"a"*20


def inv(**kwargs):
    basics=dict(
        region="sa-saopaulo-1",home_region_observed=True,
        staging_compartment="ACTIVE",root_vcn="AVAILABLE",
        root_subnet="AVAILABLE",root_instances_running=0,
        staging_instances_running=0,staging_instances_provisioning=0,
        staging_vaults_active=0,staging_vm_present=False,
        observations_from_live_api=True,
    )
    basics.update(kwargs)
    return OCIInventorySummary(**basics)


def net(**kwargs):
    basics=dict(
        region="sa-saopaulo-1",
        state="NETWORK_HTTPS_INGRESS_NOT_PREPARED",
        vcn="AVAILABLE",subnet="AVAILABLE",
        vcn_private_ipv4=True,subnet_private_ipv4=True,
        subnet_allows_public_ip=True,internet_gateway_enabled=True,
        default_ipv4_route_to_igw=True,security_lists_checked=1,
        public_tcp_80_rule_present=False,public_tcp_443_rule_present=False,
        public_tcp_22_rule_present=False,public_db_port_exposure=False,
    )
    basics.update(kwargs)
    return NetworkReport(**basics)


def test_live_evidence_2026_11_09_matches_safely_blocked_plan():
    summary=assess_staging_readiness(inv(),net())
    assert summary.root_running==0 and summary.staging_running==0
    assert summary.staging_active_vaults==0
    assert "OCI_STAGING_RUNNING_VM_ABSENT" in summary.blockers
    assert "OCI_STAGING_ACTIVE_VAULT_ABSENT" in summary.blockers
    assert "OCI_HTTPS_443_INGRESS_NOT_PREPARED" in summary.blockers
    assert summary.network_read_only_verified
    assert summary.compute_and_vault_read_only_verified
    for flag in ("live_backend_verified","public_https_verified",
                 "database_tls_and_rls_verified","restore_verified",
                 "tenant_auth_verified","provider_authorized",
                 "deploy_authorized","paid_resources_authorized",
                 "real_pix_authorized","real_users_authorized",
                 "cloud_mutations_performed"):
        assert getattr(summary,flag) is False


def test_vm_and_vault_presence_does_not_approve_deployment():
    summary=assess_staging_readiness(
        inv(staging_instances_running=1,staging_vaults_active=1,
            staging_vm_present=True),
        net(public_tcp_443_rule_present=True),
    )
    assert "OCI_STAGING_RUNNING_VM_ABSENT" not in summary.blockers
    assert "OCI_STAGING_ACTIVE_VAULT_ABSENT" not in summary.blockers
    assert "OCI_HTTPS_443_INGRESS_NOT_PREPARED" not in summary.blockers
    assert summary.blockers
    assert not summary.deploy_authorized
    assert not summary.real_users_authorized
    assert not summary.real_pix_authorized


def test_public_ssh_and_database_ports_are_blockers():
    summary=assess_staging_readiness(inv(),net(
        public_tcp_22_rule_present=True,public_db_port_exposure=True,
    ))
    assert "OCI_PUBLIC_ADMIN_OR_DB_PORT_REVIEW_REQUIRED" in summary.blockers


@pytest.mark.parametrize("change",[
    {"subnet_allows_public_ip":False},
    {"internet_gateway_enabled":False},
    {"default_ipv4_route_to_igw":False},
    {"vcn_private_ipv4":False},
])
def test_network_misconfiguration_stays_a_blocker(change):
    summary=assess_staging_readiness(inv(),net(**change))
    assert summary.blockers
    assert not summary.deploy_authorized


@pytest.mark.parametrize("what",[
    "region","home_region_observed","staging_compartment",
    "root_vcn","root_subnet","observations_from_live_api",
])
def test_unverified_inventory_fails_closed(what):
    value={
        "region":"us-ashburn-1",
        "home_region_observed":False,
        "staging_compartment":"UNKNOWN",
        "root_vcn":"MISSING",
        "root_subnet":"MISSING",
        "observations_from_live_api":False,
    }[what]
    with pytest.raises(ReleaseReadinessBlocked,match="OCI_LIVE_EVIDENCE_INCOMPLETE"):
        assess_staging_readiness(inv(**{what:value}),net())


def test_mismatched_region_fails_closed():
    with pytest.raises(ReleaseReadinessBlocked,match="OCI_LIVE_EVIDENCE_INCOMPLETE"):
        assess_staging_readiness(inv(),net(region="us-ashburn-1"))


def _script():
    path=ROOT/"backend/scripts/aistudio_oci_operational_gates_readonly.py"
    spec=importlib.util.spec_from_file_location("m37322_operational_gates",path)
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_single_read_only_script_formats_live_counts_without_ocids(monkeypatch,capsys):
    m=_script()
    calls=[]
    monkeypatch.setattr(m,"read_cli_identity",lambda:(TEN,"sa-saopaulo-1"))
    def get_inventory(**kw):
        calls.append("inventory")
        assert kw["tenancy_id"]==TEN
        return inv()
    monkeypatch.setattr(m,"inspect_live_oci_inventory",get_inventory)
    def get_network(**kw):
        calls.append("network")
        assert kw["tenancy_id"]==TEN
        return net()
    monkeypatch.setattr(m,"inspect_existing_root_network",get_network)
    class NoneRetryStrategy: pass
    sdk=SimpleNamespace(
        config=SimpleNamespace(from_file=lambda **kw:{"tenancy":TEN,"region":"sa-saopaulo-1"}),
        core=SimpleNamespace(VirtualNetworkClient=lambda *a,**k: object()),
        retry=SimpleNamespace(NoneRetryStrategy=NoneRetryStrategy),
    )
    monkeypatch.setitem(sys.modules,"oci",sdk)
    assert m.main()==0
    output=capsys.readouterr().out
    assert calls==["inventory","network"]
    assert "OCI_M37322_STATUS=READ_ONLY_PASS" in output
    assert "OCI_STAGING_VM_RUNNING=0" in output
    assert "OCI_STAGING_ACTIVE_VAULT=0" in output
    assert "OCI_BLOCKER=OCI_STAGING_RUNNING_VM_ABSENT" in output
    assert "OCI_DEPLOYMENT_AUTHORIZED=NO" in output
    assert "PIX_REAL=OFF" in output
    assert TEN not in output


def test_single_read_only_script_denies_mismatched_profile(monkeypatch,capsys):
    m=_script()
    monkeypatch.setattr(m,"read_cli_identity",lambda:(TEN,"sa-saopaulo-1"))
    monkeypatch.setattr(m,"inspect_live_oci_inventory",lambda **kw:inv())
    sdk=SimpleNamespace(
        config=SimpleNamespace(from_file=lambda **kw:{"tenancy":"different","region":"sa-saopaulo-1"}),
    )
    monkeypatch.setitem(sys.modules,"oci",sdk)
    assert m.main()==2
    output=capsys.readouterr().out
    assert "OCI_M37322_STATUS=BLOCKED" in output
    assert "OCI_PROFILE_MISMATCH" in output
    assert "OCI_DEPLOYMENT_AUTHORIZED=NO" in output


def test_no_cloud_writes_finance_or_live_enrollment_in_scripts():
    code=(ROOT/"backend/scripts/aistudio_oci_operational_gates_readonly.py").read_text()
    netcode=(ROOT/"backend/scripts/aistudio_oci_existing_network_readonly.py").read_text()
    for forbidden in (
        "terraform apply","client.launch_instance(","create_vault(","create_vcn(",
        "client.update_security_list(","client.update_route_table(",
        "client.create_internet_gateway(","create_secret(","create_key(",
        "enable_real_pix(","activate_user(",
    ):
        assert forbidden not in code+netcode
    assert "OCI_DEPLOYMENT_AUTHORIZED=NO" in code
    assert "PIX_REAL=OFF" in code


# M42690 — relocated OCI network; legacy root behavior remains unchanged.
from app.oci_staging_live_inventory import inspect_live_oci_inventory, OCIInventoryBlocked
from app.oci_existing_network_audit import inspect_existing_root_network, NetworkAuditBlocked
from test_m37312_m37316_oci_existing_network_ci import data as network_fixture

COMP="ocid1.compartment.oc1.."+"b"*25

def relocated_inventory_query(*, root_conflict=False, wrong_scope=False, wrong_parent=False):
    calls=[]
    vcn="ocid1.vcn.oc1.sa-saopaulo-1."+"b"*25
    def query(cmd):
        calls.append(cmd)
        key=cmd[:3]
        if key==("iam","region-subscription","list"):
            rows=[{"region-name":"sa-saopaulo-1","is-home-region":True,"status":"READY"}]
        elif key==("iam","compartment","list"):
            rows=[{"id":COMP,"name":"fr-finance-staging","lifecycle-state":"ACTIVE",
                   "compartment-id":COMP if wrong_parent else TEN}]
        elif key==("network","vcn","list"):
            rows=[] if cmd[4]==TEN and not root_conflict else [
                {"id":vcn,"display-name":"FR Finance","lifecycle-state":"AVAILABLE",
                 "compartment-id":TEN if wrong_scope else COMP}]
        elif key==("network","subnet","list"):
            assert cmd[4]==COMP and cmd[6]==vcn
            rows=[{"id":"ocid1.subnet.oc1.sa-saopaulo-1."+"c"*25,
                   "display-name":"FR Finance","lifecycle-state":"AVAILABLE",
                   "vcn-id":vcn,"compartment-id":COMP}]
        elif key==("compute","instance","list"):
            rows=[] if cmd[4]==TEN else [
                {"id":"ocid1.instance.oc1.sa-saopaulo-1."+"d"*25,"lifecycle-state":"RUNNING"}]
        elif cmd[:4]==("kms","management","vault","list"):
            rows=[]
        else:
            raise AssertionError("unexpected read")
        return {"data":rows}
    return query,calls

def relocated_network_query(*, drift=None, conflict=False):
    fixture=network_fixture()
    vcn=fixture[("network","vcn","list")]["data"][0]["id"]
    calls=[]
    for key,envelope in fixture.items():
        rows=envelope["data"] if type(envelope["data"]) is list else [envelope["data"]]
        for row in rows:
            row["compartment-id"]=TEN if key==drift else COMP
            if key != ("network","vcn","list"):
                row["vcn-id"]=vcn
    def query(cmd):
        calls.append(cmd)
        if cmd[:3]==("network","vcn","list") and cmd[4]==TEN:
            return fixture[cmd[:3]] if conflict else {"data":[]}
        if cmd[2]=="list":
            assert cmd[4]==COMP
        return fixture[cmd[:3]]
    return query,calls

def test_m42690_join_relocated_inventory_and_network():
    iq,ic=relocated_inventory_query()
    nq,nc=relocated_network_query()
    inventory=inspect_live_oci_inventory(tenancy_id=TEN,region="sa-saopaulo-1",
                                         query=iq,relocated_staging=True)
    network=inspect_existing_root_network(TEN,"sa-saopaulo-1",nq,staging_compartment_id=COMP)
    report=assess_staging_readiness(inventory,network)
    assert inventory.root_vcn=="MISSING" and inventory.staging_vcn=="AVAILABLE"
    assert inventory.staging_subnet=="AVAILABLE" and network.network_location=="STAGING"
    assert inventory.network_identity==network.network_identity
    assert report.staging_running==1
    assert "OCI_STAGING_RUNNING_VM_ABSENT" not in report.blockers
    assert "OCI_HTTPS_443_INGRESS_NOT_PREPARED" in report.blockers
    assert "OCI_DATABASE_TLS_RLS_NOT_VERIFIED" in report.blockers
    assert not report.deploy_authorized and not report.real_pix_authorized
    assert len(ic)==8 and len(nc)==6
    with pytest.raises(ReleaseReadinessBlocked):
        assess_staging_readiness(inventory,net())
    with pytest.raises(ReleaseReadinessBlocked):
        assess_staging_readiness(inventory,replace(network,network_identity="0"*64))

@pytest.mark.parametrize("kwargs,reason",[
    ({"root_conflict":True},"OCI_ROOT_NETWORK_CONFLICT"),
    ({"wrong_scope":True},"OCI_STAGING_VCN_NOT_VERIFIED"),
    ({"wrong_parent":True},"OCI_STAGING_PARENT_MISMATCH"),
])
def test_m42690_inventory_drift_denied(kwargs,reason):
    query,_=relocated_inventory_query(**kwargs)
    with pytest.raises(OCIInventoryBlocked,match=reason):
        inspect_live_oci_inventory(tenancy_id=TEN,region="sa-saopaulo-1",
                                   query=query,relocated_staging=True)

@pytest.mark.parametrize("key",[
    ("network","vcn","list"),("network","subnet","list"),
    ("network","route-table","get"),("network","internet-gateway","list"),
    ("network","security-list","get"),
])
def test_m42690_cross_compartment_resources_denied(key):
    query,_=relocated_network_query(drift=key)
    with pytest.raises(NetworkAuditBlocked,match="OCI_NETWORK_SCOPE_MISMATCH"):
        inspect_existing_root_network(TEN,"sa-saopaulo-1",query,staging_compartment_id=COMP)

def test_m42690_root_decoy_denied():
    query,_=relocated_network_query(conflict=True)
    with pytest.raises(NetworkAuditBlocked,match="OCI_ROOT_NETWORK_CONFLICT"):
        inspect_existing_root_network(TEN,"sa-saopaulo-1",query,staging_compartment_id=COMP)


def test_m42690_cli_relocated_mode_uses_same_identity(monkeypatch,capsys):
    m=_script()
    iq,_=relocated_inventory_query()
    nq,_=relocated_network_query()
    monkeypatch.setattr(m,"read_cli_identity",lambda:(TEN,"sa-saopaulo-1"))
    monkeypatch.setattr(m,"_run",iq)
    monkeypatch.setattr(m,"_sdk_query",lambda client,oci,cmd:nq(cmd))
    class NoRetry: pass
    sdk=SimpleNamespace(
        config=SimpleNamespace(from_file=lambda **kw:{"tenancy":TEN,"region":"sa-saopaulo-1"}),
        core=SimpleNamespace(VirtualNetworkClient=lambda *a,**kw:object()),
        retry=SimpleNamespace(NoneRetryStrategy=NoRetry),
    )
    monkeypatch.setitem(sys.modules,"oci",sdk)
    assert m.main(relocated_staging=True)==0
    output=capsys.readouterr().out
    assert "OCI_NETWORK_LOCATION=STAGING" in output
    assert "OCI_STAGING_VM_RUNNING=1" in output
    assert "OCI_DEPLOYMENT_AUTHORIZED=NO" in output
    assert "OCI_BLOCKER=OCI_HTTPS_443_INGRESS_NOT_PREPARED" in output
    assert "ocid1." not in output
