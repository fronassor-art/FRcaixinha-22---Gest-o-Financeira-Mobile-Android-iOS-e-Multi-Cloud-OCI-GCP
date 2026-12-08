#!/usr/bin/env python3
"""R59: authenticated source-only install and rollback under R41.

Requires the exact retained-restore receipt R58 or fresh composed R68 v2,\nreview digest, explicit
operator maintenance authorization, existing exclusive lock, and service
start exclusions. No DB, network, unit change, start, reload or cutover.
Local receipt and cooperative maintenance are NOT production attestation.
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
SELF=STEM+"f3d_r59_source_executor.py"
DELIVERY=STEM+"f3b3c_delivery.py"
LOCK=Path("/run/frfinance-f3b3b-f3b4-lock")
JOURNAL=Path("/root/FR_FINANCE_M18_15_F3D_R27_SOURCE_ROLLBACK.json")
ROOT=Path("/data/data/com.termux/files/home/fr-finance")
PREFIX=ROOT.parent.parent/"usr"
DEBIAN="/root/.venvs/oci-cli/bin/python"
REVIEW_APPROVAL="AUTORIZO_R59_REVISAO_FONTE_SEM_INSTALAR"
TOKENS={"install":"AUTORIZO_R59_INSTALAR_FONTE_SEM_BANCO_SEM_STARTS",
        "rollback":"AUTORIZO_R59_REVERTER_FONTE_SEM_BANCO_SEM_STARTS"}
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
PINS.update({STEM+n:v for n,v in {
    "f3d_r27_supervisor.py":"2841b1ae812cda5350da7b6d6efbe83a0233c5f2",
    "f3d_r41_review_binding.py":"e7db39c27e0187138f5a1030e7950b0c558f4fbe",
    "f3b4_backup.py":"2071a451a931c637fd69f132d97160694f1a17ae",
    "f3b4_r1.py":"ad47053f206c90d4ef3aa33a2365ecacde1bd2ca",
    "f3b4_r21.py":"f66756da3897d678e26a5d56dbc72bfa9676af5a",
    "f3b4_r58_bound_restore.py":"0009f432abc61503b423dc15d073684409632df8",
}.items()})
FILES=set(PINS)|{SELF}
HEX64=re.compile("[0-9a-f]{64}")
def valid64(v):
    return type(v) is str and HEX64.fullmatch(v) is not None and v!="0"*64
R68=STEM+"f3b4_r68_delivery.py"
R68_ROLES=("reference","protected","fresh")
R68_RESULT="E6_FRESH_PROTECTED_COMPOSE_VERIFIED_NOT_PROMOTED"
R68_REFERENCE="b33daab0a54705e95563bf3197a2f322d320324d"
R68_PROTECTED="e9b3c599729bc463b11ce246f722e269ad2842c1"
PINS[R68]="80ee6d37d11b3ca74398e3de07e91b77a5771327"
FILES.add(R68)


def v2_record(record):
    from datetime import datetime
    req(type(record) is dict and set(record)=={"version","remote","cipher_sha256",
        "verified_utc","freshness","authority","production"} and type(record["version"]) is int
        and record["version"]==2 and record["freshness"]=="PRE_POST_MATCH_NOT_WRITE_FREEZE"
        and record["authority"]=="TERMUX_UNCHANGED" and record["production"]=="BLOCKED",
        "R59_R68_RECORD")
    remote=record["remote"]
    req(type(remote) is dict and set(remote)=={"version","result","spec","bundle_sha256",
        "nonce","authority","production"} and type(remote["version"]) is int and remote["version"]==2
        and remote["result"]==R68_RESULT and remote["authority"]=="TERMUX_UNCHANGED"
        and remote["production"]=="BLOCKED" and valid64(remote["bundle_sha256"])
        and valid64(remote["nonce"]),"R59_R68_REMOTE")
    p=remote["spec"]
    req(type(p) is dict and set(p)=={"source_head","captures","frame_sha256"},"R59_R68_SPEC")
    def hex40(v):return type(v) is str and re.fullmatch("[0-9a-f]{40}",v) and v!="0"*40
    req(hex40(p["source_head"]) and type(p["captures"]) is dict
        and set(p["captures"])==set(R68_ROLES) and all(hex40(v) for v in p["captures"].values())
        and p["captures"]["reference"]==R68_REFERENCE and p["captures"]["protected"]==R68_PROTECTED
        and p["captures"]["fresh"] not in (R68_REFERENCE,R68_PROTECTED),"R59_R68_CAPTURE")
    for hashes in (p["frame_sha256"],record["cipher_sha256"]):
        req(type(hashes) is dict and set(hashes)==set(R68_ROLES)
            and all(valid64(v) for v in hashes.values()) and len(set(hashes.values()))==3,"R59_R68_HASHES")
    try:stamp=datetime.fromisoformat(record["verified_utc"])
    except (TypeError,ValueError):raise Blocked("R59_R68_TIME") from None
    req(stamp.tzinfo is not None and stamp.utcoffset().total_seconds()==0,"R59_R68_TIME")
    return record


def recovery(value):
    req(type(value) is dict and set(value)=={"record","receipt_sha256"},"R59_RECOVERY_SCOPE")
    record=value["record"]
    if type(record) is dict and type(record.get("version")) is int and record["version"]==2:
        v2_record(record)
        req(valid64(value["receipt_sha256"]) and sha(canonical(record))==value["receipt_sha256"],"R59_R68_RECEIPT_HASH")
        return {"record":record,"receipt_sha256":value["receipt_sha256"]}
    req(type(record) is dict and set(record)=={"version","source_head","restore_head",
        "cipher_sha256","frame_sha256","reference_sha256","bundle_sha256","verified_utc","result"}
        and type(record["version"]) is int and record["version"]==1
        and type(record["source_head"]) is str and re.fullmatch("[0-9a-f]{40}",record["source_head"])
        and record["restore_head"]=="e9b3c599729bc463b11ce246f722e269ad2842c1"
        and record["result"]=="E6_EXTERNAL_ARCHIVE_RESTORE_VERIFIED_NOT_PROMOTED"
        and all(valid64(record[k]) for k in ("cipher_sha256","frame_sha256","reference_sha256","bundle_sha256"))
        and type(record["verified_utc"]) is str and valid64(value["receipt_sha256"])
        and sha(canonical(record))==value["receipt_sha256"],"R59_RECOVERY_HASH")
    return {"record":dict(record),"receipt_sha256":value["receipt_sha256"]}
def authorization(operation,approved):
    req(operation in TOKENS and (approved=="-" or valid64(approved)),"R59_OPERATION")
    return REVIEW_APPROVAL if approved=="-" else TOKENS[operation]+":"+approved
def receipt(operation,approved,digest):
    authorization(operation,approved)
    req(valid64(digest) and (approved=="-" or digest==approved),"R59_PLAN_DIGEST")
    result=("NOT_MODIFIED" if approved=="-" else
        "NEW_SOURCE_VERIFIED_JOURNAL_PRESERVED" if operation=="install" else
        "OLD_SOURCE_RESTORED_JOURNAL_PRESERVED")
    phase="REVIEW_ONLY" if approved=="-" else "EXECUTED"
    return ("R59_OPERATION="+operation+"\nR59_PHASE="+phase+"\nR59_PLAN_SHA256="+digest+
        "\nR59_SOURCE="+result+"\nR59_DATABASE_AUTHORITY=TERMUX_UNCHANGED\n"
        "R59_PRODUCTION=BLOCKED\n").encode("ascii")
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
def pack(head,files,evidence):
    head_ok(head);req(set(files)==FILES,"R27_FILES")
    raw=canonical({"head":head,"files":{k:b64(v) for k,v in files.items()},"recovery":recovery(evidence)})
    unpack(raw,head,sha(raw));return raw
def unpack(raw,head,digest):
    head_ok(head)
    req(type(raw) is bytes and 0<len(raw)<=MAX and sha(raw)==digest,"R27_BUNDLE_HASH")
    obj=json.loads(raw,object_pairs_hook=unique)
    req(type(obj) is dict and set(obj)=={"head","files","recovery"} and obj["head"]==head
        and type(obj["files"]) is dict and set(obj["files"])==FILES and canonical(obj)==raw,"R27_BUNDLE_SCOPE")
    files={k:unb64(v,256*1024) for k,v in obj["files"].items()}
    req(all(blob(files[k])==v for k,v in PINS.items()),"R27_PIN")
    return files,recovery(obj["recovery"])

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
    req(all(blob(files[k])==v for k,v in PINS.items()),"R59_PIN");return files

def unit_state(raw,rc):
    req(rc in (0,1) and type(raw) is bytes and len(raw)<=4096,"R59_UNIT_QUERY")
    rows={}
    for line in raw.decode("ascii","strict").splitlines():
        key,sep,value=line.partition("=")
        req(sep and key in ("LoadState","ActiveState","UnitFileState")
            and key not in rows,"R59_UNIT_FIELDS")
        rows[key]=value
    req(set(rows)=={"LoadState","ActiveState","UnitFileState"}
        and rows["ActiveState"] in ("inactive","failed"),"R59_UNIT_ACTIVE")
    req((rows["LoadState"]=="masked" and rows["UnitFileState"] in ("masked","masked-runtime"))
        or (rows["LoadState"]=="not-found" and rows["ActiveState"]=="inactive"
            and rows["UnitFileState"] in ("","not-found")),"R59_UNIT_START_NOT_EXCLUDED")
    return rows

def maintenance(r8,inventory):
    # Cooperative maintenance only: these checks exclude known systemd starts,
    # current listeners and project processes, not a malicious concurrent root.
    states={}
    for name in inventory.UNITS:
        p=subprocess.run(["/usr/bin/systemctl","show","--no-pager",
             "--property=LoadState","--property=ActiveState","--property=UnitFileState","--",name],
             env={"PATH":"/usr/bin:/bin","LC_ALL":"C"},stdin=subprocess.DEVNULL,
             stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=15)
        states[name]=unit_state(p.stdout,p.returncode)
    r8.f1.offline()
    for p in Path("/proc").iterdir():
        if not p.name.isdecimal():continue
        try:
            comm=(p/"comm").read_text().strip()
        except (FileNotFoundError,ProcessLookupError):continue
        req(comm not in ("postgres","postmaster","uvicorn","gunicorn","caddy"),
            "R59_APPLICATION_PROCESS")
        for attr in ("cwd","exe"):
            try:target=os.readlink(p/attr)
            except (FileNotFoundError,ProcessLookupError):continue
            req(not any(target==str(base) or target.startswith(str(base)+"/")
                    for base in (r8.BASE,r8.VENV)),"R59_APPLICATION_PROCESS")
    return states

def full_source(tx):
    import frfinance_m18_15_f3d_source_install as f
    r8=f.r8
    for p in (tx.base,tx.base/"backend",tx.base/"backend/app",*tx.base.parents):
        r8.root_component(p)
        req(p.is_dir() and p.resolve(strict=True)==p,"R59_SOURCE_PARENT")
    for folder,dirs,_ in os.walk(tx.base/"backend/app",followlinks=False):
        for name in dirs:
            p=Path(folder)/name;r8.root_component(p,tx.gid)
            req(p.is_dir() and p.resolve(strict=True)==p,"R59_SOURCE_DIR")
    return tx.current()

def execute(tx,guard,snapshot,head,bundle,operation,approved,token):
    import frfinance_m18_15_f3d_r41_review_binding as r41
    req(token==authorization(operation,approved),"R59_AUTHORIZATION")
    if approved=="-":
        _,plan=r41.plan(tx,guard,snapshot,head,bundle,operation)
        return receipt(operation,approved,plan)
    result=r41.apply_reviewed(tx,guard,snapshot,head,bundle,operation,
                              approved,r41.authorization(operation,approved))
    req(result["review_sha256"]==approved and result["journal_preserved"] is True
        and result["production"]=="BLOCKED"
        and result["result"]==("NEW_SOURCE_VERIFIED_JOURNAL_PRESERVED" if operation=="install"
                              else "OLD_SOURCE_RESTORED_JOURNAL_PRESERVED"),"R59_APPLY_RESULT")
    return receipt(operation,approved,approved)

def remote(head,digest,operation,approved,token,raw):
    req(token==authorization(operation,approved),"R59_AUTHORIZATION")
    req(os.geteuid()==0 and platform.machine()=="aarch64"
        and "VERSION_CODENAME=noble" in Path("/etc/os-release").read_text().splitlines()
        and not sys.stdin.isatty() and not sys.stdout.isatty(),"R27_REMOTE_ENV")
    files,evidence=unpack(raw,head,digest);old=old_module(files)
    old["vm_identity"]();old["prior_absent"]()
    # Reuse the pinned R27 lock, loaded without executing its CLI.
    original=STEM+"f3d_r27_supervisor.py"
    ns={"__name__":"r59_lock","__file__":original}
    exec(compile(files[original],original,"exec"),ns)
    with ns["Exclusive"](LOCK) as guard:
        code=LOCK/"code";code.mkdir(mode=0o700)
        try:
            for n,v in files.items():
                path=code/n
                with path.open("xb") as f:f.write(v)
                path.chmod(0o400);req(path.read_bytes()==v,"R27_STAGING")
            sys.path.insert(0,str(code))
            import frfinance_m18_15_f3d_source_install as f
            import frfinance_m18_15_f3d_r27_supervisor as r27
            import frfinance_m18_15_f3b4_r58_bound_restore as r58
            import frfinance_m18_15_f3_review as inventory
            import frfinance_m18_15_f3b3c_delivery as delivery
            r8=f.r8
            payload={rel:files[n] for n,(rel,_) in PAYLOAD.items()}
            old_pins,new_pins=f.pins()
            tx=f.SourceTransaction(r8.BASE,JOURNAL,old_pins,new_pins,payload,0,987,0)
            with open(os.devnull,"w") as sink,contextlib.redirect_stdout(sink):
                if evidence["record"]["version"]==1:r58.validate(evidence["record"])
                else:v2_record(evidence["record"])
                full_source(tx)
                def snapshot():
                    before=maintenance(r8,inventory)
                    host=r27.oracle_snapshot(r8,inventory,delivery,guard)
                    req(maintenance(r8,inventory)==before,"R59_MAINTENANCE_DRIFT")
                    value=[host[0],host[1],sha(host[2]),host[3],before]
                    return {"host_sha256":sha(canonical(value)),
                            "recovery_sha256":sha(canonical(evidence)),
                            "services_offline":True,"database_authority":"TERMUX"}
                result=execute(tx,guard,snapshot,head,digest,operation,approved,token)
                full_source(tx)
        finally:
            for path in code.iterdir():
                req(path.name in FILES and not path.is_symlink() and path.is_file(),"R27_STAGE_DRIFT")
                path.unlink()
            code.rmdir()
        old["prior_absent"](owned=LOCK)
    old["prior_absent"]()
    sys.stdout.buffer.write(result);sys.stdout.buffer.flush()

SAFE_REASON=re.compile(r"(?:R(?:3|4|8|27|41|54|58|59|68)_[A-Z0-9_]{1,80}|F3D_[A-Z0-9_]{1,80}|F3C_[A-Z0-9_]{1,80}|PRIOR_WORKSPACE|PG_ALREADY_RUNNING|PG_NOT_OFFLINE|PG_PID_PRESENT|HOST_LISTENER|VM_IDENTITY|PROCESS_TIMEOUT|SERVICE_NOT_OFFLINE|MISSING_UNIT_ACTIVE|SYSTEMCTL_QUERY|UNIT_LOAD_UNKNOWN|R27_REVIEW_FAILED)")
def safe_reason(exc):
    value=str(exc)
    return value if SAFE_REASON.fullmatch(value) else "R27_REVIEW_FAILED"
def parse_receipt(rc,out,operation,approved):
    if rc!=0 and type(out) is bytes and len(out)<=256:
        match=re.fullmatch(rb"R27_FAILURE=([A-Z0-9_]{1,100})\n",out)
        if match and SAFE_REASON.fullmatch(match[1].decode("ascii")):
            raise Blocked(match[1].decode("ascii"))
    req(rc!=255,"R27_SSH_TRANSPORT_FAILED")
    req(rc==0 and type(out) is bytes and len(out)<=1024,"R59_REMOTE_RESULT")
    match=re.search(rb"(?m)^R59_PLAN_SHA256=([0-9a-f]{64})\n",out)
    req(match and out==receipt(operation,approved,match[1].decode("ascii")),
        "R59_REMOTE_RESULT")
    return out
def debian(head,digest,operation,approved,token,raw):
    req(token==authorization(operation,approved),"R59_AUTHORIZATION")
    req(Path(sys.executable).resolve()==Path(DEBIAN).resolve()
        and not sys.stdin.isatty() and not sys.stdout.isatty(),"R27_DEBIAN_ENV")
    envelope=json.loads(raw,object_pairs_hook=unique)
    req(type(envelope) is dict and set(envelope)=={"audit","bundle"},"R27_ENVELOPE")
    bundle=unb64(envelope["bundle"],MAX);files,_=unpack(bundle,head,digest);old=old_module(files)
    audit=old["load_verified"](unb64(envelope["audit"],256*1024),old["AUDIT_SHA"],"r27_locator","verified_audit.py")
    attempts=[];results=[];failures=[]
    def dispatch(dest):
        req(not attempts,"R27_NO_RETRY");attempts.append(True)
        dest=str(ipaddress.IPv4Address(dest))
        old["custody"](old["KEY"],{0o400,0o600});old["custody"](old["KNOWN"],{0o400,0o600,0o644})
        rc,_=old["bounded"](["/usr/bin/ssh-keygen","-F",dest,"-f",str(old["KNOWN"])],limit=16384,timeout=10)
        req(rc==0,"R27_KNOWN_HOST")
        command="sudo -n /usr/bin/python3 -I -B -u -c "+shlex.quote(files[SELF].decode())+" --remote-source "+" ".join(shlex.quote(v) for v in (head,digest,operation,approved,token))
        argv=["/usr/bin/ssh","-F","/dev/null","-T","-o","StrictHostKeyChecking=yes",
            "-o","UserKnownHostsFile="+str(old["KNOWN"]),"-o","GlobalKnownHostsFile=/dev/null",
            "-o","IdentitiesOnly=yes","-o","PreferredAuthentications=publickey","-o","PasswordAuthentication=no",
            "-o","KbdInteractiveAuthentication=no","-o","ClearAllForwardings=yes","-o","ForwardAgent=no",
            "-o","ForwardX11=no","-o","ConnectTimeout=12","-o","ServerAliveInterval=10","-o","ServerAliveCountMax=3",
            "-i",str(old["KEY"]),"ubuntu@"+dest,command]
        rc,out=old["bounded"](argv,payload=bundle,limit=4096,timeout=720)
        results.append(parse_receipt(rc,out,operation,approved));return 0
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
    req(rc in (None,0) and attempts==[True] and len(results)==1,"R59_DEBIAN_RESULT")
    sys.stdout.buffer.write(results[0]);sys.stdout.buffer.flush()

def check_cipher(value,expected):
    req(type(expected) is str and HEX64.fullmatch(expected)
        and type(value) is bytes and sha(value)==expected,"R59_BACKUP_HASH")
    return value

def inspect_backup(capture,name,expected):
    import frfinance_m18_15_f3b4_backup as backup
    import frfinance_m18_15_f3b4_r1 as transfer
    import frfinance_m18_15_f3b4_r21 as r21
    directory=backup.cap.HOME/".local/share/fr-finance/dev-backups"
    def read():
        return check_cipher(transfer.private_cipher(directory,name,protected=True),expected)
    cipher=read()
    env={"HOME":str(backup.cap.HOME),"PATH":str(PREFIX/"bin"),"LC_ALL":"C"}
    print("R59_BACKUP_PASSPHRASE=ENTER_LOCALLY",flush=True)
    plain=backup.decrypt(str(PREFIX/"bin/age"),cipher,[],env,local_tty=True)
    _,report=backup.unframe(plain,capture)
    r21.content(report,report)
    evidence={"capture":capture,"cipher_sha256":sha(cipher),
              "cipher_bytes":len(cipher),"frame_sha256":sha(plain)}
    del plain,report
    req(read()==cipher,"R59_BACKUP_DRIFT")
    return evidence,read

def native(head,operation,name,expected,receipt_name,receipt_pin,approved):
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
    files=collect()
    import frfinance_m18_15_f3b4_r58_bound_restore as r58
    directory=cap.HOME/".local/share/fr-finance/dev-backups"
    record=r58.read_record(directory,receipt_name,receipt_pin)
    req(record["cipher_sha256"]==expected,"R59_BACKUP_RECEIPT_MISMATCH")
    subprocess.check_call([str(PREFIX/"bin/git"),"merge-base","--is-ancestor",
                           record["source_head"],head],
                          stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=20)
    rel="backend/scripts/"+r58.SELF
    historical=subprocess.check_output([str(PREFIX/"bin/git"),"show",record["source_head"]+":"+rel],
                                       stderr=subprocess.DEVNULL,timeout=20)
    req(blob(historical)==PINS[r58.SELF],"R59_RECOVERY_CODE_PIN")
    history=r58.collect(ROOT,head,PREFIX/"bin/git")
    import frfinance_m18_15_f3b4_r6 as wire
    req(sha(wire.bundle(r58.CAPTURE,history,reconstruct="retained"))==record["bundle_sha256"],
        "R59_RECOVERY_BUNDLE")
    _,audit=delivery.downloaded("FR_Finance_Auditoria_OCI_Readonly",delivery.AUDIT_SHA)
    token=authorization(operation,approved)
    req(input("Confirme a autorizacao: "+token+"\n").strip()==token,
        "R59_CONFIRMATION")
    local,read=inspect_backup(record["restore_head"],name,expected)
    req(local["frame_sha256"]==record["frame_sha256"],"R59_RECOVERY_FRAME")
    evidence=recovery({"record":record,"receipt_sha256":receipt_pin})
    def preserved():
        return (collect()==files and sha(read())==expected
                and r58.read_record(directory,receipt_name,receipt_pin)==record)
    dispatch_native(head,operation,approved,token,files,evidence,audit,delivery,preserved)

def read_r68(directory,name,pin):
    """Reuse R58 custody primitives but never reinterpret a v2 record as v1."""
    import frfinance_m18_15_f3b4_r58_bound_restore as custody
    req(type(name) is str and re.fullmatch("F3B4_r68_recovery_[0-9a-f]{32}\\.json",name)
        and valid64(pin),"R59_R68_RECEIPT_NAME")
    first=custody.directory(directory)
    fd=os.open(directory,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        d=os.fstat(fd);req((d.st_dev,d.st_ino)==(first.st_dev,first.st_ino),"R59_R68_DIRECTORY")
        with os.fdopen(os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd),"rb") as stream:
            st=os.fstat(stream.fileno())
            req(stat.S_ISREG(st.st_mode) and st.st_uid==os.geteuid()
                and stat.S_IMODE(st.st_mode)==0o600 and st.st_nlink==1
                and 0<st.st_size<=8192,"R59_R68_CUSTODY")
            raw=stream.read(8193);end=os.fstat(stream.fileno())
        last=os.stat(name,dir_fd=fd,follow_symlinks=False)
        req(custody.identity(st)==custody.identity(end)==custody.identity(last)
            and len(raw)==st.st_size and sha(raw)==pin,"R59_R68_RECEIPT_DRIFT")
        record=v2_record(json.loads(raw,object_pairs_hook=unique))
        req(canonical(record)==raw,"R59_R68_CANONICAL")
        again=custody.directory(directory)
        req((again.st_dev,again.st_ino)==(d.st_dev,d.st_ino),"R59_R68_DIRECTORY")
        return record
    finally:os.close(fd)


def native_r68(head,operation,reference_name,protected_name,fresh_name,receipt_name,receipt_pin,approved):
    """Only source install/rollback. No PG connection and no new backup."""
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
    files=collect()
    # R68 itself is pinned by R59 source(), before import.
    import frfinance_m18_15_f3b4_r68_delivery as r68
    import frfinance_m18_15_f3b4_backup as backup
    import frfinance_m18_15_f3b4_r1 as transfer
    directory=cap.HOME/".local/share/fr-finance/dev-backups"
    record=read_r68(directory,receipt_name,receipt_pin)
    p=record["remote"]["spec"];captures=p["captures"]
    names=dict(zip(R68_ROLES,(reference_name,protected_name,fresh_name)))
    req(len(set(names.values()))==3,"R59_R68_BACKUP_NAMES")
    def git(*args):
        return subprocess.check_output([str(PREFIX/"bin/git"),"-C",str(ROOT),*args],
            stderr=subprocess.DEVNULL,timeout=30)
    git("merge-base","--is-ancestor",p["source_head"],head)
    historical=git("show",p["source_head"]+":backend/scripts/"+R68)
    req(blob(historical)==PINS[R68] and historical==files[R68],"R59_R68_CODE_PIN")
    history=r68.collect_native(head,captures)
    raw=r68.bundle(p["source_head"],{n:history[n] for n in r68.PINS},captures,p["frame_sha256"])
    req(sha(raw)==record["remote"]["bundle_sha256"],"R59_R68_BUNDLE")
    def read(role):
        return check_cipher(transfer.private_cipher(directory,names[role],protected=role=="protected"),
            record["cipher_sha256"][role])
    ciphertexts={role:read(role) for role in R68_ROLES}
    _,audit=delivery.downloaded("FR_Finance_Auditoria_OCI_Readonly",delivery.AUDIT_SHA)
    token=authorization(operation,approved)
    req(input("Confirme a autorizacao: "+token+"\n").strip()==token,"R59_CONFIRMATION")
    # Inspect all three selected encrypted files independently; no PostgreSQL
    # login. Exact frame and cipher hashes are bound to the original receipt.
    env={"HOME":str(cap.HOME),"PATH":str(PREFIX/"bin"),"LC_ALL":"C"}
    reports={}
    for role in R68_ROLES:
        print("R59_"+role.upper()+"_PASSPHRASE=ENTER_LOCALLY",flush=True)
        plain=backup.decrypt(str(PREFIX/"bin/age"),ciphertexts[role],[],env,local_tty=True)
        req(sha(plain)==p["frame_sha256"][role],"R59_R68_FRAME")
        _,reports[role]=backup.unframe(plain,captures[role])
        del plain
    import frfinance_m18_15_f3b4_r63_fresh_compose as compose
    compose.plan(reports["reference"],reports["protected"],reports["fresh"])
    evidence=recovery({"record":record,"receipt_sha256":receipt_pin})
    def preserved():
        return (collect()==files and r68.collect_native(head,captures)==history
            and all(read(k)==ciphertexts[k] for k in R68_ROLES)
            and read_r68(directory,receipt_name,receipt_pin)==record)
    dispatch_native(head,operation,approved,token,files,evidence,audit,delivery,preserved)


def dispatch_native(head,operation,approved,token,files,evidence,audit,delivery,preserved):
    raw=pack(head,files,evidence);digest=sha(raw)
    req(preserved(),"R59_LOCAL_DRIFT")
    envelope=canonical({"audit":b64(audit),"bundle":b64(raw)})
    argv=["proot-distro","login","debian","--",DEBIAN,"-I","-B","-u","-c",
          files[SELF].decode(),"--debian-source",head,digest,operation,approved,token]
    print("R59_DISPATCH=START_NO_RETRY",flush=True)
    try:
        rc,out=delivery.bounded(argv,payload=envelope,limit=4096,timeout=850)
        parse_receipt(rc,out,operation,approved)
        req(preserved(),"R59_POST_LOCAL_DRIFT")
    except BaseException:
        print("R59_REMOTE_STATE=UNCONFIRMED_NO_RETRY",flush=True)
        raise
    print(out.decode(),end="")
    print("R59_RECOVERY_RECEIPT=VERIFIED_LOCAL\nR59_NETWORK_CHANGES=NONE\nR59_DB_CONNECTIONS=NONE\nR59_DB_WRITES=NONE\nR59_SERVICE_RESTARTS=NONE")



def main(args):
    resource.setrlimit(resource.RLIMIT_CORE,(0,0));os.umask(0o077)
    if len(args)==7 and args[0]=="--native-plan":
        native(*args[1:],"-")
    elif len(args)==8 and args[0]=="--native-apply":
        req(valid64(args[-1]),"R59_APPLY_DIGEST")
        native(*args[1:])
    elif len(args)==8 and args[0]=="--native-plan-r68":
        native_r68(*args[1:],"-")
    elif len(args)==9 and args[0]=="--native-apply-r68":
        req(valid64(args[-1]),"R59_APPLY_DIGEST")
        native_r68(*args[1:])
    elif len(args)==6 and args[0]=="--remote-source":
        remote(*args[1:],sys.stdin.buffer.read(MAX+1))
    elif len(args)==6 and args[0]=="--debian-source":
        debian(*args[1:],sys.stdin.buffer.read(2*MAX+1))
    else:raise Blocked("R59_MODE")
if __name__=="__main__":
    try:main(sys.argv[1:])
    except Exception as exc:
        reason=safe_reason(exc)
        if len(sys.argv)>1 and sys.argv[1] in ("--remote-source","--debian-source"):
            print("R27_FAILURE="+reason,flush=True)
        else:print("R59_REASON="+reason,file=sys.stderr)
        sys.exit(1)
