#!/usr/bin/env python3
"""R78-A: exact R78 plan-bound OCI offline review, not an installer.
Transport/framing and custody are derived from the already executed R77.
Only a temporary cooperative lock and pinned helper files in /run are used.
No package acquisition, service start, mount, DB connection or persistent write.
"""
import base64
import contextlib
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import platform
import pwd
import re
import resource
import select
import selectors
import shlex
import subprocess
import sys
import time
import types

SELF="frfinance_m18_15_f3b4_r78a_oci_review.py"
R75="frfinance_m18_15_f3b4_r75_private_integration.py"
R76="frfinance_m18_15_f3b4_r76_https_ci.py"
R74="frfinance_m18_15_f3b4_r74_persistent_delivery.py"
R77="frfinance_m18_15_f3b4_r77_private_https.py"
R75_HEAD="fb88fa7281bdcbfba6402c8db8dcfeab5d3dc881"
R77_HEAD="d61678749103840e9c166ac75073f1b2c8e6e665"
R78_HEAD="ab2085ab13a3ceabb871f849620c167ce362753d"
PLAN_SHA="c5e834ebb19ce540fee4cd0734c1f2a8fe46bfd7ea53db0fc4c2691d1fab15f9"
HTTPS_SHA="228f50154a03c16547ed2a521aa65d86fb4bd7ca70fe9b87e557f4eeeccc0bfc"
HTTPS_CODE="dcb419959504c160e4188fcbbe77fe62a5943a9c526059aee5017cfa75f84fa0"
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
APPROVAL="AUTORIZO_R78A_R1_REVISAO_OCI_OFFLINE_SEM_INSTALACAO"
LIMIT=4*1024*1024
STAGES=frozenset("R78A_DIAG_"+x for x in (
    "HOST_BEFORE","CAPACITY","HOST_AFTER","REMOTE","DEBIAN","NATIVE",
    "REMOTE_BOOTSTRAP","REMOTE_IDENTITY","REMOTE_STAGE","REMOTE_CLEANUP","REMOTE_RECEIPT",
    "SSH_CUSTODY","SSH_LOCATOR","SSH_RECEIPT","RELAY_RECEIPT",
    *(hop+"_"+reason for hop in ("SSH","RELAY") for reason in (
        "SPAWN","WRITE","TIMEOUT","OUTPUT_LIMIT","EXIT","EMPTY","FORMAT","AUTH",
        "HOST_KEY","NETWORK","SUDO","PROTOCOL"))))
class Blocked(RuntimeError):pass
def req(ok,reason):
    if not ok:raise Blocked(reason)
def canonical(value):
    return json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=True,allow_nan=False).encode("ascii")
def sha(raw):return hashlib.sha256(raw).hexdigest()
def blob(raw):return hashlib.sha1(("blob %d\0"%len(raw)).encode()+raw).hexdigest()
def pin(value,n=64):return type(value) is str and re.fullmatch("[0-9a-f]{%d}"%n,value) is not None and value!="0"*n
def parse(raw,limit=16384):
    req(type(raw) is bytes and 0<len(raw)<=limit,"R78A_JSON_LIMIT")
    def unique(pairs):
        value={}
        for k,v in pairs:
            req(k not in value,"R78A_DUPLICATE");value[k]=v
        return value
    obj=json.loads(raw,object_pairs_hook=unique)
    req(canonical(obj)==raw,"R78A_CANONICAL")
    return obj

class Diagnostic(Blocked):pass
@contextlib.contextmanager
def stage(name):
    code="R78A_DIAG_"+name
    req(code in STAGES,"R78A_STAGE_SCOPE")
    try:yield
    except Diagnostic:raise
    except Exception:raise Diagnostic(code) from None

def checked_extra(files):
    req(type(files) is dict and set(files)==set(EXTRA),"R78A_EXTRA_SCOPE")
    req(all(type(raw) is bytes and 0<len(raw)<=256*1024 and blob(raw)==EXTRA[n][1]
        for n,raw in files.items()),"R78A_EXTRA_PIN")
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
    req(sha(raw)==PRIOR_RECEIPT_SHA,"R78A_PRIOR_RECEIPT_PIN")
    r75.verify_result(raw,R75_HEAD,ev,sha(extra[R75]))
    return PRIOR_RECEIPT_SHA

