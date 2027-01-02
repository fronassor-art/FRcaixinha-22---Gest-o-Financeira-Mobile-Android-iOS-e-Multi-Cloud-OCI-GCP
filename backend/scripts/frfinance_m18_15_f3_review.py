#!/usr/bin/env python3
"""F3: review-only deployment inventory. No apply/start/reload or SQL connection.
The Oracle inventory mode requires separate operator execution and verified
delivery. It does not consume an approval marker or authorize a deployment.
"""
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import resource
import stat
import subprocess
import sys

BASE_SHA = "d30c32ff5bf45d286101356f7e05b1a5bd4cf41e"
PINS = {
    "infra/oci/staging-reuse/Caddyfile.template": "0314a859a397a6110d7827748e20b937595a06de",
    "infra/oci/staging-reuse/fr-finance-staging-api.service.template": "7d4f201bc1c77e6a071cac2b52ee00ade2008569",
    "infra/oci/staging-reuse/staging-runtime.env.example": "ba9dc3ff71ec21c389d207a405d24449381ea51d",
    "infra/oci/staging-reuse/iam-instance-principal.review.template": "cfb243b1cbaeca229c9fad1afe8dd27543cffd78",
    "backend/app/oci_staging_bootstrap_plan.py": "346cc5fd25e0394f880471e5a74e1e0df589f485",
}
HOST = "api.frfinance.com.br"
API_ORIGIN = "https://" + HOST
UNIT = "fr-finance-staging-api.service"
UNITS = (UNIT, "caddy.service", "postgresql.service", "postgresql@18-frfinance.service")
MARKER = Path("/etc/fr-finance/explicitly-reviewed-staging-deploy")
RUNTIME = Path("/run/fr-finance/runtime.env")
ENV = {"PATH":"/usr/sbin:/usr/bin:/sbin:/bin","LC_ALL":"C"}
PROPERTIES = ("LoadState","ActiveState","SubState","UnitFileState","User","Group",
              "ExecStart","WorkingDirectory","EnvironmentFiles","Restart",
              "NoNewPrivileges","ProtectSystem","ProtectHome","PrivateTmp",
              "UMask","CapabilityBoundingSet","FragmentPath","DropInPaths",
              "ConditionResult","Wants","Requires","After")
REMOTE_MARKERS = frozenset((
    "R8_PG_TLS_READONLY_BEFORE=3_OF_3_PASS",
    "R8_PG_CONNECTION_NEGATIVES=9_OF_9_PASS",
    "F2B_ASGI_HEALTH=PASS_DATABASE_CONFIGURED",
    "F2_NEGATIVE_ROUTES=16_OF_16_PASS",
    "F2_PRIVATE_HEADER_FILTER=PASS",
    "R8_PG_TLS_READONLY_AFTER=3_OF_3_PASS",
    "F2_DATABASE_ATTEMPTS=0",
    "R8_PG_CONTROLLED_STOP=PASS",
    "R8_NAMESPACE_PRIVATE_ROLLBACK=PASS",
    "R8_ORIGINAL_AND_CANDIDATE_EXACT_AFTER=PASS",
    "R8_PRIVATE_INTEGRATION=PASS_REVIEW_REQUIRED",
    "R8_SQL_MUTATIONS=NONE",
    "R8_PUBLIC_HTTPS=NOT_AUTHORIZED",
    "R8_PRODUCTION=BLOCKED",
    "R8_DELIVERY_TEMP_CLEANUP=PASS",
    "R8_REMOTE_EXIT=0",
    "R8E_LOCAL_TEMP_CLEANUP=PASS",
))
GATES = (
    ("F3A","fresh offline inventory and effective service configuration"),
    ("F3B","database authority reconciliation, recoverable backup and cutover approval"),
    ("F3C","root-controlled runtime delivery, boot/restart and least privilege review"),
    ("F3D","private sustained health service and rollback authorization"),
    ("F3E","DNS ownership, ACME, ingress, IPv6 and cost authorization"),
    ("F3F","Android exact origin build and physical health-only TLS test"),
    ("F3G","adversarial identity/RLS, route-level antiabuse and synthetic E2E review"),
    ("F3H","independent acceptance and separate real-user/financial authorization"),
)

class Blocked(RuntimeError):
    pass

def req(value, code):
    if not value:
        raise Blocked(code)

