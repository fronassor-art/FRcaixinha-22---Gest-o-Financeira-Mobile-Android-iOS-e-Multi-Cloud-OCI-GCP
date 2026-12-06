#!/usr/bin/env python3
"""F3B3C authenticated, bounded delivery. Native Termux -> existing Debian -> existing OCI.

No credential or source catalog receipt is sent to Debian or OCI. No automatic
retry after dispatch. The only cloud mutation is the already-authorized manual
SSH /32 recovery using the exact successful R1 network helper.
"""
import base64
import contextlib
import hashlib
import http.client
import ipaddress
import json
import os
from pathlib import Path
import platform
import re
import resource
import selectors
import shlex
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time

APPROVAL="AUTORIZO_F3B3C_CATALOGO_READONLY_OVERLAY"
R1_HEAD="115aac6440389bb040f21593bf11ada747f3b0c5"
R1_SHA="906178a1028651a9c9fd61349d19acb2d070b2384b287898ed8c98a51a822390"
AUDIT_SHA="7a635b67b14a6f1b40497d0cd33b0221f1975e876154cc0216515344a5cecac2"
VM="f5e2939b6af5"
KEY=Path("/root/.ssh/frfinance_oci_a1_ed25519")
KNOWN=Path("/root/.ssh/frfinance_oci_known_hosts")
DEBIAN_PY="/root/.venvs/oci-cli/bin/python"
ROOT=Path("/data/data/com.termux/files/home/fr-finance")
STEM="frfinance_m18_15_"
MAIN=STEM+"f3b3b_catalog_compare.py"
SELF=STEM+"f3b3c_delivery.py"
OP=STEM+"f3b3c_operational.py"
BASE_PINS={
    STEM+"f1_supervisor.py":"04369742b5c33b0282886d2a314f780ee351e15e",
    STEM+"f2_fastapi_transport_ci.py":"58e95756ec2dc812436cc18027a8983373bc85be",
    STEM+"f2b_mount_rollback.py":"544a6918575d83572280500dc5e3552b26f9b977",
    STEM+"f2b_oracle_preflight.py":"5535882fd865ff012bab66743493238d762b1fc5",
    STEM+"f2b_oracle_reconcile.py":"eca8c9c5e1e3eadd29898e1548661349ef6a1fc3",
    STEM+"f2b_oracle_trial.py":"540330432a171dd15aa0fd3e8693d46e5a9a13f8",
    STEM+"f2b_private_rollback.py":"d2bff4ac5fc3c5b69129fd1c8fcfd1b87fb81786",
    STEM+"f2b_readonly_supervisor.py":"7ba9c4e1639610862dd811630f7deaf4f03a914d",
    STEM+"f2b_runtime_pins.json":"6d2714b9723a8792d06599f9ef91f97fc534240e",
    STEM+"f3b2_semantic_review.py":"d1b8f2be7085a8f652b1b8dfa12852eab0c2b52f",
    STEM+"f3b3a_catalog_capture.py":"601e262fae5150a1c5aed2a445a41aed839614ca",
    STEM+"f3b3c_catalog_diagnosis.py":"ba66f1d77f9c25aaa4e839059ff388605e607702",
    STEM+"private_https_ci.py":"97a40e5b3bb765e32fe0b03a78d619b1ad67ff25",
}
FILES=frozenset(BASE_PINS)|{MAIN,SELF,OP}
DEFINITION_FILES=FILES|{STEM+"f3b4_r9.py"}
DEFINITION_APPROVAL="AUTORIZO_F3B4_R10_CATALOGO_READONLY_E6"
RECOVERY_APPROVAL="AUTORIZO_F3B4_R16_LEITURA_FINGERPRINTS_E6"
RECOVERY_FILES=DEFINITION_FILES|{STEM+n for n in ("f3b4_backup.py","f3b4_r1.py","f3b4_r2.py","f3b4_r16_catalog.py")}

