#!/usr/bin/env python3
"""R69: review persistent recovery of the existing E6 candidate, offline.

No apply mode. No PostgreSQL connection/start, backup creation, SQL, authority
switch, configuration mutation or source installation. R59 and R68 remain
byte-for-byte historical dependencies. Only metadata travels over SSH.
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
import types

SELF="frfinance_m18_15_f3b4_r69_persistent_review.py"
R59="frfinance_m18_15_f3d_r59_source_executor.py"
R59_PIN="9f7b5b733080798788a30bb1af5a7687472f2549"
ROOT=Path("/data/data/com.termux/files/home/fr-finance")
PREFIX=ROOT.parent.parent/"usr"
DEBIAN="/root/.venvs/oci-cli/bin/python"
LOCK=Path("/run/frfinance-f3b3b-f3b4-lock")
ROLLBACK_PARENT=Path("/root")
ORIGINAL=Path("/var/lib/postgresql/18/frfinance")
CANDIDATE=Path("/var/lib/postgresql/18/.frfinance-e6-e2-a121fb7752e2078f-r1")
APPROVAL="AUTORIZO_R69_REVISAO_PGDATA_OFFLINE_SEM_BANCO_SEM_STARTS"
MAX=1024*1024
GIB=1024**3

class Blocked(RuntimeError):pass
def req(ok,reason):
    if not ok:raise Blocked(reason)
def sha(raw):return hashlib.sha256(raw).hexdigest()
def blob(raw):return hashlib.sha1(("blob %d\0"%len(raw)).encode()+raw).hexdigest()
def canonical(value):return json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=True).encode("ascii")
def unique(pairs):
    result={}
    for key,value in pairs:
        req(key not in result,"R69_DUPLICATE")
        result[key]=value
    return result
def hexval(v,n):return type(v) is str and re.fullmatch("[0-9a-f]{%d}"%n,v) is not None and v!="0"*n
def b64(v):return base64.b64encode(v).decode("ascii")
def unb64(v,limit):
    req(type(v) is str and 0<len(v)<=4*((limit+2)//3),"R69_B64_LIMIT")
    try:raw=base64.b64decode(v,validate=True)
    except ValueError:raise Blocked("R69_B64") from None
    req(0<len(raw)<=limit and b64(raw)==v,"R69_B64")
    return raw
def parse(raw,limit):
    req(type(raw) is bytes and 0<len(raw)<=limit,"R69_FRAME")
    obj=json.loads(raw,object_pairs_hook=unique)
    req(canonical(obj)==raw,"R69_CANONICAL")
    return obj
def load_r59(raw):
    req(blob(raw)==R59_PIN,"R69_R59_PIN")
    module=types.ModuleType("r69_pinned_r59")
    module.__file__=R59
    exec(compile(raw,R59,"exec"),module.__dict__)
    return module
def bundle_parts(raw,head,digest):
    req(hexval(head,40) and hexval(digest,64) and sha(raw)==digest,"R69_BUNDLE_PIN")
    obj=parse(raw,MAX)
    req(type(obj) is dict and type(obj.get("files")) is dict and R59 in obj["files"],"R69_BUNDLE_SCOPE")
    r59=load_r59(unb64(obj["files"][R59],256*1024))
    files,evidence=r59.unpack(raw,head,digest)
    req(evidence["record"]["version"]==2,"R69_R68_REQUIRED")
    return r59,files,evidence

def footprint(root):
    """Inspect the existing offline PGDATA only. No symlink or device crossing."""
    req(root.is_absolute() and root.resolve(strict=True)==root,"R69_PATH")
    st=root.lstat();req(stat.S_ISDIR(st.st_mode),"R69_PATH")
    count=0;apparent=0;allocated=0
    def walk_error(exc):raise Blocked("R69_FOOTPRINT_READ") from None
    for parent,dirs,files in os.walk(root,followlinks=False,onerror=walk_error):
        for name in [".",*dirs,*files]:
            # Count each directory when visited, and check its children now.
            p=Path(parent)/name
            a=p.lstat()
            req(a.st_dev==st.st_dev and (stat.S_ISDIR(a.st_mode) or stat.S_ISREG(a.st_mode)),
                "R69_SPECIAL")
            if name=="." or stat.S_ISREG(a.st_mode):
                count+=1;allocated+=a.st_blocks*512
                if stat.S_ISREG(a.st_mode):
                    req(a.st_nlink==1,"R69_HARDLINK")
                    apparent+=a.st_size
            req(count<=1000000 and apparent<=2**60 and allocated<=2**60,"R69_FOOTPRINT_LIMIT")
    req(count>0 and apparent>0 and allocated>0,"R69_FOOTPRINT")
    return (count,apparent,allocated)

def capacity(measure,free_pg,free_backup,same_device):
    req(type(measure) is tuple and len(measure)==3 and all(type(v) is int and 0<v<=2**60 for v in measure)
        and type(free_pg) is int and type(free_backup) is int and 0<=free_pg<=2**63-1
        and 0<=free_backup<=2**63-1 and type(same_device) is bool,"R69_CAPACITY_SCOPE")
    # Conservative planning scenario, not a bound on future WAL or RPO.
    # Include tar overhead, two full-sized work allowances, and 1 GiB reserve.
    size=max(measure[1],measure[2])+measure[0]*4096
    archive=size+GIB
    work=2*size+GIB
    required=archive+work if same_device else work
    fits=(min(free_pg,free_backup)>=required if same_device else free_pg>=work and free_backup>=archive)
    return {"candidate_entries":measure[0],"candidate_bytes":measure[1],
        "candidate_allocated_bytes":measure[2],"pg_free_bytes":free_pg,
        "backup_free_bytes":free_backup,"same_device":same_device,
        "archive_budget_bytes":archive,"work_budget_bytes":work,
        "capacity_scenario_fits":fits}

def bind_plan(head,bundle_pin,code_pin,first,second):
    req(hexval(head,40) and hexval(bundle_pin,64) and hexval(code_pin,64),"R69_PLAN_PINS")
    req(type(first) is dict and first==second,"R69_HOST_DRIFT")
    # Free capacity may fluctuate; it is a review observation, not a future
    # freeze. Future preparation must remeasure and bind its own evidence.
    return sha(canonical({"version":1,"head":head,"bundle":bundle_pin,"code":code_pin,
        "witness":first,"operation":"PERSISTENT_E6_PREPARATION_REVIEW_ONLY",
        "authority":"TERMUX","rollback":"PHYSICAL_ENCRYPTED_READBACK_REQUIRED",
        "write_exclusion":"NOT_ATTESTED","production":"BLOCKED"}))
def receipt(plan,cap):
    req(hexval(plan,64),"R69_PLAN")
    keys=("candidate_entries","candidate_bytes","candidate_allocated_bytes","pg_free_bytes",
          "backup_free_bytes","archive_budget_bytes","work_budget_bytes")
    req(set(cap)==set(keys)|{"same_device","capacity_scenario_fits"}
        and all(type(cap[k]) is int and 0<=cap[k]<=2**63-1 for k in keys)
        and type(cap["same_device"]) is bool and type(cap["capacity_scenario_fits"]) is bool,"R69_CAPACITY")
    return ("R69_PHASE=REVIEW_ONLY\nR69_PLAN_SHA256="+plan+"\nR69_CAPACITY="+canonical(cap).decode("ascii")+
        "\nR69_SOURCE=INSTALLED_259_VERIFIED_JOURNAL_PRESERVED\nR69_PGDATA=OFFLINE_PINNED\n"
        "R69_ROLLBACK_ARCHIVE=REQUIRED_NOT_CREATED\nR69_FRESHNESS=RECHECK_REQUIRED_BEFORE_WRITE\n"
        "R69_WRITE_EXCLUSION=NOT_ATTESTED\nR69_DATABASE_AUTHORITY=TERMUX_UNCHANGED\n"
        "R69_DB_CONNECTIONS=NONE\nR69_DB_WRITES=NONE\nR69_SERVICE_STARTS=NONE\n"
        "R69_NETWORK_CHANGES=NONE\nR69_PRODUCTION=BLOCKED\n").encode("ascii")
def safe_reason(exc):
    value=str(exc)
    if re.fullmatch(r"R69_[A-Z0-9_]{1,70}",value):return value
    if re.fullmatch(r"(?:R(?:3|4|8|27|59|68)_[A-Z0-9_]{1,80}|F3D_[A-Z0-9_]{1,80}|F2B_[A-Z0-9_]{1,80}|PRIOR_WORKSPACE|PG_ALREADY_RUNNING|PG_NOT_OFFLINE|PG_PID_PRESENT|HOST_LISTENER|VM_IDENTITY|PROCESS_TIMEOUT|SERVICE_NOT_OFFLINE|SYSTEMCTL_QUERY)",value):return value
    return "R69_REVIEW_FAILED"
def parse_receipt(rc,raw):
    if rc!=0 and type(raw) is bytes:
        m=re.fullmatch(rb"R69_FAILURE=([A-Z0-9_]{1,100})\n",raw)
        if m:
            reason=m[1].decode("ascii")
            raise Blocked(safe_reason(Blocked(reason)))
    req(rc!=255,"R69_SSH_TRANSPORT_FAILED")
    req(rc==0 and type(raw) is bytes and 0<len(raw)<=4096,"R69_REMOTE_RESULT")
    m=re.search(rb"(?m)^R69_PLAN_SHA256=([0-9a-f]{64})\nR69_CAPACITY=([^\n]+)\n",raw)
    req(m is not None,"R69_REMOTE_RESULT")
    cap=parse(m[2],2048)
    req(raw==receipt(m[1].decode("ascii"),cap),"R69_REMOTE_RESULT")
    # Independently recompute arithmetic from the received observations.
    req(cap==capacity((cap["candidate_entries"],cap["candidate_bytes"],cap["candidate_allocated_bytes"]),
        cap["pg_free_bytes"],cap["backup_free_bytes"],cap["same_device"]),"R69_CAPACITY_RESULT")
    return raw

def remote(head,digest,code_pin,raw,*,on_review=None):
    req(os.geteuid()==0 and platform.machine()=="aarch64"
        and "VERSION_CODENAME=noble" in Path("/etc/os-release").read_text().splitlines()
        and not sys.stdin.isatty() and not sys.stdout.isatty(),"R69_REMOTE_ENV")
    req(hexval(code_pin,64),"R69_CODE_PIN")
    r59,files,evidence=bundle_parts(raw,head,digest);old=r59.old_module(files)
    old["vm_identity"]();old["prior_absent"]()
    ns={"__name__":"r69_lock","__file__":"r27"}
    name=r59.STEM+"f3d_r27_supervisor.py"
    exec(compile(files[name],name,"exec"),ns)
    with ns["Exclusive"](LOCK) as guard:
        stage=LOCK/"code";stage.mkdir(mode=0o700)
        try:
            for n,value in files.items():
                path=stage/n
                with path.open("xb") as stream:stream.write(value)
                path.chmod(0o400);req(path.read_bytes()==value,"R69_STAGE")
            sys.path.insert(0,str(stage))
            import frfinance_m18_15_f3d_source_install as f
            import frfinance_m18_15_f3d_r27_supervisor as r27
            import frfinance_m18_15_f3_review as inventory
            import frfinance_m18_15_f3b3c_delivery as delivery
            from frfinance_m18_15_f2b_mount_rollback import mount_rows
            r8=f.r8
            req((r8.ORIGINAL,r8.CANDIDATE)==(ORIGINAL,CANDIDATE),"R69_TARGET")
            payload={rel:files[n] for n,(rel,_) in r59.PAYLOAD.items()}
            old_pins,new_pins=f.pins()
            tx=f.SourceTransaction(r8.BASE,r59.JOURNAL,old_pins,new_pins,payload,0,987,0)
            def observe():
                guard.check()
                units=r59.maintenance(r8,inventory)
                host=r27.oracle_snapshot(r8,inventory,delivery,guard)
                req(r59.full_source(tx)==r27.new_delta(tx),"R69_SOURCE_NOT_INSTALLED")
                tx.read_journal()
                journal=sha(r8.regular(tx.journal))
                mounts=mount_rows(Path("/proc/self/mountinfo").read_text())
                req(bool(mounts),"R69_MOUNT_INVENTORY")
                req(not any(path==str(p) or path.startswith(str(p)+"/")
                    for path,_,_ in mounts for p in (ORIGINAL,CANDIDATE)),"R69_PGDATA_MOUNT")
                for p in (ORIGINAL,CANDIDATE):
                    for name in ("standby.signal","recovery.signal","postmaster.pid"):
                        req(not os.path.lexists(p/name),"R69_RECOVERY_OR_ONLINE")
                req(ROLLBACK_PARENT.resolve(strict=True)==ROLLBACK_PARENT
                    and ROLLBACK_PARENT.is_dir() and ROLLBACK_PARENT.stat().st_uid==0
                    and not ROLLBACK_PARENT.stat().st_mode&0o077,"R69_ROLLBACK_PARENT")
                measured=footprint(CANDIDATE)
                ids=[r8.r3.control_fields(r8.r3.pg_command("pg_controldata",p)) for p in (ORIGINAL,CANDIDATE)]
                req(ids[0]==ids[1],"R69_CLUSTER_ID")
                req(r59.maintenance(r8,inventory)==units,"R69_UNIT_DRIFT")
                guard.check()
                witness={"host_sha256":sha(canonical([host[0],host[1],sha(host[2]),host[3],units])),
                    "original_manifest":r8.manifest(ORIGINAL),"candidate_manifest":r8.manifest(CANDIDATE),
                    "system_sha256":sha(ids[0].encode("ascii")),"source_binding":tx.binding,
                    "journal_sha256":journal,"recovery_sha256":sha(canonical(evidence)),
                    "footprint":measured}
                req(measured[0]==witness["candidate_manifest"][0],"R69_FOOTPRINT_DRIFT")
                return witness
            with open(os.devnull,"w") as sink,contextlib.redirect_stdout(sink):
                first=observe()
                pg=os.statvfs(CANDIDATE);back=os.statvfs(ROLLBACK_PARENT)
                cap=capacity(first["footprint"],pg.f_bavail*pg.f_frsize,back.f_bavail*back.f_frsize,
                    CANDIDATE.stat().st_dev==ROLLBACK_PARENT.stat().st_dev)
                second=observe()
                plan=bind_plan(head,digest,code_pin,first,second)
                result=(receipt(plan,cap) if on_review is None else
                    on_review(first,cap,observe,r59,files,evidence))
                if on_review is not None:
                    req(type(result) is bytes and first==observe(),"R69_POST_REVIEW_DRIFT")
        finally:
            for p in stage.iterdir():
                req(p.name in files and p.is_file() and not p.is_symlink(),"R69_STAGE_DRIFT")
                p.unlink()
            stage.rmdir()
        old["prior_absent"](owned=LOCK)
    old["prior_absent"]()
    sys.stdout.buffer.write(result);sys.stdout.buffer.flush()

def debian(head,digest,code_pin,raw):
    req(Path(sys.executable).resolve()==Path(DEBIAN).resolve()
        and not sys.stdin.isatty() and not sys.stdout.isatty(),"R69_DEBIAN_ENV")
    obj=parse(raw,2*MAX)
    req(type(obj) is dict and set(obj)=={"audit","bundle","code"},"R69_ENVELOPE")
    code=unb64(obj["code"],64*1024);req(sha(code)==code_pin,"R69_CODE_PIN")
    bundle=unb64(obj["bundle"],MAX)
    r59,files,_=bundle_parts(bundle,head,digest);old=r59.old_module(files)
    audit=old["load_verified"](unb64(obj["audit"],256*1024),old["AUDIT_SHA"],"r69_locator","verified_audit.py")
    attempts=[];results=[];failures=[]
    def dispatch(dest):
        req(not attempts,"R69_NO_RETRY");attempts.append(True)
        dest=str(ipaddress.IPv4Address(dest))
        old["custody"](old["KEY"],{0o400,0o600});old["custody"](old["KNOWN"],{0o400,0o600,0o644})
        rc,_=old["bounded"](["/usr/bin/ssh-keygen","-F",dest,"-f",str(old["KNOWN"])],limit=16384,timeout=10)
        req(rc==0,"R69_KNOWN_HOST")
        command="sudo -n /usr/bin/python3 -I -B -u -c "+shlex.quote(code.decode())+" --remote-review "+" ".join(shlex.quote(v) for v in (head,digest,code_pin))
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
        except SystemExit as exc:rc=exc.code
        except Exception:
            if failures:raise Blocked(failures[0]) from None
            raise
    if failures:raise Blocked(failures[0])
    req(rc in (None,0) and attempts==[True] and len(results)==1,"R69_DEBIAN_RESULT")
    sys.stdout.buffer.write(results[0]);sys.stdout.buffer.flush()

def native(head,reference,protected,fresh,receipt_name,receipt_pin,*,on_ready=None):
    req(Path.cwd()==ROOT and Path.home()==ROOT.parent and os.environ.get("PREFIX")==str(PREFIX)
        and os.geteuid()!=0 and sys.stdin.isatty() and hexval(head,40),"R69_NATIVE_ENV")
    git=PREFIX/"bin/git"
    def read_code(name):
        path=ROOT/"backend/scripts"/name
        raw=subprocess.check_output([str(git),"-C",str(ROOT),"show",head+":backend/scripts/"+name],timeout=30)
        req(path.resolve(strict=True)==path and path.is_file() and path.read_bytes()==raw,"R69_SOURCE_PIN")
        return raw
    code=read_code(SELF);r59=load_r59(read_code(R59));files=r59.source(ROOT,head,git)
    # The R59 and R68 pins authenticate the historical source before import.
    import frfinance_m18_15_f3b3a_catalog_capture as cap
    import frfinance_m18_15_f3b4_r68_delivery as r68
    import frfinance_m18_15_f3b4_r1 as transfer
    import frfinance_m18_15_f3b3c_delivery as delivery
    directory=cap.HOME/".local/share/fr-finance/dev-backups"
    cap.preflight(head)
    record=r59.read_r68(directory,receipt_name,receipt_pin)
    spec=record["remote"]["spec"];captures=spec["captures"]
    subprocess.check_call([str(git),"-C",str(ROOT),"merge-base","--is-ancestor",spec["source_head"],head],
        stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=30)
    historical=subprocess.check_output([str(git),"-C",str(ROOT),"show",
        spec["source_head"]+":backend/scripts/"+r59.R68],stderr=subprocess.DEVNULL,timeout=30)
    req(historical==files[r59.R68] and blob(historical)==r59.PINS[r59.R68],"R69_R68_HISTORY")
    history=r68.collect_native(head,captures)
    bound=r68.bundle(spec["source_head"],{n:history[n] for n in r68.PINS},captures,spec["frame_sha256"])
    req(sha(bound)==record["remote"]["bundle_sha256"],"R69_R68_BUNDLE")
    names=dict(zip(r59.R68_ROLES,(reference,protected,fresh)))
    req(len(set(names.values()))==3,"R69_BACKUP_NAMES")
    def custody():
        for role in r59.R68_ROLES:
            raw=transfer.private_cipher(directory,names[role],protected=role=="protected")
            req(sha(raw)==record["cipher_sha256"][role],"R69_CIPHER_DRIFT")
    def preserved():
        custody();cap.preflight(head)
        req(read_code(SELF)==code and r59.source(ROOT,head,git)==files
            and r68.collect_native(head,captures)==history
            and r59.read_r68(directory,receipt_name,receipt_pin)==record,"R69_LOCAL_DRIFT")
    preserved()
    evidence=r59.recovery({"record":record,"receipt_sha256":receipt_pin})
    bundle=r59.pack(head,files,evidence);digest=sha(bundle);code_pin=sha(code)
    _,audit=delivery.downloaded("FR_Finance_Auditoria_OCI_Readonly",delivery.AUDIT_SHA)
    if on_ready is not None:
        return on_ready(head,code,bundle,audit,preserved,directory)
    req(input("Confirme a autorizacao: "+APPROVAL+"\n").strip()==APPROVAL,"R69_APPROVAL")
    preserved()
    argv=["proot-distro","login","debian","--",DEBIAN,"-I","-B","-u","-c",
        code.decode(),"--debian-review",head,digest,code_pin]
    envelope=canonical({"audit":b64(audit),"bundle":b64(bundle),"code":b64(code)})
    print("R69_DISPATCH=EXISTING_SSH_REVIEW_ONLY_NO_RETRY",flush=True)
    try:
        rc,out=delivery.bounded(argv,payload=envelope,limit=4096,timeout=850)
        parse_receipt(rc,out);preserved()
    except BaseException:
        print("R69_REMOTE_STATE=UNCONFIRMED_NO_RETRY",flush=True);raise
    print(out.decode(),end="")
    print("R69_LOCAL_CUSTODY=UNCHANGED\nR69_NEW_BACKUP=NONE\nR69_APPLY=NOT_AUTHORIZED")

def main(args):
    resource.setrlimit(resource.RLIMIT_CORE,(0,0));os.umask(0o077)
    if len(args)==7 and args[0]=="--native-review":native(*args[1:])
    elif len(args)==4 and args[0]=="--debian-review":debian(*args[1:],sys.stdin.buffer.read(2*MAX+1))
    elif len(args)==4 and args[0]=="--remote-review":remote(*args[1:],sys.stdin.buffer.read(MAX+1))
    else:raise Blocked("R69_REVIEW_ONLY")
if __name__=="__main__":
    try:main(sys.argv[1:])
    except Exception as exc:
        reason=safe_reason(exc)
        if len(sys.argv)>1 and sys.argv[1] in ("--remote-review","--debian-review"):
            print("R69_FAILURE="+reason,flush=True)
        else:print("R69_REASON="+reason,file=sys.stderr)
        sys.exit(1)