def out(key, value):
    print("F3_"+key+"="+str(value),flush=True)

def blob(raw):
    return hashlib.sha1(("blob %d\0"%len(raw)).encode()+raw).hexdigest()

def bounded_read(path, limit=128*1024):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as f:
        st=os.fstat(f.fileno())
        req(stat.S_ISREG(st.st_mode) and st.st_nlink==1 and 0<st.st_size<=limit,
            "FILE_SCOPE")
        raw=f.read(limit+1)
        end=os.fstat(f.fileno())
        req(len(raw)==st.st_size and (st.st_dev,st.st_ino,st.st_mtime_ns,st.st_ctime_ns)==
            (end.st_dev,end.st_ino,end.st_mtime_ns,end.st_ctime_ns),"FILE_DRIFT")
        return raw

def verify_templates(root):
    req(root.is_absolute() and root.resolve(strict=True)==root,"REPO_PATH")
    for name,pin in PINS.items():
        p=root/name
        req(p.resolve(strict=True)==p and blob(bounded_read(p))==pin,"TEMPLATE_PIN")
    return len(PINS)

def reconcile_receipt(lines, transport_exit):
    """Never convert a failing transport into an overall successful exit.
    The operator receipt is historical, not a cryptographic remote attestation.
    """
    req(type(transport_exit) is int and 0<=transport_exit<=255,"EXIT_TYPE")
    lines=list(lines)
    req(all(type(x) is str for x in lines),"RECEIPT_TYPE")
    if not REMOTE_MARKERS.issubset(lines):
        return "INCOMPLETE_OR_FAILED"
    for line in lines:
        if line.startswith(("R8_BLOCKED=","R8_REASON=")) or (
                line.startswith("R8_REMOTE_EXIT=") and line!="R8_REMOTE_EXIT=0"):
            return "INCOMPLETE_OR_FAILED"
    if transport_exit:
        return "REMOTE_PASS_TRANSPORT_REVIEW"
    return "REMOTE_PASS_REVIEW_REQUIRED"

def parse_properties(raw):
    req(len(raw)<=128*1024,"UNIT_OUTPUT_SIZE")
    result={}
    for line in raw.splitlines():
        if not line:
            continue
        key,sep,value=line.partition("=")
        req(sep and key in PROPERTIES and key not in result,"UNIT_OUTPUT_GRAMMAR")
        result[key]=value
    req("LoadState" in result and "ActiveState" in result,"UNIT_OUTPUT_INCOMPLETE")
    return result

def service_summary(props, name):
    # Never publish ExecStart, environment file paths, unit bodies or raw logs.
    req(name in UNITS,"UNIT_NAME")
    load=props.get("LoadState")
    active=props.get("ActiveState")
    if load=="not-found":
        req(active=="inactive","MISSING_UNIT_ACTIVE")
        return {"state":"NOT_FOUND","activation":"NOT_ATTESTED"}
    req(load in ("loaded","masked","error","bad-setting"),"UNIT_LOAD_UNKNOWN")
    req(active in ("inactive","failed"),"SERVICE_NOT_OFFLINE")
    enabled=props.get("UnitFileState")
    auto=enabled in ("enabled","enabled-runtime","linked","linked-runtime","alias")
    report={"state":"OFFLINE","boot_enabled":"YES" if auto else "NO_OR_UNKNOWN",
            "dropins":"PRESENT" if props.get("DropInPaths") else "NONE_REPORTED"}
    if name==UNIT:
        expected={"User":"frfinance","Group":"frfinance",
                  "WorkingDirectory":"/opt/fr-finance/current/backend",
                  "NoNewPrivileges":"yes","ProtectSystem":"strict",
                  "ProtectHome":"yes","PrivateTmp":"yes","UMask":"0077",
                  "CapabilityBoundingSet":""}
        report["template_hardening"]="MATCH" if all(props.get(k)==v for k,v in expected.items()) else "REVIEW"
        report["restart"]="NO" if props.get("Restart")=="no" else "REVIEW_REQUIRED"
        report["launcher"]="REVIEW_REQUIRED"
        report["environment_delivery"]="REVIEW_REQUIRED"
    return report

