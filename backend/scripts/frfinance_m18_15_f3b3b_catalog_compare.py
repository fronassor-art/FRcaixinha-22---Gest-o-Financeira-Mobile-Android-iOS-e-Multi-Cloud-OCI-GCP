#!/usr/bin/env python3
"""F3B3B: compare the captured Termux catalog against the existing E6 overlay.

Operational execution requires separate explicit approval, exact SHA CI and
verified SSH delivery. No credentials or HMAC key leave Termux. Only metadata
digests travel back over authenticated SSH, captured (not printed) by the
delivery. No application row queries, permanent service, or cutover.
"""
import hashlib
import contextlib
import hmac
import json
import os
from pathlib import Path
import platform
import pwd
import re
import resource
import signal
import stat
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone

sys.path.insert(0,str(Path(__file__).resolve().parent))
import frfinance_m18_15_f3b3a_catalog_capture as cap

CAPTURE_HEAD = "dfab824d3705877569a84b00b03d99d9dc61cddc"
RECEIPT = "F3B3A_catalog_de0b5cb9041994c0bd22ddb02014c390.json"
CANDIDATE = Path("/var/lib/postgresql/18/.frfinance-e6-e2-a121fb7752e2078f-r1")
IDENT = Path("/etc/postgresql/18/frfinance/pg_ident.conf")
APPROVAL = "AUTORIZO_F3B3B_ORACLE_OVERLAY_CATALOGO"
RECEIPT_FIELDS = {"schema","head","captured_utc","scope","comparison_key_hex","catalog",
    "context","authority","freshness","semantic_equivalence","cutover","production"}
OBSERVED = {"tables":74,"rls_tables":73,"forced_rls_tables":73,"technical_roles":3,
    "unsupported_relations":0,"other_user_schemas":0,"wal_level":"replica",
    "archive_mode":"off","archive_configured":True}
ENV = {"PATH":"/usr/sbin:/usr/bin:/sbin:/bin","LC_ALL":"C",
       "PGOPTIONS":"-c default_transaction_read_only=on -c statement_timeout=10000 -c lock_timeout=2000",
       "PGPASSFILE":"/dev/null","PGCONNECT_TIMEOUT":"5"}
LIMIT = cap.MAX_REPORT

class Blocked(RuntimeError): pass

def req(ok,reason):
    if not ok: raise Blocked(reason)

def parse_context(context,entries):
    # Reuse exact previous grammar; validate without exposing the original digest.
    rows=[context]+[{"section":"catalog","name":name,"count":e["count"],
         "sha256":"0"*64} for name,e in entries.items()]
    return cap.parse(b"\n".join(cap.canonical(r) for r in rows)+b"\n")[0]

def receipt(raw,*,operator=True):
    req(type(raw) is bytes and 0<len(raw)<=LIMIT and raw.endswith(b"\n"),"RECEIPT_SIZE")
    d=json.loads(raw.decode("ascii"),object_pairs_hook=cap.unique)
    req(type(d) is dict and set(d)==RECEIPT_FIELDS,"RECEIPT_FIELDS")
    req(d["schema"]=="FR_FINANCE_F3B3A_LOCAL_V1" and d["head"]==CAPTURE_HEAD
        and d["scope"]=="TERMUX_PG18_CATALOG_ONLY" and d["authority"]=="TERMUX_UNCHANGED"
        and d["freshness"]==d["semantic_equivalence"]=="NOT_ATTESTED"
        and d["cutover"]=="NOT_AUTHORIZED" and d["production"]=="BLOCKED","RECEIPT_STATUS")
    req(type(d["comparison_key_hex"]) is str and re.fullmatch("[0-9a-f]{64}",d["comparison_key_hex"]),"KEY")
    stamp=datetime.fromisoformat(d["captured_utc"])
    req(stamp.tzinfo is not None and stamp.utcoffset().total_seconds()==0
        and stamp<=datetime.now(timezone.utc),"CAPTURE_TIMESTAMP")
    req(type(d["catalog"]) is dict and set(d["catalog"])==set(cap.CATALOG),"CATALOG_FIELDS")
    for row in d["catalog"].values():
        req(type(row) is dict and set(row)=={"count","hmac_sha256"}
            and type(row["count"]) is int and 0<=row["count"]<=100000
            and type(row["hmac_sha256"]) is str and re.fullmatch("[0-9a-f]{64}",row["hmac_sha256"]),
            "CATALOG_ENTRY")
    c=parse_context(d["context"],d["catalog"])
    if operator:
        req(all(type(c[k]) is type(v) and c[k]==v for k,v in OBSERVED.items()),"OPERATOR_CONTEXT")
    return d

