#!/usr/bin/env python3
"""F3B4-R5: authenticated-session wire and E6 parent/worker supervisor.

Only the internal namespace worker is executable here. An outer delivery
adapter must verify the exact Git blobs, own the exclusive R8 lock, establish
strict SSH, and release a success receipt only after its staging cleanup.
No operational SSH dispatcher, package install, service restart or cutover.
"""
import contextlib
import hashlib
import os
from pathlib import Path
import platform
import re
import resource
import select
import signal
import stat
import struct
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frfinance_m18_15_f3b4_backup as b
import frfinance_m18_15_f3b4_r1 as transfer
import frfinance_m18_15_f3b4_r2 as gate
import frfinance_m18_15_f3b4_r3 as restore
import frfinance_m18_15_f3b3b_catalog_compare as overlay
import frfinance_m18_15_f3b3c_delivery as delivery

req = b.req
OFFER = b"FRFINANCE_F3B4_R5_OFFER\n"
REQUEST = b"FRFINANCE_F3B4_R5_REQUEST\n"
MAX_WIRE = len(REQUEST)+36+b.MAX_CIPHER
MARKERS = ("F3B3B_NAMESPACE_ROLLBACK=PASS",
           "F3B4_R3_PRIVATE_OVERLAY_RESTORE=VERIFIED_NOT_PROMOTED")
AGE = "/usr/bin/age"
KEYGEN = "/usr/bin/age-keygen"


def offer(capture, head, challenge, recipient):
    transfer.binding(capture, head, challenge, recipient)
    return OFFER + (capture+" "+head+" "+challenge+" "+recipient+"\n").encode("ascii")


def parse_offer(raw, capture, head):
    req(type(raw) is bytes and len(raw)<=256 and raw.startswith(OFFER)
        and raw.endswith(b"\n"), "R5_OFFER")
    parts=raw[len(OFFER):-1].decode("ascii").split(" ")
    req(len(parts)==4 and parts[:2]==[capture,head], "R5_OFFER_HEAD")
    _,_,challenge,recipient=parts
    req(offer(capture,head,challenge,recipient)==raw,"R5_OFFER_CANONICAL")
    return challenge,recipient


def request(cipher):
    req(type(cipher) is bytes and 0<len(cipher)<=b.MAX_CIPHER
        and cipher.startswith(b"age-encryption.org/v1\n"),"R5_CIPHER")
    return REQUEST+struct.pack(">I",len(cipher))+hashlib.sha256(cipher).digest()+cipher


def decode_request(raw):
    pos=len(REQUEST)
    req(type(raw) is bytes and pos+36<len(raw)<=MAX_WIRE
        and raw.startswith(REQUEST),"R5_REQUEST")
    n=struct.unpack(">I",raw[pos:pos+4])[0]
    cipher=raw[pos+36:]
    req(n==len(cipher),"R5_REQUEST_LENGTH")
    req(request(cipher)==raw,"R5_REQUEST_DIGEST")
    return cipher,raw[pos+4:pos+36].hex()


def read_exact(fd,n,deadline):
    req(type(n) is int and 0<n<=MAX_WIRE,"R5_READ_LIMIT")
    raw=bytearray()
    while len(raw)<n:
        left=deadline-time.monotonic()
        req(left>0 and bool(select.select([fd],[],[],left)[0]),"R5_WIRE_TIMEOUT")
        block=os.read(fd,min(65536,n-len(raw)))
        req(bool(block),"R5_WIRE_EOF")
        raw.extend(block)
    return bytes(raw)


def read_request(fd,timeout=300):
    req(0<timeout<=300,"R5_WIRE_TIMEOUT_SCOPE")
    deadline=time.monotonic()+timeout
    prefix=read_exact(fd,len(REQUEST)+36,deadline)
    req(prefix.startswith(REQUEST),"R5_REQUEST")
    size=struct.unpack(">I",prefix[len(REQUEST):len(REQUEST)+4])[0]
    req(0<size<=b.MAX_CIPHER,"R5_REQUEST_LENGTH")
    payload=read_exact(fd,size,deadline)
    # Client must close its send half after a single request.
    left=deadline-time.monotonic()
    req(left>0 and bool(select.select([fd],[],[],left)[0]),"R5_WIRE_TIMEOUT")
    req(os.read(fd,1)==b"","R5_EXTRA_INPUT")
    return decode_request(prefix+payload)