def checked_deploy(r75,ev,deploy,https):
    req(type(deploy) is dict and sha(canonical(deploy))==PLAN_SHA,"R78A_PLAN_PIN")
    req(type(https) is dict and sha(canonical(https))==HTTPS_SHA,"R78A_HTTPS_PIN")
    req(deploy.get("review_head")==R78_HEAD and deploy.get("r77_head")==R77_HEAD
        and deploy.get("r77_receipt_sha256")==HTTPS_SHA
        and deploy.get("decision")=="PLAN_ONLY_NO_APPLY"
        and deploy.get("authority")=="TERMUX_UNCHANGED"
        and deploy.get("production")=="BLOCKED"
        and deploy.get("bind")=="127.0.0.1"
        and all(deploy.get(k) is False for k in ("install_authorized","start_authorized",
            "rollback_authorized","cutover_authorized","production_authorized","public_https_authorized")),
        "R78A_PLAN_SCOPE")
    expected={"source_head":R77_HEAD,"executor_sha256":HTTPS_CODE,
        "r75_receipt_sha256":PRIOR_RECEIPT_SHA,"restore_plan_sha256":ev["approved"],
        "candidate_manifest":ev["receipt"]["candidate_manifest"],
        "candidate_entries":ev["receipt"]["candidate_entries"],
        "completed_intent_sha256":sha(r75.journal_bytes(ev["approved"])),
        "host_review_sha256":sha(canonical(ev["review"])),
        "caddy_binary_sha256":https.get("caddy_binary_sha256"),
        "result":"PRIVATE_HTTPS_POOL_VERIFIED_OVERLAY_DISCARDED",
        "authority":"TERMUX_UNCHANGED","production":"BLOCKED",
        "persistent_db_writes":"NONE","public_listener":"NONE",
        "real_sessions":"NONE","service_installations":"NONE"}
    req(pin(expected["caddy_binary_sha256"]) and https==expected,"R78A_HTTPS_BINDING")

def approval_token(head,code_pin):
    req(pin(head,40) and pin(code_pin),"R78A_APPROVAL_PIN")
    return APPROVAL+":"+head+":"+PLAN_SHA+":"+code_pin

def pack(r74,r75,head,files,raw74,extra,plan,restore,prior,deploy,https,code_pin,token,window):
    checked_extra(extra);r74.checked_files(files)
    req(blob(raw74)==r75.R74_PIN,"R78A_R74_PIN")
    ev=checked_evidence(r75,plan,restore,prior,extra)
    checked_deploy(r75,ev,deploy,https)
    req(token==approval_token(head,code_pin) and window==WINDOW,"R78A_APPROVAL")
    raw=canonical({"head":head,"files":{n:r74.b64(v) for n,v in files.items()},
        "r74":r74.b64(raw74),"extra":{n:r74.b64(v) for n,v in extra.items()},
        "plan":plan,"restore":restore,"prior":prior,"deploy":deploy,"https":https,
        "code_sha256":code_pin,"token":token,"window":window})
    req(len(raw)<=LIMIT,"R78A_BUNDLE_LIMIT")
    return raw

def unpack(raw,head,digest):
    req(pin(digest) and sha(raw)==digest,"R78A_BUNDLE_PIN")
    obj=parse(raw,LIMIT)
    req(type(obj) is dict and set(obj)=={"head","files","r74","extra","plan","restore","prior",
        "deploy","https","code_sha256","token","window"} and obj["head"]==head
        and type(obj["extra"]) is dict and type(obj["files"]) is dict,"R78A_BUNDLE_SCOPE")
    req(set(obj["extra"])==set(EXTRA),"R78A_EXTRA_SCOPE")
    extra=checked_extra({n:base64.b64decode(v,validate=True) for n,v in obj["extra"].items()})
    r75=load_r75(extra)
    raw74=base64.b64decode(obj["r74"],validate=True);r74=r75.load_r74(raw74)
    req(set(obj["files"])==set(r74.PINS),"R78A_FILE_SCOPE")
    files=r74.checked_files({n:r74.unb64(v,256*1024) for n,v in obj["files"].items()})
    req(pack(r74,r75,head,files,raw74,extra,obj["plan"],obj["restore"],obj["prior"],
        obj["deploy"],obj["https"],obj["code_sha256"],obj["token"],obj["window"])==raw,"R78A_BUNDLE_CANONICAL")
    ev=checked_evidence(r75,obj["plan"],obj["restore"],obj["prior"],extra)
    return r74,r75,files,extra,obj,ev