def read_receipt(directory,name=RECEIPT):
    req(name==RECEIPT,"RECEIPT_NAME")
    st=cap.private_dir(directory,os.geteuid())
    fd=os.open(directory,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        d=os.fstat(fd)
        req((d.st_dev,d.st_ino)==(st.st_dev,st.st_ino),"DIRECTORY_DRIFT")
        with os.fdopen(os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd),"rb") as f:
            a=os.fstat(f.fileno())
            req(stat.S_ISREG(a.st_mode) and a.st_uid==os.geteuid() and a.st_nlink==1
                and stat.S_IMODE(a.st_mode)==0o600 and 0<a.st_size<=LIMIT,"RECEIPT_CUSTODY")
            raw=f.read(LIMIT+1)
            b=os.fstat(f.fileno())
            c=os.stat(name,dir_fd=fd,follow_symlinks=False)
            def ident(v):return (v.st_dev,v.st_ino,v.st_size,v.st_mode,v.st_uid,v.st_nlink,v.st_mtime_ns,v.st_ctime_ns)
            req(len(raw)==a.st_size and ident(a)==ident(b)==ident(c),"RECEIPT_DRIFT")
        d=directory.lstat()
        req((d.st_dev,d.st_ino)==(st.st_dev,st.st_ino),"DIRECTORY_DRIFT")
    finally:os.close(fd)
    return receipt(raw)

def compare(local,remote_raw,*,operator=True):
    local=receipt(cap.canonical(local)+b"\n",operator=operator)
    context,entries=cap.parse(remote_raw)
    protected=cap.protect(entries,bytes.fromhex(local["comparison_key_hex"]))
    differences=sorted(name for name in cap.CATALOG
        if not hmac.compare_digest(cap.canonical(local["catalog"][name]),cap.canonical(protected[name])))
    # The overlay is intentionally read-only, archive off. Compare structural
    # context exactly; report runtime differences separately, never normalize.
    structural=("tables","rls_tables","forced_rls_tables","technical_roles",
                "unsupported_relations","other_user_schemas")
    configuration=("wal_level","archive_mode","archive_configured")
    context_diff=[k for k in structural if context[k]!=local["context"][k]]
    config_diff=[k for k in configuration if context[k]!=local["context"][k]]
    return {"catalog_sections":len(cap.CATALOG),"catalog_differences":differences,
        "context_differences":context_diff,"trial_config_differences":config_diff,
        "result":"DIVERGENCE_REVIEW_REQUIRED" if differences or context_diff else "CATALOG_MATCH_REVIEW_REQUIRED",
        "source_archive_mode":local["context"]["archive_mode"],
        "source_wal_archiving":"DISABLED" if local["context"]["archive_mode"]=="off" else "NOT_ATTESTED",
        "candidate_archive_mode":context["archive_mode"],"rpo":"NOT_ATTESTED","rto":"NOT_ATTESTED",
        "data_equivalence":"NOT_ATTESTED","freshness":"NOT_ATTESTED",
        "authority":"TERMUX_UNCHANGED","cutover":"NOT_AUTHORIZED","production":"BLOCKED"}

