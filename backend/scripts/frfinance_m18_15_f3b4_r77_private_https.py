#!/usr/bin/env python3
"""R77: receipt-bound private HTTPS on the existing restored OCI E6 overlay.

Reuse immutable R75.6 host/PGDATA guards and R76 tested transport. No host
service start, installation, public listener, actual session, migration or
cutover. One explicitly approved SSH dispatch; no automatic retry.
"""
import asyncio
import base64
import contextlib
import hashlib
import io
import ipaddress
import json
import os
from pathlib import Path
import platform
import pwd
import re
import resource
import select
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import types

SELF="frfinance_m18_15_f3b4_r77_private_https.py"
R75="frfinance_m18_15_f3b4_r75_private_integration.py"
R76="frfinance_m18_15_f3b4_r76_https_ci.py"
R74="frfinance_m18_15_f3b4_r74_persistent_delivery.py"
R75_HEAD="fb88fa7281bdcbfba6402c8db8dcfeab5d3dc881"
R76_HEAD="9b280360b6292cd837bd046679cc29bc57d735f1"
PRIOR_RECEIPT_SHA="f6edd9700816e6b2dd3e23731fee1c748141b737cbcad6284d402d8c2f743944"
EXTRA={
    R75:("backend/scripts/"+R75,"b3784d0715cc5bd9039e3b87678286acc204ba8b"),
    R76:("backend/scripts/"+R76,"962dfd4c0d29cbb397f85a3733be1bb1f29bc030"),
    "Caddyfile":("infra/oci/staging-reuse/Caddyfile.template","0314a859a397a6110d7827748e20b937595a06de"),
}
ROOT=Path("/data/data/com.termux/files/home/fr-finance")
PREFIX=ROOT.parent.parent/"usr"
LOCK=Path("/run/frfinance-f3b3b-f3b4-lock")
DEBIAN="/root/.venvs/oci-cli/bin/python"
WINDOW="AUTORIZO_JANELA_COOPERATIVA_E6_SEM_STARTS_EXTERNOS"
APPROVAL="AUTORIZO_R77_HTTPS_PRIVADO_E6_SEM_ESCRITA_PERSISTENTE"
ENV={"PATH":"/usr/sbin:/usr/bin:/sbin:/bin","LC_ALL":"C"}
LIMIT=4*1024*1024
CI_MARKERS=("R76_CI_TLS_NEGATIVES=2_OF_2_PASS","R76_CI_NEGATIVE_ROUTES=16_OF_16_PASS",
    "R76_CI_REAL_POOL_DURING_HTTPS=PASS","R76_CI_TRANSPORT_CLEANUP=PASS")
WORKER_MARKERS=tuple(x.replace("R76_CI_","R77_PRIVATE_") for x in CI_MARKERS)
NAMESPACE_MARKER="R77_OVERLAY_STOP_AND_LOWER_PRESERVED=PASS"
STAGES=frozenset("R77_DIAG_"+x for x in (
    "HOST_BEFORE","CAPACITY","PACKAGE","STAGING","NS_IDENTITY","NS_NETWORK",
    "NS_MOUNTS","NS_SOURCE","NS_PG_CONFIG","NS_RUNTIME","NS_PG_START",
    "NS_WORKER","WORKER_ACCESS","WORKER_POOL_ASGI","WORKER_HTTPS","NS_PG_STOP",
    "NS_PG_STOP_AFTER_FAILURE","NS_PRESERVATION","NS_LISTENERS","HOST_CLEANUP",
    "HOST_AFTER","REMOTE","DEBIAN","NATIVE"))
class Blocked(RuntimeError):pass
def req(ok,reason):
    if not ok:raise Blocked(reason)
def canonical(value):
    return json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=True,allow_nan=False).encode("ascii")
def sha(raw):return hashlib.sha256(raw).hexdigest()
def blob(raw):return hashlib.sha1(("blob %d\0"%len(raw)).encode()+raw).hexdigest()
def pin(value,n=64):return type(value) is str and re.fullmatch("[0-9a-f]{%d}"%n,value) is not None and value!="0"*n
def parse(raw,limit=16384):
    req(type(raw) is bytes and 0<len(raw)<=limit,"R77_JSON_LIMIT")
    def unique(pairs):
        value={}
        for k,v in pairs:
            req(k not in value,"R77_DUPLICATE");value[k]=v
        return value
    obj=json.loads(raw,object_pairs_hook=unique)
    req(canonical(obj)==raw,"R77_CANONICAL")
    return obj