RECONSTRUCTION_MARKERS=(MARKERS[0],"F3B4_R19_PRIVATE_TYPED_DATA_RECONSTRUCTION=VERIFIED_NOT_PROMOTED")

PROTECTED_MARKERS=(MARKERS[0],"F3B4_R20_PRIVATE_PROTECTED_LOGICAL_RESTORE=VERIFIED_NOT_PROMOTED")
EXPORT_MARKERS=(MARKERS[0],"F3B4_R21_PRIVATE_RETAINED_ARCHIVE=VERIFIED_NOT_PROMOTED")
RETAINED_MARKERS=(MARKERS[0],"F3B4_R21_PRIVATE_EXTERNAL_RESTORE=VERIFIED_NOT_PROMOTED")
def worker_mode(reconstruct):
    req(reconstruct is False or reconstruct is True or reconstruct in ("protected","export","retained"),"R5_MODE")
    return reconstruct if reconstruct in ("protected","export","retained") else "reconstruction" if reconstruct is True else "restore"

def require_result(rc,out,*,reconstruct=False):
    markers={"restore":MARKERS,"reconstruction":RECONSTRUCTION_MARKERS,"protected":PROTECTED_MARKERS,"export":EXPORT_MARKERS,"retained":RETAINED_MARKERS}[worker_mode(reconstruct)]
    req(type(out) is bytes and len(out)<=65536,"R5_WORKER_EXIT")
    if rc!=0:
        # Worker emits only a fixed reason marker, never raw command stderr.
        # It cannot be interpreted as a successful restore receipt.
        prefix=b"F3B4_R5_WORKER_FAILURE="
        failures=[x for x in out.splitlines() if x.startswith(prefix)]
        if len(failures)==1 and out.splitlines()[-1]==failures[0]:
            value=failures[0][len(prefix):]
            if re.fullmatch(rb"(?:R(?:3|4|5|8|19|20|21)_[A-Z0-9_]{1,80}|PG_STOP_FAILED|PG_STOP_TIMEOUT|PROCESS_TIMEOUT|OUTPUT_LIMIT)",value):
                raise b.Blocked(value.decode("ascii"))
        raise b.Blocked("R5_WORKER_EXIT")
    lines=out.decode("ascii").splitlines()
    req(all(lines.count(marker)==1 for marker in markers),"R5_WORKER_MARKERS")
    req(lines[-2:]==list(markers),"R5_WORKER_ORDER")
    req(all(other[1] not in lines for other in (MARKERS,RECONSTRUCTION_MARKERS,PROTECTED_MARKERS,EXPORT_MARKERS,RETAINED_MARKERS) if other!=markers),"R5_WORKER_CROSS_MODE")


def baseline(r8):
    r8.f1.vm_identity()
    host=r8.f1.host_snapshot()
    req(host[0]==r8.r3.FIREWALL_PIN and host[1][-1]==r8.r3.CONTROL_PIN,"R5_HOST_BASELINE")
    identity=r8.r4.verify_r3_manifests()
    r8.history_check(identity)
    r8.source_check();r8.venv_check()
    runtime,_=r8.runtime_values()
    r8.tls_ca();overlay.safe_ident(r8)
    return host,identity,runtime


def preservation(r8,state):
    host,identity,runtime=state
    req(r8.r4.verify_r3_manifests()==identity
        and r8.f1.host_snapshot()==host
        and r8.r3.protected_bytes(r8.r3.RUNTIME,runtime=True)==runtime,
        "R5_HOST_OR_PGDATA_DRIFT")
    r8.source_check();r8.venv_check()