def oracle_sql():
    # One exact identity substitution; all 16 catalog queries unchanged.
    old=("current_database()='frcaixinha_aistudio_dev' AND current_user='frc_ai_owner' "
         "AND session_user='frc_ai_owner' AND inet_server_addr()=inet '127.0.0.1' "
         "AND inet_server_port()=5433 AND current_setting('data_directory')="
         "'/data/data/com.termux/files/usr/var/lib/frcaixinha_aistudio_pg18'")
    new=("current_database()='frcaixinha_aistudio_dev' AND current_user='frc_ai_owner' "
         "AND session_user='frc_ai_owner' AND inet_server_addr() IS NULL "
         "AND inet_client_addr() IS NULL AND current_setting('data_directory')="
         "'"+str(CANDIDATE)+"' AND current_setting('listen_addresses')='' "
         "AND current_setting('default_transaction_read_only')='on' "
         "AND current_setting('archive_mode')='off'")
    sql=cap.sql("termux")
    req(sql.count(old)==1,"SQL_IDENTITY_ANCHOR")
    return sql.replace(old,new)

def peer_mapping(raw):
    # Do not invent/repair a mapping. Only a literal pre-existing postgres
    # -> frc_ai_owner mapping in the existing named map is accepted.
    req(type(raw) is bytes and 0<len(raw)<=131072,"PEER_SIZE")
    text=raw.decode("ascii")
    req(all(ord(c)>=32 or c in "\t\r\n" for c in text) and "\x7f" not in text,"PEER_ENCODING")
    # Comments are ignored; do not mistake a quoted comment for a rule.
    active=[line.split("#",1)[0] for line in text.splitlines()]
    req(not any(c in line for line in active for c in ('\\','"',"'",'\x00')),"PEER_GRAMMAR")
    rows=[line.split() for line in active if line.strip()]
    req(all(len(r)==3 and all(re.fullmatch("[A-Za-z0-9_-]+",x) for x in r) for r in rows),"PEER_GRAMMAR")
    req([r for r in rows if r[0]=="frfinance_restore"]==
        [["frfinance_restore","postgres","frc_ai_owner"]],"PEER_MAP_NOT_ATTESTED")

def settings(r8,sock):
    # Copy existing explicit trial configuration, never edit host config.
    req(sock.is_absolute() and sock.name=="sock","SOCKET_SCOPE")
    d=dict(r8.PG_SETTINGS)
    req(d["data_directory"]==str(CANDIDATE),"CANDIDATE_SCOPE")
    d.update({"listen_addresses":"","unix_socket_directories":str(sock),
        "unix_socket_permissions":"0700","unix_socket_group":"","ident_file":str(IDENT),
        "archive_library":"","ssl_passphrase_command_supports_reload":"off"})
    return d

def command_args(r8,config):
    return [r8.r3.PG_BIN/"postgres","-D",CANDIDATE,
        *[v for k,value in config.items() for v in ("-c",k+"="+value)]]

def config_matches(name,expected,actual):
    # PG18 postgres -C uses GetConfigOption, which can print the integer
    # permission mask in decimal rather than SHOW's octal representation.
    # Accept ONLY the exact equivalents of 0700; no generic numeric coercion.
    if name=="unix_socket_permissions":
        return expected=="0700" and actual in ("0700","448")
    return actual==expected

def socket_custody(sock,uid,gid):
    directory=sock.lstat()
    endpoint=(sock/".s.PGSQL.5433").lstat()
    req(stat.S_ISDIR(directory.st_mode) and stat.S_IMODE(directory.st_mode)==0o700
        and (directory.st_uid,directory.st_gid)==(uid,gid),"PG_SOCKET_DIRECTORY_CUSTODY")
    req(stat.S_ISSOCK(endpoint.st_mode) and stat.S_IMODE(endpoint.st_mode)==0o700
        and (endpoint.st_uid,endpoint.st_gid)==(uid,gid),"PG_SOCKET_CUSTODY")

def helpers():
    import frfinance_m18_15_f2b_oracle_trial as r8
    return r8

def safe_ident(r8):
    s=IDENT.lstat()
    req(IDENT.resolve(strict=True)==IDENT and stat.S_ISREG(s.st_mode)
        and s.st_uid in (0,pwd.getpwnam("postgres").pw_uid) and not s.st_mode&0o022,
        "PEER_CUSTODY")
    peer_mapping(r8.regular(IDENT,131072))