class Diagnostic(Blocked):pass
@contextlib.contextmanager
def stage(name):
    code="R77_DIAG_"+name
    req(code in STAGES,"R77_STAGE_SCOPE")
    try:yield
    except Diagnostic:raise
    except Exception:raise Diagnostic(code) from None

def checked_extra(files):
    req(type(files) is dict and set(files)==set(EXTRA),"R77_EXTRA_SCOPE")
    req(all(type(raw) is bytes and 0<len(raw)<=256*1024 and blob(raw)==EXTRA[n][1]
        for n,raw in files.items()),"R77_EXTRA_PIN")
    return files

def load_r75(extra):
    checked_extra(extra)
    mod=types.ModuleType("verified_r75");mod.__file__=R75
    exec(compile(extra[R75],R75,"exec"),mod.__dict__)
    return mod

def checked_evidence(r75,plan,restore,prior,extra):
    ev=r75.evidence(plan,restore,r75.REVIEW["restore_plan_sha256"],r75.REVIEW)
    verify_prior(r75,ev,prior,extra)
    return ev

def verify_prior(r75,ev,prior,extra):
    raw=canonical(prior)
    req(sha(raw)==PRIOR_RECEIPT_SHA,"R77_PRIOR_RECEIPT_PIN")
    r75.verify_result(raw,R75_HEAD,ev,sha(extra[R75]))
    return PRIOR_RECEIPT_SHA

def approval_token(head,code_pin):
    req(pin(head,40) and pin(code_pin),"R77_APPROVAL_PIN")
    return APPROVAL+":"+head+":"+PRIOR_RECEIPT_SHA+":"+code_pin

def pack(r74,r75,head,files,raw74,extra,plan,restore,prior,code_pin,token,window):
    checked_extra(extra);r74.checked_files(files)
    req(blob(raw74)==r75.R74_PIN,"R77_R74_PIN")
    checked_evidence(r75,plan,restore,prior,extra)
    req(token==approval_token(head,code_pin) and window==WINDOW,"R77_APPROVAL")
    raw=canonical({"head":head,"files":{n:r74.b64(v) for n,v in files.items()},
        "r74":r74.b64(raw74),"extra":{n:r74.b64(v) for n,v in extra.items()},
        "plan":plan,"restore":restore,"prior":prior,"code_sha256":code_pin,
        "token":token,"window":window})
    req(len(raw)<=LIMIT,"R77_BUNDLE_LIMIT")
    return raw

def unpack(raw,head,digest):
    req(pin(digest) and sha(raw)==digest,"R77_BUNDLE_PIN")
    obj=parse(raw,LIMIT)
    req(type(obj) is dict and set(obj)=={"head","files","r74","extra","plan","restore","prior",
        "code_sha256","token","window"} and obj["head"]==head
        and type(obj["extra"]) is dict and type(obj["files"]) is dict,"R77_BUNDLE_SCOPE")
    req(set(obj["extra"])==set(EXTRA),"R77_EXTRA_SCOPE")
    extra=checked_extra({n:base64.b64decode(v,validate=True) for n,v in obj["extra"].items()})
    r75=load_r75(extra)
    raw74=base64.b64decode(obj["r74"],validate=True);r74=r75.load_r74(raw74)
    req(set(obj["files"])==set(r74.PINS),"R77_FILE_SCOPE")
    files=r74.checked_files({n:r74.unb64(v,256*1024) for n,v in obj["files"].items()})
    req(pack(r74,r75,head,files,raw74,extra,obj["plan"],obj["restore"],obj["prior"],
        obj["code_sha256"],obj["token"],obj["window"])==raw,"R77_BUNDLE_CANONICAL")
    ev=checked_evidence(r75,obj["plan"],obj["restore"],obj["prior"],extra)
    return r74,r75,files,extra,obj,ev