def assess(first,second,cap1,cap2,calculator):
    req(first==second,"R78A_HOST_DRIFT")
    keys=("candidate_entries","candidate_bytes","candidate_allocated_bytes")
    req(all(cap1[k]==cap2[k] for k in (*keys,"same_device"))
        and cap1["candidate_entries"]==first[1][0],"R78A_CAPACITY_DRIFT")
    req(cap1["capacity_scenario_fits"] is True and cap2["capacity_scenario_fits"] is True,
        "R78A_CAPACITY")
    cap=calculator(tuple(cap1[k] for k in keys),min(cap1["pg_free_bytes"],cap2["pg_free_bytes"]),
        min(cap1["backup_free_bytes"],cap2["backup_free_bytes"]),cap1["same_device"])
    req(cap["capacity_scenario_fits"] is True,"R78A_CAPACITY")
    return {"host_witness_sha256":sha(canonical(first)),"capacity":cap}

def review_host(guard,files,ev):
    import frfinance_m18_15_f2b_oracle_trial as r8
    import frfinance_m18_15_f3b4_r75_private_integration as r75
    from frfinance_m18_15_f3b4_r69_persistent_review import footprint,capacity,ROLLBACK_PARENT
    def measure():
        guard.check()
        req((pwd.getpwnam("frfinance").pw_uid,pwd.getpwnam("frfinance").pw_gid)==(997,987),
            "R78A_ACCOUNT")
        pg=os.statvfs(r8.CANDIDATE);back=os.statvfs(ROLLBACK_PARENT)
        return capacity(footprint(r8.CANDIDATE),pg.f_bavail*pg.f_frsize,back.f_bavail*back.f_frsize,
            r8.CANDIDATE.stat().st_dev==ROLLBACK_PARENT.stat().st_dev)
    with stage("HOST_BEFORE"):first=r75.host_state(guard,files,ev)
    with stage("CAPACITY"):cap1=measure();cap2=measure()
    with stage("HOST_AFTER"):
        second=r75.host_state(guard,files,ev);guard.check()
        return assess(first,second,cap1,cap2,capacity)

def receipt_result(r74,files,head,ev,code_pin,observed):
    req(pin(head,40) and pin(code_pin) and type(observed) is dict
        and set(observed)=={"host_witness_sha256","capacity"}
        and pin(observed["host_witness_sha256"]),"R78A_RESULT_SCOPE")
    cap=observed["capacity"]
    keys=("candidate_entries","candidate_bytes","candidate_allocated_bytes","pg_free_bytes",
          "backup_free_bytes","archive_budget_bytes","work_budget_bytes")
    req(type(cap) is dict and set(cap)==set(keys)|{"same_device","capacity_scenario_fits"}
        and all(type(cap[k]) is int and 0<=cap[k]<=2**63-1 for k in keys)
        and type(cap["same_device"]) is bool and cap["capacity_scenario_fits"] is True
        and cap["candidate_entries"]==ev["receipt"]["candidate_entries"],"R78A_RESULT_CAPACITY")
    # R69 capacity calculation is loaded only from pinned source; its module
    # imports other scripts, so do not execute it outside the staged host.
    size=max(cap["candidate_bytes"],cap["candidate_allocated_bytes"])+cap["candidate_entries"]*4096
    archive=size+2**30;work=2*size+2**30
    req(cap["candidate_bytes"]>0 and cap["candidate_allocated_bytes"]>0
        and cap["archive_budget_bytes"]==archive and cap["work_budget_bytes"]==work
        and (min(cap["pg_free_bytes"],cap["backup_free_bytes"])>=archive+work if cap["same_device"]
             else cap["pg_free_bytes"]>=work and cap["backup_free_bytes"]>=archive),"R78A_RESULT_CAPACITY")
    return {"source_head":head,"executor_sha256":code_pin,"r78_plan_sha256":PLAN_SHA,
        "r77_receipt_sha256":HTTPS_SHA,"restore_plan_sha256":ev["approved"],
        "candidate_manifest":ev["receipt"]["candidate_manifest"],
        "candidate_entries":ev["receipt"]["candidate_entries"],**observed,
        "result":"OFFLINE_HOST_REVIEW_VERIFIED_NO_APPLY","authority":"TERMUX_UNCHANGED",
        "production":"BLOCKED","database_connections":"NONE","persistent_db_writes":"NONE",
        "package_installations":"NONE","service_starts":"NONE","public_listener":"NONE",
        "oci_cloud_rules":"NOT_REATTESTED_BY_HOST_REVIEW","deployment":"NOT_AUTHORIZED"}