def namespace(work,parent_net,parent_mount,*,granular=False,restore_operation=None,definitions=False,operation_marker="F3B4_R3_PRIVATE_OVERLAY_RESTORE=VERIFIED_NOT_PROMOTED"):
    req((restore_operation is None or not granular) and (not definitions or granular),"RESTORE_MODE")
    req(operation_marker in ("F3B4_R3_PRIVATE_OVERLAY_RESTORE=VERIFIED_NOT_PROMOTED",
        "F3B4_R19_PRIVATE_TYPED_DATA_RECONSTRUCTION=VERIFIED_NOT_PROMOTED",
        "F3B4_R20_PRIVATE_PROTECTED_LOGICAL_RESTORE=VERIFIED_NOT_PROMOTED",
        "F3B4_R21_PRIVATE_RETAINED_ARCHIVE=VERIFIED_NOT_PROMOTED",
        "F3B4_R21_PRIVATE_EXTERNAL_RESTORE=VERIFIED_NOT_PROMOTED"),"OPERATION_MARKER")
    req(restore_operation is not None or operation_marker=="F3B4_R3_PRIVATE_OVERLAY_RESTORE=VERIFIED_NOT_PROMOTED","OPERATION_SCOPE")
    r8=helpers()
    if granular:
        import frfinance_m18_15_f3b3c_catalog_diagnosis as diag
        from frfinance_m18_15_f3b3c_delivery import bounded
        if definitions=="recovery":
            import frfinance_m18_15_f3b4_r16_catalog as diag
            report_limit=diag.LIMIT
        elif definitions:
            import frfinance_m18_15_f3b4_r9 as diag
            report_limit=diag.LIMIT
        else:report_limit=diag.MAX_REPORT
        query=diag.sql("oracle")
        parse=diag.parse
    else:
        query=oracle_sql()
        parse=cap.parse
    req(os.geteuid()==0 and os.getpid()==1 and not sys.stdout.isatty()
        and work.parent==Path("/tmp") and work.name.startswith("frfinance-f2b-r8-f3b3b-")
        and work.resolve(strict=True)==work and work.is_dir()
        and work.stat().st_uid==0 and stat.S_IMODE(work.stat().st_mode)==0o711,
        "NAMESPACE_INIT")
    r8.f1.command(["ip","link","set","lo","up"])
    r8.f1.private_namespace(parent_net)
    lower=r8.mount_scope(r8.ORIGINAL,CANDIDATE,work,parent_mount,ci=False)
    before=r8.manifest(lower)
    # Preserve original and installed config. Socket exists only under the
    # temporary work tree, mode 0700, and no TCP listener is enabled.
    for path in (r8.BASE,r8.VENV,r8.r3.CONFIG.parent):
        r8.f1.command(["mount","--bind",path,path])
        r8.f1.command(["mount","-o","remount,bind,ro,nosuid,nodev",path])
    safe_ident(r8)
    account=pwd.getpwnam("postgres")
    sock=work/"sock"
    sock.mkdir(mode=0o700);os.chown(sock,account.pw_uid,account.pw_gid)
    config=settings(r8,sock)
    args=command_args(r8,config)
    for k,value in config.items():
        got=r8.f1.command(r8.unprivileged("postgres",*args,"-C",k),limit=15).strip()
        req(config_matches(k,value,got),"PG_CONFIG_"+k.upper())
    p=subprocess.Popen(r8.unprivileged("postgres",*args),env=ENV,
        stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    raw=None
    try:
        deadline=time.monotonic()+35
        while True:
            req(p.poll() is None and time.monotonic()<deadline,"PG_STARTUP")
            check=subprocess.run(r8.unprivileged("postgres",r8.r3.PG_BIN/"pg_isready",
                "-h",sock,"-p","5433","-U","frc_ai_owner","-d","frcaixinha_aistudio_dev"),
                env=ENV,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=5)
            if check.returncode==0:break
            time.sleep(.25)
        req(not r8.f1.command(["ss","-ltnH"]).strip()
            and not r8.f1.command(["ss","-lunH"]).strip(),"TCP_LISTENER")
        socket_custody(sock,account.pw_uid,account.pw_gid)
        cmd=r8.unprivileged("postgres",r8.r3.PG_BIN/"psql",
            "-X","-w","-qAt","-v","ON_ERROR_STOP=1","-h",sock,"-p","5433",
            "-U","frc_ai_owner","-d","frcaixinha_aistudio_dev","-f","-")
        if restore_operation is not None:
            restore_operation(r8,lower,sock,cmd)
            raw=b"RESTORE_VERIFIED"
        elif granular:
            rc,output=bounded(cmd,payload=query.encode(),env=ENV,limit=report_limit,timeout=180)
        else:
            child=subprocess.run(cmd,input=query.encode(),env=ENV,
                stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=180)
            rc,output=child.returncode,child.stdout
        if restore_operation is None:
            req(rc==0,"PG_CATALOG_QUERY")
            parse(output)
            raw=output
    finally:
        if p.poll() is None:
            p.send_signal(signal.SIGINT)
            try:p.wait(timeout=30)
            except subprocess.TimeoutExpired:
                p.kill();p.wait(timeout=5)
                raise Blocked("PG_STOP_TIMEOUT")
        req(p.returncode==0,"PG_STOP_FAILED")
    req(raw is not None and r8.manifest(lower)==before,"CANDIDATE_LOWER_DRIFT")
    for path in (r8.ORIGINAL,lower):
        r8.protected_mount(Path("/proc/self/mountinfo").read_text(),path)
    req(not r8.f1.command(["ss","-ltnH"]).strip() and not r8.f1.command(["ss","-lunH"]).strip(),"LISTENER_REMAINS")
    req(not (sock/".s.PGSQL.5433").exists(),"SOCKET_REMAINS")
    # Namespace stdout goes exclusively to the parent supervisor. No receipt
    # material is emitted before the controlled stop and rollback checks.
    print("F3B3B_NAMESPACE_ROLLBACK=PASS",flush=True)
    if restore_operation is None:
        print("F3B3B_INTERNAL_REPORT="+raw.hex(),flush=True)
    else:
        print(operation_marker,flush=True)

def capture_oracle_checked(r8,*,granular,report_limit,parse,run_bounded,definitions=False):
    req(not definitions or granular,"DEFINITION_MODE")
    r8.f1.vm_identity()
    baseline=r8.f1.host_snapshot()
    req(baseline[0]==r8.r3.FIREWALL_PIN and baseline[1][-1]==r8.r3.CONTROL_PIN,"HOST_BASELINE")
    identity=r8.r4.verify_r3_manifests()
    r8.history_check(identity)
    r8.source_check();r8.venv_check()
    runtime,_=r8.runtime_values()
    r8.tls_ca()
    safe_ident(r8)
    if not granular:print("F3B3B_EXISTING_PEER_MAPPING=PASS",flush=True)
    raw=None
    try:
        with tempfile.TemporaryDirectory(prefix="frfinance-f2b-r8-f3b3b-",dir="/tmp") as t:
            work=Path(t);work.chmod(0o711)
            cmd=["unshare","--net","--mount","--pid","--fork","--kill-child=SIGKILL",
                "--mount-proc","--propagation","private","/usr/bin/python3","-I","-B","-S",
                str(Path(__file__).resolve()),("--namespace-recovery" if definitions=="recovery" else ("--namespace-definitions" if definitions else "--namespace-granular")) if granular else "--namespace",str(work),
                os.readlink("/proc/self/ns/net"),os.readlink("/proc/self/ns/mnt")]
            if granular:
                rc,output=run_bounded(cmd,env=r8.ENV,limit=report_limit*2+8192,timeout=240,group=True)
            else:
                rc,output=r8.launch_namespace(cmd)
            lines=output.decode("ascii").splitlines()
            # Only fixed sanitized diagnostics, never arbitrary child stdout.
            for line in lines:
                if re.fullmatch(r"F3B3B_(?:BLOCKED|REASON)=[A-Za-z0-9_]{1,100}",line):
                    print(line,flush=True)
            if granular and rc!=0:
                from frfinance_m18_15_f3b3c_delivery import failure_reason
                raise Blocked(failure_reason(output,"NAMESPACE_RESULT"))
            req(rc==0 and lines.count("F3B3B_NAMESPACE_ROLLBACK=PASS")==1,"NAMESPACE_RESULT")
            reports=[l.removeprefix("F3B3B_INTERNAL_REPORT=") for l in lines if l.startswith("F3B3B_INTERNAL_REPORT=")]
            req(len(reports)==1 and 0<len(reports[0])<=report_limit*2 and re.fullmatch("[0-9a-f]+",reports[0]),"NAMESPACE_REPORT")
            raw=bytes.fromhex(reports[0]);parse(raw)
            req(not (work/"lower").is_mount() and not r8.ORIGINAL.is_mount() and not CANDIDATE.is_mount(),"HOST_MOUNT_LEAK")
    finally:
        req(r8.r4.verify_r3_manifests()==identity and r8.f1.host_snapshot()==baseline
            and r8.r3.protected_bytes(r8.r3.RUNTIME,runtime=True)==runtime,"HOST_OR_PGDATA_DRIFT")
        r8.source_check();r8.venv_check()
    req(raw is not None,"REPORT_MISSING")
    return raw


def run_oracle(*,granular=False,definitions=False):
    req(not definitions or granular,"DEFINITION_MODE")
    r8=helpers()
    if granular:
        import frfinance_m18_15_f3b3c_catalog_diagnosis as diag
        from frfinance_m18_15_f3b3c_delivery import APPROVAL as granular_approval, bounded
        if definitions=="recovery":
            from frfinance_m18_15_f3b3c_delivery import RECOVERY_APPROVAL
            import frfinance_m18_15_f3b4_r16_catalog as diag
            approval=RECOVERY_APPROVAL
            report_limit=diag.LIMIT
        elif definitions:
            from frfinance_m18_15_f3b3c_delivery import DEFINITION_APPROVAL
            import frfinance_m18_15_f3b4_r9 as diag
            approval=DEFINITION_APPROVAL
            report_limit=diag.LIMIT
        else:
            approval=granular_approval
            report_limit=diag.MAX_REPORT
        parse=diag.parse
    else:
        approval=APPROVAL
        report_limit=LIMIT
        parse=cap.parse
    req(os.geteuid()==0 and platform.machine()=="aarch64"
        and "VERSION_CODENAME=noble" in Path("/etc/os-release").read_text().splitlines(),"ORACLE_IDENTITY")
    req(not sys.stdin.isatty() and not sys.stdout.isatty(),"PRIVATE_PIPE_REQUIRED")
    req(sys.stdin.buffer.read(256)==(approval+"\n").encode(),"SPECIFIC_APPROVAL")
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    os.umask(0o077)
    # Helper diagnostics are not protocol records. Keep them off the
    # private stdout channel in granular mode. No check is skipped; the
    # protocol is emitted only after capture and the final preservation checks.
    scope=contextlib.redirect_stdout(sys.stderr) if granular else contextlib.nullcontext()
    with scope:
        raw=capture_oracle_checked(r8,granular=granular,report_limit=report_limit,
            parse=parse,run_bounded=bounded if granular else None,definitions=definitions)
    if granular:print("F3B3B_EXISTING_PEER_MAPPING=PASS",flush=True)
    # This line MUST be captured by the exact verified transport, never
    # streamed into the operator chat or terminal. The key stays in Termux.
    prefix="F3B4_R16" if definitions=="recovery" else ("F3B4_R10" if definitions else ("F3B3C" if granular else "F3B3B"))
    print(prefix+"_ORACLE_PRIVATE_REPORT="+raw.hex(),flush=True)
    print(prefix+"_ORACLE_PRESERVED=PASS",flush=True)
    print(prefix+("_ORACLE_RESULT=RECOVERY_READONLY_REVIEW_REQUIRED" if definitions=="recovery" else "_ORACLE_RESULT=CATALOG_CAPTURE_REVIEW_REQUIRED"),flush=True)
    print(prefix+("_APPLICATION_ROWS=FINGERPRINTS_ONLY" if definitions=="recovery" else "_APPLICATION_ROWS=NOT_READ"),flush=True)
    print(prefix+"_DB_WRITES=NONE",flush=True)
    print(prefix+"_PRODUCTION=BLOCKED",flush=True)

def ci_fixture(raw):
    context,entries=cap.parse(raw)
    key=b"\x23"*32
    return {"schema":"FR_FINANCE_F3B3A_LOCAL_V1","head":CAPTURE_HEAD,
        "captured_utc":"2026-01-01T00:00:00+00:00","scope":"TERMUX_PG18_CATALOG_ONLY",
        "comparison_key_hex":key.hex(),"catalog":cap.protect(entries,key),"context":context,
        "authority":"TERMUX_UNCHANGED","freshness":"NOT_ATTESTED","semantic_equivalence":"NOT_ATTESTED",
        "cutover":"NOT_AUTHORIZED","production":"BLOCKED"}

def main(args):
    if args==["--review"]:
        oracle_sql()
        print("F3B3B_CATALOG_SECTIONS="+str(len(cap.CATALOG)))
        print("F3B3B_TERMUX_ARCHIVE_MODE=OFF_OPERATOR_EVIDENCE")
        print("F3B3B_ORACLE_APPROVAL=SPECIFIC_REQUIRED")
        print("F3B3B_CUTOVER=NOT_AUTHORIZED")
        print("F3B3B_PRODUCTION=BLOCKED")
    elif len(args)==4 and args[0]=="--ci-compare":
        req(os.environ.get("GITHUB_ACTIONS")=="true","CI_ONLY")
        def read(path):
            with Path(path).open("rb") as f:return f.read(LIMIT+1)
        left,right=read(args[1]),read(args[2])
        result=compare(ci_fixture(left),right,operator=False)
        wanted={"match":[],"acl_policy":["default_acl","policies"]}
        req(args[3] in wanted and result["catalog_differences"]==wanted[args[3]]
            and not result["context_differences"] and not result["trial_config_differences"],"CI_EXPECTATION")
        print("F3B3B_CI_"+args[3].upper()+"=PASS")
    elif len(args)==2 and args[0]=="--ci-socket-mode":
        req(os.environ.get("GITHUB_ACTIONS")=="true","CI_ONLY")
        req(args[1] in ("accept","reject"),"CI_EXPECTATION")
        raw=sys.stdin.buffer.read(33)
        req(0<len(raw)<=32 and re.fullmatch(rb"[0-9]+\n",raw),"CI_MODE_OUTPUT")
        got=raw.decode("ascii").rstrip("\n")
        req(config_matches("unix_socket_permissions","0700",got)==(args[1]=="accept"),"CI_EXPECTATION")
        print("F3B3B_SOCKET_MODE_CI_"+args[1].upper()+"=PASS")
    elif args in (["--oracle-capture-private"],["--oracle-granular-private"],["--oracle-definitions-private"],["--oracle-recovery-private"]):
        def interrupted(signum,frame):
            raise KeyboardInterrupt("F3B3B_INTERRUPTED")
        for sig in (signal.SIGTERM,signal.SIGINT,signal.SIGHUP):
            signal.signal(sig,interrupted)
        run_oracle(granular=args!=["--oracle-capture-private"],definitions="recovery" if args==["--oracle-recovery-private"] else args==["--oracle-definitions-private"])
    elif len(args)==4 and args[0] in ("--namespace","--namespace-granular","--namespace-definitions","--namespace-recovery"):
        namespace(Path(args[1]),args[2],args[3],granular=args[0]!="--namespace",definitions="recovery" if args[0]=="--namespace-recovery" else args[0]=="--namespace-definitions")
    else:raise Blocked("MODE")
    return 0

if __name__=="__main__":
    try:rc=main(sys.argv[1:])
    except BaseException as exc:
        print("F3B3B_BLOCKED="+type(exc).__name__)
        if isinstance(exc,RuntimeError) and re.fullmatch("[A-Z0-9_]{1,100}",str(exc)):
            print("F3B3B_REASON="+str(exc))
        print("F3B3B_PRODUCTION=BLOCKED")
        rc=1
    sys.exit(rc)
