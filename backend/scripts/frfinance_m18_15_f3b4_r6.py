#!/usr/bin/env python3
"""F3B4-R6: bounded bidirectional delivery; no autonomous jobs or cutover.

Native delivery is limited to an explicitly selected existing F3B4 archive.
Only encrypted packets cross Debian. The remote worker uses the existing
E6 overlay and R5 host preservation gates. No retry after dispatch.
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
import select
import shlex
import subprocess
import sys
import time

STEM="frfinance_m18_15_"
SELF=STEM+"f3b4_r6.py"
OLD=STEM+"f3b3c_delivery.py"
ROOT=Path("/data/data/com.termux/files/home/fr-finance")
DEBIAN="/root/.venvs/oci-cli/bin/python"
LOCK=Path("/run/frfinance-f3b3b-f3b4-lock")
APPROVAL="AUTORIZO_F3B4_RESTORE_ISOLADO_E6"
OFFER=b"FRFINANCE_F3B4_R5_OFFER\n"
REQUEST=b"FRFINANCE_F3B4_R5_REQUEST\n"
RECEIPT=b"F3B4_R6_RESULT=E6_RESTORE_VERIFIED_NOT_PROMOTED\n"
MAX_BUNDLE=2*1024*1024
MAX_CIPHER=64*1024*1024+2*1024*1024+4096+1024*1024
MAX_REQUEST=len(REQUEST)+36+MAX_CIPHER
HEX40=re.compile("[0-9a-f]{40}")
HEX64=re.compile("[0-9a-f]{64}")
RECIPIENT=re.compile("age1[qpzry9x8gf2tvdw0s3jn54khce6mua7l]{58}")
OLD_FILES=frozenset(STEM+n for n in (
    "f1_supervisor.py","f2_fastapi_transport_ci.py","f2b_mount_rollback.py",
    "f2b_oracle_preflight.py","f2b_oracle_reconcile.py","f2b_oracle_trial.py",
    "f2b_private_rollback.py","f2b_readonly_supervisor.py","f2b_runtime_pins.json",
    "f3b2_semantic_review.py","f3b3a_catalog_capture.py","f3b3c_catalog_diagnosis.py",
    "private_https_ci.py","f3b3b_catalog_compare.py","f3b3c_delivery.py","f3b3c_operational.py"))
FILES=OLD_FILES|frozenset(STEM+n for n in (
    "f3b4_backup.py","f3b4_r1.py","f3b4_r2.py","f3b4_r3.py","f3b4_r5.py","f3b4_r6.py"))
RECONSTRUCTION_FILES=FILES|frozenset(STEM+"f3b4_"+n+".py" for n in ("r9","r10","r12","r13","r14","r15","r16_catalog","r19"))
RECONSTRUCTION_APPROVAL="AUTORIZO_R19_RECONSTRUCAO_TEMPORARIA_E6_E_LEITURA_TERMUX"
RECONSTRUCTION_CAPTURE="b33daab0a54705e95563bf3197a2f322d320324d"
RECONSTRUCTION_RECEIPT=b"F3B4_R19_RESULT=E6_TYPED_DATA_RECONSTRUCTION_VERIFIED_NOT_PROMOTED\n"
PROTECTED_FILES=RECONSTRUCTION_FILES|{STEM+"f3b4_r20.py"}
PROTECTED_APPROVAL="AUTORIZO_R20_RESTORE_INTEGRAL_CATALOGO_E6_ISOLADO_E_LEITURA_TERMUX"
PROTECTED_RECEIPT=b"F3B4_R20_RESULT=E6_PROTECTED_LOGICAL_RESTORE_VERIFIED_NOT_PROMOTED\n"
REVIEW_RECEIPT=b"F3B4_R20_POST_FAILURE=OFFLINE_BASELINE_VERIFIED_NO_RESTORE\n"
REVIEW_APPROVAL="AUTORIZO_R20_REVISAO_ORACLE_SEM_BANCO_E_RECUPERACAO_SSH_32"
EXPORT_FILES=PROTECTED_FILES|{STEM+"f3b4_r21.py"}
EXPORT_RECEIPT=b"F3B4_R21_RESULT=E6_PROTECTED_ARCHIVE_VERIFIED_FOR_EXTERNAL_CUSTODY\n"
EXPORT_APPROVAL="AUTORIZO_R21_BACKUP_PROTEGIDO_E6_CIFRADO_FORA_DA_VM"
RETAINED_RECEIPT=b"F3B4_R21_RESULT=E6_EXTERNAL_ARCHIVE_RESTORE_VERIFIED_NOT_PROMOTED\n"
RETAINED_APPROVAL="AUTORIZO_R21_RESTORE_COPIA_EXTERNA_E6_E_LEITURA_TERMUX"
FAILURE=b"F3B4_R6_FAILURE="
# Never relay raw PostgreSQL, SSH, shell or exception diagnostics.
SAFE_CODE=re.compile(r"(?:R(?:3|4|5|6|8|19|20|21)_[A-Z0-9_]{1,80}|PRIOR_WORKSPACE|PG_ALREADY_RUNNING|VM_IDENTITY|HOST_BASELINE|PROCESS_TIMEOUT|PROCESS_INPUT_CLOSED|OUTPUT_LIMIT|PG_STOP_FAILED|PG_STOP_TIMEOUT|OPERATION_MARKER|OPERATION_SCOPE)")
def safe_reason(exc):
    value=str(exc) if isinstance(exc,RuntimeError) else ""
    return value if SAFE_CODE.fullmatch(value) else "R6_INTERNAL_ERROR"
def failure(exc):
    return FAILURE+safe_reason(exc).encode("ascii")+b"\n"
def failure_code(raw):
    if not raw.startswith(FAILURE):return None
    req(raw.endswith(b"\n") and len(raw)<=128,"R6_FAILURE_FRAME")
    code=raw[len(FAILURE):-1].decode("ascii","strict")
    req(bool(SAFE_CODE.fullmatch(code)),"R6_FAILURE_FRAME")
    return code
def mode(reconstruct):
    req(reconstruct is False or reconstruct is True or reconstruct in ("protected","review","export","retained"),"R6_MODE")
    return reconstruct if reconstruct in ("protected","review","export","retained") else "reconstruction" if reconstruct is True else "restore"
def file_scope(reconstruct):
    return {"restore":FILES,"reconstruction":RECONSTRUCTION_FILES,"protected":PROTECTED_FILES,"review":PROTECTED_FILES,"export":EXPORT_FILES,"retained":EXPORT_FILES}[mode(reconstruct)]
def receipt(reconstruct):
    return {"restore":RECEIPT,"reconstruction":RECONSTRUCTION_RECEIPT,"protected":PROTECTED_RECEIPT,"review":REVIEW_RECEIPT,"export":EXPORT_RECEIPT,"retained":RETAINED_RECEIPT}[mode(reconstruct)]
def supervisor_result(reconstruct):
    return {"restore":"E6_RESTORE_VERIFIED_NOT_PROMOTED","reconstruction":"E6_TYPED_DATA_RECONSTRUCTION_VERIFIED_NOT_PROMOTED","protected":"E6_PROTECTED_LOGICAL_RESTORE_VERIFIED_NOT_PROMOTED","retained":"E6_EXTERNAL_ARCHIVE_RESTORE_VERIFIED_NOT_PROMOTED"}[mode(reconstruct)]
def stage_arg(stage,reconstruct):
    req(stage in ("remote","debian"),"R6_STAGE")
    return "--"+stage+{"restore":"","reconstruction":"-reconstruction","protected":"-protected","review":"-review","export":"-export","retained":"-retained"}[mode(reconstruct)]
class Blocked(RuntimeError):pass
def req(ok,reason):
    if not ok:raise Blocked(reason)
def sha(raw):return hashlib.sha256(raw).hexdigest()
def blob(raw):return hashlib.sha1(("blob %d\0"%len(raw)).encode()+raw).hexdigest()
def canonical(d):return json.dumps(d,sort_keys=True,separators=(",",":"),ensure_ascii=True).encode("ascii")
def unique(pairs):
    d={}
    for k,v in pairs:
        req(k not in d,"R6_DUPLICATE_JSON");d[k]=v
    return d
def b64(raw):return base64.b64encode(raw).decode("ascii")
def unb64(value,limit):
    req(type(value) is str and 0<len(value)<=4*((limit+2)//3),"R6_BASE64_SIZE")
    raw=base64.b64decode(value,validate=True)
    req(0<len(raw)<=limit and b64(raw)==value,"R6_BASE64")
    return raw
def heads(capture,head):
    req(type(capture) is str and HEX40.fullmatch(capture) and type(head) is str and HEX40.fullmatch(head),"R6_HEAD")
def bundle(head,files,*,reconstruct=False):
    heads(head,head);req(set(files)==file_scope(reconstruct),"R6_FILE_SCOPE")
    return canonical({"head":head,"files":{n:{"blob":blob(v),"sha":sha(v),"data":b64(v)} for n,v in files.items()}})
def decode_bundle(raw,head,digest,*,reconstruct=False):
    req(type(raw) is bytes and 0<len(raw)<=MAX_BUNDLE and HEX64.fullmatch(digest) and sha(raw)==digest,"R6_BUNDLE_HASH")
    d=json.loads(raw.decode("ascii"),object_pairs_hook=unique)
    req(type(d) is dict and set(d)=={"head","files"} and d["head"]==head and type(d["files"]) is dict and set(d["files"])==file_scope(reconstruct),"R6_BUNDLE_SCOPE")
    out={}
    for n,v in d["files"].items():
        req(type(v) is dict and set(v)=={"blob","sha","data"},"R6_BLOB_FIELDS")
        value=unb64(v["data"],256*1024)
        req(blob(value)==v["blob"] and sha(value)==v["sha"],"R6_BLOB_HASH");out[n]=value
    return out
def old_module(files):
    ns={"__name__":"verified_f3b3c_delivery","__file__":OLD}
    exec(compile(files[OLD],OLD,"exec"),ns)
    req(set(ns["FILES"])==OLD_FILES,"R6_HISTORICAL_SCOPE")
    for n,pin in ns["BASE_PINS"].items():req(blob(files[n])==pin,"R6_HISTORICAL_PIN")
    return ns
def exact(fd,n,end):
    req(type(n) is int and 0<n<=MAX_REQUEST,"R6_READ_LIMIT")
    data=bytearray()
    while len(data)<n:
        left=end-time.monotonic()
        req(left>0 and bool(select.select([fd],[],[],left)[0]),"R6_TIMEOUT")
        chunk=os.read(fd,min(65536,n-len(data)))
        req(bool(chunk),"R6_EOF");data.extend(chunk)
    return bytes(data)
def write_all(fd,data,end):
    req(type(data) is bytes and 0<len(data)<=MAX_REQUEST,"R6_WRITE_LIMIT")
    original=os.get_blocking(fd);os.set_blocking(fd,False)
    try:
        view=memoryview(data)
        while view:
            left=end-time.monotonic()
            req(left>0 and bool(select.select([],[fd],[],left)[1]),"R6_TIMEOUT")
            try:n=os.write(fd,view[:65536])
            except BlockingIOError:continue
            req(n>0,"R6_WRITE");view=view[n:]
    finally:os.set_blocking(fd,original)
def initial(raw):
    req(0<len(raw)<=MAX_BUNDLE,"R6_INITIAL_SIZE")
    return len(raw).to_bytes(4,"big")+raw
def read_initial(fd):
    end=time.monotonic()+60;n=int.from_bytes(exact(fd,4,end),"big")
    req(0<n<=MAX_BUNDLE,"R6_INITIAL_SIZE")
    return exact(fd,n,end)
def line(fd,end,limit=256):
    value=bytearray()
    while len(value)<limit:
        value.extend(exact(fd,1,end))
        if value.endswith(b"\n"):return bytes(value)
    raise Blocked("R6_LINE_LIMIT")

def read_offer(fd,capture,head):
    end=time.monotonic()+180
    first=line(fd,end)
    code=failure_code(first)
    if code:raise Blocked(code)
    req(first==OFFER,"R6_OFFER")
    raw=first+line(fd,end)
    req(raw.startswith(OFFER) and raw.endswith(b"\n"),"R6_OFFER")
    parts=raw[len(OFFER):-1].decode("ascii").split(" ")
    req(len(parts)==4 and parts[:2]==[capture,head] and HEX64.fullmatch(parts[2])
        and parts[2]!="0"*64 and RECIPIENT.fullmatch(parts[3]),"R6_OFFER_BINDING")
    return raw,parts[2],parts[3]
def eof(fd,end):
    left=end-time.monotonic()
    req(left>0 and bool(select.select([fd],[],[],left)[0]) and os.read(fd,1)==b"","R6_EXPECTED_EOF")
def read_packet(fd):
    end=time.monotonic()+300;prefix=exact(fd,len(REQUEST)+36,end)
    req(prefix.startswith(REQUEST),"R6_PACKET")
    n=int.from_bytes(prefix[len(REQUEST):len(REQUEST)+4],"big")
    req(0<n<=MAX_CIPHER,"R6_PACKET_SIZE")
    cipher=exact(fd,n,end)
    req(cipher.startswith(b"age-encryption.org/v1\n") and hashlib.sha256(cipher).digest()==prefix[-32:],"R6_PACKET_HASH")
    eof(fd,end)
    return prefix+cipher
def export_spec(raw,head):
    req(type(raw) is bytes and 0<len(raw)<=256 and raw.endswith(b"\n"),"R21_EXPORT_SPEC")
    parts=tuple(raw[:-1].decode("ascii","strict").split(" "))
    req(len(parts)==3 and parts[0]==head and HEX40.fullmatch(head)
        and HEX64.fullmatch(parts[1]) and parts[1]!="0"*64
        and RECIPIENT.fullmatch(parts[2]),"R21_EXPORT_SPEC")
    return parts

def export_challenge(spec,receiver):
    raw=(" ".join(spec)+"\n").encode("ascii")
    export_spec(raw,spec[0])
    req(bool(RECIPIENT.fullmatch(receiver)),"R21_EXPORT_RECEIVER")
    # Return recipient is bound to the encrypted inbound frame. A relay
    # substituting it cannot manufacture a matching encrypted request.
    return sha(b"FRFINANCE_R21_RETURN_BINDING\0"+raw+receiver.encode("ascii"))

def result(child,*,reconstruct=False):
    expected=receipt(reconstruct)
    end=time.monotonic()+1200;fd=child.stdout.fileno()
    raw=line(fd,end)
    code=failure_code(raw)
    packet=None
    if not code and mode(reconstruct)=="export":
        req(raw==expected,"R6_REMOTE_RESULT")
        packet=read_packet(fd)
    else:eof(fd,end)
    rc=child.wait(timeout=max(.01,end-time.monotonic()))
    if code:
        req(rc!=0,"R6_FAILURE_EXIT_CONTRADICTION")
        raise Blocked(code)
    req(raw==expected,"R6_REMOTE_RESULT")
    req(rc==0,"R6_REMOTE_EXIT")
    return (expected,packet) if mode(reconstruct)=="export" else expected
@contextlib.contextmanager
def process(argv):
    p=subprocess.Popen(argv,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,bufsize=0)
    try:yield p
    finally:
        if p.stdin and not p.stdin.closed:p.stdin.close()
        if p.poll() is None:
            p.terminate()
            try:p.wait(timeout=15)
            except subprocess.TimeoutExpired:p.kill();p.wait(timeout=15)
        if p.stdout:p.stdout.close()
def relay(argv,raw,capture,head,in_fd,out_fd,*,reconstruct=False,return_raw=None):
    with process(argv) as child:
        write_all(child.stdin.fileno(),initial(raw),time.monotonic()+60)
        if mode(reconstruct)=="export":
            export_spec(return_raw,head)
            write_all(child.stdin.fileno(),initial(return_raw),time.monotonic()+30)
        else:req(return_raw is None,"R21_EXPORT_SCOPE")
        if mode(reconstruct)=="review":
            child.stdin.close()
            return result(child,reconstruct=reconstruct)
        try:offered,_,_=read_offer(child.stdout.fileno(),capture,head)
        except Blocked as exc:
            if str(exc)=="R6_EOF":raise Blocked("R6_SSH_OFFER_EOF") from None
            raise
        write_all(out_fd,offered,time.monotonic()+30)
        packet=read_packet(in_fd)
        write_all(child.stdin.fileno(),packet,time.monotonic()+300);child.stdin.close()
        return result(child,reconstruct=reconstruct)

def review_baseline(supervisor,old,lock):
    # Keep any internal status text away from the wire's exact receipt.
    with contextlib.redirect_stdout(sys.stderr):
        helper=supervisor.overlay.helpers()
        old["prior_absent"](owned=lock)
        state=supervisor.baseline(helper)
        supervisor.preservation(helper,state)
        req(not helper.ORIGINAL.is_mount() and not supervisor.overlay.CANDIDATE.is_mount(),"R6_REVIEW_MOUNT")
        old["prior_absent"](owned=lock)

def remote(capture,head,digest,*,reconstruct=False):
    heads(capture,head)
    if mode(reconstruct)=="retained":req(capture==head,"R21_RETAINED_HEAD")
    if mode(reconstruct)=="export":req(capture==RECONSTRUCTION_CAPTURE,"R19_CAPTURE")
    req(os.geteuid()==0 and platform.machine()=="aarch64" and "VERSION_CODENAME=noble" in Path("/etc/os-release").read_text().splitlines()
        and not sys.stdin.isatty() and not sys.stdout.isatty(),"R6_REMOTE_ENV")
    files=decode_bundle(read_initial(sys.stdin.fileno()),head,digest,reconstruct=reconstruct);old=old_module(files)
    exporting=mode(reconstruct)=="export"
    spec=export_spec(read_initial(sys.stdin.fileno()),head) if exporting else None
    packet=None
    old["vm_identity"]();old["prior_absent"]();LOCK.mkdir(mode=0o700);code=LOCK/"code"
    try:
        old["prior_absent"](owned=LOCK);code.mkdir(mode=0o700)
        for n,v in files.items():
            p=code/n
            with p.open("xb") as f:f.write(v)
            p.chmod(0o400);req(p.read_bytes()==v,"R6_STAGE_READBACK")
        sys.path.insert(0,str(code))
        import frfinance_m18_15_f3b4_r5 as supervisor
        req(supervisor.MAX_WIRE==MAX_REQUEST,"R6_WIRE_VERSION")
        if mode(reconstruct)=="review":
            eof(sys.stdin.fileno(),time.monotonic()+30)
            # No archive, namespace, database connection or service start.
            review_baseline(supervisor,old,LOCK)
        elif exporting:
            value,cipher=supervisor.serve(capture,head,LOCK,sys.stdin.fileno(),
                lambda offered:write_all(sys.stdout.fileno(),offered,time.monotonic()+30),
                reconstruct=reconstruct,return_spec=spec)
            req(value=="E6_PROTECTED_ARCHIVE_VERIFIED_FOR_EXTERNAL_CUSTODY","R21_SUPERVISOR_RESULT")
            packet=supervisor.request(cipher)
        else:
            value=supervisor.serve(capture,head,LOCK,sys.stdin.fileno(),
                lambda offered:write_all(sys.stdout.fileno(),offered,time.monotonic()+30),reconstruct=reconstruct)
            req(value==supervisor_result(reconstruct),"R6_SUPERVISOR_RESULT")
        old["prior_absent"](owned=LOCK)
    finally:
        if code.is_dir() and not code.is_symlink():
            for p in code.iterdir():
                req(p.name in file_scope(reconstruct) and p.is_file() and not p.is_symlink(),"R6_STAGE_DRIFT");p.unlink()
            code.rmdir()
        LOCK.rmdir()
    old["prior_absent"]();write_all(sys.stdout.fileno(),receipt(reconstruct),time.monotonic()+30)
    if exporting:
        req(packet is not None,"R21_EXPORT_MISSING")
        write_all(sys.stdout.fileno(),packet,time.monotonic()+300)

def ssh_argv(old,dest,files,capture,head,digest,*,reconstruct=False):
    dest=str(ipaddress.IPv4Address(dest))
    old["custody"](old["KEY"],{0o400,0o600});old["custody"](old["KNOWN"],{0o400,0o600,0o644})
    rc,_=old["bounded"](["/usr/bin/ssh-keygen","-F",dest,"-f",str(old["KNOWN"])],limit=16384,timeout=10)
    req(rc==0,"R6_KNOWN_HOST")
    command="sudo -n /usr/bin/python3 -I -B -u -c "+shlex.quote(files[SELF].decode("utf-8"))+(" "+stage_arg("remote",reconstruct)+" ")+capture+" "+head+" "+digest
    return ["/usr/bin/ssh","-F","/dev/null","-T","-o","StrictHostKeyChecking=yes",
        "-o","UserKnownHostsFile="+str(old["KNOWN"]),"-o","GlobalKnownHostsFile=/dev/null",
        "-o","IdentitiesOnly=yes","-o","PreferredAuthentications=publickey",
        "-o","PasswordAuthentication=no","-o","KbdInteractiveAuthentication=no",
        "-o","ClearAllForwardings=yes","-o","ForwardAgent=no","-o","ForwardX11=no",
        "-o","ConnectTimeout=12","-o","ServerAliveInterval=10","-o","ServerAliveCountMax=3",
        "-i",str(old["KEY"]),"ubuntu@"+dest,command]
def debian(capture,head,digest,*,reconstruct=False):
    heads(capture,head)
    if mode(reconstruct)=="retained":req(capture==head,"R21_RETAINED_HEAD")
    if mode(reconstruct)=="export":req(capture==RECONSTRUCTION_CAPTURE,"R19_CAPTURE")
    req(not sys.stdin.isatty() and not sys.stdout.isatty() and Path(sys.executable).resolve()==Path(DEBIAN).resolve(),"R6_DEBIAN_ENV")
    d=json.loads(read_initial(sys.stdin.fileno()).decode("ascii"),object_pairs_hook=unique)
    exporting=mode(reconstruct)=="export"
    req(type(d) is dict and set(d)==({"audit","bundle","return_spec"} if exporting else {"audit","bundle"}),"R6_DEBIAN_FIELDS")
    return_raw=unb64(d["return_spec"],256) if exporting else None
    if exporting:export_spec(return_raw,head)
    raw=unb64(d["bundle"],MAX_BUNDLE);files=decode_bundle(raw,head,digest,reconstruct=reconstruct);old=old_module(files)
    audit=old["load_verified"](unb64(d["audit"],256*1024),old["AUDIT_SHA"],"verified_oci_locator","verified_audit.py")
    attempts=[];completed=[];failed=[]
    def once(dest):
        req(not attempts,"R6_SSH_REPEAT");attempts.append(True)
        try:
            completed.append(relay(ssh_argv(old,dest,files,capture,head,digest,reconstruct=reconstruct),raw,capture,head,sys.stdin.fileno(),sys.__stdout__.fileno(),reconstruct=reconstruct,return_raw=return_raw))
        except Exception as exc:
            failed.append(safe_reason(exc))
            raise
        return 0
    audit["ssh_audit"]=once;audit["https_status"]=lambda *a,**kw:None
    with open(os.devnull,"w") as sink,contextlib.redirect_stdout(sink):
        try:rc=audit["debian"]()
        except SystemExit as e:rc=e.code
        except Exception:
            if failed:raise Blocked(failed[0]) from None
            raise
    if failed:raise Blocked(failed[0])
    req(rc in (None,0) and attempts==[True] and len(completed)==1,"R6_DEBIAN_RESULT")
    if exporting:
        req(type(completed[0]) is tuple and completed[0][0]==receipt(reconstruct),"R21_DEBIAN_RESULT")
    else:req(completed==[receipt(reconstruct)],"R6_DEBIAN_RESULT")
    write_all(sys.stdout.fileno(),receipt(reconstruct),time.monotonic()+30)
    if exporting:write_all(sys.stdout.fileno(),completed[0][1],time.monotonic()+300)

def native(capture,head,name,*,reconstruct=False,reference_name=None):
    retained=mode(reconstruct)=="retained"
    if retained:req(capture==head and reference_name is not None,"R21_RETAINED_HEAD")
    elif mode(reconstruct)!="restore":req(capture==RECONSTRUCTION_CAPTURE,"R19_CAPTURE")
    if not retained:req(reference_name is None,"R21_REFERENCE_SCOPE")
    heads(capture,head);sys.path.insert(0,str(ROOT/"backend/scripts"))
    import frfinance_m18_15_f3b4_backup as b
    import frfinance_m18_15_f3b4_r1 as transfer
    import frfinance_m18_15_f3b4_r5 as supervisor
    import frfinance_m18_15_f3b3c_delivery as old
    import getpass,warnings
    cap=b.cap;cap.preflight(head)
    def git(*args):
        return subprocess.check_output([str(cap.PREFIX/"bin/git"),"-C",str(ROOT),*args],stderr=subprocess.DEVNULL,timeout=20)
    req(git("cat-file","-t",capture)==b"commit\n","R6_CAPTURE_COMMIT")
    git("merge-base","--is-ancestor",capture,head)
    def source():
        cap.preflight(head);files={}
        for n in file_scope(reconstruct):
            p=ROOT/"backend/scripts"/n;v=git("show",head+":backend/scripts/"+n)
            req(p.resolve(strict=True)==p and p.is_file() and p.read_bytes()==v and len(v)<=256*1024,"R6_SOURCE_DRIFT");files[n]=v
        return files
    files=source();raw=bundle(head,files,reconstruct=reconstruct);digest=sha(raw);decode_bundle(raw,head,digest,reconstruct=reconstruct);old_module(files)
    review=mode(reconstruct)=="review"
    directory=cap.HOME/".local/share/fr-finance/dev-backups"
    cipher=None if review else transfer.private_cipher(directory,name,protected=retained)
    reference_cipher=transfer.private_cipher(directory,reference_name) if retained else None
    _,audit=old.downloaded("FR_Finance_Auditoria_OCI_Readonly",old.AUDIT_SHA);network=old.network_helper()
    approval={"restore":APPROVAL,"reconstruction":RECONSTRUCTION_APPROVAL,"protected":PROTECTED_APPROVAL,"review":REVIEW_APPROVAL,"export":EXPORT_APPROVAL,"retained":RETAINED_APPROVAL}[mode(reconstruct)]
    req(input("Confirme a autorizacao: "+approval+"\n").strip()==approval,"R6_CONFIRMATION")
    if review:
        old.recover(network)
        req(source()==files,"R6_LOCAL_DRIFT")
        envelope=canonical({"audit":b64(audit),"bundle":b64(raw)})
        argv=["proot-distro","login","debian","--",DEBIAN,"-I","-B","-u","-c",files[SELF].decode("utf-8"),stage_arg("debian",reconstruct),capture,head,digest]
        with process(argv) as child:
            write_all(child.stdin.fileno(),initial(envelope),time.monotonic()+60)
            child.stdin.close()
            result(child,reconstruct=reconstruct)
        req(source()==files,"R6_POST_LOCAL_DRIFT")
        print(REVIEW_RECEIPT.decode("ascii").strip())
        print("F3B4_R20_REVIEW_DB_CONNECTIONS=NONE")
        print("F3B4_R20_REVIEW_DB_WRITES=NONE")
        print("F3B4_R20_REVIEW_RESTORE=NOT_EXECUTED")
        print("F3B4_R6_PRODUCTION=BLOCKED")
        return
    exporting=mode(reconstruct)=="export"
    if exporting or retained:
        import frfinance_m18_15_f3b4_r21 as export
    if exporting:
        req(os.access(cap.PREFIX/"bin/age-keygen",os.X_OK),"R21_KEYGEN_UNAVAILABLE")
        b.publication_preflight(directory)
    env={"HOME":str(cap.HOME),"PATH":str(cap.PREFIX/"bin"),"LC_ALL":"C","PGPASSFILE":"/dev/null",
        "PGCONNECT_TIMEOUT":"5","PGOPTIONS":"-c default_transaction_read_only=on -c lock_timeout=5000 -c statement_timeout=120000"}
    age=str(cap.PREFIX/"bin/age");psql=str(cap.PREFIX/"bin/psql")
    ver=b.checked([psql,"--version"],env=env,limit=256,reason="R6_PG_VERSION").decode("ascii").strip()
    req(re.fullmatch(r"psql \(PostgreSQL\) 18(?:\.[0-9]+)?(?: .*)?",ver),"R6_PG18")
    plain=b.decrypt(age,cipher,[],env,local_tty=True);_,protected_report=b.unframe(plain,capture)
    reference_plain=plain;reference_head=capture
    if retained:
        print("R21_R7A_REFERENCE_PASSPHRASE=ENTER_LOCALLY",flush=True)
        reference_head=RECONSTRUCTION_CAPTURE
        reference_plain=b.decrypt(age,reference_cipher,[],env,local_tty=True)
        _,reference_report=b.unframe(reference_plain,reference_head)
        export.content(reference_report,protected_report)
    with warnings.catch_warnings():
        warnings.simplefilter("error",getpass.GetPassWarning);pw=getpass.getpass("Senha PostgreSQL local (oculta): ")
    req(bool(pw),"R6_PASSWORD");env["PGPASSWORD"]=pw
    cmd=[psql,"-X","-w","-qAt","-v","ON_ERROR_STOP=1","-h","127.0.0.1","-p","5433","-U","frc_ai_owner","-d",b.SOURCE]
    try:
        for _ in range(2):
            req(not any(transfer.reuse_differences(reference_plain,reference_head,b.report(cmd,"termux",env)).values()),"R6_BACKUP_NOT_CURRENT")
    finally:env.pop("PGPASSWORD",None);del pw
    def files_preserved():
        return (transfer.private_cipher(directory,name,protected=retained)==cipher
            and (not retained or transfer.private_cipher(directory,reference_name)==reference_cipher))
    old.recover(network)
    req(source()==files and files_preserved(),"R6_LOCAL_DRIFT")
    with (export.local_return(directory,head,env) if exporting else contextlib.nullcontext((None,None))) as (identity,spec):
        envelope_fields={"audit":b64(audit),"bundle":b64(raw)}
        if exporting:
            return_raw=(" ".join(spec)+"\n").encode("ascii")
            export_spec(return_raw,head)
            envelope_fields["return_spec"]=b64(return_raw)
        envelope=canonical(envelope_fields)
        argv=["proot-distro","login","debian","--",DEBIAN,"-I","-B","-u","-c",files[SELF].decode("utf-8"),stage_arg("debian",reconstruct),capture,head,digest]
        print("F3B4_R6_DISPATCH=START_NO_RETRY",flush=True)
        try:
            with process(argv) as child:
                write_all(child.stdin.fileno(),initial(envelope),time.monotonic()+60)
                offered,nonce,recipient=read_offer(child.stdout.fileno(),capture,head)
                req(supervisor.parse_offer(offered,capture,head)==(nonce,recipient),"R6_OFFER_PARSE")
                if exporting:req(nonce==export_challenge(spec,recipient),"R21_RETURN_BINDING")
                print("F3B4_R6_AUTHENTICATED_OFFER=PASS",flush=True)
                packet=supervisor.request(transfer.seal(age,plain,capture,head,nonce,recipient,env))
                write_all(child.stdin.fileno(),packet,time.monotonic()+300);child.stdin.close()
                print("F3B4_R6_ENCRYPTED_PACKET=DISPATCHED",flush=True)
                received=result(child,reconstruct=reconstruct)
        except BaseException:
            print("F3B4_R6_REMOTE_STATE=UNCONFIRMED_REVIEW_NO_RETRY",flush=True);raise
        req(source()==files and files_preserved(),"R6_POST_LOCAL_DRIFT")
        if exporting:
            _,source_report=b.unframe(plain,capture)
            returned,_=supervisor.decode_request(received[1])
            protected=export.unwrap(age,returned,identity,spec,env,source_report)
            new_name=export.retain_local(directory,age,protected,spec,env)
            print("R21_EXTERNAL_BACKUP="+new_name)
            print("R21_EXTERNAL_CUSTODY=0600_ENCRYPTED_READBACK_PASS")
            print("R21_EXTERNAL_RESTORE=NOT_EXECUTED")
    print(receipt(reconstruct).decode("ascii").strip())
    print("F3B4_R6_BACKUP_FRESHNESS=COMPARED_BEFORE_DISPATCH_NOT_WRITE_FREEZE")
    print("F3B4_R6_DATABASE_AUTHORITY=TERMUX_UNCHANGED")
    print("F3B4_R6_PRODUCTION=BLOCKED")

def main(args):
    resource.setrlimit(resource.RLIMIT_CORE,(0,0));os.umask(0o077)
    if len(args)==4 and args[0]=="--remote":remote(*args[1:])
    elif len(args)==4 and args[0]=="--debian":debian(*args[1:])
    elif len(args)==4 and args[0]=="--native-existing-backup":native(*args[1:])
    elif len(args)==4 and args[0]=="--remote-reconstruction":remote(*args[1:],reconstruct=True)
    elif len(args)==4 and args[0]=="--debian-reconstruction":debian(*args[1:],reconstruct=True)
    elif len(args)==4 and args[0]=="--native-reconstruction":native(*args[1:],reconstruct=True)
    elif len(args)==4 and args[0]=="--remote-protected":remote(*args[1:],reconstruct="protected")
    elif len(args)==4 and args[0]=="--debian-protected":debian(*args[1:],reconstruct="protected")
    elif len(args)==4 and args[0]=="--native-protected":native(*args[1:],reconstruct="protected")
    elif len(args)==4 and args[0]=="--remote-review":remote(*args[1:],reconstruct="review")
    elif len(args)==4 and args[0]=="--debian-review":debian(*args[1:],reconstruct="review")
    elif len(args)==2 and args[0]=="--native-review":native(RECONSTRUCTION_CAPTURE,args[1],None,reconstruct="review")
    elif len(args)==4 and args[0]=="--remote-export":remote(*args[1:],reconstruct="export")
    elif len(args)==4 and args[0]=="--debian-export":debian(*args[1:],reconstruct="export")
    elif len(args)==4 and args[0]=="--native-export":native(*args[1:],reconstruct="export")
    elif len(args)==4 and args[0]=="--remote-retained":remote(*args[1:],reconstruct="retained")
    elif len(args)==4 and args[0]=="--debian-retained":debian(*args[1:],reconstruct="retained")
    elif len(args)==5 and args[0]=="--native-retained":native(*args[1:4],reconstruct="retained",reference_name=args[4])
    else:raise Blocked("R6_MODE")
if __name__=="__main__":
    try:main(sys.argv[1:])
    except BaseException as exc:
        if len(sys.argv)>1 and sys.argv[1].startswith(("--remote","--debian")):
            try:write_all(sys.__stdout__.fileno(),failure(exc),time.monotonic()+5)
            except BaseException:pass
        else:print("F3B4_R6_REASON="+safe_reason(exc),file=sys.stderr)
        sys.exit(1)