def verify_result(r74,files,raw,head,ev,code_pin):
    obj=parse(raw)
    req(type(obj) is dict and obj==receipt_result(r74,files,head,ev,code_pin,
        {"host_witness_sha256":obj.get("host_witness_sha256"),"capacity":obj.get("capacity")}),
        "R78A_RESULT_BINDING")
    return obj

def initial(raw):
    req(type(raw) is bytes and 0<len(raw)<=LIMIT,"R78A_INPUT_LIMIT")
    return len(raw).to_bytes(4,"big")+raw
def read_initial():
    fd=sys.stdin.fileno();end=time.monotonic()+90
    def exact(n):
        data=bytearray()
        while len(data)<n:
            left=end-time.monotonic()
            req(left>0 and bool(select.select([fd],[],[],left)[0]),"R78A_INPUT_TIMEOUT")
            part=os.read(fd,min(65536,n-len(data)));req(bool(part),"R78A_INPUT_EOF");data.extend(part)
        return bytes(data)
    n=int.from_bytes(exact(4),"big");req(0<n<=LIMIT,"R78A_INPUT_LIMIT")
    return exact(n)
def transport_error(hop,reason):
    code="R78A_DIAG_"+hop+"_"+reason
    req(code in STAGES,"R78A_STAGE_SCOPE")
    return Diagnostic(code)

def classify_reply(hop,rc,raw,stderr):
    """Only fixed, allowlisted diagnostics cross the relay; no raw stderr."""
    if rc:
        try:obj=parse(raw)
        except Exception:obj=None
        if type(obj) is dict and set(obj)=={"reason"} and type(obj["reason"]) is str and obj["reason"] in STAGES:
            raise Diagnostic(obj["reason"])
        err=stderr.lower()
        # Distinguish an SSH authentication/host/network failure from remote
        # Python or sudo exit. Never print stderr, addresses or command lines.
        if hop=="SSH":
            if b"host key verification failed" in err or b"remote host identification has changed" in err:
                raise transport_error(hop,"HOST_KEY")
            if b"sudo:" in err:raise transport_error(hop,"SUDO")
            if rc==255 and b"permission denied" in err:
                raise transport_error(hop,"AUTH")
            if rc==255 and any(x in err for x in (b"connection timed out",b"connection refused",
                b"connection reset",b"no route to host",b"connection closed",b"broken pipe")):
                raise transport_error(hop,"NETWORK")
        raise transport_error(hop,"EXIT")
    if not raw:raise transport_error(hop,"EMPTY")
    try:obj=parse(raw)
    except Exception:raise transport_error(hop,"FORMAT") from None
    if type(obj) is not dict or "reason" in obj:
        raise transport_error(hop,"PROTOCOL")
    return raw