DEPLOY_MAIN=STEM+"f3_deployment_trial.py"
DEPLOY_APPROVAL="AUTORIZO_F3C_ENSAIO_PRIVADO_BACKEND_R18A"
DEPLOY_BLOBS={
    "deploy-database.py":("backend/app/database.py","9e65b85f54c71529b715bd2bcc5f6d8e8c64c687"),
    "deploy-dependencies.py":("backend/app/dependencies.py","b7bbf6c7f0bdfd2e4062f641fea8b01c5778539c"),
    "deploy-auth.py":("backend/app/routers/auth.py","3ee6a0386880760d65465df598d91193094e354d"),
    "deploy-runtime-role.py":("backend/app/runtime_role_boundary.py","06b05916037a622a3ae69ba0099bfb1d2a5e725c"),
    "deploy-Caddyfile":("infra/oci/staging-reuse/Caddyfile.template","0314a859a397a6110d7827748e20b937595a06de"),
}
DEPLOY_FILES=FILES|{DEPLOY_MAIN}|set(DEPLOY_BLOBS)

def scope_for(definitions):
    req(definitions is False or definitions is True or definitions in ("recovery","deploy"),"DELIVERY_MODE")
    if definitions=="deploy":return DEPLOY_FILES
    return RECOVERY_FILES if definitions=="recovery" else (DEFINITION_FILES if definitions else FILES)
MAX_BUNDLE=1024*1024
MAX_REPORT=8*1024*1024
MAX_FRAME=2*MAX_REPORT+8192
PRIVATE="F3B3C_ORACLE_PRIVATE_REPORT="
SUPERVISOR=("F3B3B_EXISTING_PEER_MAPPING=PASS","F3B3C_ORACLE_PRESERVED=PASS",
    "F3B3C_ORACLE_RESULT=CATALOG_CAPTURE_REVIEW_REQUIRED","F3B3C_APPLICATION_ROWS=NOT_READ",
    "F3B3C_DB_WRITES=NONE","F3B3C_PRODUCTION=BLOCKED")
REMOTE=("F3B3C_REMOTE_VM=PASS","F3B3C_REMOTE_PREVIOUS_ABSENT=PASS",
    "F3B3C_REMOTE_BLOBS=16_OF_16_PASS","F3B3C_REMOTE_TEMP_CLEANUP=PASS")

class Blocked(RuntimeError):pass

def req(ok,reason):
    if not ok:raise Blocked(reason)

def emit(name,value):
    print("F3B3C_DELIVERY_"+name+"="+str(value),flush=True)

def canonical(v):
    return json.dumps(v,sort_keys=True,separators=(",",":"),ensure_ascii=True).encode("ascii")

def unique(pairs):
    d={}
    for k,v in pairs:
        req(k not in d,"DUPLICATE_JSON")
        d[k]=v
    return d

def b64(raw):return base64.b64encode(raw).decode("ascii")