def receipt_result(r75,head,ev,code_pin,journal,binary_pin):
    req(pin(head,40) and pin(code_pin) and pin(binary_pin) and
        journal==sha(r75.journal_bytes(ev["approved"])),"R77_RECEIPT_PINS")
    return {"source_head":head,"executor_sha256":code_pin,"r75_receipt_sha256":PRIOR_RECEIPT_SHA,
        "restore_plan_sha256":ev["approved"],"candidate_manifest":ev["receipt"]["candidate_manifest"],
        "candidate_entries":ev["receipt"]["candidate_entries"],"completed_intent_sha256":journal,
        "host_review_sha256":sha(canonical(ev["review"])),"caddy_binary_sha256":binary_pin,
        "result":"PRIVATE_HTTPS_POOL_VERIFIED_OVERLAY_DISCARDED","authority":"TERMUX_UNCHANGED",
        "production":"BLOCKED","persistent_db_writes":"NONE","public_listener":"NONE",
        "real_sessions":"NONE","service_installations":"NONE"}
def verify_result(r75,raw,head,ev,code_pin):
    obj=parse(raw)
    req(type(obj) is dict and obj==receipt_result(r75,head,ev,code_pin,
        sha(r75.journal_bytes(ev["approved"])),obj.get("caddy_binary_sha256")),"R77_RESULT_BINDING")
    return obj

def check_report(rc,raw,markers,*,relay=False):
    req(type(raw) is bytes and len(raw)<=256*1024,"R77_REPORT_LIMIT")
    lines=raw.decode("ascii",errors="replace").splitlines()
    diag=[line for line in lines if line.startswith("R77_DIAG_")]
    if rc!=0 and relay and len(diag)==1 and diag[0] in STAGES:
        raise Diagnostic(diag[0])
    req(rc==0 and not diag and all(lines.count(m)==1 for m in markers),"R77_REPORT")

def worker(work,parent_net,binary_pin):
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    import frfinance_m18_15_f2b_oracle_trial as r8
    import frfinance_m18_15_f3b4_r75_private_integration as r75
    import frfinance_m18_15_f3b4_r76_https_ci as r76
    code=work/"code";binary=code/"caddy";template=code/"Caddyfile"
    with stage("WORKER_ACCESS"):
        r8.worker_access(work,binary,template)
        req(Path(__file__).resolve().parent==code and
            os.readlink("/proc/self/ns/net")!=parent_net,"R77_WORKER_NS")
        for n in (SELF,R75,R76):
            p=code/n;s=p.lstat()
            req(stat.S_ISREG(s.st_mode) and s.st_uid==0 and s.st_gid==987
                and stat.S_IMODE(s.st_mode)==0o440 and s.st_nlink==1
                and not os.access(p,os.W_OK),"R77_WORKER_CUSTODY")
        req(all(blob(r8.regular(code/n))==EXTRA[n][1] for n in EXTRA)
            and sha(r8.regular(binary))==binary_pin,"R77_WORKER_PINS")
        status=json.loads(r8.f1.command(["ip","-j","link","show"]))
        req(len(status)==1 and status[0]["ifname"]=="lo" and "UP" in status[0]["flags"],"R77_WORKER_LOOPBACK")
        for family in ("-4","-6"):
            req(not json.loads(r8.f1.command(["ip","-j",family,"route","show","table","main"])),"R77_WORKER_ROUTE")
        sys.path.insert(0,str(r8.SITE))
        values=parse(sys.stdin.buffer.read(32769),32768)
    async def run():
        # Keep the same proven R75 source/config/pool checks, then run the
        # exact R76 transport in the same loop and isolated PG runtime.
        with stage("WORKER_POOL_ASGI"),contextlib.redirect_stdout(io.StringIO()) as out:
            await r75.probe_app(values,work/"pg-ca.crt",work/"asgi",r8.BASE/"backend/app")
            check_report(0,out.getvalue().encode(),r75.MARKERS)
        with stage("WORKER_HTTPS"),contextlib.redirect_stdout(io.StringIO()) as out:
            await r76.transport(binary,template,work/"asgi")
            check_report(0,out.getvalue().encode(),CI_MARKERS)
    asyncio.run(run())
    for marker in WORKER_MARKERS:print(marker,flush=True)