def exchange(r74,argv,payload,timeout,*,hop):
    """Bound all three streams concurrently; stdin is protocol, not passphrase.
    Preserve controlling tty for OpenSSH; no new session, no raw log export,
    no retry. Close input at EOF and require successful exit plus exact receipt.
    """
    req(hop in ("SSH","RELAY") and type(payload) is bytes
        and 0<len(payload)<=2*LIMIT+8 and 0<timeout<=1260,"R78A_EXCHANGE_SCOPE")
    try:
        p=subprocess.Popen(argv,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,bufsize=0)
    except OSError:raise transport_error(hop,"SPAWN") from None
    out=bytearray();err=bytearray();offset=0;write_failed=False
    deadline=time.monotonic()+timeout;write_deadline=min(deadline,time.monotonic()+180)
    try:
        with selectors.DefaultSelector() as sel:
            for stream,events,name in ((p.stdin,selectors.EVENT_WRITE,"in"),
                (p.stdout,selectors.EVENT_READ,"out"),(p.stderr,selectors.EVENT_READ,"err")):
                os.set_blocking(stream.fileno(),False);sel.register(stream,events,name)
            def close_stream(stream):
                sel.unregister(stream);stream.close()
            while sel.get_map():
                limit=deadline if p.stdin.closed else min(deadline,write_deadline)
                left=limit-time.monotonic()
                if left<=0:raise transport_error(hop,"TIMEOUT")
                events=sel.select(left)
                if not events:raise transport_error(hop,"TIMEOUT")
                for key,_ in events:
                    stream=key.fileobj;name=key.data
                    if name=="in":
                        try:n=os.write(stream.fileno(),payload[offset:offset+65536])
                        except BlockingIOError:continue
                        except BrokenPipeError:
                            write_failed=True;close_stream(stream);continue
                        if n<=0:raise transport_error(hop,"WRITE")
                        offset+=n
                        if offset==len(payload):close_stream(stream)
                    else:
                        try:part=os.read(stream.fileno(),65536)
                        except BlockingIOError:continue
                        if not part:close_stream(stream);continue
                        if name=="out":
                            out.extend(part)
                            if len(out)>16384:raise transport_error(hop,"OUTPUT_LIMIT")
                        else:
                            # Bounded rolling diagnostic tail, even when the
                            # remote writes more than a pipe buffer to stderr.
                            err.extend(part)
                            if len(err)>32768:del err[:-32768]
        try:rc=p.wait(timeout=max(0.01,deadline-time.monotonic()))
        except subprocess.TimeoutExpired:raise transport_error(hop,"TIMEOUT") from None
        raw=classify_reply(hop,rc,bytes(out),bytes(err))
        if write_failed or offset!=len(payload):raise transport_error(hop,"WRITE")
        return raw
    finally:
        for stream in (p.stdin,p.stdout,p.stderr):
            if not stream.closed:stream.close()
        if p.poll() is None:
            try:p.wait(timeout=20)
            except subprocess.TimeoutExpired:
                p.terminate()
                try:p.wait(timeout=15)
                except subprocess.TimeoutExpired:p.kill();p.wait(timeout=15)

def remote(head,digest,bootstrap_pin):
    with stage("REMOTE"):
        req(os.geteuid()==0 and platform.machine()=="aarch64"
            and "VERSION_CODENAME=noble" in Path("/etc/os-release").read_text().splitlines()
            and not sys.stdin.isatty() and not sys.stdout.isatty(),"R78A_REMOTE_ENV")
        with stage("REMOTE_BOOTSTRAP"):
            r74,r75,files,extra,obj,ev=unpack(read_initial(),head,digest)
            bootstrap=read_initial()
            req(obj["code_sha256"]==bootstrap_pin and sha(bootstrap)==bootstrap_pin
                and len(bootstrap)<=256*1024,"R78A_BOOTSTRAP")
            req(sha(files["frfinance_m18_15_f3b4_r73_oracle_persistent.py"])==ev["plan"]["executor_sha256"],
                "R78A_RESTORE_EXECUTOR")
        old=r74.load(files,"frfinance_m18_15_f3b3c_delivery.py")
        lock=r74.load(files,"frfinance_m18_15_f3d_r27_supervisor.py")
        with stage("REMOTE_IDENTITY"):
            old["vm_identity"]();old["prior_absent"]()
        req(not set(files)&set(extra),"R78A_STAGE_COLLISION")
        payload={**files,**extra}
        with lock["Exclusive"](LOCK) as guard:
            folder=LOCK/"code";folder.mkdir(mode=0o700);created=set()
            try:
                with stage("REMOTE_STAGE"):
                    for n,v in payload.items():
                        p=folder/n
                        with p.open("xb") as f:created.add(n);f.write(v)
                        p.chmod(0o400);old["custody"](p,{0o400});req(p.read_bytes()==v,"R78A_STAGE")
                    sys.path.insert(0,str(folder))
                with contextlib.redirect_stdout(sys.stderr):
                    observed=review_host(guard,files,ev)
            finally:
                with stage("REMOTE_CLEANUP"):
                    old["prior_absent"](owned=LOCK);guard.check()
                    req({p.name for p in folder.iterdir()}==created,"R78A_STAGE_DRIFT")
                    for n in created:
                        p=folder/n;old["custody"](p,{0o400});req(p.read_bytes()==payload[n],"R78A_STAGE_DRIFT");p.unlink()
                    folder.rmdir()
        with stage("REMOTE_CLEANUP"):old["prior_absent"]()
        with stage("REMOTE_RECEIPT"):
            sys.stdout.buffer.write(canonical(receipt_result(r74,files,head,ev,bootstrap_pin,observed)))
            sys.stdout.buffer.flush()

