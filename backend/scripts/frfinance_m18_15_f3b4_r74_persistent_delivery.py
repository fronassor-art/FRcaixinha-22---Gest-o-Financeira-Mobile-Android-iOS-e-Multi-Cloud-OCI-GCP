#!/usr/bin/env python3
"""R74: authenticated operator/OCI transport for the persistent E6 candidate.

Only the existing SSH route and root maintenance staging are used. Debian
relays encrypted payloads, not database passwords or plaintext archives.
The SSH relay is trusted for control-message integrity, not an independent
end-to-end attestation. Review cannot apply. Apply requires a separate
operator-approved exact plan and live read-only source checks.
No cutover, network change, host service start, retry or automatic rollback.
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
import secrets
import select
import shlex
import stat
import struct
import subprocess
import sys
import tempfile
import time

SELF="frfinance_m18_15_f3b4_r74_persistent_delivery.py"
STEM="frfinance_m18_15_"
R73=STEM+"f3b4_r73_oracle_persistent.py"
R69=STEM+"f3b4_r69_persistent_review.py"
R59=STEM+"f3d_r59_source_executor.py"
ROOT=Path("/data/data/com.termux/files/home/fr-finance")
PREFIX=ROOT.parent.parent/"usr"
LOCK=Path("/run/frfinance-f3b3b-f3b4-lock")
DEBIAN="/root/.venvs/oci-cli/bin/python"
BASE="a9e9af1ef2bc9d8902623df56de923d4ae18cb4f"
REVIEW_HEAD="8d313ff8baa979df5215870411f4a48702af1f28"
ROLES=("reference","protected","fresh","physical")
WINDOW="AUTORIZO_JANELA_COOPERATIVA_E6_SEM_STARTS_EXTERNOS"
REVIEW_TOKEN="AUTORIZO_R74_REVISAO_SSH_E_LEITURA_TERMUX_SEM_ESCRITA"
APPLY_TOKEN="AUTORIZO_R72_RESTAURAR_CANDIDATO_E6_SEM_CUTOVER"
MAX_BUNDLE=4*1024*1024
MAX_CIPHER=68*1024*1024
MAX_FRESH=3*1024*1024
MAX_CTL=16384
MAX_READS=12
ENV={"PATH":"/usr/bin:/bin","LC_ALL":"C"}
PINS={
  "frfinance_m18_15_f1_supervisor.py": "04369742b5c33b0282886d2a314f780ee351e15e",
  "frfinance_m18_15_f2_fastapi_transport_ci.py": "58e95756ec2dc812436cc18027a8983373bc85be",
  "frfinance_m18_15_f2b_mount_rollback.py": "544a6918575d83572280500dc5e3552b26f9b977",
  "frfinance_m18_15_f2b_oracle_preflight.py": "5535882fd865ff012bab66743493238d762b1fc5",
  "frfinance_m18_15_f2b_oracle_reconcile.py": "eca8c9c5e1e3eadd29898e1548661349ef6a1fc3",
  "frfinance_m18_15_f2b_oracle_trial.py": "540330432a171dd15aa0fd3e8693d46e5a9a13f8",
  "frfinance_m18_15_f2b_private_rollback.py": "d2bff4ac5fc3c5b69129fd1c8fcfd1b87fb81786",
  "frfinance_m18_15_f2b_readonly_supervisor.py": "7ba9c4e1639610862dd811630f7deaf4f03a914d",
  "frfinance_m18_15_f2b_runtime_pins.json": "6d2714b9723a8792d06599f9ef91f97fc534240e",
  "frfinance_m18_15_f3b2_semantic_review.py": "d1b8f2be7085a8f652b1b8dfa12852eab0c2b52f",
  "frfinance_m18_15_f3b3a_catalog_capture.py": "601e262fae5150a1c5aed2a445a41aed839614ca",
  "frfinance_m18_15_f3b3b_catalog_compare.py": "35897898531f31f3c891730b7f71630a531e782d",
  "frfinance_m18_15_f3b3c_catalog_diagnosis.py": "ba66f1d77f9c25aaa4e839059ff388605e607702",
  "frfinance_m18_15_f3b3c_delivery.py": "67a0d4f2adc0249ebbf420eaa40436deac827215",
  "frfinance_m18_15_f3b3c_operational.py": "5b53b005340ea3d4149a3b48414f495607a7fd97",
  "frfinance_m18_15_f3b4_backup.py": "2071a451a931c637fd69f132d97160694f1a17ae",
  "frfinance_m18_15_f3b4_r1.py": "ad47053f206c90d4ef3aa33a2365ecacde1bd2ca",
  "frfinance_m18_15_f3b4_r10.py": "8dfc9da99252347490392a8cc5af16fbdc630d72",
  "frfinance_m18_15_f3b4_r12.py": "562bf155706ee57dfcd0d7ab0a0fcc140bc7d5bd",
  "frfinance_m18_15_f3b4_r13.py": "577733445517f38fc6784225fd68fe7725faae91",
  "frfinance_m18_15_f3b4_r14.py": "0e45edb4bf8a93f2b9f10169b97460a9516844e0",
  "frfinance_m18_15_f3b4_r15.py": "5315c47328cf3e0d6c5c1ce9c9e03d69bdee39d5",
  "frfinance_m18_15_f3b4_r16_catalog.py": "5296ce34569492b2f50e9cfc8646bf37d228aded",
  "frfinance_m18_15_f3b4_r19.py": "f5ec8bf27c4184efa528702debfb3018aff04666",
  "frfinance_m18_15_f3b4_r2.py": "150f59882eafc57e9e282e89492e91cfd26dae62",
  "frfinance_m18_15_f3b4_r20.py": "56fb32271e4be12d9c110cd16dbd3e87f74c8e10",
  "frfinance_m18_15_f3b4_r21.py": "f66756da3897d678e26a5d56dbc72bfa9676af5a",
  "frfinance_m18_15_f3b4_r3.py": "7e20dcc88b4faf4344c61d8c9116d754fe37bdf3",
  "frfinance_m18_15_f3b4_r5.py": "79ede5b32f226e0f84485b86c961e6cc7fa97c36",
  "frfinance_m18_15_f3b4_r6.py": "bda61aba1d8de81b0ed3f28aab43a8923a7d5b6b",
  "frfinance_m18_15_f3b4_r63_fresh_compose.py": "33b49d1464f2df6480ffd182da56a35299aadf4d",
  "frfinance_m18_15_f3b4_r65_transport_contract.py": "5bbe9a74ca708e550c44dc8411597eb4ebc5c38b",
  "frfinance_m18_15_f3b4_r66_encrypted_session.py": "68cd704873b2d1bd1a45625e82332f576fdd89b6",
  "frfinance_m18_15_f3b4_r67_supervisor.py": "577efc89bd52eda5fbfc2b93be3ecc9774e89887",
  "frfinance_m18_15_f3b4_r9.py": "5d56c39249a1852e13f36761b816a27539c409cb",
  "frfinance_m18_15_private_https_ci.py": "97a40e5b3bb765e32fe0b03a78d619b1ad67ff25",
  "frfinance_m18_15_f3_deployment_trial.py": "d40f330f4e2cdaae5808a2baa366dd0d6868f8b6",
  "frfinance_m18_15_f3d_source_install.py": "98e2251a94bcf2718c049eefb23b8eabe3356eca",
  "frfinance_m18_15_f3_review.py": "7130a46f8ee167933466f07e1871574f62834f72",
  "frfinance_m18_15_f3d_r27_supervisor.py": "2841b1ae812cda5350da7b6d6efbe83a0233c5f2",
  "frfinance_m18_15_f3d_r41_review_binding.py": "e7db39c27e0187138f5a1030e7950b0c558f4fbe",
  "frfinance_m18_15_f3b4_r58_bound_restore.py": "0009f432abc61503b423dc15d073684409632df8",
  "deploy-database.py": "9e65b85f54c71529b715bd2bcc5f6d8e8c64c687",
  "deploy-dependencies.py": "b7bbf6c7f0bdfd2e4062f641fea8b01c5778539c",
  "deploy-auth.py": "3ee6a0386880760d65465df598d91193094e354d",
  "deploy-runtime-role.py": "06b05916037a622a3ae69ba0099bfb1d2a5e725c",
  "frfinance_m18_15_f3b4_r69_persistent_review.py": "cc35142f0336a7cf243c1bb503b25eec10e37602",
  "frfinance_m18_15_f3b4_r70_physical_backup.py": "0161ce90060eb20b5c5b4b1e7d0c65a84c0eb211",
  "frfinance_m18_15_f3b4_r71_restore_plan.py": "1281f927235c374fade1611f99ec17a08b705458",
  "frfinance_m18_15_f3b4_r72_persistent_executor.py": "4afd28feaab790e05f2b0efca0ab822d6f53fbaf",
  "frfinance_m18_15_f3b4_r68_delivery.py": "6d6cb7af534841c5941c937137c5b01e975b1356",
  "frfinance_m18_15_f3d_r59_source_executor.py": "9f7b5b733080798788a30bb1af5a7687472f2549",
  "frfinance_m18_15_f3b4_r73_oracle_persistent.py": "e8f3ee0b6639cae424fe77f770b6d158933f21ca"
}
PAYLOAD={
  "deploy-database.py": "backend/app/database.py",
  "deploy-dependencies.py": "backend/app/dependencies.py",
  "deploy-auth.py": "backend/app/routers/auth.py",
  "deploy-runtime-role.py": "backend/app/runtime_role_boundary.py"
}

class Blocked(RuntimeError):pass
def req(ok,reason):
    if not ok:raise Blocked(reason)
def canonical(v):return json.dumps(v,sort_keys=True,separators=(",",":"),ensure_ascii=True,allow_nan=False).encode("ascii")
def sha(v):return hashlib.sha256(v).hexdigest()
def blob(v):return hashlib.sha1(("blob %d\0"%len(v)).encode()+v).hexdigest()
def pin(v,n=64):return type(v) is str and re.fullmatch("[0-9a-f]{%d}"%n,v) is not None and v!="0"*n
def unique(pairs):
    out={}
    for k,v in pairs:
        req(k not in out,"R74_DUPLICATE_KEY");out[k]=v
    return out
def parse(raw,limit=MAX_CTL):
    req(type(raw) is bytes and 0<len(raw)<=limit,"R74_JSON_LIMIT")
    value=json.loads(raw,object_pairs_hook=unique)
    req(canonical(value)==raw,"R74_CANONICAL")
    return value
def b64(v):return base64.b64encode(v).decode("ascii")
def unb64(v,limit):
    req(type(v) is str and len(v)<=4*((limit+2)//3),"R74_BASE64_LIMIT")
    raw=base64.b64decode(v,validate=True)
    req(0<len(raw)<=limit and b64(raw)==v,"R74_BASE64")
    return raw

def read_exact(fd,n,end):
    req(type(n) is int and 0<n<=MAX_CIPHER,"R74_READ_LIMIT")
    raw=bytearray()
    while len(raw)<n:
        left=end-time.monotonic()
        req(left>0 and bool(select.select([fd],[],[],left)[0]),"R74_TIMEOUT")
        chunk=os.read(fd,min(n-len(raw),65536))
        req(bool(chunk),"R74_EOF");raw.extend(chunk)
    return bytes(raw)
def write_all(fd,raw,end):
    req(type(raw) is bytes and 0<len(raw)<=MAX_CIPHER,"R74_WRITE_LIMIT")
    original=os.get_blocking(fd);os.set_blocking(fd,False)
    try:
        view=memoryview(raw)
        while view:
            left=end-time.monotonic()
            req(left>0 and bool(select.select([],[fd],[],left)[1]),"R74_TIMEOUT")
            try:n=os.write(fd,view[:65536])
            except BlockingIOError:continue
            req(n>0,"R74_WRITE");view=view[n:]
    finally:os.set_blocking(fd,original)
LIMITS={b"B":MAX_BUNDLE,b"O":MAX_CTL,b"D":MAX_CIPHER,b"F":MAX_CTL,b"f":MAX_FRESH,
        b"P":MAX_CTL,b"A":MAX_CTL,b"X":MAX_CTL,b"R":MAX_CTL,b"E":MAX_CTL}
def send(fd,tag,raw,timeout=120):
    req(tag in LIMITS and type(raw) is bytes and 0<len(raw)<=LIMITS[tag],"R74_RECORD")
    end=time.monotonic()+timeout
    write_all(fd,tag+struct.pack(">I",len(raw)),end);write_all(fd,raw,end)
def recv(fd,allowed,timeout=120):
    end=time.monotonic()+timeout
    header=read_exact(fd,5,end);tag=header[:1];n=struct.unpack(">I",header[1:])[0]
    req(tag in allowed and tag in LIMITS and 0<n<=LIMITS[tag],"R74_RECORD")
    return tag,read_exact(fd,n,end)
def eof(fd,timeout=30):
    req(bool(select.select([fd],[],[],timeout)[0]) and os.read(fd,1)==b"","R74_TRAILING")
def cipher(raw):
    req(type(raw) is bytes and raw.startswith(b"age-encryption.org/v1\n"),"R74_CIPHER")
    return raw
def binding(nonce,role):
    req(pin(nonce) and (role in ROLES or re.fullmatch(r"fresh-read:[1-9][0-9]?",role)),
        "R74_BINDING")
    return ("FRFINANCE_R74_V1 "+nonce+" "+role+"\n").encode("ascii")
def seal(b,age,nonce,role,raw,recipient,env):
    return cipher(b.encrypt(age,binding(nonce,role)+raw,["--recipient",recipient],env))
def open_cipher(b,age,nonce,role,raw,identity,env):
    value=b.decrypt(age,cipher(raw),["--identity",str(identity)],env)
    prefix=binding(nonce,role)
    req(value.startswith(prefix) and len(value)>len(prefix),"R74_CIPHER_BINDING")
    return value[len(prefix):]

def checked_files(files):
    req(type(files) is dict and set(files)==set(PINS),"R74_STAGE_SCOPE")
    req(all(type(raw) is bytes and 0<len(raw)<=256*1024 and blob(raw)==PINS[n]
        for n,raw in files.items()),"R74_STAGE_PIN")
    return files
def load(files,name):
    req(name in PINS and blob(files[name])==PINS[name],"R74_MODULE_PIN")
    ns={"__name__":"r74_verified_"+name[:-3],"__file__":name}
    exec(compile(files[name],name,"exec"),ns)
    return ns
def encode_bundle(head,files,source_bundle,reviewed,review_digest,mode,approved,window):
    req(pin(head,40) and pin(review_digest) and sha(canonical(reviewed))==review_digest,
        "R74_REVIEW_DIGEST")
    req(reviewed.get("head")==REVIEW_HEAD and reviewed.get("apply")=="NOT_AUTHORIZED"
        and reviewed.get("authority")=="TERMUX_UNCHANGED" and reviewed.get("production")=="BLOCKED",
        "R74_REVIEW_SCOPE")
    req((mode=="review" and approved=="-") or (mode=="apply" and pin(approved)),"R74_MODE")
    req(window==WINDOW,"R74_WINDOW")
    return canonical({"head":head,"files":{n:b64(v) for n,v in checked_files(files).items()},
        "source_bundle":b64(source_bundle),"reviewed":reviewed,"review_digest":review_digest,
        "mode":mode,"approved":approved,"window":window})
def decode_bundle(raw,head,digest):
    req(pin(head,40) and pin(digest) and sha(raw)==digest,"R74_BUNDLE_PIN")
    obj=parse(raw,MAX_BUNDLE)
    req(type(obj) is dict and set(obj)=={"head","files","source_bundle","reviewed","review_digest","mode","approved","window"}
        and obj["head"]==head and type(obj["files"]) is dict and set(obj["files"])==set(PINS),"R74_BUNDLE_SCOPE")
    files=checked_files({n:unb64(v,256*1024) for n,v in obj["files"].items()})
    source_bundle=unb64(obj["source_bundle"],1024*1024)
    req(encode_bundle(head,files,source_bundle,obj["reviewed"],obj["review_digest"],
        obj["mode"],obj["approved"],obj["window"])==raw,"R74_BUNDLE_CANONICAL")
    return files,source_bundle,obj

def plan_message(core,plan,reviewed,review_digest,head,code_pin,nonce,mode,approved):
    req(type(plan) is dict and plan==core.apply_plan(reviewed,review_digest,head,code_pin,plan["host"]),
        "R74_PLAN_BINDING")
    digest=sha(canonical(plan))
    req(mode=="review" or digest==approved,"R74_APPROVED_PLAN_DRIFT")
    return {"nonce":nonce,"plan":plan,"digest":digest}
def decision(obj,nonce,digest,mode,approved):
    req(type(obj) is dict and set(obj)=={"nonce","digest","token"} and obj["nonce"]==nonce
        and obj["digest"]==digest,"R74_DECISION_BINDING")
    if mode=="review":
        req(obj["token"]=="REVIEW_ONLY" and approved=="-","R74_REVIEW_CANNOT_APPLY")
        return False
    req(mode=="apply" and digest==approved and obj["token"]==APPLY_TOKEN+":"+digest,
        "R74_APPLY_APPROVAL")
    return True
def validate_receipt(obj,nonce,digest,mode):
    base={"nonce":nonce,"plan_sha256":digest,"authority":"TERMUX_UNCHANGED","production":"BLOCKED"}
    req(type(obj) is dict and all(obj.get(k)==v for k,v in base.items()),"R74_RECEIPT_BINDING")
    if mode=="review":
        req(obj=={**base,"result":"REVIEW_ONLY_NO_WRITE"},"R74_REVIEW_RECEIPT")
    else:
        req(set(obj)==set(base)|{"result","candidate_entries","candidate_manifest","original","source"}
            and obj["result"]=="PERSISTENT_CANDIDATE_VERIFIED_NOT_PROMOTED"
            and type(obj["candidate_entries"]) is int and obj["candidate_entries"]>0
            and pin(obj["candidate_manifest"]) and obj["original"]=="UNCHANGED"
            and obj["source"]=="TERMUX_RECHECKED_NOT_FREEZE","R74_APPLY_RECEIPT")
    return obj

@contextlib.contextmanager
def process(argv):
    p=subprocess.Popen(argv,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,bufsize=0)
    try:yield p
    finally:
        if not p.stdin.closed:p.stdin.close()
        if p.poll() is None:
            try:p.wait(timeout=20)
            except subprocess.TimeoutExpired:
                p.terminate()
                try:p.wait(timeout=15)
                except subprocess.TimeoutExpired:p.kill();p.wait(timeout=15)
        p.stdout.close()

def reads_required(mode):
    req(mode in ("review","apply"),"R74_MODE")
    return 4 if mode=="review" else 8

def relay(argv,raw,fd,out,mode):
    """Relay only fixed protocol records; cannot replace reports with PASS."""
    with process(argv) as p:
        si=p.stdin.fileno();so=p.stdout.fileno()
        send(si,b"B",raw)
        tag,v=recv(so,{b"O",b"E"},180)
        send(out,tag,v)
        req(tag==b"O","R74_REMOTE_FAILURE")
        for _ in ROLES:
            tag,v=recv(fd,{b"D"},360);send(si,tag,cipher(v),360)
        seen=False;count=0
        while True:
            tag,v=recv(so,{b"F",b"P",b"R",b"E"},1200)
            if tag==b"E":
                send(out,tag,v);raise Blocked("R74_REMOTE_FAILURE")
            if tag==b"F":
                count+=1;req(count<=MAX_READS,"R74_FRESH_COUNT")
                send(out,tag,v);_,reply=recv(fd,{b"f"},420);send(si,b"f",cipher(reply))
            elif tag==b"P":
                req(not seen and count==2,"R74_PLAN_SEQUENCE");seen=True
                send(out,tag,v);expected=b"X" if mode=="review" else b"A"
                tag,reply=recv(fd,{expected},300);send(si,tag,reply)
            else:
                req(seen and count==reads_required(mode),"R74_PREMATURE_RECEIPT")
                p.stdin.close();eof(so);req(p.wait(timeout=30)==0,"R74_SSH_EXIT")
                send(out,b"R",v);return

def debian(head,digest,bootstrap_pin):
    req(Path(sys.executable).resolve()==Path(DEBIAN).resolve()
        and not sys.stdin.isatty() and not sys.stdout.isatty(),"R74_DEBIAN_ENV")
    fd=sys.stdin.fileno();out=sys.stdout.fileno()
    _,raw=recv(fd,{b"B"})
    env=parse(raw,MAX_BUNDLE)
    req(type(env) is dict and set(env)=={"audit","bundle","bootstrap"},"R74_ENVELOPE")
    bundle=unb64(env["bundle"],MAX_BUNDLE)
    bootstrap=unb64(env["bootstrap"],256*1024)
    req(pin(bootstrap_pin) and sha(bootstrap)==bootstrap_pin,"R74_BOOTSTRAP")
    files,_,obj=decode_bundle(bundle,head,digest)
    old=load(files,STEM+"f3b3c_delivery.py")
    audit=old["load_verified"](unb64(env["audit"],256*1024),old["AUDIT_SHA"],
        "r74_locator","verified_audit.py")
    attempts=[];results=[];failures=[]
    def once(dest):
        try:
            req(not attempts,"R74_NO_RETRY");attempts.append(True)
            dest=str(ipaddress.IPv4Address(dest))
            old["custody"](old["KEY"],{0o400,0o600});old["custody"](old["KNOWN"],{0o400,0o600,0o644})
            rc,_=old["bounded"](["/usr/bin/ssh-keygen","-F",dest,"-f",str(old["KNOWN"])],limit=16384,timeout=10)
            req(rc==0,"R74_KNOWN_HOST")
            cmd="sudo -n /usr/bin/python3 -I -B -u -c "+shlex.quote(bootstrap.decode())+" --remote "+head+" "+digest
            argv=["/usr/bin/ssh","-F","/dev/null","-T","-o","StrictHostKeyChecking=yes",
                "-o","UserKnownHostsFile="+str(old["KNOWN"]),"-o","GlobalKnownHostsFile=/dev/null",
                "-o","IdentitiesOnly=yes","-o","PreferredAuthentications=publickey","-o","PasswordAuthentication=no",
                "-o","KbdInteractiveAuthentication=no","-o","ClearAllForwardings=yes","-o","ForwardAgent=no",
                "-o","ForwardX11=no","-o","ConnectTimeout=12","-o","ServerAliveInterval=10","-o","ServerAliveCountMax=3",
                "-i",str(old["KEY"]),"ubuntu@"+dest,cmd]
            relay(argv,bundle,fd,out,obj["mode"]);results.append(True);return 0
        except BaseException as exc:
            failures.append(reason(exc));raise
    audit["ssh_audit"]=once;audit["https_status"]=lambda *a,**kw:None
    with open(os.devnull,"w") as sink,contextlib.redirect_stdout(sink):
        try:rc=audit["debian"]()
        except SystemExit as exc:rc=exc.code
        except Exception:
            if failures:raise Blocked(failures[0]) from None
            raise
    req(not failures and rc in (None,0) and attempts==results==[True],"R74_DEBIAN_RESULT")

def remote(head,digest):
    req(os.geteuid()==0 and platform.machine()=="aarch64"
        and "VERSION_CODENAME=noble" in Path("/etc/os-release").read_text().splitlines()
        and not sys.stdin.isatty() and not sys.stdout.isatty(),"R74_REMOTE_ENV")
    fd=sys.stdin.fileno();out=sys.stdout.fileno()
    _,raw=recv(fd,{b"B"})
    files,source_bundle,obj=decode_bundle(raw,head,digest)
    old=load(files,STEM+"f3b3c_delivery.py")
    lock=load(files,STEM+"f3d_r27_supervisor.py")
    old["vm_identity"]();old["prior_absent"]()
    with lock["Exclusive"](LOCK) as guard:
        stage=LOCK/"code";stage.mkdir(mode=0o700)
        created=set()
        try:
            for n,value in files.items():
                path=stage/n
                with path.open("xb") as f:created.add(n);f.write(value)
                path.chmod(0o400);old["custody"](path,{0o400})
                req(path.read_bytes()==value,"R74_STAGE_READBACK")
            sys.path.insert(0,str(stage))
            import frfinance_m18_15_f3b4_r73_oracle_persistent as supervisor
            import frfinance_m18_15_f3b4_r69_persistent_review as review
            import frfinance_m18_15_f3b4_backup as b
            import frfinance_m18_15_f3b4_r5 as wire
            import frfinance_m18_15_f3b4_r65_transport_contract as contract
            _,source_files,evidence=review.bundle_parts(source_bundle,head,sha(source_bundle))
            reviewed=obj["reviewed"];record=evidence["record"];spec=record["remote"]["spec"]
            req(all(files[n]==v for n,v in source_files.items()),"R74_SOURCE_BUNDLE")
            nonce=secrets.token_hex(32)
            expected=contract.manifest(head,nonce,spec["captures"],spec["frame_sha256"])
            with tempfile.TemporaryDirectory(prefix="identity-r74-",dir=LOCK) as tmp:
                identity=Path(tmp)/"age.key"
                b.checked([wire.KEYGEN,"-o",str(identity)],env=ENV,limit=4096,reason="R74_KEYGEN")
                old["custody"](identity,{0o600})
                recipient=b.checked([wire.KEYGEN,"-y",str(identity)],env=ENV,limit=256,
                    reason="R74_RECIPIENT").decode("ascii").strip()
                send(out,b"O",wire.offer(spec["captures"]["reference"],head,nonce,recipient))
                frames={}
                for role in ROLES:
                    _,enc=recv(fd,{b"D"},360)
                    frames[role]=open_cipher(b,wire.AGE,nonce,role,enc,identity,ENV)
                physical_frame=frames.pop("physical")
                supervisor.packet.pack(frames,expected)
                counter=0
                def live():
                    nonlocal counter
                    guard.check();counter+=1;req(counter<=MAX_READS,"R74_FRESH_COUNT")
                    send(out,b"F",canonical({"nonce":nonce,"seq":counter}))
                    _,enc=recv(fd,{b"f"},420)
                    return open_cipher(b,wire.AGE,nonce,"fresh-read:"+str(counter),enc,identity,ENV)
                with contextlib.redirect_stdout(sys.stderr):
                    plan,state=supervisor.prepare(guard,source_files,evidence,reviewed,obj["review_digest"],head,
                        sha(files[R73]),record,evidence["receipt_sha256"],physical_frame,
                        reviewed["r70_cipher_sha256"],frames,REVIEW_HEAD,sha(files[STEM+"f3b4_r71_restore_plan.py"]),
                        obj["window"],live)
                    msg=plan_message(supervisor.core,plan,reviewed,obj["review_digest"],head,
                        sha(files[R73]),nonce,obj["mode"],obj["approved"])
                    send(out,b"P",canonical(msg))
                    tag,answer=recv(fd,{b"X" if obj["mode"]=="review" else b"A"},300)
                    apply=decision(parse(answer),nonce,msg["digest"],obj["mode"],obj["approved"])
                    if apply:
                        result=supervisor.execute_locked(plan,msg["digest"],APPLY_TOKEN+":"+msg["digest"],
                            reviewed,state,frames,expected)
                    else:
                        req(state.observe()==plan["host"],"R74_REVIEW_DRIFT")
                        result={"result":"REVIEW_ONLY_NO_WRITE","plan_sha256":msg["digest"],
                            "authority":"TERMUX_UNCHANGED","production":"BLOCKED"}
                    req(counter==reads_required(obj["mode"]),"R74_FRESH_COUNT")
                    receipt=validate_receipt({**result,"nonce":nonce},nonce,msg["digest"],obj["mode"])
            old["prior_absent"](owned=LOCK)
        finally:
            # If a child/workspace remains, retain the lock and stage for
            # operator inspection. Do not erase a foreign or ambiguous state.
            old["prior_absent"](owned=LOCK);guard.check()
            req({p.name for p in stage.iterdir()}==created,"R74_STAGE_DRIFT")
            for n in created:
                path=stage/n;old["custody"](path,{0o400})
                req(path.read_bytes()==files[n],"R74_STAGE_DRIFT")
                path.unlink()
            stage.rmdir()
    old["prior_absent"]()
    send(out,b"R",canonical(receipt))

def native_sources(head):
    req(Path.cwd()==ROOT and Path.home()==ROOT.parent and os.environ.get("PREFIX")==str(PREFIX)
        and os.geteuid()!=0 and sys.stdin.isatty() and pin(head,40),"R74_NATIVE_ENV")
    git=str(PREFIX/"bin/git")
    def cmd(*args):
        return subprocess.check_output([git,"-C",str(ROOT),*args],stderr=subprocess.DEVNULL,timeout=30)
    req(cmd("rev-parse","HEAD").decode().strip()==head and not cmd("status","--porcelain","--untracked-files=no"),
        "R74_SOURCE_HEAD")
    cmd("merge-base","--is-ancestor",BASE,head);cmd("merge-base","--is-ancestor",REVIEW_HEAD,head)
    files={}
    for n in sorted(set(PINS)|{SELF}):
        rel=PAYLOAD.get(n,"backend/scripts/"+n);path=ROOT/rel
        raw=cmd("show",head+":"+rel)
        req(path.resolve(strict=True)==path and path.is_file() and path.read_bytes()==raw
            and 0<len(raw)<=256*1024,"R74_SOURCE_FILE")
        files[n]=raw
    bootstrap=files.pop(SELF)
    return checked_files(files),bootstrap

def read_review_plan(review_digest,plan_json=None,*,stream=None):
    """Accept only the same canonical digest, never a changed plan.

    The optional CLI input contains review metadata, not credentials.
    Keep stdin as a TTY for every authorization and password prompt.
    """
    req(pin(review_digest),"R74_REVIEW_DIGEST")
    if plan_json is None:
        stream=sys.stdin if stream is None else stream
        print("Cole o JSON completo R71_PLAN (somente o JSON):",flush=True)
        for _ in range(4):
            line=stream.readline(MAX_CTL+len("R71_PLAN=")+2)
            req(line!="","R74_PLAN_INPUT_EOF")
            if line.strip():break
        else:raise Blocked("R74_PLAN_INPUT_EMPTY")
    else:
        req(type(plan_json) is str,"R74_PLAN_INPUT")
        line=plan_json
    req(len(line)<=MAX_CTL+len("R71_PLAN=")+2,"R74_JSON_LIMIT")
    line=line.strip()
    if line.startswith("R71_PLAN="):line=line[len("R71_PLAN="):]
    req(bool(line),"R74_PLAN_INPUT_EMPTY")
    try:raw=line.encode("ascii")
    except UnicodeEncodeError:raise Blocked("R74_PLAN_INPUT_ENCODING") from None
    reviewed=parse(raw)
    req(type(reviewed) is dict and sha(canonical(reviewed))==review_digest,"R74_REVIEW_DIGEST")
    return reviewed

def native(mode,head,reference,protected,fresh,receipt_name,receipt_pin,review_digest,approved,*,plan_json=None):
    import getpass,warnings
    files,bootstrap=native_sources(head)
    reviewed=read_review_plan(review_digest,plan_json)
    import frfinance_m18_15_f3b4_r69_persistent_review as review
    import frfinance_m18_15_f3b4_r70_physical_backup as physical
    import frfinance_m18_15_f3b4_r72_persistent_executor as core
    import frfinance_m18_15_f3b4_backup as b
    import frfinance_m18_15_f3b4_r1 as transfer
    import frfinance_m18_15_f3b4_r5 as wire
    def ready(head,review_code,source_bundle,audit,preserved,directory):
        _,_,evidence=review.bundle_parts(source_bundle,head,sha(source_bundle))
        record=evidence["record"];spec=record["remote"]["spec"]
        req(evidence["receipt_sha256"]==receipt_pin,"R74_RECEIPT")
        token=REVIEW_TOKEN if mode=="review" else APPLY_TOKEN+":"+approved
        req(input("Confirme a autorizacao: "+token+"\n").strip()==token,"R74_APPROVAL")
        window=input("Confirme a janela de manutencao: "+WINDOW+"\n").strip()
        bundle=encode_bundle(head,files,source_bundle,reviewed,review_digest,mode,approved,window)
        digest=sha(bundle)
        names=dict(zip(ROLES[:3],(reference,protected,fresh)))
        def logical(role):
            raw=transfer.private_cipher(directory,names[role],protected=role=="protected")
            req(sha(raw)==record["cipher_sha256"][role],"R74_LOGICAL_CIPHER")
            return raw
        def rollback():
            raw=physical.read_cipher(directory,physical.existing_name(reviewed["r69_plan_sha256"]),b)
            req(sha(raw)==reviewed["r70_cipher_sha256"],"R74_PHYSICAL_CIPHER")
            return raw
        env={"HOME":str(ROOT.parent),"PATH":str(PREFIX/"bin"),"LC_ALL":"C",
            "PGPASSFILE":"/dev/null","PGCONNECT_TIMEOUT":"5",
            "PGOPTIONS":"-c default_transaction_read_only=on -c lock_timeout=5000 -c statement_timeout=120000"}
        age=str(PREFIX/"bin/age");psql=str(PREFIX/"bin/psql")
        version=b.checked([psql,"--version"],env=env,limit=256,reason="R74_PG_VERSION").decode("ascii").strip()
        req(re.fullmatch(r"psql \(PostgreSQL\) 18(?:\.[0-9]+)?(?: .*)?",version),"R74_PG18")
        frames={}
        for role in ROLES:
            print("R74_"+role.upper()+"_PASSPHRASE=ENTER_LOCALLY",flush=True)
            frames[role]=b.decrypt(age,rollback() if role=="physical" else logical(role),[],env,local_tty=True)
            req(len(binding("a"*64,role))+len(frames[role])<=b.MAX_FRAME,"R74_FRAME_LIMIT")
        reports,_=core.validate_review(reviewed,review_digest,record=record,receipt_pin=receipt_pin,
            physical_frame=frames["physical"],physical_pin=reviewed["r70_cipher_sha256"],
            frames={k:frames[k] for k in ROLES[:3]},head=REVIEW_HEAD,
            code_pin=sha(files[STEM+"f3b4_r71_restore_plan.py"]),r70=physical)
        def custody():
            preserved();req(native_sources(head)==(files,bootstrap),"R74_LOCAL_DRIFT")
            rollback()
        custody()
        with warnings.catch_warnings():
            warnings.simplefilter("error",getpass.GetPassWarning)
            pw=getpass.getpass("Senha PostgreSQL local (oculta): ")
        req(bool(pw),"R74_PASSWORD")
        db_env={**env,"PGPASSWORD":pw};del pw
        cmd=[psql,"-X","-w","-qAt","-v","ON_ERROR_STOP=1","-h","127.0.0.1",
            "-p","5433","-U","frc_ai_owner","-d",b.SOURCE]
        def live():
            custody()
            raw=b.report(cmd,"termux",db_env)
            delta=b.compare(reports["fresh"],raw)
            req(set(delta)=={"context","catalog","data","sequences"} and
                all(type(v) is int and v==0 for v in delta.values()),"R74_FRESH_DRIFT")
            return raw
        try:
            live();live()
            envelope=canonical({"audit":b64(audit),"bundle":b64(bundle),"bootstrap":b64(bootstrap)})
            req(len(envelope)<=MAX_BUNDLE,"R74_ENVELOPE_LIMIT")
            argv=["proot-distro","login","debian","--",DEBIAN,"-I","-B","-u","-c",
                bootstrap.decode(),"--debian",head,digest,sha(bootstrap)]
            print("R74_DISPATCH=EXISTING_SSH_SINGLE_ATTEMPT",flush=True)
            with process(argv) as p:
                si=p.stdin.fileno();so=p.stdout.fileno()
                send(si,b"B",envelope)
                tag,v=recv(so,{b"O",b"E"},180)
                if tag==b"E":raise Blocked(remote_reason(v))
                nonce,recipient=wire.parse_offer(v,spec["captures"]["reference"],head)
                import frfinance_m18_15_f3b4_r65_transport_contract as contract
                import frfinance_m18_15_f3b4_r67_supervisor as packet
                packet.pack({k:frames[k] for k in ROLES[:3]},contract.manifest(head,nonce,spec["captures"],spec["frame_sha256"]))
                for role in ROLES:
                    send(si,b"D",seal(b,age,nonce,role,frames[role],recipient,env),360)
                count=0;msg=None
                while True:
                    tag,v=recv(so,{b"F",b"P",b"R",b"E"},1200)
                    if tag==b"E":raise Blocked(remote_reason(v))
                    if tag==b"F":
                        count+=1;req(count<=MAX_READS and parse(v)=={"nonce":nonce,"seq":count},
                            "R74_FRESH_CHALLENGE")
                        send(si,b"f",seal(b,age,nonce,"fresh-read:"+str(count),live(),recipient,env))
                    elif tag==b"P":
                        req(msg is None and count==2,"R74_PLAN_SEQUENCE")
                        value=parse(v)
                        msg=plan_message(core,value["plan"],reviewed,review_digest,head,sha(files[R73]),
                            nonce,mode,approved)
                        req(value==msg,"R74_PLAN_MESSAGE")
                        custody()
                        print("R74_APPLY_PLAN="+canonical(msg["plan"]).decode(),flush=True)
                        print("R74_APPLY_PLAN_SHA256="+msg["digest"],flush=True)
                        send(si,b"X" if mode=="review" else b"A",canonical({"nonce":nonce,
                            "digest":msg["digest"],"token":"REVIEW_ONLY" if mode=="review" else token}))
                    else:
                        req(msg is not None and count==reads_required(mode),"R74_RECEIPT_SEQUENCE")
                        result=validate_receipt(parse(v),nonce,msg["digest"],mode)
                        p.stdin.close();eof(so);req(p.wait(timeout=30)==0,"R74_DEBIAN_EXIT")
                        break
            live();live();custody()
        except BaseException:
            print("R74_REMOTE_STATE=UNCONFIRMED_NO_RETRY",flush=True);raise
        finally:db_env.pop("PGPASSWORD",None)
        print("R74_PHASE="+("REVIEW_ONLY" if mode=="review" else "PERSISTENT_CANDIDATE_VERIFIED"))
        print("R74_RECEIPT="+canonical(result).decode())
        print("R74_FRESHNESS=PRE_POST_MATCH_NOT_WRITE_FREEZE")
        print("R74_CUSTODY=UNCHANGED")
        print("R74_DATABASE_AUTHORITY=TERMUX_UNCHANGED\nR74_PRODUCTION=BLOCKED")
        if mode=="review":print("R74_DB_WRITES=NONE\nR74_SERVICE_STARTS=NONE\nR74_APPLY=NOT_AUTHORIZED")
    review.native(head,reference,protected,fresh,receipt_name,receipt_pin,on_ready=ready)

def remote_reason(raw):
    value=parse(raw)
    req(type(value) is dict and set(value)=={"reason"} and reason(Blocked(value["reason"]))==value["reason"],"R74_FAILURE_FRAME")
    return value["reason"]
def reason(exc):
    v=str(exc)
    return v if re.fullmatch(r"(?:R74|R73|R72|R71|R70|R69|R68|R63|R59|R27|R3|R5|R6|R8|F2B)_[A-Z0-9_]{1,80}",v) else "R74_FAILED"
def main(args):
    resource.setrlimit(resource.RLIMIT_CORE,(0,0));os.umask(0o077)
    if len(args)==10 and args[0]=="--native-review" and args[-2]=="--plan-json":
        native("review",*args[1:-2],"-",plan_json=args[-1])
    elif len(args)==11 and args[0]=="--native-apply" and args[-2]=="--plan-json":
        native("apply",*args[1:-2],plan_json=args[-1])
    elif len(args)==8 and args[0]=="--native-review":native("review",*args[1:],"-")
    elif len(args)==9 and args[0]=="--native-apply":native("apply",*args[1:])
    elif len(args)==4 and args[0]=="--debian":debian(*args[1:])
    elif len(args)==3 and args[0]=="--remote":remote(*args[1:])
    else:raise Blocked("R74_MODE")
if __name__=="__main__":
    try:main(sys.argv[1:])
    except BaseException as exc:
        code=reason(exc)
        if sys.argv[1:2] in (["--remote"],["--debian"]):
            try:send(sys.stdout.fileno(),b"E",canonical({"reason":code}),10)
            except Exception:pass
        print("R74_REASON="+code,file=sys.stderr,flush=True);sys.exit(1)