def unb64(s,maximum):
    req(type(s) is str and 0<len(s)<=4*((maximum+2)//3),"BASE64_SIZE")
    raw=base64.b64decode(s,validate=True)
    req(0<len(raw)<=maximum and b64(raw)==s,"BASE64_CANONICAL")
    return raw

def blob(raw):
    return hashlib.sha1(("blob "+str(len(raw))+"\0").encode()+raw).hexdigest()

def hexhead(head):
    req(type(head) is str and re.fullmatch("[0-9a-f]{40}",head),"HEAD")
    return head

def bundle(head,files,*,definitions=False):
    hexhead(head)
    scope=scope_for(definitions)
    req(set(files)==scope,"FILE_SCOPE")
    d={"head":head,"files":{n:{"git_blob":blob(v),"sha256":hashlib.sha256(v).hexdigest(),
        "data":b64(v)} for n,v in files.items()}}
    raw=canonical(d)
    decode_bundle(raw,head,definitions=definitions)
    return raw

def decode_bundle(raw,head,*,definitions=False):
    scope=scope_for(definitions)
    hexhead(head)
    req(type(raw) is bytes and 0<len(raw)<=MAX_BUNDLE,"BUNDLE_SIZE")
    d=json.loads(raw.decode("ascii"),object_pairs_hook=unique)
    req(type(d) is dict and set(d)=={"head","files"} and d["head"]==head
        and type(d["files"]) is dict and set(d["files"])==scope,"BUNDLE_SCOPE")
    files={}
    for name,entry in d["files"].items():
        req(type(entry) is dict and set(entry)=={"git_blob","sha256","data"},"BLOB_FIELDS")
        value=unb64(entry["data"],256*1024)
        req(blob(value)==entry["git_blob"] and hashlib.sha256(value).hexdigest()==entry["sha256"],"BLOB_HASH")
        if name in BASE_PINS:req(entry["git_blob"]==BASE_PINS[name],"HISTORICAL_BLOB_DRIFT")
        if definitions=="deploy" and name in DEPLOY_BLOBS:req(entry["git_blob"]==DEPLOY_BLOBS[name][1],"DEPLOY_BLOB_DRIFT")
        files[name]=value
    return files

def bounded(argv,*,payload=None,env=None,limit,timeout,group=False):
    """Bound stdout while running, not just after buffering. Keep caller tty
    for SSH/psql passphrases when group=False; never put a secret in stdin."""
    req(type(limit) is int and 0<limit<=MAX_FRAME and 0<timeout<=900,"PROCESS_LIMIT")
    with tempfile.TemporaryFile() as inp:
        if payload is not None:
            req(type(payload) is bytes and len(payload)<=2*MAX_BUNDLE,"INPUT_LIMIT")
            inp.write(payload);inp.seek(0)
        p=subprocess.Popen(argv,env=env,stdin=inp if payload is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,start_new_session=group)
        deadline=time.monotonic()+timeout
        raw=bytearray()
        try:
            with selectors.DefaultSelector() as sel:
                sel.register(p.stdout,selectors.EVENT_READ)
                while True:
                    left=deadline-time.monotonic()
                    req(left>0 and bool(sel.select(left)),"PROCESS_TIMEOUT")
                    part=os.read(p.stdout.fileno(),min(65536,limit+1-len(raw)))
                    if not part:break
                    raw.extend(part)
                    req(len(raw)<=limit,"PROCESS_OUTPUT_LIMIT")
            rc=p.wait(timeout=max(0.01,deadline-time.monotonic()))
            return rc,bytes(raw)
        except BaseException:
            # Let the supervisor run its controlled stop and preservation
            # finally blocks before escalation if it fails to exit.
            if group:
                try:os.killpg(p.pid,signal.SIGTERM)
                except ProcessLookupError:pass
                try:p.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    try:os.killpg(p.pid,signal.SIGKILL)
                    except ProcessLookupError:pass
                    p.wait(timeout=15)
            else:
                if p.poll() is None:p.kill()
                p.wait(timeout=15)
            raise
        finally:p.stdout.close()

def failure_reason(raw,default):
    # Only fixed-format reason markers, never arbitrary stderr or report.
    if type(raw) is bytes and len(raw)<=MAX_FRAME:
        for line in reversed(raw.splitlines()):
            match=re.fullmatch(rb"F3B3[BC]_(?:DELIVERY_)?REASON=([A-Z0-9_]{1,100})",line)
            if match:return match.group(1).decode("ascii")
    return default

def protocol(remote,definitions):
    if definitions=="deploy":
        markers=("F3C_DEPLOY_PRIVATE_TRIAL=PASS","F3C_DEPLOY_HOST_PRESERVED=PASS","F3C_DEPLOY_PRODUCTION=BLOCKED")
        outer=tuple(x.replace("F3B3C_","F3C_DEPLOY_").replace("16_OF_16",str(len(DEPLOY_FILES))+"_OF_"+str(len(DEPLOY_FILES))) for x in REMOTE)
        return markers+(outer if remote else ()),"F3C_DEPLOY_PRIVATE_REPORT="
    if definitions=="recovery":
        markers=tuple(x.replace("F3B3C_","F3B4_R16_").replace("CATALOG_CAPTURE_REVIEW_REQUIRED","RECOVERY_READONLY_REVIEW_REQUIRED").replace("APPLICATION_ROWS=NOT_READ","APPLICATION_ROWS=FINGERPRINTS_ONLY") for x in SUPERVISOR)
        outer=tuple(x.replace("F3B3C_","F3B4_R16_").replace("16_OF_16","21_OF_21") for x in REMOTE)
        return markers+(outer if remote else ()),"F3B4_R16_ORACLE_PRIVATE_REPORT="
    if not definitions:return SUPERVISOR+(REMOTE if remote else ()),PRIVATE
    markers=tuple(x.replace("F3B3C_","F3B4_R10_") for x in SUPERVISOR)
    outer=tuple(x.replace("F3B3C_","F3B4_R10_").replace("16_OF_16","17_OF_17") for x in REMOTE)
    return markers+(outer if remote else ()),"F3B4_R10_ORACLE_PRIVATE_REPORT="

def report(raw,rc,*,remote=True,definitions=False):
    req(rc==0,failure_reason(raw,"REMOTE_EXIT"))
    req(type(raw) is bytes and 0<len(raw)<=MAX_FRAME and raw.endswith(b"\n"),"REMOTE_FRAME")
    lines=raw.decode("ascii").splitlines()
    required,private=protocol(remote,definitions)
    for line in required:req(lines.count(line)==1,"REMOTE_MARKER")
    secret=[l[len(private):] for l in lines if l.startswith(private)]
    req(len(secret)==1 and 0<len(secret[0])<=MAX_REPORT*2
        and len(secret[0])%2==0 and re.fullmatch("[0-9a-f]+",secret[0]),"PRIVATE_REPORT")
    req(len(lines)==len(required)+1 and all(l in required or l.startswith(private) for l in lines),"UNEXPECTED_REMOTE_OUTPUT")
    return bytes.fromhex(secret[0])

def wire(raw,*,remote=True,definitions=False):
    req(type(raw) is bytes and 0<len(raw)<=MAX_REPORT,"REPORT_SIZE")
    markers,private=protocol(remote,definitions)
    return ("\n".join(markers)+"\n"+private+raw.hex()+"\n").encode("ascii")

def source_blobs(root,head,git,*,definitions=False):
    hexhead(head)
    def cmd(*args):
        return subprocess.check_output([str(git),"-C",str(root),*args],stderr=subprocess.DEVNULL,timeout=20)
    req(cmd("rev-parse","HEAD").decode().strip()==head
        and not cmd("status","--porcelain","--untracked-files=no"),"SOURCE_HEAD")
    files={}
    for n in sorted(scope_for(definitions)):
        rel=DEPLOY_BLOBS[n][0] if definitions=="deploy" and n in DEPLOY_BLOBS else "backend/scripts/"+n
        p=root/rel
        req(p.resolve(strict=True)==p and p.is_file(),"SOURCE_FILE")
        value=cmd("show",head+":"+rel)
        req(len(value)<=256*1024 and p.read_bytes()==value,"SOURCE_DRIFT")
        files[n]=value
    bundle(head,files,definitions=definitions)
    return files

def downloaded(stem,pin):
    for folder in (Path.home()/"storage/downloads",Path("/sdcard/Download")):
        for p in sorted(folder.glob(stem+"*.py")):
            if not p.is_file():continue
            with p.open("rb") as f:raw=f.read(256*1024+1)
            if len(raw)<=256*1024 and hashlib.sha256(raw).hexdigest()==pin:
                return p,raw
    raise Blocked("VERIFIED_HELPER_NOT_FOUND")

def load_verified(raw,pin,name,file):
    req(type(raw) is bytes and len(raw)<=256*1024 and hashlib.sha256(raw).hexdigest()==pin,"HELPER_HASH")
    ns={"__name__":name,"__file__":str(file)}
    exec(compile(raw,str(file),"exec"),ns)
    return ns

def network_helper():
    p,raw=downloaded("FR_Finance_F3B3B_R1_Comparacao_Oracle",R1_SHA)
    ns=load_verified(raw,R1_SHA,"verified_r1_network",p)
    req(ns.get("HEAD")==R1_HEAD and callable(ns.get("recover_network")),"R1_INTERFACE")
    return ns["recover_network"]

def recover(network):
    # Only the already successful R1 network-only function, never native()
    # or its PostgreSQL supervisor. Existing manual /32 scope unchanged.
    network()
    emit("NETWORK_RECOVERY","PASS")

def vm_identity():
    conn=http.client.HTTPConnection("169.254.169.254",80,timeout=5)
    try:
        conn.request("GET","/opc/v2/instance/id",headers={"Authorization":"Bearer Oracle"})
        r=conn.getresponse()
        req(r.status==200 and hashlib.sha256(r.read(4096).strip()).hexdigest()[:12]==VM,"VM_IDENTITY")
    finally:conn.close()

def prior_absent(owned=None):
    for parent,prefix in ((Path("/run"),"frfinance-f3b3b-"),(Path("/tmp"),"frfinance-f2b-r8-")):
        req(not any(p.name.startswith(prefix) and p!=owned for p in parent.iterdir()),"PRIOR_WORKSPACE")
    for p in Path("/proc").iterdir():
        if not p.name.isdecimal():continue
        try:name=(p/"comm").read_text().strip()
        except (FileNotFoundError,ProcessLookupError):continue
        req(name not in ("postgres","postmaster") and not name.startswith("postgres:"),"PG_ALREADY_RUNNING")

def remote(head,raw,*,definitions=False):
    req(os.geteuid()==0 and platform.machine()=="aarch64"
        and "VERSION_CODENAME=noble" in Path("/etc/os-release").read_text().splitlines()
        and not sys.stdin.isatty() and not sys.stdout.isatty(),"REMOTE_ENV")
    resource.setrlimit(resource.RLIMIT_CORE,(0,0));os.umask(0o077)
    files=decode_bundle(raw,head,definitions=definitions)
    vm_identity();prior_absent()
    lock=Path("/run/frfinance-f3b3b-f3b3c-lock")
    lock.mkdir(mode=0o700)
    try:
        prior_absent(owned=lock)
        with tempfile.TemporaryDirectory(prefix="frfinance-f3b3b-f3b3c-",dir="/run") as tmp:
            work=Path(tmp)
            for n,value in files.items():
                p=work/n
                with p.open("xb") as f:f.write(value)
                p.chmod(0o400)
                req(p.read_bytes()==value,"STAGED_BLOB")
            if definitions=="deploy":
                args=[str(work/DEPLOY_MAIN),"--oracle-private"]
                approval=DEPLOY_APPROVAL
            else:
                args=[str(work/MAIN),"--oracle-recovery-private" if definitions=="recovery" else ("--oracle-definitions-private" if definitions else "--oracle-granular-private")]
                approval=RECOVERY_APPROVAL if definitions=="recovery" else (DEFINITION_APPROVAL if definitions else APPROVAL)
            rc,out=bounded(["/usr/bin/python3","-I","-B","-S",*args],
                payload=(approval+"\n").encode(),limit=MAX_FRAME,timeout=600,group=True)
            req(rc==0,failure_reason(out,"SUPERVISOR_EXIT"))
            raw_report=report(out,rc,remote=False,definitions=definitions)
        # Verify there is no remaining process or workspace before removing
        # the lock and releasing the report. No cleanup by killing services.
        prior_absent(owned=lock)
    finally:lock.rmdir()
    # Only after verified supervisor exit and temporary directory cleanup.
    sys.stdout.buffer.write(wire(raw_report,definitions=definitions));sys.stdout.buffer.flush()

def custody(path,allowed):
    st=path.lstat()
    req(path.resolve(strict=True)==path and stat.S_ISREG(st.st_mode) and st.st_uid==0
        and st.st_nlink==1 and stat.S_IMODE(st.st_mode) in allowed,"SSH_CUSTODY")

def ssh_capture(dest,head,payload,source,*,definitions=False):
    dest=str(ipaddress.IPv4Address(dest))
    custody(KEY,{0o400,0o600});custody(KNOWN,{0o400,0o600,0o644})
    rc,_=bounded(["/usr/bin/ssh-keygen","-F",dest,"-f",str(KNOWN)],limit=16384,timeout=10)
    req(rc==0,"KNOWN_HOST")
    with socket.create_connection((dest,22),timeout=12):pass
    command="sudo -n /usr/bin/python3 -I -B -u -c "+shlex.quote(source.decode("utf-8"))+(" --remote-deploy " if definitions=="deploy" else (" --remote-recovery " if definitions=="recovery" else (" --remote-definitions " if definitions else " --remote ")))+head
    argv=["/usr/bin/ssh","-F","/dev/null","-T","-o","StrictHostKeyChecking=yes",
        "-o","UserKnownHostsFile="+str(KNOWN),"-o","GlobalKnownHostsFile=/dev/null",
        "-o","IdentitiesOnly=yes","-o","PreferredAuthentications=publickey",
        "-o","PasswordAuthentication=no","-o","KbdInteractiveAuthentication=no",
        "-o","ConnectTimeout=12","-o","ServerAliveInterval=10","-o","ServerAliveCountMax=3",
        "-i",str(KEY),"ubuntu@"+dest,command]
    rc,out=bounded(argv,payload=payload,limit=MAX_FRAME,timeout=730)
    return report(out,rc,definitions=definitions)

def debian(head,raw,*,definitions=False):
    req(not sys.stdin.isatty() and not sys.stdout.isatty()
        and Path(sys.executable).resolve()==Path(DEBIAN_PY).resolve(),"DEBIAN_ENV")
    req(0<len(raw)<=2*MAX_BUNDLE,"DEBIAN_INPUT")
    resource.setrlimit(resource.RLIMIT_CORE,(0,0));os.umask(0o077)
    d=json.loads(raw.decode("ascii"),object_pairs_hook=unique)
    req(type(d) is dict and set(d)=={"audit","bundle"},"DEBIAN_FIELDS")
    payload=unb64(d["bundle"],MAX_BUNDLE)
    files=decode_bundle(payload,head,definitions=definitions)
    audit=load_verified(unb64(d["audit"],256*1024),AUDIT_SHA,"verified_oci_locator","verified_audit.py")
    req(callable(audit.get("debian")) and callable(audit.get("ssh_audit")),"AUDIT_INTERFACE")
    captured=[]
    attempts=[]
    errors=[]
    def once(dest):
        req(not attempts,"SSH_REPEAT")
        attempts.append(True)
        try:captured.append(ssh_capture(dest,head,payload,files[SELF],definitions=definitions) if definitions else ssh_capture(dest,head,payload,files[SELF]))
        except BaseException as e:
            errors.append(str(e) if isinstance(e,Blocked) and re.fullmatch("[A-Z0-9_]{1,100}",str(e)) else "SSH_CAPTURE_FAILED")
            raise
        return 0
    audit["ssh_audit"]=once
    audit["https_status"]=lambda *a,**kw:None
    # Verified locator only; discard its stdout, never emit addresses or
    # original audit output. The callback is exactly one SSH dispatch.
    with open(os.devnull,"w") as sink,contextlib.redirect_stdout(sink):
        try:rc=audit["debian"]()
        except SystemExit as e:rc=e.code
        except BaseException:
            if errors:raise Blocked(errors[0]) from None
            raise
    req(not errors,errors[0] if errors else "SSH_CAPTURE_FAILED")
    req(rc in (None,0) and len(captured)==1 and len(attempts)==1,"DEBIAN_LOCATOR_OR_SSH")
    sys.stdout.buffer.write(wire(captured[0],definitions=definitions));sys.stdout.buffer.flush()

def native(head):
    prefix=Path("/data/data/com.termux/files/usr")
    req(os.environ.get("PREFIX")==str(prefix) and Path.home()==ROOT.parent
        and Path.cwd()==ROOT and ROOT.resolve(strict=True)==ROOT
        and os.geteuid()!=0 and sys.stdin.isatty(),"NATIVE_ENV")
    resource.setrlimit(resource.RLIMIT_CORE,(0,0));os.umask(0o077)
    files=source_blobs(ROOT,head,prefix/"bin/git")
    sys.path.insert(0,str(ROOT/"backend/scripts"))
    import frfinance_m18_15_f3b3c_operational as op
    op.cap.preflight(head)
    directory=op.cap.HOME/".local/share/fr-finance/dev-backups"
    history=op.prior.read_receipt(directory)
    _,audit=downloaded("FR_Finance_Auditoria_OCI_Readonly",AUDIT_SHA)
    network=network_helper()
    req(input("Confirme a autorizacao especifica: "+APPROVAL+"\n").strip()==APPROVAL,"CONFIRMATION")
    left=op.capture_source(head,APPROVAL)
    emit("TERMUX_CATALOG","CAPTURED_PRIVATE")
    recover(network)
    op.cap.preflight(head)
    req(source_blobs(ROOT,head,op.cap.PREFIX/"bin/git")==files,"SOURCE_RECHECK")
    envelope=canonical({"audit":b64(audit),"bundle":b64(bundle(head,files))})
    emit("ORACLE_DISPATCH","START_NO_AUTOMATIC_RETRY")
    try:
        rc,output=bounded(["proot-distro","login","debian","--",DEBIAN_PY,"-I","-B","-u","-c",
            files[SELF].decode("utf-8"),"--debian",head],payload=envelope,limit=MAX_FRAME,timeout=850)
        right=report(output,rc)
    except BaseException:
        emit("REMOTE_STATE","UNCONFIRMED_REVIEW_NO_RETRY")
        raise
    op.cap.preflight(head)
    req(source_blobs(ROOT,head,op.cap.PREFIX/"bin/git")==files
        and op.prior.read_receipt(directory)==history,"LOCAL_DRIFT")
    for line in REMOTE+SUPERVISOR:print(line,flush=True)
    name,summary=op.finalize(directory,head,left,right,history)
    emit("PRIVATE_RECEIPT",name)
    emit("PRIVATE_RECEIPT_CUSTODY","0600_HMAC_READBACK_PASS")
    print("F3B3C_PUBLIC_SUMMARY="+canonical(summary).decode("ascii"),flush=True)
    emit("COMPARISON","REVIEW_REQUIRED")

def main(args):
    if len(args)==3 and args[:2]==["--termux","--expected-head"]:
        native(hexhead(args[2]))
    elif len(args)==2 and args[0] in ("--debian","--debian-definitions","--debian-recovery","--debian-deploy"):
        if args[0]=="--debian":debian(hexhead(args[1]),sys.stdin.buffer.read(2*MAX_BUNDLE+1))
        else:debian(hexhead(args[1]),sys.stdin.buffer.read(2*MAX_BUNDLE+1),definitions="deploy" if args[0]=="--debian-deploy" else ("recovery" if args[0]=="--debian-recovery" else True))
    elif len(args)==2 and args[0] in ("--remote","--remote-definitions","--remote-recovery","--remote-deploy"):
        if args[0]=="--remote":remote(hexhead(args[1]),sys.stdin.buffer.read(MAX_BUNDLE+1))
        else:remote(hexhead(args[1]),sys.stdin.buffer.read(MAX_BUNDLE+1),definitions="deploy" if args[0]=="--remote-deploy" else ("recovery" if args[0]=="--remote-recovery" else True))
    elif len(args)==2 and args[0]=="--ci-bundle":
        req(os.environ.get("GITHUB_ACTIONS")=="true","CI_ONLY")
        head=hexhead(args[1]);files=source_blobs(Path.cwd(),head,"/usr/bin/git")
        req(decode_bundle(bundle(head,files),head)==files,"CI_BUNDLE")
        emit("CI_BUNDLE","16_OF_16_PASS")
    else:raise Blocked("MODE")
    return 0

def interrupted(signum,frame):
    raise KeyboardInterrupt("F3B3C_INTERRUPTED")

# All private modes share one lifecycle policy. A successful private
# invocation emits only the already validated wire from main(), at both hops.
PRIVATE_MODES=frozenset(("--remote","--debian","--remote-definitions","--debian-definitions","--remote-recovery","--debian-recovery","--remote-deploy","--debian-deploy"))

def entrypoint(args):
    mode=args[0] if args else ""
    if mode in PRIVATE_MODES or mode=="--termux":
        for sig in (signal.SIGTERM,signal.SIGINT,signal.SIGHUP):signal.signal(sig,interrupted)
    try:rc=main(args)
    except BaseException as e:
        emit("BLOCKED",type(e).__name__)
        if isinstance(e,RuntimeError) and re.fullmatch("[A-Z0-9_]{1,100}",str(e)):
            emit("REASON",str(e))
        rc=1
    if mode not in PRIVATE_MODES or rc:emit("PRODUCTION","BLOCKED")
    return rc

if __name__=="__main__":
    sys.exit(entrypoint(sys.argv[1:]))