def debian(head,digest,bootstrap_pin):
    with stage("DEBIAN"):
        req(Path(sys.executable).resolve()==Path(DEBIAN).resolve()
            and not sys.stdin.isatty() and not sys.stdout.isatty(),"R78A_DEBIAN_ENV")
        env=parse(read_initial(),LIMIT)
        req(type(env) is dict and set(env)=={"bundle","audit","bootstrap"},"R78A_ENVELOPE")
        raw=base64.b64decode(env["bundle"],validate=True);bootstrap=base64.b64decode(env["bootstrap"],validate=True)
        req(sha(bootstrap)==bootstrap_pin and len(bootstrap)<=256*1024,"R78A_BOOTSTRAP")
        r74,r75,files,extra,obj,ev=unpack(raw,head,digest)
        req(obj["code_sha256"]==bootstrap_pin,"R78A_BOOTSTRAP_PIN")
        old=r74.load(files,"frfinance_m18_15_f3b3c_delivery.py")
        audit=old["load_verified"](r74.unb64(env["audit"],256*1024),old["AUDIT_SHA"],"r78a_locator","verified_audit.py")
        attempts=[];results=[];failures=[]
        def once(dest):
            try:
                req(not attempts,"R78A_NO_RETRY");attempts.append(True)
                with stage("SSH_CUSTODY"):
                    dest=str(ipaddress.IPv4Address(dest))
                    old["custody"](old["KEY"],{0o400,0o600});old["custody"](old["KNOWN"],{0o400,0o600,0o644})
                    rc,_=old["bounded"](["/usr/bin/ssh-keygen","-F",dest,"-f",str(old["KNOWN"])],limit=16384,timeout=10)
                    req(rc==0,"R78A_KNOWN_HOST")
                cmd="sudo -n /usr/bin/python3 -I -B -u -c "+shlex.quote(bootstrap.decode())+" --remote "+head+" "+digest+" "+bootstrap_pin
                argv=["/usr/bin/ssh","-F","/dev/null","-T","-o","StrictHostKeyChecking=yes","-o",
                    "UserKnownHostsFile="+str(old["KNOWN"]),"-o","GlobalKnownHostsFile=/dev/null","-o","IdentitiesOnly=yes",
                    "-o","PreferredAuthentications=publickey","-o","PasswordAuthentication=no","-o","KbdInteractiveAuthentication=no",
                    "-o","ClearAllForwardings=yes","-o","ForwardAgent=no","-o","ForwardX11=no","-o","ConnectTimeout=12",
                    "-o","ServerAliveInterval=10","-o","ServerAliveCountMax=3","-i",str(old["KEY"]),"ubuntu@"+dest,cmd]
                result=exchange(r74,argv,initial(raw)+initial(bootstrap),1200,hop="SSH")
                with stage("SSH_RECEIPT"):
                    verify_result(r74,files,result,head,ev,bootstrap_pin)
                results.append(result);return 0
            except BaseException as exc:
                failures.append(exc if isinstance(exc,Diagnostic) else Diagnostic("R78A_DIAG_DEBIAN"));raise
        audit["ssh_audit"]=once;audit["https_status"]=lambda *a,**kw:None
        with open(os.devnull,"w") as sink,contextlib.redirect_stdout(sink):
            try:rc=audit["debian"]()
            except SystemExit as exc:rc=exc.code
            except Exception:
                if failures:raise failures[0] from None
                raise
        if failures:raise failures[0]
        with stage("SSH_LOCATOR"):
            req(rc in (None,0) and attempts==[True] and len(results)==1,"R78A_DEBIAN_RESULT")
        sys.stdout.buffer.write(results[0]);sys.stdout.buffer.flush()