def run_overlay(plain,capture,lock,*,reconstruct=False,return_spec=None):
    """Parent on OCI host; no plaintext file or host PG start."""
    b.unframe(plain,capture)
    exporting=worker_mode(reconstruct)=="export"
    req(exporting==(return_spec is not None),"R21_EXPORT_SCOPE")
    ciphertext=None
    if exporting:
        import frfinance_m18_15_f3b4_r21 as export
        export.binding(*return_spec)
    delivery.prior_absent(owned=lock)
    r8=overlay.helpers()
    state=baseline(r8)
    try:
        work=Path(tempfile.mkdtemp(prefix="frfinance-f2b-r8-f3b3b-",dir="/tmp"))
        try:
            work.chmod(0o711)
            cmd=["unshare","--net","--mount","--pid","--fork","--kill-child=SIGKILL",
                "--mount-proc","--propagation","private","/usr/bin/python3","-I","-B","-S",
                str(Path(__file__).resolve()),{"restore":"--namespace-worker","reconstruction":"--namespace-reconstruction","protected":"--namespace-protected","export":"--namespace-export","retained":"--namespace-retained"}[worker_mode(reconstruct)],capture,str(work),
                os.readlink("/proc/self/ns/net"),os.readlink("/proc/self/ns/mnt")]
            if exporting:cmd.extend(return_spec)
            try:
                rc,out=b.run(cmd,payload=plain,env=r8.ENV,limit=65536,timeout=600)
                require_result(rc,out,reconstruct=reconstruct)
                if exporting:ciphertext=export.read_cipher(work)
            finally:
                # Never remove a still-mounted workspace. TemporaryDirectory
                # cleanup follows only after unshare has exited and mount checks.
                req(not (work/"lower").is_mount() and not r8.ORIGINAL.is_mount()
                    and not overlay.CANDIDATE.is_mount(),"R5_HOST_MOUNT_LEAK")
        finally:
            # Do not traverse a mount on an unconfirmed cleanup path.
            req(not (work/"lower").is_mount() and not r8.ORIGINAL.is_mount()
                and not overlay.CANDIDATE.is_mount(),"R5_HOST_MOUNT_LEAK")
            import shutil
            shutil.rmtree(work)
    finally:
        preservation(r8,state)
        delivery.prior_absent(owned=lock)
    if exporting:
        req(ciphertext is not None,"R21_EXPORT_MISSING")
        return "E6_PROTECTED_ARCHIVE_VERIFIED_FOR_EXTERNAL_CUSTODY",ciphertext
    return {"restore":"E6_RESTORE_VERIFIED_NOT_PROMOTED","reconstruction":"E6_TYPED_DATA_RECONSTRUCTION_VERIFIED_NOT_PROMOTED","protected":"E6_PROTECTED_LOGICAL_RESTORE_VERIFIED_NOT_PROMOTED","retained":"E6_EXTERNAL_ARCHIVE_RESTORE_VERIFIED_NOT_PROMOTED"}[worker_mode(reconstruct)]


def tool_custody(path):
    p=Path(path);st=p.lstat()
    req(p.resolve(strict=True)==p and stat.S_ISREG(st.st_mode)
        and st.st_uid==0 and not st.st_mode&0o022 and os.access(p,os.X_OK),"R5_TOOL_CUSTODY")


