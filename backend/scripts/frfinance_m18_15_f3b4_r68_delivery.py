#!/usr/bin/env python3
"""R68 pinned SSH relay and isolated remote staging. No native dispatch CLI.

The future native caller must verify current source, archive custody, freshness
and specific approval BEFORE invoking this bootstrap. No permanent receipt,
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
import sys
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
    "frfinance_m18_15_f3b4_r67_supervisor.py":"ba36a24315c9b0cb6ba7520446fd002601800e9c",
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

def result(w,child,p,digest,nonce):
    end=time.monotonic()+1200;fd=child.stdout.fileno()
    got=w["line"](fd,end,limit=4096)
    w["eof"](fd,end)
    rc=child.wait(timeout=max(.01,end-time.monotonic()))
    req(rc==0 and got==receipt(p,digest,nonce),"R68_REMOTE_RESULT")
    return got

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
    with w["process"](argv) as child:
        w["write_all"](child.stdin.fileno(),w["initial"](raw),time.monotonic()+60)
        offered,nonce,_=w["read_offer"](child.stdout.fileno(),p["captures"]["reference"],p["source_head"])
        w["write_all"](out_fd,offered,time.monotonic()+30)
        relay_packets(w,in_fd,child.stdin.fileno())
        child.stdin.close()
        return result(w,child,p,digest,nonce)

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
    fd=sys.stdin.fileno()
    files,p=decode(read_initial(fd),head,digest)
    w,old=wire(files)
    out=sys.stdout.fileno()
    offered=[]
    def run(code):
        sys.path.insert(0,str(code))
        import importlib
        supervisor=importlib.import_module(SUPERVISOR)
        def offer(raw):
            req(not offered,"R68_OFFER_REPEAT")
            nonce,_=supervisor.old.parse_offer(raw,p["captures"]["reference"],head)
            offered.append(nonce)
            w["write_all"](out,raw,time.monotonic()+30)
        with contextlib.redirect_stdout(sys.stderr):
            value=supervisor.serve(head,p["captures"],p["frame_sha256"],LOCK,fd,offer)
        req(value==RESULT and len(offered)==1,"R68_SUPERVISOR_RESULT")
        return value
    req(stage(files,old,run)==RESULT,"R68_STAGE_RESULT")
    old["prior_absent"]()
    w["write_all"](out,receipt(p,digest,offered[0]),time.monotonic()+30)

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
        except BaseException:
            failed.append(True);raise
        return 0
    audit["ssh_audit"]=once
    audit["https_status"]=lambda *a,**kw:None
    with open(os.devnull,"w") as sink,contextlib.redirect_stdout(sink):
        try:rc=audit["debian"]()
        except SystemExit as exc:rc=exc.code
    req(not failed and rc in (None,0) and attempted==[True] and len(completed)==1,"R68_DEBIAN_RESULT")
    w["write_all"](out,completed[0],time.monotonic()+30)

def main(args):
    resource.setrlimit(resource.RLIMIT_CORE,(0,0));os.umask(0o077)
    if len(args)==3 and args[0]=="--remote":remote(*args[1:])
    elif len(args)==4 and args[0]=="--debian":debian(*args[1:])
    else:raise Blocked("R68_NO_NATIVE_CLI")

if __name__=="__main__":
    try:main(sys.argv[1:])
    except BaseException:
        # No data, credentials, raw stdout or exception details cross the wire.
        print("R68_DELIVERY_FAILED_NO_RETRY",file=sys.stderr)
        sys.exit(1)