def query_unit(name):
    req(name in UNITS,"UNIT_NAME")
    args=["/usr/bin/systemctl","show","--no-pager",
          *["--property="+p for p in PROPERTIES],"--",name]
    p=subprocess.run(args,env=ENV,stdin=subprocess.DEVNULL,
                     stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=15)
    req(p.returncode in (0,1),"SYSTEMCTL_QUERY")
    props=parse_properties(p.stdout.decode("utf-8","strict"))
    req(p.returncode==0 or props["LoadState"]=="not-found","SYSTEMCTL_QUERY")
    return service_summary(props,name)

def capacity(path):
    s=os.statvfs(path)
    req(s.f_frsize>0 and s.f_blocks>0 and 0<=s.f_bavail<=s.f_blocks,"CAPACITY")
    return s.f_bavail*s.f_frsize//(1024*1024)

def inventory():
    # Imports occur only in operator-authorized offline inventory mode.
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    import frfinance_m18_15_f1_supervisor as f1
    import frfinance_m18_15_f2b_oracle_preflight as r3
    import frfinance_m18_15_f2b_oracle_reconcile as r4
    import frfinance_m18_15_f2b_oracle_trial as r8
    req(os.geteuid()==0 and platform.machine()=="aarch64" and
        "VERSION_CODENAME=noble" in Path("/etc/os-release").read_text().splitlines(),
        "ORACLE_MODE")
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    f1.vm_identity()
    before=f1.host_snapshot()
    req(before[0]==r3.FIREWALL_PIN and before[1][-1]==r3.CONTROL_PIN,"HOST_BASELINE")
    ident=r4.verify_r3_manifests()
    r8.history_check(ident)
    out("VM_AND_OFFLINE_BASELINE","PASS")
    # No systemctl start/enable, no unit body printed; absent units are findings.
    for idx,name in enumerate(UNITS):
        summary=query_unit(name)
        for key,value in summary.items():
            out("UNIT_"+str(idx+1)+"_"+key.upper(),value)
    out("APPROVAL_MARKER","PRESENT_REVIEW_REQUIRED" if os.path.lexists(MARKER) else "ABSENT")
    if os.path.lexists(RUNTIME):
        raw=r3.protected_bytes(RUNTIME,runtime=True)
        r3.parse_runtime(raw)
        out("RUNTIME_FLAGS_AND_CUSTODY","PASS_VOLATILE_REVIEW_REQUIRED")
    else:
        raw=None
        out("RUNTIME_FLAGS_AND_CUSTODY","MISSING_REVIEW_REQUIRED")
    r8.tls_ca()
    out("ROOT_FREE_MIB",capacity(Path("/")))
    out("PG_FREE_MIB",capacity(r3.ORIGINAL))
    # Fresh status only: a pinned plan never proves a live application.
    req(f1.host_snapshot()==before and r4.verify_r3_manifests()==ident,
        "HOST_OR_PGDATA_DRIFT")
    if raw is not None:
        req(r3.protected_bytes(RUNTIME,runtime=True)==raw,"RUNTIME_DRIFT")
    else:
        req(not os.path.lexists(RUNTIME),"RUNTIME_DRIFT")
    out("HOST_AND_PGDATA_PRESERVED","PASS")
    out("INVENTORY","PASS_REVIEW_REQUIRED")
    out("DB_CONNECTIONS","NONE")
    out("SERVICE_CHANGES","NONE")

def main(argv):
    if argv==["--review"]:
        root=Path(__file__).resolve().parents[2]
        out("TEMPLATE_PINS",str(verify_templates(root))+"_OF_5_PASS")
        out("DOMAIN_CANDIDATE",HOST)
        for gate,_ in GATES:
            out(gate,"REVIEW_REQUIRED")
    elif argv==["--oracle-readonly"]:
        inventory()
    else:
        raise Blocked("MODE")
    out("DATABASE_AUTHORITY","TERMUX_UNCHANGED")
    out("PUBLIC_HTTPS","NOT_AUTHORIZED")
    out("DEPLOYMENT","NOT_AUTHORIZED")
    out("PRODUCTION","BLOCKED")
    return 0

if __name__=="__main__":
    # SystemExit must be outside exception handling: zero stays zero.
    try:
        rc=main(sys.argv[1:])
    except Exception as exc:
        out("BLOCKED",type(exc).__name__)
        if isinstance(exc,Blocked) and re.fullmatch(r"[A-Z0-9_]{1,80}",str(exc)):
            out("REASON",str(exc))
        out("PRODUCTION","BLOCKED")
        rc=1
    sys.exit(rc)