def serve(capture,head,lock,read_fd,write_offer,*,reconstruct=False,return_spec=None):
    """Outer authenticated and pinned delivery invokes once, not a CLI.

    The digest is transported in the same authenticated SSH stream. A
    successful return is internal only; outer cleanup is still mandatory.
    """
    req(os.geteuid()==0 and platform.machine()=="aarch64"
        and "VERSION_CODENAME=noble" in Path("/etc/os-release").read_text().splitlines()
        and lock==Path("/run/frfinance-f3b3b-f3b4-lock"),"R5_REMOTE_ENV")
    st=lock.lstat()
    req(lock.resolve(strict=True)==lock and stat.S_ISDIR(st.st_mode)
        and st.st_uid==0 and stat.S_IMODE(st.st_mode)==0o700
        and Path(__file__).resolve().parent==lock/"code","R5_STAGE_CUSTODY")
    resource.setrlimit(resource.RLIMIT_CORE,(0,0));os.umask(0o077)
    delivery.vm_identity();delivery.prior_absent(owned=lock)
    tool_custody(AGE);tool_custody(KEYGEN)
    env={"PATH":"/usr/bin:/bin","LC_ALL":"C"}
    with tempfile.TemporaryDirectory(prefix="identity-",dir=lock) as tmp:
        identity=Path(tmp)/"age.key"
        b.checked([KEYGEN,"-o",str(identity)],env=env,limit=4096,reason="R5_KEYGEN")
        delivery.custody(identity,{0o600})
        recipient=b.checked([KEYGEN,"-y",str(identity)],env=env,limit=256,
            reason="R5_RECIPIENT").decode("ascii").strip()
        challenge=None
        if worker_mode(reconstruct)=="export":
            import frfinance_m18_15_f3b4_r6 as wire
            req(return_spec is not None and return_spec[0]==head,"R21_EXPORT_HEAD")
            challenge=wire.export_challenge(return_spec,recipient)
        session=gate.Session(capture,head,recipient,challenge=challenge)
        write_offer(offer(capture,head,session.challenge,recipient))
        cipher,digest=read_request(read_fd)
        plain=session.receive(AGE,cipher,identity,digest,env)
    # Identity has been unlinked before opening the isolated PostgreSQL.
    req(not Path(tmp).exists(),"R5_IDENTITY_CLEANUP")
    with contextlib.redirect_stdout(sys.stderr):
        if worker_mode(reconstruct)=="export":
            req(return_spec is not None and return_spec[0]==head,"R21_EXPORT_HEAD")
            result=run_overlay(plain,capture,lock,reconstruct=reconstruct,return_spec=return_spec)
        else:
            req(return_spec is None,"R21_EXPORT_SCOPE")
            result=run_overlay(plain,capture,lock,reconstruct=reconstruct)
    delivery.prior_absent(owned=lock)
    return result


def internal_worker(args):
    req((len(args)==5 and args[0] in ("--namespace-worker","--namespace-reconstruction","--namespace-protected","--namespace-retained"))
        or (len(args)==8 and args[0]=="--namespace-export"),"R5_INTERNAL_MODE")
    _,capture,path,net,mount,*extra=args
    req(os.geteuid()==0 and os.getpid()==1 and not sys.stdin.isatty()
        and not sys.stdout.isatty() and transfer.HEX40.fullmatch(capture)
        and os.readlink("/proc/self/ns/net")!=net
        and os.readlink("/proc/self/ns/mnt")!=mount,"R5_INTERNAL_SCOPE")
    resource.setrlimit(resource.RLIMIT_CORE,(0,0));os.umask(0o077)
    def interrupted(signum,frame):
        raise KeyboardInterrupt("R5_INTERRUPTED")
    for sig in (signal.SIGTERM,signal.SIGINT,signal.SIGHUP):
        signal.signal(sig,interrupted)
    plain=sys.stdin.buffer.read(b.MAX_FRAME+1)
    b.unframe(plain,capture)
    if args[0]=="--namespace-reconstruction":
        import frfinance_m18_15_f3b4_r19 as reconstruction
        reconstruction.worker(plain,capture,Path(path),net,mount)
    elif args[0]=="--namespace-protected":
        import frfinance_m18_15_f3b4_r20 as protected
        protected.worker(plain,capture,Path(path),net,mount)
    elif args[0]=="--namespace-export":
        import frfinance_m18_15_f3b4_r21 as export
        export.worker(plain,capture,Path(path),net,mount,export.binding(*extra))
    elif args[0]=="--namespace-retained":
        import frfinance_m18_15_f3b4_r21 as export
        export.restore_worker(plain,capture,Path(path),net,mount)
    else:restore.worker(plain,capture,Path(path),net,mount)


if __name__=="__main__":
    try:internal_worker(sys.argv[1:])
    except BaseException as exc:
        # Diagnostics only. Never print archive, report or subprocess args.
        value=str(exc) if isinstance(exc,RuntimeError) else ""
        if not re.fullmatch(r"(?:R(?:3|4|5|8|19|20|21)_[A-Z0-9_]{1,80}|PG_STOP_FAILED|PG_STOP_TIMEOUT|PROCESS_TIMEOUT|OUTPUT_LIMIT)",value):
            value="R5_INTERNAL_ERROR"
        print("F3B4_R5_WORKER_FAILURE="+value,flush=True)
        sys.exit(1)