def namespace(work,parent_net,parent_mount,candidate_pin,original_pin,binary_pin):
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    import frfinance_m18_15_f2b_oracle_trial as r8
    import frfinance_m18_15_f3_deployment_trial as f3
    import frfinance_m18_15_f3b4_r75_private_integration as r75
    with stage("NS_IDENTITY"):
        req(os.geteuid()==0 and os.getpid()==1 and work.parent==Path("/tmp")
            and work.name.startswith("frfinance-f2b-r8-r77-"),"R77_NS")
    with stage("NS_NETWORK"):
        r8.f1.command(["ip","link","set","lo","up"]);r8.f1.private_namespace(parent_net)
    with stage("NS_MOUNTS"):
        req(r8.manifest(r8.ORIGINAL)[1]==original_pin and r8.manifest(r8.CANDIDATE)[1]==candidate_pin,
            "R77_PRE_MOUNT")
        lower=r8.mount_scope(r8.ORIGINAL,r8.CANDIDATE,work,parent_mount,ci=False)
        baseline=r8.manifest(lower);req(baseline[1]==candidate_pin,"R77_LOWER")
        topology=r75.protected_topology(Path("/proc/self/mountinfo").read_text(),
            r8.ORIGINAL,r8.CANDIDATE,lower)
    with stage("NS_SOURCE"):
        for path in (r8.BASE,r8.VENV,r8.r3.CONFIG.parent):
            r8.f1.command(["mount","--bind",path,path])
            r8.f1.command(["mount","-o","remount,bind,ro,nosuid,nodev",path])
        f3.verify_files(r8.BASE,f3.expected())
        req(sha(r8.regular(work/"code/caddy"))==binary_pin,"R77_BINARY")
    with stage("NS_PG_CONFIG"):
        settings,args=r75.pg_args(r8)
        for k,v in settings.items():
            req(r8.f1.command(r8.unprivileged("postgres",*args,"-C",k),limit=15).strip()==v,
                "R77_PG_SETTING")
    with stage("NS_RUNTIME"):
        _,selected=r8.runtime_values()
    with stage("NS_PG_START"):
        pg=subprocess.Popen(r8.unprivileged("postgres",*args),env=ENV,
            stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    failed=True
    try:
        with stage("NS_PG_START"):
            deadline=time.monotonic()+35
            while True:
                req(pg.poll() is None and time.monotonic()<deadline,"R77_PG_START")
                p=subprocess.run([str(r8.r3.PG_BIN/"pg_isready"),"-h","127.0.0.1","-p","5433",
                    "-U","frc_ai_app","-d","frcaixinha_aistudio_dev"],env=ENV,
                    stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=5)
                if p.returncode==0:break
                time.sleep(.25)
        with stage("NS_WORKER"):
            child=subprocess.run(r8.unprivileged("frfinance",r8.VENV/"bin/python3","-I","-B","-S",
                work/"code"/SELF,"--worker",work,parent_net,binary_pin),
                input=canonical(selected),env=ENV,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=150)
            check_report(child.returncode,child.stdout,WORKER_MARKERS,relay=True)
        failed=False
    finally:
        with stage("NS_PG_STOP_AFTER_FAILURE" if failed else "NS_PG_STOP"):
            if pg.poll() is None:
                pg.send_signal(signal.SIGINT)
                try:pg.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    pg.kill();pg.wait(timeout=5);raise Blocked("R77_PG_STOP_TIMEOUT")
            req(pg.returncode==0,"R77_PG_STOP")
    with stage("NS_PRESERVATION"):
        req(r8.manifest(lower)==baseline and r8.manifest(r8.ORIGINAL)[1]==original_pin
            and r75.protected_topology(Path("/proc/self/mountinfo").read_text(),
                r8.ORIGINAL,r8.CANDIDATE,lower)==topology,"R77_LAYER_DRIFT")
        f3.verify_files(r8.BASE,f3.expected())
        req(sha(r8.regular(work/"code/caddy"))==binary_pin,"R77_BINARY_DRIFT")
    with stage("NS_LISTENERS"):
        req(not r8.f1.command(["ss","-ltnH"]).strip() and not r8.f1.command(["ss","-lunH"]).strip(),
            "R77_LISTENERS")
    for marker in (*WORKER_MARKERS,NAMESPACE_MARKER):print(marker,flush=True)

def trial(guard,files,extra,ev,stage_dir,bootstrap):
    import frfinance_m18_15_f2b_oracle_trial as r8
    import frfinance_m18_15_f3b4_r75_private_integration as r75
    import frfinance_m18_15_f3b3c_delivery as delivery
    from frfinance_m18_15_f3b4_r69_persistent_review import footprint,capacity,ROLLBACK_PARENT
    from frfinance_m18_15_f2b_mount_rollback import mount_rows
    with stage("HOST_BEFORE"):
        before=r75.host_state(guard,files,ev)
    with stage("CAPACITY"):
        measured=footprint(r8.CANDIDATE);pg=os.statvfs(r8.CANDIDATE);back=os.statvfs(ROLLBACK_PARENT)
        tmp=os.statvfs("/tmp")
        req(capacity(measured,pg.f_bavail*pg.f_frsize,back.f_bavail*back.f_frsize,
            r8.CANDIDATE.stat().st_dev==ROLLBACK_PARENT.stat().st_dev)["capacity_scenario_fits"]
            and tmp.f_bavail*tmp.f_frsize>=2*1024**3,"R77_CAPACITY")
        req((pwd.getpwnam("frfinance").pw_uid,pwd.getpwnam("frfinance").pw_gid)==(997,987)
            and shutil.rmtree.avoids_symlink_attacks,"R77_ACCOUNT")
        req(r75.host_state(guard,files,ev)==before,"R77_BEFORE_DRIFT")
    work=Path(tempfile.mkdtemp(prefix="frfinance-f2b-r8-r77-",dir="/tmp"))
    try:
        with stage("PACKAGE"):
            work.chmod(0o711)
            # Only public package workspace objects need _apt traversal.
            # No credentials are present there. Restore strict umask immediately.
            old_mask=os.umask(0o022)
            try:verified=r8.f1.acquire(work,"arm64",False)
            finally:os.umask(old_mask)
            binary_pin=sha(r8.regular(verified))
            guard.check();r8.f1.offline()
        with stage("STAGING"):
            binary,template=r8.stage_worker(work,verified,stage_dir/"Caddyfile")
            code=work/"code"
            needed={"frfinance_m18_15_f3_deployment_trial.py",
                "frfinance_m18_15_f3b3c_delivery.py","frfinance_m18_15_f2b_runtime_pins.json"}
            payload={**{n:files[n] for n in needed},R75:extra[R75],R76:extra[R76],SELF:bootstrap}
            for n,raw in payload.items():
                p=code/n
                with p.open("xb") as f:f.write(raw)
                os.chown(p,0,987);p.chmod(0o440)
                req(r8.regular(p)==raw,"R77_STAGE_BYTES")
            ca=work/"pg-ca.crt";ca.write_bytes(r8.tls_ca());ca.chmod(0o444)
            home=work/"asgi";home.mkdir(mode=0o700);os.chown(home,997,987)
            req(sha(r8.regular(binary))==binary_pin and r8.regular(template)==extra["Caddyfile"],
                "R77_STAGE_BINARY")
        rc,raw=r8.launch_namespace(["unshare","--net","--mount","--pid","--fork","--kill-child=SIGKILL",
            "--mount-proc","--propagation","private","/usr/bin/python3","-I","-B","-S",str(code/SELF),
            "--namespace",str(work),os.readlink("/proc/self/ns/net"),os.readlink("/proc/self/ns/mnt"),
            ev["receipt"]["candidate_manifest"],ev["plan"]["host"]["original_manifest"],binary_pin])
        check_report(rc,raw,(*WORKER_MARKERS,NAMESPACE_MARKER),relay=True)
        with stage("STAGING"):
            req(all(r8.regular(code/n)==v for n,v in payload.items())
                and sha(r8.regular(binary))==binary_pin and r8.regular(template)==extra["Caddyfile"],"R77_STAGE_DRIFT")
    finally:
        with stage("HOST_CLEANUP"):
            rows=mount_rows(Path("/proc/self/mountinfo").read_text())
            req(bool(rows) and not any(p==str(work) or p.startswith(str(work)+"/") for p,_,_ in rows),"R77_MOUNT_LEAK")
            r8.f1.offline()
            req(work.resolve(strict=True)==work and work.parent==Path("/tmp")
                and work.name.startswith("frfinance-f2b-r8-r77-"),"R77_CLEANUP_SCOPE")
            shutil.rmtree(work)
        with stage("HOST_AFTER"):
            delivery.prior_absent(owned=LOCK)
            req(r75.host_state(guard,files,ev)==before,"R77_HOST_DRIFT")
    return before[2],binary_pin

def initial(raw):
    req(type(raw) is bytes and 0<len(raw)<=LIMIT,"R77_INPUT_LIMIT")
    return len(raw).to_bytes(4,"big")+raw
def read_initial():
    fd=sys.stdin.fileno();end=time.monotonic()+90
    def exact(n):
        data=bytearray()
        while len(data)<n:
            left=end-time.monotonic()
            req(left>0 and bool(select.select([fd],[],[],left)[0]),"R77_INPUT_TIMEOUT")
            part=os.read(fd,min(65536,n-len(data)));req(bool(part),"R77_INPUT_EOF");data.extend(part)
        return bytes(data)
    n=int.from_bytes(exact(4),"big");req(0<n<=LIMIT,"R77_INPUT_LIMIT")
    return exact(n)
def exchange(r74,argv,payload,timeout):
    with r74.process(argv) as p:
        r74.write_all(p.stdin.fileno(),payload,time.monotonic()+90);p.stdin.close()
        end=time.monotonic()+timeout;out=bytearray()
        while True:
            left=end-time.monotonic()
            req(left>0 and bool(select.select([p.stdout.fileno()],[],[],left)[0]),"R77_TIMEOUT")
            part=os.read(p.stdout.fileno(),16385-len(out))
            if not part:break
            out.extend(part);req(len(out)<=16384,"R77_OUTPUT_LIMIT")
        raw=bytes(out);rc=p.wait(timeout=30)
        if rc:
            try:obj=parse(raw)
            except Exception:raise Blocked("R77_REMOTE_STATE_UNCONFIRMED") from None
            req(type(obj) is dict and set(obj)=={"reason"} and obj["reason"] in STAGES,"R77_REMOTE_STATE_UNCONFIRMED")
            raise Diagnostic(obj["reason"])
        return raw

def remote(head,digest,bootstrap_pin):
    with stage("REMOTE"):
        req(os.geteuid()==0 and platform.machine()=="aarch64"
            and "VERSION_CODENAME=noble" in Path("/etc/os-release").read_text().splitlines()
            and not sys.stdin.isatty() and not sys.stdout.isatty(),"R77_REMOTE_ENV")
        r74,r75,files,extra,obj,ev=unpack(read_initial(),head,digest)
        bootstrap=read_initial()
        req(obj["code_sha256"]==bootstrap_pin and sha(bootstrap)==bootstrap_pin
            and len(bootstrap)<=256*1024,"R77_BOOTSTRAP")
        req(sha(files["frfinance_m18_15_f3b4_r73_oracle_persistent.py"])==ev["plan"]["executor_sha256"],
            "R77_RESTORE_EXECUTOR")
        old=r74.load(files,"frfinance_m18_15_f3b3c_delivery.py")
        lock=r74.load(files,"frfinance_m18_15_f3d_r27_supervisor.py")
        old["vm_identity"]();old["prior_absent"]()
        req(not set(files)&set(extra),"R77_STAGE_COLLISION")
        payload={**files,**extra}
        with lock["Exclusive"](LOCK) as guard:
            folder=LOCK/"code";folder.mkdir(mode=0o700);created=set()
            try:
                for n,v in payload.items():
                    p=folder/n
                    with p.open("xb") as f:created.add(n);f.write(v)
                    p.chmod(0o400);old["custody"](p,{0o400});req(p.read_bytes()==v,"R77_STAGE")
                sys.path.insert(0,str(folder))
                with contextlib.redirect_stdout(sys.stderr):
                    journal,binary_pin=trial(guard,files,extra,ev,folder,bootstrap)
            finally:
                old["prior_absent"](owned=LOCK);guard.check()
                req({p.name for p in folder.iterdir()}==created,"R77_STAGE_DRIFT")
                for n in created:
                    p=folder/n;old["custody"](p,{0o400});req(p.read_bytes()==payload[n],"R77_STAGE_DRIFT");p.unlink()
                folder.rmdir()
        old["prior_absent"]()
        sys.stdout.buffer.write(canonical(receipt_result(r75,head,ev,bootstrap_pin,journal,binary_pin)))
        sys.stdout.buffer.flush()

def debian(head,digest,bootstrap_pin):
    with stage("DEBIAN"):
        req(Path(sys.executable).resolve()==Path(DEBIAN).resolve()
            and not sys.stdin.isatty() and not sys.stdout.isatty(),"R77_DEBIAN_ENV")
        env=parse(read_initial(),LIMIT)
        req(type(env) is dict and set(env)=={"bundle","audit","bootstrap"},"R77_ENVELOPE")
        raw=base64.b64decode(env["bundle"],validate=True);bootstrap=base64.b64decode(env["bootstrap"],validate=True)
        req(sha(bootstrap)==bootstrap_pin and len(bootstrap)<=256*1024,"R77_BOOTSTRAP")
        r74,r75,files,extra,obj,ev=unpack(raw,head,digest)
        req(obj["code_sha256"]==bootstrap_pin,"R77_BOOTSTRAP_PIN")
        old=r74.load(files,"frfinance_m18_15_f3b3c_delivery.py")
        audit=old["load_verified"](r74.unb64(env["audit"],256*1024),old["AUDIT_SHA"],"r77_locator","verified_audit.py")
        attempts=[];results=[];failures=[]
        def once(dest):
            try:
                req(not attempts,"R77_NO_RETRY");attempts.append(True)
                dest=str(ipaddress.IPv4Address(dest))
                old["custody"](old["KEY"],{0o400,0o600});old["custody"](old["KNOWN"],{0o400,0o600,0o644})
                rc,_=old["bounded"](["/usr/bin/ssh-keygen","-F",dest,"-f",str(old["KNOWN"])],limit=16384,timeout=10)
                req(rc==0,"R77_KNOWN_HOST")
                cmd="sudo -n /usr/bin/python3 -I -B -u -c "+shlex.quote(bootstrap.decode())+" --remote "+head+" "+digest+" "+bootstrap_pin
                argv=["/usr/bin/ssh","-F","/dev/null","-T","-o","StrictHostKeyChecking=yes","-o",
                    "UserKnownHostsFile="+str(old["KNOWN"]),"-o","GlobalKnownHostsFile=/dev/null","-o","IdentitiesOnly=yes",
                    "-o","PreferredAuthentications=publickey","-o","PasswordAuthentication=no","-o","KbdInteractiveAuthentication=no",
                    "-o","ClearAllForwardings=yes","-o","ForwardAgent=no","-o","ForwardX11=no","-o","ConnectTimeout=12",
                    "-o","ServerAliveInterval=10","-o","ServerAliveCountMax=3","-i",str(old["KEY"]),"ubuntu@"+dest,cmd]
                result=exchange(r74,argv,initial(raw)+initial(bootstrap),1200)
                verify_result(r75,result,head,ev,bootstrap_pin);results.append(result);return 0
            except BaseException as exc:
                failures.append(exc if isinstance(exc,Diagnostic) else Diagnostic("R77_DIAG_DEBIAN"));raise
        audit["ssh_audit"]=once;audit["https_status"]=lambda *a,**kw:None
        with open(os.devnull,"w") as sink,contextlib.redirect_stdout(sink):
            try:rc=audit["debian"]()
            except SystemExit as exc:rc=exc.code
            except Exception:
                if failures:raise failures[0] from None
                raise
        if failures:raise failures[0]
        req(rc in (None,0) and attempts==[True] and len(results)==1,"R77_DEBIAN_RESULT")
        sys.stdout.buffer.write(results[0]);sys.stdout.buffer.flush()

def native(head,plan_json,restore_json,prior_json):
    req(pin(head,40) and Path.cwd()==ROOT and Path.home()==ROOT.parent
        and os.environ.get("PREFIX")==str(PREFIX) and os.geteuid()!=0 and sys.stdin.isatty(),"R77_NATIVE_ENV")
    git=str(PREFIX/"bin/git")
    def read(rel):
        p=ROOT/rel;raw=subprocess.check_output([git,"-C",str(ROOT),"show",head+":"+rel],timeout=30)
        req(p.resolve(strict=True)==p and p.is_file() and p.read_bytes()==raw
            and 0<len(raw)<=256*1024,"R77_NATIVE_FILE")
        return raw
    extra=checked_extra({n:read(rel) for n,(rel,_) in EXTRA.items()});r75=load_r75(extra)
    raw74=read("backend/scripts/"+R74);r74=r75.load_r74(raw74)
    files,observed74=r74.native_sources(head);req(observed74==raw74,"R77_R74_DRIFT")
    import frfinance_m18_15_f3b3a_catalog_capture as cap
    import frfinance_m18_15_f3b3c_delivery as delivery
    cap.preflight(head)
    subprocess.check_call([git,"-C",str(ROOT),"merge-base","--is-ancestor",R76_HEAD,head],
        stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=30)
    plan,restore,prior=(parse(v.encode("ascii")) for v in (plan_json,restore_json,prior_json))
    ev=checked_evidence(r75,plan,restore,prior,extra)
    bootstrap=read("backend/scripts/"+SELF);code_pin=sha(bootstrap)
    _,audit=delivery.downloaded("FR_Finance_Auditoria_OCI_Readonly",delivery.AUDIT_SHA)
    print("R77_PRIOR_R75_RECEIPT=VERIFIED",flush=True)
    print("R77_SCOPE=TEMPORARY_SIGNED_CADDY_PACKAGE_PRIVATE_OVERLAY_ONLY",flush=True)
    token=input("Confirme a autorizacao: "+approval_token(head,code_pin)+"\n").strip()
    window=input("Confirme a janela de manutencao: "+WINDOW+"\n").strip()
    raw=pack(r74,r75,head,files,raw74,extra,plan,restore,prior,code_pin,token,window)
    envelope=canonical({"audit":r74.b64(audit),"bundle":r74.b64(raw),"bootstrap":r74.b64(bootstrap)})
    try:
        print("R77_DISPATCH=EXISTING_SSH_SINGLE_ATTEMPT",flush=True)
        result=exchange(r74,["proot-distro","login","debian","--",DEBIAN,"-I","-B","-u","-c",
            bootstrap.decode(),"--debian",head,sha(raw),code_pin],initial(envelope),1260)
        verify_result(r75,result,head,ev,code_pin);cap.preflight(head)
        req(r74.native_sources(head)==(files,raw74) and read("backend/scripts/"+SELF)==bootstrap
            and checked_extra({n:read(rel) for n,(rel,_) in EXTRA.items()})==extra,"R77_LOCAL_DRIFT")
    except BaseException:
        print("R77_REMOTE_STATE=UNCONFIRMED_NO_RETRY",flush=True);raise
    print("R77_RECEIPT="+result.decode("ascii"))
    print("R77_PRIVATE_HTTPS_POOL=PASS\nR77_PERSISTENT_DB_WRITES=NONE\nR77_DATABASE_AUTHORITY=TERMUX_UNCHANGED\nR77_PRODUCTION=BLOCKED")

def main(args):
    resource.setrlimit(resource.RLIMIT_CORE,(0,0));os.umask(0o077)
    if len(args)==5 and args[0]=="--native":native(*args[1:])
    elif len(args)==4 and args[0]=="--remote":remote(*args[1:])
    elif len(args)==4 and args[0]=="--debian":debian(*args[1:])
    elif len(args)==4 and args[0]=="--worker":worker(Path(args[1]),*args[2:])
    elif len(args)==7 and args[0]=="--namespace":namespace(Path(args[1]),*args[2:])
    else:raise Blocked("R77_MODE")
if __name__=="__main__":
    try:main(sys.argv[1:])
    except BaseException as exc:
        mode=sys.argv[1:2]
        reason=str(exc) if isinstance(exc,Diagnostic) and str(exc) in STAGES else (
            "R77_DIAG_REMOTE" if mode==["--remote"] else "R77_DIAG_DEBIAN" if mode==["--debian"]
            else "R77_DIAG_NS_WORKER" if mode==["--namespace"] else
            "R77_DIAG_WORKER_ACCESS" if mode==["--worker"] else "R77_DIAG_NATIVE")
        if mode in (["--worker"],["--namespace"]):print(reason,flush=True)
        if mode in (["--remote"],["--debian"]):
            try:sys.stdout.buffer.write(canonical({"reason":reason}));sys.stdout.buffer.flush()
            except Exception:pass
        print("R77_REASON="+reason,file=sys.stderr,flush=True);sys.exit(1)
