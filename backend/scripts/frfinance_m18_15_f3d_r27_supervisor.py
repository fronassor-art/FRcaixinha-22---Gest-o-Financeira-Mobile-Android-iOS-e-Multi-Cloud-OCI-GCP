#!/usr/bin/env python3
"""R27: supervise the existing F3D source transaction under an exclusive lock.

Real transport is REVIEW ONLY. Apply/rollback supervisor primitives are
exercised on disposable fixtures; no real apply CLI, service or DB operation.
"""
import base64
import contextlib
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import platform
import re
import resource
import shlex
import stat
import subprocess
import sys

STEM="frfinance_m18_15_"
SELF=STEM+"f3d_r27_supervisor.py"
DELIVERY=STEM+"f3b3c_delivery.py"
LOCK=Path("/run/frfinance-f3b3b-f3b4-lock")
JOURNAL=Path("/root/FR_FINANCE_M18_15_F3D_R27_SOURCE_ROLLBACK.json")
ROOT=Path("/data/data/com.termux/files/home/fr-finance")
PREFIX=ROOT.parent.parent/"usr"
DEBIAN="/root/.venvs/oci-cli/bin/python"
APPROVAL="AUTORIZO_R27_REVISAO_ORACLE_SEM_BANCO_E_RECUPERACAO_SSH_32"
EXISTING_APPROVAL="AUTORIZO_R27_REVISAO_ORACLE_SSH_EXISTENTE_SEM_ALTERAR_REDE"
MAX=1024*1024
PINS={STEM+n:v for n,v in {
 "f1_supervisor.py":"04369742b5c33b0282886d2a314f780ee351e15e",
 "f2_fastapi_transport_ci.py":"58e95756ec2dc812436cc18027a8983373bc85be",
 "f2b_mount_rollback.py":"544a6918575d83572280500dc5e3552b26f9b977",
 "f2b_oracle_preflight.py":"5535882fd865ff012bab66743493238d762b1fc5",
 "f2b_oracle_reconcile.py":"eca8c9c5e1e3eadd29898e1548661349ef6a1fc3",
 "f2b_oracle_trial.py":"540330432a171dd15aa0fd3e8693d46e5a9a13f8",
 "f2b_private_rollback.py":"d2bff4ac5fc3c5b69129fd1c8fcfd1b87fb81786",
 "f2b_readonly_supervisor.py":"7ba9c4e1639610862dd811630f7deaf4f03a914d",
 "f2b_runtime_pins.json":"6d2714b9723a8792d06599f9ef91f97fc534240e",
 "f3b2_semantic_review.py":"d1b8f2be7085a8f652b1b8dfa12852eab0c2b52f",
 "f3b3a_catalog_capture.py":"601e262fae5150a1c5aed2a445a41aed839614ca",
 "f3b3c_catalog_diagnosis.py":"ba66f1d77f9c25aaa4e839059ff388605e607702",
 "private_https_ci.py":"97a40e5b3bb765e32fe0b03a78d619b1ad67ff25",
 "f3b3b_catalog_compare.py":"35897898531f31f3c891730b7f71630a531e782d",
 "f3b3c_delivery.py":"67a0d4f2adc0249ebbf420eaa40436deac827215",
 "f3b3c_operational.py":"5b53b005340ea3d4149a3b48414f495607a7fd97",
 "f3_deployment_trial.py":"d40f330f4e2cdaae5808a2baa366dd0d6868f8b6",
 "f3d_source_install.py":"98e2251a94bcf2718c049eefb23b8eabe3356eca",
 "f3_review.py":"7130a46f8ee167933466f07e1871574f62834f72",
}.items()}
PAYLOAD={
 "deploy-database.py":("backend/app/database.py","9e65b85f54c71529b715bd2bcc5f6d8e8c64c687"),
 "deploy-dependencies.py":("backend/app/dependencies.py","b7bbf6c7f0bdfd2e4062f641fea8b01c5778539c"),
 "deploy-auth.py":("backend/app/routers/auth.py","3ee6a0386880760d65465df598d91193094e354d"),
 "deploy-runtime-role.py":("backend/app/runtime_role_boundary.py","06b05916037a622a3ae69ba0099bfb1d2a5e725c"),
}
PINS.update({k:v[1] for k,v in PAYLOAD.items()})
FILES=set(PINS)|{SELF}
RECEIPT=b"R27_ORACLE_SOURCE_PREFLIGHT=PASS_REVIEW_ONLY\nR27_DATABASE_AUTHORITY=TERMUX_UNCHANGED\nR27_INSTALL=NOT_EXECUTED\nR27_PRODUCTION=BLOCKED\n"
class Blocked(RuntimeError):pass
def req(ok,reason):
    if not ok:raise Blocked(reason)