def native(head,plan_json,restore_json,prior_json,deploy_json,https_json):
    req(pin(head,40) and Path.cwd()==ROOT and Path.home()==ROOT.parent
        and os.environ.get("PREFIX")==str(PREFIX) and os.geteuid()!=0 and sys.stdin.isatty(),"R78A_NATIVE_ENV")
    git=str(PREFIX/"bin/git")
    def read(rel):
        p=ROOT/rel;raw=subprocess.check_output([git,"-C",str(ROOT),"show",head+":"+rel],timeout=30)
        req(p.resolve(strict=True)==p and p.is_file() and p.read_bytes()==raw
            and 0<len(raw)<=256*1024,"R78A_NATIVE_FILE")
        return raw
    extra=checked_extra({n:read(rel) for n,(rel,_) in EXTRA.items()});r75=load_r75(extra)
    raw74=read("backend/scripts/"+R74);r74=r75.load_r74(raw74)
    files,observed74=r74.native_sources(head);req(observed74==raw74,"R78A_R74_DRIFT")
    import frfinance_m18_15_f3b3a_catalog_capture as cap
    import frfinance_m18_15_f3b3c_delivery as delivery
    cap.preflight(head)
    subprocess.check_call([git,"-C",str(ROOT),"merge-base","--is-ancestor",R78_HEAD,head],
        stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=30)
    plan,restore,prior=(parse(v.encode("ascii")) for v in (plan_json,restore_json,prior_json))
    ev=checked_evidence(r75,plan,restore,prior,extra)
    deploy,https=(parse(v.encode("ascii")) for v in (deploy_json,https_json))
    checked_deploy(r75,ev,deploy,https)
    bootstrap=read("backend/scripts/"+SELF);code_pin=sha(bootstrap)
    _,audit=delivery.downloaded("FR_Finance_Auditoria_OCI_Readonly",delivery.AUDIT_SHA)
    print("R78A_PRIOR_R75_RECEIPT=VERIFIED",flush=True)
    print("R78A_SCOPE=OFFLINE_HOST_REVIEW_ONLY_NO_PACKAGE_NO_START",flush=True)
    token=input("Confirme a autorizacao: "+approval_token(head,code_pin)+"\n").strip()
    window=input("Confirme a janela de manutencao: "+WINDOW+"\n").strip()
    raw=pack(r74,r75,head,files,raw74,extra,plan,restore,prior,deploy,https,code_pin,token,window)
    envelope=canonical({"audit":r74.b64(audit),"bundle":r74.b64(raw),"bootstrap":r74.b64(bootstrap)})
    try:
        print("R78A_DISPATCH=EXISTING_SSH_SINGLE_ATTEMPT",flush=True)
        result=exchange(r74,["proot-distro","login","debian","--",DEBIAN,"-I","-B","-u","-c",
            bootstrap.decode(),"--debian",head,sha(raw),code_pin],initial(envelope),1260,hop="RELAY")
        with stage("RELAY_RECEIPT"):
            verify_result(r74,files,result,head,ev,code_pin)
        cap.preflight(head)
        req(r74.native_sources(head)==(files,raw74) and read("backend/scripts/"+SELF)==bootstrap
            and checked_extra({n:read(rel) for n,(rel,_) in EXTRA.items()})==extra,"R78A_LOCAL_DRIFT")
    except BaseException:
        print("R78A_REMOTE_STATE=UNCONFIRMED_NO_RETRY",flush=True);raise
    print("R78A_RECEIPT="+result.decode("ascii"))
    print("R78A_HOST_REVIEW=PASS\nR78A_PERSISTENT_DB_WRITES=NONE\nR78A_DATABASE_AUTHORITY=TERMUX_UNCHANGED\nR78A_DEPLOYMENT=NOT_AUTHORIZED\nR78A_PRODUCTION=BLOCKED")

def main(args):
    resource.setrlimit(resource.RLIMIT_CORE,(0,0));os.umask(0o077)
    if len(args)==7 and args[0]=="--native":native(*args[1:])
    elif len(args)==4 and args[0]=="--remote":remote(*args[1:])
    elif len(args)==4 and args[0]=="--debian":debian(*args[1:])
    else:raise Blocked("R78A_MODE")
if __name__=="__main__":
    try:main(sys.argv[1:])
    except BaseException as exc:
        mode=sys.argv[1:2]
        reason=str(exc) if isinstance(exc,Diagnostic) and str(exc) in STAGES else (
            "R78A_DIAG_REMOTE" if mode==["--remote"] else "R78A_DIAG_DEBIAN" if mode==["--debian"]
            else "R78A_DIAG_NATIVE")
        if mode in (["--remote"],["--debian"]):
            try:sys.stdout.buffer.write(canonical({"reason":reason}));sys.stdout.buffer.flush()
            except Exception:pass
        print("R78A_REASON="+reason,file=sys.stderr,flush=True);sys.exit(1)
