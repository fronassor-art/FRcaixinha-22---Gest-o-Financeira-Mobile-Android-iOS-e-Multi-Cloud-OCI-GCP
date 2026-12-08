#!/usr/bin/env python3
"""R68 pinned native recovery, SSH relay and isolated remote staging.

The native caller must verify current source, archive custody, freshness
and specific approval BEFORE invoking this bootstrap. Only local custody evidence,
no R59 promotion, no network mutation or retry. Debian sees ciphertext only.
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
import threading
import select
import time

BASE="008197b96d0ba00dd3a4f40349720ddc2cc214cf"
SELF="frfinance_m18_15_f3b4_r68_delivery.py"
WIRE="frfinance_m18_15_f3b4_r6.py"
SUPERVISOR="frfinance_m18_15_f3b4_r67_supervisor"
LOCK=Path("/run/frfinance-f3b3b-f3b4-lock")
DEBIAN="/root/.venvs/oci-cli/bin/python"
ROLES=("reference","protected","fresh")
REF="b33daab0a54705e95563bf3197a2f322d320324d"
PROTECTED="e9b3c599729bc463b11ce246f722e269ad2842c1"
MAX_BUNDLE=2*1024*1024
RESULT="E6_FRESH_PROTECTED_COMPOSE_VERIFIED_NOT_PROMOTED"
PINS={
    "frfinance_m18_15_f1_supervisor.py":"04369742b5c33b0282886d2a314f780ee351e15e",
    "frfinance_m18_15_f2_fastapi_transport_ci.py":"58e95756ec2dc812436cc18027a8983373bc85be",
    "frfinance_m18_15_f2b_mount_rollback.py":"544a6918575d83572280500dc5e3552b26f9b977",
    "frfinance_m18_15_f2b_oracle_preflight.py":"5535882fd865ff012bab66743493238d762b1fc5",
    "frfinance_m18_15_f2b_oracle_reconcile.py":"eca8c9c5e1e3eadd29898e1548661349ef6a1fc3",
    "frfinance_m18_15_f2b_oracle_trial.py":"540330432a171dd15aa0fd3e8693d46e5a9a13f8",
    "frfinance_m18_15_f2b_private_rollback.py":"d2bff4ac5fc3c5b69129fd1c8fcfd1b87fb81786",
    "frfinance_m18_15_f2b_readonly_supervisor.py":"7ba9c4e1639610862dd811630f7deaf4f03a914d",
    "frfinance_m18_15_f2b_runtime_pins.json":"6d2714b9723a8792d06599f9ef91f97fc534240e",
    "frfinance_m18_15_f3b2_semantic_review.py":"d1b8f2be7085a8f652b1b8dfa12852eab0c2b52f",
    "frfinance_m18_15_f3b3a_catalog_capture.py":"601e262fae5150a1c5aed2a445a41aed839614ca",
    "frfinance_m18_15_f3b3b_catalog_compare.py":"35897898531f31f3c891730b7f71630a531e782d",
    "frfinance_m18_15_f3b3c_catalog_diagnosis.py":"ba66f1d77f9c25aaa4e839059ff388605e607702",
    "frfinance_m18_15_f3b3c_delivery.py":"67a0d4f2adc0249ebbf420eaa40436deac827215",
    "frfinance_m18_15_f3b3c_operational.py":"5b53b005340ea3d4149a3b48414f495607a7fd97",
    "frfinance_m18_15_f3b4_backup.py":"2071a451a931c637fd69f132d97160694f1a17ae",
    "frfinance_m18_15_f3b4_r1.py":"ad47053f206c90d4ef3aa33a2365ecacde1bd2ca",
    "frfinance_m18_15_f3b4_r10.py":"8dfc9da99252347490392a8cc5af16fbdc630d72",
    "frfinance_m18_15_f3b4_r12.py":"562bf155706ee57dfcd0d7ab0a0fcc140bc7d5bd",
    "frfinance_m18_15_f3b4_r13.py":"577733445517f38fc6784225fd68fe7725faae91",
    "frfinance_m18_15_f3b4_r14.py":"0e45edb4bf8a93f2b9f10169b97460a9516844e0",
    "frfinance_m18_15_f3b4_r15.py":"5315c47328cf3e0d6c5c1ce9c9e03d69bdee39d5",
    "frfinance_m18_15_f3b4_r16_catalog.py":"5296ce34569492b2f50e9cfc8646bf37d228aded",
    "frfinance_m18_15_f3b4_r19.py":"f5ec8bf27c4184efa528702debfb3018aff04666",
    "frfinance_m18_15_f3b4_r2.py":"150f59882eafc57e9e282e89492e91cfd26dae62",
    "frfinance_m18_15_f3b4_r20.py":"56fb32271e4be12d9c110cd16dbd3e87f74c8e10",
    "frfinance_m18_15_f3b4_r21.py":"f66756da3897d678e26a5d56dbc72bfa9676af5a",
    "frfinance_m18_15_f3b4_r3.py":"7e20dcc88b4faf4344c61d8c9116d754fe37bdf3",
    "frfinance_m18_15_f3b4_r5.py":"79ede5b32f226e0f84485b86c961e6cc7fa97c36",
    "frfinance_m18_15_f3b4_r6.py":"bda61aba1d8de81b0ed3f28aab43a8923a7d5b6b",
    "frfinance_m18_15_f3b4_r63_fresh_compose.py":"7af2c05110cdb597d03eb9546e0ba39f324e8103",
    "frfinance_m18_15_f3b4_r65_transport_contract.py":"5bbe9a74ca708e550c44dc8411597eb4ebc5c38b",
    "frfinance_m18_15_f3b4_r66_encrypted_session.py":"df0ee0f5599c1cc73d1183788c91f7ff179bfa10",
    "frfinance_m18_15_f3b4_r67_supervisor.py":"577efc89bd52eda5fbfc2b93be3ecc9774e89887",
    "frfinance_m18_15_f3b4_r9.py":"5d56c39249a1852e13f36761b816a27539c409cb",
    "frfinance_m18_15_private_https_ci.py":"97a40e5b3bb765e32fe0b03a78d619b1ad67ff25",
}
class Blocked(RuntimeError):pass
def req(ok,reason):
    if not ok:raise Blocked(reason)
def sha(raw):return hashlib.sha256(raw).hexdigest()
def blob(raw):return hashlib.sha1(("blob %d\0"%len(raw)).encode()+raw).hexdigest()
def canonical(value):return json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=True).encode("ascii")
def unique(pairs):
    result={}
    for k,v in pairs:
        req(k not in result,"R68_DUPLICATE");result[k]=v
    return result
def parse(raw):
    try:d=json.loads(raw.decode("ascii"),object_pairs_hook=unique)
    except (UnicodeError,ValueError,RecursionError):raise Blocked("R68_JSON") from None
    req(canonical(d)==raw,"R68_CANONICAL")
    return d
def hexval(v,n):return type(v) is str and re.fullmatch("[0-9a-f]{%d}"%n,v) is not None and v!="0"*n
def b64(v):return base64.b64encode(v).decode("ascii")
def unb64(v,limit):
    req(type(v) is str and 0<len(v)<=4*((limit+2)//3),"R68_B64_LIMIT")
    try:raw=base64.b64decode(v,validate=True)
    except ValueError:raise Blocked("R68_B64") from None
    req(0<len(raw)<=limit and b64(raw)==v,"R68_B64");return raw

def spec(head,captures,hashes):
    req(hexval(head,40) and type(captures) is dict and type(hashes) is dict
        and set(captures)==set(hashes)==set(ROLES),"R68_SPEC")
    req(all(hexval(captures[k],40) and hexval(hashes[k],64) for k in ROLES)
        and captures["reference"]==REF and captures["protected"]==PROTECTED
        and captures["fresh"] not in (REF,PROTECTED)
        and len(set(hashes.values()))==3,"R68_CAPTURE_PINS")
    return {"source_head":head,"captures":dict(captures),"frame_sha256":dict(hashes)}

def bundle(head,files,captures,hashes):
    req(type(files) is dict and set(files)==set(PINS),"R68_FILE_SCOPE")
    req(all(type(v) is bytes and 0<len(v)<=256*1024 and blob(v)==PINS[n]
        for n,v in files.items()),"R68_BLOB_PIN")
    raw=canonical({"spec":spec(head,captures,hashes),"files":{n:b64(v) for n,v in files.items()}})
    req(len(raw)<=MAX_BUNDLE,"R68_BUNDLE_LIMIT")
    return raw

def decode(raw,head,digest):
    req(type(raw) is bytes and 0<len(raw)<=MAX_BUNDLE and hexval(digest,64)
        and sha(raw)==digest,"R68_BUNDLE_HASH")
    d=parse(raw)
    req(type(d) is dict and set(d)=={"spec","files"} and type(d["files"]) is dict
        and set(d["files"])==set(PINS),"R68_BUNDLE_SCOPE")
    p=d["spec"]
    req(type(p) is dict and set(p)=={"source_head","captures","frame_sha256"}
        and p["source_head"]==head,"R68_HEAD")
    files={n:unb64(v,256*1024) for n,v in d["files"].items()}
    req(bundle(head,files,p["captures"],p["frame_sha256"])==raw,"R68_BUNDLE_PIN")
    return files,p

def wire(files):
    # Every executable byte is pinned before exec; R6 is stdlib-only at import.
    req(set(files)==set(PINS) and all(blob(v)==PINS[n] for n,v in files.items()),"R68_WIRE_PIN")
    ns={"__name__":"verified_r6","__file__":WIRE}
    exec(compile(files[WIRE],WIRE,"exec"),ns)
    return ns,ns["old_module"](files)

def read_initial(fd):
    # Bootstrap reader before importing the pinned R6.
    import select
    end=time.monotonic()+60
    def exact(n):
        buf=bytearray()
        while len(buf)<n:
            left=end-time.monotonic()
            req(left>0 and bool(select.select([fd],[],[],left)[0]),"R68_INITIAL_TIMEOUT")
            part=os.read(fd,min(65536,n-len(buf)))
            req(bool(part),"R68_INITIAL_EOF");buf.extend(part)
        return bytes(buf)
    size=int.from_bytes(exact(4),"big")
    req(0<size<=MAX_BUNDLE,"R68_INITIAL_LIMIT")
    return exact(size)

def receipt(p,digest,nonce):
    req(hexval(digest,64) and hexval(nonce,64),"R68_RECEIPT_BINDING")
    return canonical({"version":2,"result":RESULT,"spec":p,"bundle_sha256":digest,
        "nonce":nonce,"authority":"TERMUX_UNCHANGED","production":"BLOCKED"})+b"\n"

FAILURE=b"F3B4_R68_FAILURE="
SAFE_CODE=re.compile(r"(?:R(?:1|2|3|4|5|6|8|15|19|20|21|63|65|66|67|68)_[A-Z0-9_]{1,80}|PRIOR_WORKSPACE|PG_ALREADY_RUNNING|VM_IDENTITY|HOST_BASELINE|PROCESS_TIMEOUT|PROCESS_INPUT_CLOSED|OUTPUT_LIMIT|PG_STOP_FAILED|PG_STOP_TIMEOUT|OPERATION_MARKER|OPERATION_SCOPE|TTY_MODE|AGE_DECRYPT|AGE_HEADER|NAMESPACE_INIT|CANDIDATE_LOWER_DRIFT|PG_STARTUP|TCP_LISTENER|SOCKET_REMAINS|LISTENER_REMAINS|PG_CATALOG_QUERY)")
def safe_reason(exc):
    value=str(exc) if isinstance(exc,RuntimeError) else ""
    if SAFE_CODE.fullmatch(value):return value
    if isinstance(exc,BrokenPipeError):return "R68_BROKEN_PIPE"
    if isinstance(exc,FileExistsError):return "R68_EXISTING_WORKSPACE"
    if isinstance(exc,PermissionError):return "R68_PERMISSION"
    if isinstance(exc,ImportError):return "R68_IMPORT"
    if isinstance(exc,OSError):return "R68_OS_ERROR"
    return "R68_INTERNAL_ERROR"

def failure_frame(exc):
    return FAILURE+safe_reason(exc).encode("ascii")+b"\n"

def check_failure(raw):
    if not raw.startswith(FAILURE):return
    req(raw.endswith(b"\n") and len(raw)<=128,"R68_FAILURE_FRAME")
    try:code=raw[len(FAILURE):-1].decode("ascii")
    except UnicodeError:raise Blocked("R68_FAILURE_FRAME") from None
    req(bool(SAFE_CODE.fullmatch(code)),"R68_FAILURE_FRAME")
    raise Blocked(code)

def read_offer(w,fd,capture,head,phase):
    end=time.monotonic()+180
    try:
        first=w["line"](fd,end)
        check_failure(first)
        req(first==w["OFFER"],"R68_OFFER_HEADER")
        second=w["line"](fd,end)
        check_failure(second)
    except w["Blocked"] as exc:
        if str(exc)=="R6_EOF":raise Blocked("R68_"+phase+"_OFFER_EOF") from None
        raise
    raw=first+second
    parts=second[:-1].decode("ascii").split(" ")
    req(len(parts)==4 and parts[:2]==[capture,head] and w["HEX64"].fullmatch(parts[2])
        and parts[2]!="0"*64 and w["RECIPIENT"].fullmatch(parts[3]),"R68_OFFER_BINDING")
    return raw,parts[2],parts[3]

TRACE_PHASES=("ENTER","BUNDLE_VERIFIED","STAGED","OFFER_SENT","RECEIVED",
    "IDENTITY_CLEANED","WORKER_START","WORKER_RETURNED","OVERLAY_CLEANED",
    "STAGE_CLEANED","RECEIPT_SENT")
TRACE_PREFIX=b"FRFINANCE_R68_PHASE="
TRACE_FAILURE=b"FRFINANCE_R68_FAILURE="

def remote_trace(phase):
    req(phase in TRACE_PHASES,"R68_TRACE_PHASE")
    try:os.write(2,TRACE_PREFIX+phase.encode("ascii")+b"\n")
    except OSError:pass # diagnostics only; the stdout receipt remains mandatory

def remote_trace_failure(exc):
    try:os.write(2,TRACE_FAILURE+safe_reason(exc).encode("ascii")+b"\n")
    except OSError:pass

class SSHTrace:
    """Drain stderr concurrently, retain only fixed markers and classifications.

    Never write raw SSH logs, arguments, database output or archive bytes to
    disk, stdout or the caller. Oversized lines are discarded in their entirety.
    """
    def __init__(self,fd):
        self.fd=fd;self.phase="NONE";self.cause="UNKNOWN";self.failure=None
        self.pending=b"";self.discard=False;self.stop=threading.Event()
        self.thread=threading.Thread(target=self.read,daemon=True)
        self.thread.start()

    def line(self,line):
        if line.startswith(TRACE_PREFIX):
            value=line[len(TRACE_PREFIX):].decode("ascii","replace")
            if value in TRACE_PHASES and (self.phase=="NONE" or
                    TRACE_PHASES.index(value)>TRACE_PHASES.index(self.phase)):
                self.phase=value
        elif line.startswith(TRACE_FAILURE):
            value=line[len(TRACE_FAILURE):].decode("ascii","replace")
            if self.failure is None and SAFE_CODE.fullmatch(value):self.failure=value
        else:
            lower=line.lower()
            for pattern,code in (
                (rb"^(?:client_loop: |read: |write: |ssh: |connection )[^\r\n]*connection reset(?: by peer)?\.?$","RESET"),
                (rb"^(?:client_loop: |write: )[^\r\n]*broken pipe\.?$","PIPE"),
                (rb"^(?:ssh: |connection to |timeout, server )[^\r\n]*(?:timed out|not responding)\.?$","TIMEOUT"),
                (rb"^connection [^\r\n]*closed by remote host\.?$","CLOSED"),
                (rb"^host key verification failed\.?$","HOSTKEY"),
                (rb"^[^\r\n]*: permission denied \(publickey[^\r\n]*$","AUTH"),
            ):
                if re.fullmatch(pattern,lower):
                    self.cause=code;break

    def feed(self,chunk):
        parts=chunk.split(b"\n")
        for i,part in enumerate(parts):
            if not self.discard:
                if len(self.pending)+len(part)>8192:
                    self.pending=b"";self.discard=True
                else:self.pending+=part
            if i!=len(parts)-1:
                if not self.discard:self.line(self.pending.rstrip(b"\r"))
                self.pending=b"";self.discard=False

    def read(self):
        try:
            while not self.stop.is_set():
                if not select.select([self.fd],[],[],.2)[0]:continue
                chunk=os.read(self.fd,8192)
                if not chunk:
                    if self.pending and not self.discard:self.line(self.pending.rstrip(b"\r"))
                    return
                self.feed(chunk)
        except (OSError,ValueError):return

    def finish(self):
        self.thread.join(2)
        if self.thread.is_alive():
            self.stop.set();self.thread.join(1)

    def reason(self,rc):
        if self.failure is not None:return self.failure
        status=("UNKNOWN" if rc is None else
            "SIG"+str(-rc) if rc<0 else "RC"+str(rc))
        return "R68_SSH_EOF_"+status+"_"+self.phase+"_"+self.cause

@contextlib.contextmanager
def observed_process(argv):
    """Same pipe custody as R6; concurrent bounded stderr classification."""
    p=subprocess.Popen(argv,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,bufsize=0)
    trace=SSHTrace(p.stderr.fileno());p.r68_trace=trace
    try:yield p
    finally:
        try:
            if p.stdin and not p.stdin.closed:
                try:p.stdin.close()
                except BrokenPipeError:pass
            if p.poll() is None:
                p.terminate()
                try:p.wait(timeout=15)
                except subprocess.TimeoutExpired:p.kill();p.wait(timeout=15)
        finally:
            trace.finish()
            p.stdout.close();p.stderr.close()

def terminal(w,child,phase,timeout=1200):
    """Drain exactly one terminal frame and reap its sender before classifying."""
    end=time.monotonic()+timeout;fd=child.stdout.fileno()
    try:got=w["line"](fd,end,limit=4096)
    except w["Blocked"] as exc:
        if str(exc)=="R6_EOF":
            trace=getattr(child,"r68_trace",None)
            if phase=="SSH" and trace is not None:
                try:rc=child.wait(timeout=max(.01,min(10,end-time.monotonic())))
                except subprocess.TimeoutExpired:rc=None
                trace.finish()
                raise Blocked(trace.reason(rc)) from None
            raise Blocked("R68_"+phase+"_RESULT_EOF") from None
        raise
    w["eof"](fd,end)
    rc=child.wait(timeout=max(.01,end-time.monotonic()))
    if got.startswith(FAILURE):
        req(rc!=0,"R68_FAILURE_EXIT_STATUS")
        check_failure(got)
    return rc,got


def result(w,child,p,digest,nonce,phase="REMOTE"):
    rc,got=terminal(w,child,phase)
    req(rc==0 and got==receipt(p,digest,nonce),"R68_REMOTE_RESULT")
    return got


def upload(w,child,send,phase):
    """On EPIPE preserve a pending peer failure instead of losing it on cleanup.

    A closed upload is never successful, even if the peer returns a receipt.
    Do not resend, log payloads, or accept a failure without nonzero exit and EOF.
    """
    try:
        send()
        child.stdin.close()
    except BrokenPipeError:
        if not child.stdin.closed:
            try:child.stdin.close()
            except BrokenPipeError:pass
        try:terminal(w,child,phase,timeout=180)
        except Blocked as exc:
            if str(exc)=="R68_"+phase+"_RESULT_EOF":
                raise Blocked("R68_"+phase+"_UPLOAD_PIPE_NO_FRAME") from None
            raise
        raise Blocked("R68_"+phase+"_UPLOAD_PIPE_INVALID_RESULT") from None


def relay_packets(w,in_fd,out_fd):
    end=time.monotonic()+300
    total=0
    for _ in ROLES:
        header=w["exact"](in_fd,len(w["REQUEST"])+36,end)
        req(header.startswith(w["REQUEST"]),"R68_PACKET_HEADER")
        size=int.from_bytes(header[len(w["REQUEST"]):len(w["REQUEST"])+4],"big")
        req(0<size<=w["MAX_CIPHER"],"R68_PACKET_SIZE")
        total+=size
        req(total<=3*w["MAX_CIPHER"],"R68_PACKET_TOTAL")
        cipher=w["exact"](in_fd,size,end)
        req(cipher.startswith(b"age-encryption.org/v1\n") and hashlib.sha256(cipher).digest()==header[-32:],"R68_PACKET_HASH")
        w["write_all"](out_fd,header+cipher,end)
    w["eof"](in_fd,end)

def relay(w,argv,raw,p,digest,in_fd,out_fd):
    with observed_process(argv) as child:
        w["write_all"](child.stdin.fileno(),w["initial"](raw),time.monotonic()+60)
        offered,nonce,_=read_offer(w,child.stdout.fileno(),p["captures"]["reference"],p["source_head"],"SSH")
        w["write_all"](out_fd,offered,time.monotonic()+30)
        upload(w,child,lambda:relay_packets(w,in_fd,child.stdin.fileno()),"SSH")
        return result(w,child,p,digest,nonce,"SSH")

def stage(files,old,run):
    """Own only the existing exclusive staging lock. No cleanup of foreign files."""
    old["vm_identity"]();old["prior_absent"]()
    LOCK.mkdir(mode=0o700)
    code=LOCK/"code"
    created=set()
    try:
        old["prior_absent"](owned=LOCK)
        code.mkdir(mode=0o700)
        for name,value in files.items():
            path=code/name
            with path.open("xb") as f:
                created.add(name);f.write(value)
            path.chmod(0o400)
            old["custody"](path,{0o400})
            req(path.read_bytes()==value,"R68_STAGE_READBACK")
        value=run(code)
        old["prior_absent"](owned=LOCK)
        return value
    finally:
        if code.exists():
            req(code.is_dir() and not code.is_symlink() and
                {p.name for p in code.iterdir()}==created,"R68_STAGE_DRIFT")
            for name in created:
                path=code/name
                req(path.is_file() and not path.is_symlink(),"R68_STAGE_DRIFT")
                path.unlink()
            code.rmdir()
        LOCK.rmdir()

def remote(head,digest):
    req(os.geteuid()==0 and platform.machine()=="aarch64"
        and "VERSION_CODENAME=noble" in Path("/etc/os-release").read_text().splitlines()
        and not sys.stdin.isatty() and not sys.stdout.isatty(),"R68_REMOTE_ENV")
    remote_trace("ENTER")
    fd=sys.stdin.fileno()
    files,p=decode(read_initial(fd),head,digest)
    remote_trace("BUNDLE_VERIFIED")
    w,old=wire(files)
    out=sys.stdout.fileno()
    offered=[]
    def run(code):
        remote_trace("STAGED")
        sys.path.insert(0,str(code))
        import importlib
        supervisor=importlib.import_module(SUPERVISOR)
        def offer(raw):
            req(not offered,"R68_OFFER_REPEAT")
            nonce,_=supervisor.old.parse_offer(raw,p["captures"]["reference"],head)
            offered.append(nonce)
            w["write_all"](out,raw,time.monotonic()+30)
            remote_trace("OFFER_SENT")
        with contextlib.redirect_stdout(sys.stderr):
            value=supervisor.serve(head,p["captures"],p["frame_sha256"],LOCK,fd,offer,remote_trace)
        req(value==RESULT and len(offered)==1,"R68_SUPERVISOR_RESULT")
        return value
    try:
        req(stage(files,old,run)==RESULT,"R68_STAGE_RESULT")
        old["prior_absent"]()
        remote_trace("STAGE_CLEANED")
    except BrokenPipeError:
        raise Blocked("R68_ORACLE_STAGE_BROKEN_PIPE") from None
    try:w["write_all"](out,receipt(p,digest,offered[0]),time.monotonic()+30)
    except BrokenPipeError:
        raise Blocked("R68_ORACLE_RECEIPT_PIPE") from None
    remote_trace("RECEIPT_SENT")

def ssh_argv(w,old,dest,files,bootstrap,head,digest):
    # Retain R6 exact key, known_hosts and forwarding policy; replace only
    # the remote command with this same reviewed bootstrap.
    req(type(bootstrap) is bytes and 0<len(bootstrap)<=256*1024,"R68_BOOTSTRAP")
    argv=w["ssh_argv"](old,str(ipaddress.IPv4Address(dest)),files,REF,head,digest,reconstruct="retained")
    argv[-1]="sudo -n /usr/bin/python3 -I -B -u -c "+shlex.quote(bootstrap.decode("utf-8"))+" --remote "+head+" "+digest
    return argv

def debian(head,digest,bootstrap_digest):
    req(not sys.stdin.isatty() and not sys.stdout.isatty()
        and Path(sys.executable).resolve()==Path(DEBIAN).resolve(),"R68_DEBIAN_ENV")
    envelope=parse(read_initial(sys.stdin.fileno()))
    req(type(envelope) is dict and set(envelope)=={"audit","bundle","bootstrap"},"R68_ENVELOPE")
    raw=unb64(envelope["bundle"],MAX_BUNDLE)
    bootstrap=unb64(envelope["bootstrap"],256*1024)
    req(hexval(bootstrap_digest,64) and sha(bootstrap)==bootstrap_digest,"R68_BOOTSTRAP_PIN")
    files,p=decode(raw,head,digest);w,old=wire(files)
    audit=old["load_verified"](unb64(envelope["audit"],256*1024),old["AUDIT_SHA"],
        "verified_oci_locator","verified_audit.py")
    attempted=[];completed=[];failed=[]
    out=sys.stdout.fileno()
    def once(dest):
        req(not attempted,"R68_SSH_REPEAT");attempted.append(True)
        try:
            completed.append(relay(w,ssh_argv(w,old,dest,files,bootstrap,head,digest),
                raw,p,digest,sys.stdin.fileno(),out))
        except Exception as exc:
            failed.append(safe_reason(exc));raise
        return 0
    audit["ssh_audit"]=once
    audit["https_status"]=lambda *a,**kw:None
    with open(os.devnull,"w") as sink,contextlib.redirect_stdout(sink):
        try:rc=audit["debian"]()
        except SystemExit as exc:rc=exc.code
        except Exception:
            if failed:raise Blocked(failed[0]) from None
            raise
    if failed:raise Blocked(failed[0])
    req(not failed and rc in (None,0) and attempted==[True] and len(completed)==1,"R68_DEBIAN_RESULT")
    w["write_all"](out,completed[0],time.monotonic()+30)

ROOT=Path("/data/data/com.termux/files/home/fr-finance")
PREFIX=ROOT.parent.parent/"usr"
APPROVAL="AUTORIZO_R68_RESTORE_ISOLADO_E6_E_LEITURA_TERMUX_SEM_CUTOVER"


def collect_native(head,captures):
    """Verify the exact native checkout and all code before importing it."""
    import subprocess
    req(hexval(head,40) and Path.cwd()==ROOT and Path.home()==ROOT.parent
        and os.environ.get("PREFIX")==str(PREFIX) and os.geteuid()!=0
        and sys.stdin.isatty(),"R68_NATIVE_ENV")
    env={"PATH":str(PREFIX/"bin"),"HOME":str(ROOT.parent),"LC_ALL":"C"}
    def git(*args):
        return subprocess.check_output([str(PREFIX/"bin/git"),"-C",str(ROOT),*args],
            env=env,stderr=subprocess.DEVNULL,timeout=30)
    req(ROOT.resolve(strict=True)==ROOT and git("rev-parse","HEAD").decode().strip()==head
        and git("branch","--show-current").decode().strip()=="atualizacao-ai-studio-9b46a63187"
        and git("remote","get-url","origin").decode().strip() in (
            "https://github.com/fronassor-art/FRcaixinha-22---Gest-o-Financeira-Mobile-Android-iOS-e-Multi-Cloud-OCI-GCP.git",
            "https://github.com/fronassor-art/FRcaixinha-22---Gest-o-Financeira-Mobile-Android-iOS-e-Multi-Cloud-OCI-GCP",
            "git@github.com:fronassor-art/FRcaixinha-22---Gest-o-Financeira-Mobile-Android-iOS-e-Multi-Cloud-OCI-GCP.git",
            "git@github.com:fronassor-art/FRcaixinha-22---Gest-o-Financeira-Mobile-Android-iOS-e-Multi-Cloud-OCI-GCP")
        and not git("status","--porcelain","--untracked-files=no"),"R68_SOURCE_BASELINE")
    for capture in (BASE,*captures.values()):
        req(hexval(capture,40) and git("cat-file","-t",capture)==b"commit\n","R68_CAPTURE_COMMIT")
        git("merge-base","--is-ancestor",capture,head)
    files={}
    for name in sorted(set(PINS)|{SELF}):
        rel="backend/scripts/"+name
        path=ROOT/rel;raw=git("show",head+":"+rel)
        req(path.resolve(strict=True)==path and path.is_file() and path.read_bytes()==raw
            and 0<len(raw)<=256*1024,"R68_NATIVE_BLOB")
        if name in PINS:req(blob(raw)==PINS[name],"R68_NATIVE_PIN")
        files[name]=raw
    return files


def local_record(remote_raw,cipher_hashes):
    from datetime import datetime,timezone
    req(type(remote_raw) is bytes and remote_raw.endswith(b"\n") and len(remote_raw)<=4096,"R68_RECORD")
    remote=parse(remote_raw[:-1])
    req(type(remote) is dict and set(remote)=={"version","result","spec","bundle_sha256","nonce","authority","production"},"R68_RECORD_SCOPE")
    p=remote["spec"]
    req(type(p) is dict and set(p)=={"source_head","captures","frame_sha256"}
        and spec(p["source_head"],p["captures"],p["frame_sha256"])==p
        and remote_raw==receipt(p,remote["bundle_sha256"],remote["nonce"]),"R68_RECORD_BINDING")
    req(type(cipher_hashes) is dict and set(cipher_hashes)==set(ROLES)
        and all(hexval(v,64) for v in cipher_hashes.values()) and len(set(cipher_hashes.values()))==3,"R68_CIPHER_PINS")
    return {"version":2,"remote":remote,"cipher_sha256":dict(cipher_hashes),
        "verified_utc":datetime.now(timezone.utc).isoformat(),
        "freshness":"PRE_POST_MATCH_NOT_WRITE_FREEZE","authority":"TERMUX_UNCHANGED",
        "production":"BLOCKED"}


def persist_record(directory,record,backup):
    """Atomic no-replace publication with 0600 readback; no archive bytes."""
    import secrets
    raw=canonical(record);req(0<len(raw)<=8192,"R68_RECORD_LIMIT")
    st=backup.cap.private_dir(directory,os.geteuid())
    fd=os.open(directory,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    partial=".r68-"+secrets.token_hex(16)+".partial"
    name="F3B4_r68_recovery_"+secrets.token_hex(16)+".json"
    owned=False
    try:
        d=os.fstat(fd);req((d.st_dev,d.st_ino)==(st.st_dev,st.st_ino),"R68_RECORD_DIR")
        out=os.open(partial,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=fd)
        owned=True
        with os.fdopen(out,"wb") as f:
            f.write(raw);f.flush();os.fsync(f.fileno());original=os.fstat(f.fileno())
        with os.fdopen(os.open(partial,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd),"rb") as f:
            check=os.fstat(f.fileno())
            req(stat.S_ISREG(check.st_mode) and check.st_uid==os.geteuid()
                and stat.S_IMODE(check.st_mode)==0o600 and check.st_nlink==1
                and (check.st_dev,check.st_ino)==(original.st_dev,original.st_ino)
                and f.read(8193)==raw,"R68_RECORD_READBACK")
        backup.publish_noreplace(fd,partial,name);owned=False
        os.fsync(fd)
        with os.fdopen(os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd),"rb") as f:
            final=os.fstat(f.fileno())
            req((final.st_dev,final.st_ino)==(original.st_dev,original.st_ino)
                and stat.S_IMODE(final.st_mode)==0o600 and final.st_uid==os.geteuid()
                and final.st_nlink==1 and f.read(8193)==raw,"R68_RECORD_FINAL")
        current=directory.lstat()
        req((current.st_dev,current.st_ino)==(st.st_dev,st.st_ino),"R68_RECORD_DIR")
        return name,sha(raw)
    finally:
        try:
            if owned:os.unlink(partial,dir_fd=fd)
        finally:os.close(fd)


def check_fresh(backup,psql,env,expected):
    for _ in range(2):
        req(not any(backup.compare(expected,backup.report(psql,"termux",env)).values()),"R68_FRESH_DRIFT")


def native(head,fresh_head,ref_name,ref_hash,protected_name,protected_hash,fresh_name,fresh_hash):
    """Explicit operator-selected existing captures, never create another backup."""
    import getpass,warnings
    captures=dict(zip(ROLES,(REF,PROTECTED,fresh_head)))
    cipher_hashes=dict(zip(ROLES,(ref_hash,protected_hash,fresh_hash)))
    spec(head,captures,cipher_hashes)
    files=collect_native(head,captures)
    sys.path.insert(0,str(ROOT/"backend/scripts"))
    import frfinance_m18_15_f3b4_backup as backup
    import frfinance_m18_15_f3b4_r1 as transfer
    import frfinance_m18_15_f3b4_r63_fresh_compose as compose
    import frfinance_m18_15_f3b4_r65_transport_contract as contract
    import frfinance_m18_15_f3b4_r66_encrypted_session as session
    import frfinance_m18_15_f3b3c_delivery as delivery
    backup.cap.preflight(head)
    directory=backup.cap.HOME/".local/share/fr-finance/dev-backups"
    names=dict(zip(ROLES,(ref_name,protected_name,fresh_name)))
    req(len(set(names.values()))==3,"R68_BACKUP_NAMES")
    def read(role):
        raw=transfer.private_cipher(directory,names[role],protected=role=="protected")
        req(sha(raw)==cipher_hashes[role],"R68_BACKUP_HASH")
        return raw
    ciphertexts={role:read(role) for role in ROLES}
    _,audit=delivery.downloaded("FR_Finance_Auditoria_OCI_Readonly",delivery.AUDIT_SHA)
    req(input("Confirme a autorizacao: "+APPROVAL+"\n").strip()==APPROVAL,"R68_APPROVAL")
    env={"HOME":str(backup.cap.HOME),"PATH":str(PREFIX/"bin"),"LC_ALL":"C",
         "PGPASSFILE":"/dev/null","PGCONNECT_TIMEOUT":"5",
         "PGOPTIONS":"-c default_transaction_read_only=on -c lock_timeout=5000 -c statement_timeout=120000"}
    age=str(PREFIX/"bin/age");psql=str(PREFIX/"bin/psql")
    version=backup.checked([psql,"--version"],env=env,limit=256,reason="R68_PG_VERSION").decode("ascii").strip()
    req(re.fullmatch(r"psql \(PostgreSQL\) 18(?:\.[0-9]+)?(?: .*)?",version),"R68_PG18")
    frames={};reports={}
    for role in ROLES:
        print("R68_"+role.upper()+"_PASSPHRASE=ENTER_LOCALLY",flush=True)
        frames[role]=backup.decrypt(age,ciphertexts[role],[],env,local_tty=True)
        _,reports[role]=backup.unframe(frames[role],captures[role])
    changed=compose.plan(reports["reference"],reports["protected"],reports["fresh"])
    req(bool(changed),"R68_COMPOSE_SCOPE")
    frame_hashes={role:sha(frames[role]) for role in ROLES}
    raw=bundle(head,{n:files[n] for n in PINS},captures,frame_hashes);digest=sha(raw)
    _,p=decode(raw,head,digest)
    # Existing transport limits, checked before any SSH.
    synthetic=contract.manifest(head,"1"*64,captures,frame_hashes)
    from frfinance_m18_15_f3b4_r67_supervisor import pack
    pack(frames,synthetic)
    for role in ROLES:
        req(len(session.MAGIC)+104+len(contract.encode(role,frames[role],synthetic))<=backup.MAX_FRAME,
            "R68_FRAME_LIMIT")
    w,_=wire({n:files[n] for n in PINS})
    bootstrap=files[SELF]
    envelope=canonical({"audit":b64(audit),"bundle":b64(raw),"bootstrap":b64(bootstrap)})
    initial=w["initial"](envelope)
    def preserved():
        backup.cap.preflight(head)
        req(collect_native(head,captures)==files and all(read(k)==ciphertexts[k] for k in ROLES),"R68_LOCAL_DRIFT")
    with warnings.catch_warnings():
        warnings.simplefilter("error",getpass.GetPassWarning)
        pw=getpass.getpass("Senha PostgreSQL local (oculta): ")
    req(bool(pw),"R68_PASSWORD")
    env["PGPASSWORD"]=pw;del pw
    cmd=[psql,"-X","-w","-qAt","-v","ON_ERROR_STOP=1","-h","127.0.0.1",
         "-p","5433","-U","frc_ai_owner","-d",backup.SOURCE]
    try:
        check_fresh(backup,cmd,env,reports["fresh"])
        preserved()
        argv=["proot-distro","login","debian","--",DEBIAN,"-I","-B","-u","-c",
            bootstrap.decode("utf-8"),"--debian",head,digest,sha(bootstrap)]
        print("R68_DISPATCH=EXISTING_SSH_NO_NETWORK_MUTATION_NO_RETRY",flush=True)
        try:
            with w["process"](argv) as child:
                w["write_all"](child.stdin.fileno(),initial,time.monotonic()+60)
                offered,nonce,recipient=read_offer(w,child.stdout.fileno(),REF,head,"DEBIAN")
                print("R68_PHASE=OFFER_VERIFIED",flush=True)
                from frfinance_m18_15_f3b4_r5 import parse_offer
                req(parse_offer(offered,REF,head)==(nonce,recipient),"R68_OFFER")
                expected=contract.manifest(head,nonce,captures,frame_hashes)
                deadline=time.monotonic()+300
                # Never send the database password to an encryption child.
                age_env={k:v for k,v in env.items() if k!="PGPASSWORD"}
                def send():
                    for role in ROLES:
                        packet=session.seal(age,role,frames[role],expected,recipient,age_env)
                        w["write_all"](child.stdin.fileno(),packet,deadline)
                upload(w,child,send,"DEBIAN")
                print("R68_PHASE=THREE_CIPHERTEXTS_SENT",flush=True)
                received=result(w,child,p,digest,nonce,"DEBIAN")
                print("R68_PHASE=REMOTE_RECEIPT_VERIFIED",flush=True)
            try:
                preserved()
                check_fresh(backup,cmd,env,reports["fresh"])
                record=local_record(received,cipher_hashes)
                name,pin=persist_record(directory,record,backup)
            except BrokenPipeError:
                raise Blocked("R68_NATIVE_POST_RESULT_BROKEN_PIPE") from None
        except BaseException:
            print("R68_REMOTE_STATE=UNCONFIRMED_NO_RETRY",flush=True);raise
    finally:env.pop("PGPASSWORD",None)
    print("R68_RESTORE=VERIFIED_ISOLATED_NOT_PROMOTED")
    print("R68_RECOVERY_RECEIPT="+name)
    print("R68_RECOVERY_RECEIPT_SHA256="+pin)
    print("R68_FRESHNESS=PRE_POST_MATCH_NOT_WRITE_FREEZE")
    print("R68_DATABASE_AUTHORITY=TERMUX_UNCHANGED")
    print("R68_ORIGINAL_DB_WRITES=NONE")
    print("R68_PRODUCTION=BLOCKED")


def main(args):
    resource.setrlimit(resource.RLIMIT_CORE,(0,0));os.umask(0o077)
    if len(args)==3 and args[0]=="--remote":remote(*args[1:])
    elif len(args)==4 and args[0]=="--debian":debian(*args[1:])
    elif len(args)==9 and args[0]=="--native-existing":native(*args[1:])
    else:raise Blocked("R68_MODE")

if __name__=="__main__":
    try:main(sys.argv[1:])
    except BaseException as exc:
        # Only bounded protocol codes, no remote traceback, secrets or raw stderr.
        mode=sys.argv[1] if len(sys.argv)>1 else ""
        if mode in ("--remote","--debian"):
            if mode=="--remote":remote_trace_failure(exc)
            try:
                sys.__stdout__.buffer.write(failure_frame(exc));sys.__stdout__.buffer.flush()
            except (OSError,ValueError):pass
        else:
            print("R68_REASON="+safe_reason(exc),file=sys.stderr)
            print("R68_DELIVERY_FAILED_NO_RETRY",file=sys.stderr)
        sys.exit(1)