def sha(v):return hashlib.sha256(v).hexdigest()
def blob(v):return hashlib.sha1(("blob %d\0"%len(v)).encode()+v).hexdigest()
def canonical(v):return json.dumps(v,sort_keys=True,separators=(",",":"),ensure_ascii=True).encode("ascii")
def unique(pairs):
    out={}
    for k,v in pairs:
        req(k not in out,"R27_DUPLICATE");out[k]=v
    return out
def b64(v):return base64.b64encode(v).decode("ascii")
def unb64(v,limit):
    req(type(v) is str and 0<len(v)<=4*((limit+2)//3),"R27_BASE64")
    raw=base64.b64decode(v,validate=True)
    req(0<len(raw)<=limit and b64(raw)==v,"R27_BASE64")
    return raw
def head_ok(h):
    req(type(h) is str and re.fullmatch("[0-9a-f]{40}",h),"R27_HEAD")
def pack(head,files):
    head_ok(head);req(set(files)==FILES,"R27_FILES")
    raw=canonical({"head":head,"files":{k:b64(v) for k,v in files.items()}})
    unpack(raw,head,sha(raw));return raw
def unpack(raw,head,digest):
    head_ok(head)
    req(type(raw) is bytes and 0<len(raw)<=MAX and sha(raw)==digest,"R27_BUNDLE_HASH")
    obj=json.loads(raw,object_pairs_hook=unique)
    req(type(obj) is dict and set(obj)=={"head","files"} and obj["head"]==head
        and type(obj["files"]) is dict and set(obj["files"])==FILES and canonical(obj)==raw,"R27_BUNDLE_SCOPE")
    files={k:unb64(v,256*1024) for k,v in obj["files"].items()}
    req(all(blob(files[k])==v for k,v in PINS.items()),"R27_PIN")
    return files

class Exclusive:
    """Shared R6 lock; never adopt, remove or overwrite a foreign lock."""
    def __init__(self,path):self.path=path;self.fd=None
    def __enter__(self):
        self.path.mkdir(mode=0o700)
        self.fd=os.open(self.path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        self.check();return self
    def check(self):
        req(self.fd is not None,"R27_LOCK_REQUIRED")
        st=os.fstat(self.fd);now=self.path.lstat()
        req(self.path.resolve(strict=True)==self.path and stat.S_ISDIR(st.st_mode)
            and st.st_uid==os.geteuid() and stat.S_IMODE(st.st_mode)==0o700
            and (st.st_dev,st.st_ino)==(now.st_dev,now.st_ino),"R27_LOCK_DRIFT")
    def __exit__(self,*exc):
        try:self.check();self.path.rmdir()
        finally:os.close(self.fd);self.fd=None

def old_delta(tx):return {n:tx.old[n] for n in tx.payload if n in tx.old}
def new_delta(tx):return {n:tx.new[n] for n in tx.payload}
def observe(guard,snapshot):
    guard.check();state=snapshot();guard.check();return state
def review(tx,guard,snapshot):
    before=observe(guard,snapshot)
    req(not os.path.lexists(tx.journal),"R27_EXISTING_JOURNAL_REVIEW")
    req(tx.current()==old_delta(tx),"R27_NOT_OLD")
    req(observe(guard,snapshot)==before,"R27_HOST_DRIFT")
    req(tx.current()==old_delta(tx) and not os.path.lexists(tx.journal),"R27_SOURCE_DRIFT")
    guard.check()
    return "SOURCE_PREFLIGHT_REVIEW_ONLY"
def install_offline(tx,guard,snapshot):
    """Source-only primitive. Caller must separately authorize and exclude
    service starts; remote review cannot dispatch this function.
    """
    before=observe(guard,snapshot)
    req(not os.path.lexists(tx.journal) and tx.current()==old_delta(tx),"R27_NOT_OLD")
    req(observe(guard,snapshot)==before,"R27_HOST_DRIFT")
    result=tx.install()
    # If host changes, do not mutate source again blindly; preserve journal.
    req(observe(guard,snapshot)==before,"R27_POST_HOST_DRIFT_JOURNAL_PRESERVED")
    req(result=="NEW_SOURCE_VERIFIED_JOURNAL_PRESERVED" and tx.current()==new_delta(tx),
        "R27_POST_SOURCE_REVIEW")
    tx.read_journal()
    return result
def rollback_offline(tx,guard,snapshot):
    before=observe(guard,snapshot)
    tx.read_journal();tx.current()
    req(observe(guard,snapshot)==before,"R27_HOST_DRIFT")
    result=tx.rollback()
    req(observe(guard,snapshot)==before and tx.current()==old_delta(tx),"R27_ROLLBACK_REVIEW")
    return result

def old_module(files):
    ns={"__name__":"r27_verified_delivery","__file__":DELIVERY}
    exec(compile(files[DELIVERY],DELIVERY,"exec"),ns);return ns

def source(root,head,git):
    head_ok(head)
    def cmd(*args):
        return subprocess.check_output([str(git),"-C",str(root),*args],stderr=subprocess.DEVNULL,timeout=30)
    req(cmd("rev-parse","HEAD").decode().strip()==head and not cmd("status","--porcelain","--untracked-files=no"),"R27_SOURCE_HEAD")
    files={}
    for n in sorted(FILES):
        rel=PAYLOAD[n][0] if n in PAYLOAD else "backend/scripts/"+n
        path=root/rel
        raw=cmd("show",head+":"+rel)
        req(path.resolve(strict=True)==path and path.is_file() and path.read_bytes()==raw
            and 0<len(raw)<=256*1024,"R27_SOURCE_FILE")
        files[n]=raw
    pack(head,files);return files

def oracle_snapshot(r8,inventory,delivery,guard):
    guard.check();delivery.prior_absent(owned=LOCK)
    r8.f1.vm_identity()
    host=r8.f1.host_snapshot()
    req(host[0]==r8.r3.FIREWALL_PIN and host[1][-1]==r8.r3.CONTROL_PIN,"R27_HOST_BASELINE")
    ident=r8.r4.verify_r3_manifests();r8.history_check(ident)
    req(not r8.ORIGINAL.is_mount() and not r8.CANDIDATE.is_mount(),"R27_MOUNT")
    r8.venv_check();runtime,_=r8.runtime_values();r8.tls_ca()
    units=tuple(inventory.query_unit(n) for n in inventory.UNITS)
    guard.check()
    return host,ident,runtime,units

def remote(head,digest,raw):
    req(os.geteuid()==0 and platform.machine()=="aarch64"
        and "VERSION_CODENAME=noble" in Path("/etc/os-release").read_text().splitlines()
        and not sys.stdin.isatty() and not sys.stdout.isatty(),"R27_REMOTE_ENV")
    files=unpack(raw,head,digest);old=old_module(files)
    old["vm_identity"]();old["prior_absent"]()
    with Exclusive(LOCK) as guard:
        code=LOCK/"code";code.mkdir(mode=0o700)
        try:
            for n,v in files.items():
                path=code/n
                with path.open("xb") as f:f.write(v)
                path.chmod(0o400);req(path.read_bytes()==v,"R27_STAGING")
            sys.path.insert(0,str(code))
            import frfinance_m18_15_f3d_source_install as f
            import frfinance_m18_15_f3_review as inventory
            import frfinance_m18_15_f3b3c_delivery as delivery
            r8=f.r8
            payload={rel:files[n] for n,(rel,_) in PAYLOAD.items()}
            old_pins,new_pins=f.pins()
            tx=f.SourceTransaction(r8.BASE,JOURNAL,old_pins,new_pins,payload,0,987,0)
            with open(os.devnull,"w") as sink,contextlib.redirect_stdout(sink):
                r8.source_check()
                review(tx,guard,lambda:oracle_snapshot(r8,inventory,delivery,guard))
                r8.source_check()
        finally:
            for path in code.iterdir():
                req(path.name in FILES and not path.is_symlink() and path.is_file(),"R27_STAGE_DRIFT")
                path.unlink()
            code.rmdir()
        old["prior_absent"](owned=LOCK)
    old["prior_absent"]()
    sys.stdout.buffer.write(RECEIPT);sys.stdout.buffer.flush()

SAFE_REASON=re.compile(r"(?:R(?:3|4|8|27)_[A-Z0-9_]{1,80}|F3D_[A-Z0-9_]{1,80}|F3C_[A-Z0-9_]{1,80}|PRIOR_WORKSPACE|PG_ALREADY_RUNNING|PG_NOT_OFFLINE|PG_PID_PRESENT|HOST_LISTENER|VM_IDENTITY|PROCESS_TIMEOUT|SERVICE_NOT_OFFLINE|MISSING_UNIT_ACTIVE|SYSTEMCTL_QUERY|UNIT_LOAD_UNKNOWN|R27_REVIEW_FAILED)")
def safe_reason(exc):
    value=str(exc)
    return value if SAFE_REASON.fullmatch(value) else "R27_REVIEW_FAILED"
def parse_receipt(rc,out):
    if rc!=0 and type(out) is bytes and len(out)<=256:
        match=re.fullmatch(rb"R27_FAILURE=([A-Z0-9_]{1,100})\n",out)
        if match and SAFE_REASON.fullmatch(match[1].decode("ascii")):
            raise Blocked(match[1].decode("ascii"))
    req(rc!=255,"R27_SSH_TRANSPORT_FAILED")
    req(rc==0 and out==RECEIPT,"R27_REMOTE_RESULT")
    return out
def debian(head,digest,raw):
    req(Path(sys.executable).resolve()==Path(DEBIAN).resolve()
        and not sys.stdin.isatty() and not sys.stdout.isatty(),"R27_DEBIAN_ENV")
    envelope=json.loads(raw,object_pairs_hook=unique)
    req(type(envelope) is dict and set(envelope)=={"audit","bundle"},"R27_ENVELOPE")
    bundle=unb64(envelope["bundle"],MAX);files=unpack(bundle,head,digest);old=old_module(files)
    audit=old["load_verified"](unb64(envelope["audit"],256*1024),old["AUDIT_SHA"],"r27_locator","verified_audit.py")
    attempts=[];results=[];failures=[]
    def dispatch(dest):
        req(not attempts,"R27_NO_RETRY");attempts.append(True)
        dest=str(ipaddress.IPv4Address(dest))
        old["custody"](old["KEY"],{0o400,0o600});old["custody"](old["KNOWN"],{0o400,0o600,0o644})
        rc,_=old["bounded"](["/usr/bin/ssh-keygen","-F",dest,"-f",str(old["KNOWN"])],limit=16384,timeout=10)
        req(rc==0,"R27_KNOWN_HOST")
        command="sudo -n /usr/bin/python3 -I -B -u -c "+shlex.quote(files[SELF].decode())+" --remote-review "+head+" "+digest
        argv=["/usr/bin/ssh","-F","/dev/null","-T","-o","StrictHostKeyChecking=yes",
            "-o","UserKnownHostsFile="+str(old["KNOWN"]),"-o","GlobalKnownHostsFile=/dev/null",
            "-o","IdentitiesOnly=yes","-o","PreferredAuthentications=publickey","-o","PasswordAuthentication=no",
            "-o","KbdInteractiveAuthentication=no","-o","ClearAllForwardings=yes","-o","ForwardAgent=no",
            "-o","ForwardX11=no","-o","ConnectTimeout=12","-o","ServerAliveInterval=10","-o","ServerAliveCountMax=3",
            "-i",str(old["KEY"]),"ubuntu@"+dest,command]
        rc,out=old["bounded"](argv,payload=bundle,limit=4096,timeout=720)
        results.append(parse_receipt(rc,out));return 0
    def once(dest):
        try:return dispatch(dest)
        except Exception as exc:
            failures.append(safe_reason(exc));raise
    audit["ssh_audit"]=once;audit["https_status"]=lambda *a,**kw:None
    with open(os.devnull,"w") as sink,contextlib.redirect_stdout(sink):
        try:rc=audit["debian"]()
        except SystemExit as e:rc=e.code
        except Exception:
            if failures:raise Blocked(failures[0]) from None
            raise
    if failures:raise Blocked(failures[0])
    req(rc in (None,0) and attempts==[True] and results==[RECEIPT],"R27_DEBIAN_RESULT")
    sys.stdout.buffer.write(RECEIPT);sys.stdout.buffer.flush()

def prepare_network(delivery,existing_only,confirm=input):
    """Existing SSH never changes ingress. Recovery is a distinct approval."""
    req(type(existing_only) is bool,"R27_NETWORK_MODE")
    approval=EXISTING_APPROVAL if existing_only else APPROVAL
    req(confirm("Confirme a autorizacao: "+approval+"\n").strip()==approval,"R27_CONFIRMATION")
    if existing_only:
        print("R27_NETWORK_MODE=EXISTING_SSH_NO_MUTATION",flush=True)
        return
    delivery.recover(delivery.network_helper())

def native(head,*,existing_only=False):
    req(Path.cwd()==ROOT and os.environ.get("PREFIX")==str(PREFIX) and Path.home()==ROOT.parent
        and os.geteuid()!=0 and sys.stdin.isatty(),"R27_NATIVE_ENV")
    import frfinance_m18_15_f3d_source_install as f
    import frfinance_m18_15_f3b3a_catalog_capture as cap
    import frfinance_m18_15_f3b3c_delivery as delivery
    cap.preflight(head)
    def collect():
        cap.preflight(head)
        f.trial.verify_checkout(ROOT,head,PREFIX/"bin/git",f.pins()[1])
        return source(ROOT,head,PREFIX/"bin/git")
    files=collect();raw=pack(head,files);digest=sha(raw)
    _,audit=delivery.downloaded("FR_Finance_Auditoria_OCI_Readonly",delivery.AUDIT_SHA)
    prepare_network(delivery,existing_only)
    req(collect()==files,"R27_LOCAL_DRIFT")
    envelope=canonical({"audit":b64(audit),"bundle":b64(raw)})
    argv=["proot-distro","login","debian","--",DEBIAN,"-I","-B","-u","-c",
          files[SELF].decode(),"--debian-review",head,digest]
    print("R27_DISPATCH=START_NO_RETRY",flush=True)
    try:
        rc,out=delivery.bounded(argv,payload=envelope,limit=4096,timeout=850)
        parse_receipt(rc,out)
    except BaseException:
        print("R27_REMOTE_STATE=UNCONFIRMED_NO_RETRY",flush=True)
        raise
    req(collect()==files,"R27_POST_LOCAL_DRIFT")
    print(out.decode(),end="")
    print("R27_DB_CONNECTIONS=NONE\nR27_DB_WRITES=NONE\nR27_SERVICE_RESTARTS=NONE")

def main(args):
    resource.setrlimit(resource.RLIMIT_CORE,(0,0));os.umask(0o077)
    if len(args)==2 and args[0]=="--native-review":native(args[1])
    elif len(args)==2 and args[0]=="--native-review-existing-ssh":native(args[1],existing_only=True)
    elif len(args)==3 and args[0]=="--remote-review":remote(args[1],args[2],sys.stdin.buffer.read(MAX+1))
    elif len(args)==3 and args[0]=="--debian-review":debian(args[1],args[2],sys.stdin.buffer.read(2*MAX+1))
    else:raise Blocked("R27_REVIEW_ONLY")
if __name__=="__main__":
    try:main(sys.argv[1:])
    except Exception as exc:
        reason=safe_reason(exc)
        if len(sys.argv)>1 and sys.argv[1] in ("--remote-review","--debian-review"):
            print("R27_FAILURE="+reason,flush=True)
        else:print("R27_REASON="+reason,file=sys.stderr)
        sys.exit(1)
