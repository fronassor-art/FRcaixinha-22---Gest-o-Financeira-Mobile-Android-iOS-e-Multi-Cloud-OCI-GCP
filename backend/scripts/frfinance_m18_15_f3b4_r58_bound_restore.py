#!/usr/bin/env python3
"""R58 exact retained-archive restore receipt, using the unchanged R21 wire.

No new project or database. The historical R21 transport is pinned byte for
byte; the current checkout and the retained ciphertext are checked before
and after dispatch. Only an authenticated successful isolated restore can
produce a receipt here. The local receipt is operator custody evidence, not
an independent signature or a production RPO/RTO attestation.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import resource
import secrets
import stat
import subprocess
import sys
import time
import getpass
import warnings
from datetime import datetime, timezone

STEM="frfinance_m18_15_"
SELF=STEM+"f3b4_r58_bound_restore.py"
CAPTURE="e9b3c599729bc463b11ce246f722e269ad2842c1"
APPROVAL="AUTORIZO_R58_RESTORE_ISOLADO_HASH_E_LEITURA_TERMUX_SEM_CUTOVER"
RESULT="E6_EXTERNAL_ARCHIVE_RESTORE_VERIFIED_NOT_PROMOTED"
HEX40=re.compile("[0-9a-f]{40}")
HEX64=re.compile("[0-9a-f]{64}")
NAME=re.compile(r"F3B4_r58_recovery_[0-9a-f]{32}\.json")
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
    "f3b4_backup.py":"2071a451a931c637fd69f132d97160694f1a17ae",
    "f3b4_r1.py":"ad47053f206c90d4ef3aa33a2365ecacde1bd2ca",
    "f3b4_r2.py":"150f59882eafc57e9e282e89492e91cfd26dae62",
    "f3b4_r3.py":"7e20dcc88b4faf4344c61d8c9116d754fe37bdf3",
    "f3b4_r5.py":"79ede5b32f226e0f84485b86c961e6cc7fa97c36",
    "f3b4_r6.py":"bda61aba1d8de81b0ed3f28aab43a8923a7d5b6b",
    "f3b4_r9.py":"5d56c39249a1852e13f36761b816a27539c409cb",
    "f3b4_r10.py":"8dfc9da99252347490392a8cc5af16fbdc630d72",
    "f3b4_r12.py":"562bf155706ee57dfcd0d7ab0a0fcc140bc7d5bd",
    "f3b4_r13.py":"577733445517f38fc6784225fd68fe7725faae91",
    "f3b4_r14.py":"0e45edb4bf8a93f2b9f10169b97460a9516844e0",
    "f3b4_r15.py":"5315c47328cf3e0d6c5c1ce9c9e03d69bdee39d5",
    "f3b4_r16_catalog.py":"5296ce34569492b2f50e9cfc8646bf37d228aded",
    "f3b4_r19.py":"f5ec8bf27c4184efa528702debfb3018aff04666",
    "f3b4_r20.py":"56fb32271e4be12d9c110cd16dbd3e87f74c8e10",
    "f3b4_r21.py":"f66756da3897d678e26a5d56dbc72bfa9676af5a",
}.items()}

class Blocked(RuntimeError):pass
def req(ok,reason):
    if not ok:raise Blocked(reason)
def sha(raw):return hashlib.sha256(raw).hexdigest()
def blob(raw):return hashlib.sha1(("blob %d\0"%len(raw)).encode()+raw).hexdigest()
def canonical(obj):return json.dumps(obj,sort_keys=True,separators=(",",":"),ensure_ascii=True).encode("ascii")
def unique(pairs):
    result={}
    for k,v in pairs:
        req(k not in result,"R58_DUPLICATE")
        result[k]=v
    return result
def hexval(value,pattern):
    return type(value) is str and pattern.fullmatch(value) is not None and value!="0"*len(value)

def validate(record):
    req(type(record) is dict and set(record)=={
        "version","source_head","restore_head","cipher_sha256","frame_sha256",
        "reference_sha256","bundle_sha256","verified_utc","result"},
        "R58_RECEIPT_SCOPE")
    req(type(record["version"]) is int and record["version"]==1
        and hexval(record["source_head"],HEX40)
        and record["restore_head"]==CAPTURE and record["result"]==RESULT
        and all(hexval(record[k],HEX64) for k in
            ("cipher_sha256","frame_sha256","reference_sha256","bundle_sha256")),
        "R58_RECEIPT_FIELDS")
    stamp=datetime.fromisoformat(record["verified_utc"])
    req(stamp.tzinfo is not None and stamp.utcoffset().total_seconds()==0,
        "R58_RECEIPT_TIME")
    return dict(record)

def directory(path):
    st=path.lstat()
    req(path.is_absolute() and path.resolve(strict=True)==path
        and stat.S_ISDIR(st.st_mode) and st.st_uid==os.geteuid()
        and not st.st_mode&0o077,"R58_DIRECTORY")
    return st

def identity(st):
    return (st.st_dev,st.st_ino,st.st_uid,st.st_mode,st.st_nlink,st.st_size,
            st.st_mtime_ns,st.st_ctime_ns)

def read_record(root,name,expected):
    req(type(name) is str and NAME.fullmatch(name)
        and hexval(expected,HEX64),"R58_RECEIPT_NAME")
    first=directory(root)
    fd=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        d=os.fstat(fd)
        req((d.st_dev,d.st_ino)==(first.st_dev,first.st_ino),"R58_DIRECTORY_DRIFT")
        with os.fdopen(os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,
                              dir_fd=fd),"rb") as stream:
            st=os.fstat(stream.fileno())
            req(stat.S_ISREG(st.st_mode) and st.st_uid==os.geteuid()
                and stat.S_IMODE(st.st_mode)==0o600 and st.st_nlink==1
                and 0<st.st_size<=4096,"R58_RECEIPT_CUSTODY")
            raw=stream.read(4097);end=os.fstat(stream.fileno())
        last=os.stat(name,dir_fd=fd,follow_symlinks=False)
        req(identity(st)==identity(end)==identity(last) and len(raw)==st.st_size
            and sha(raw)==expected,"R58_RECEIPT_DRIFT")
        record=validate(json.loads(raw,object_pairs_hook=unique))
        req(canonical(record)==raw,"R58_RECEIPT_CANONICAL")
        again=directory(root)
        req((again.st_dev,again.st_ino)==(d.st_dev,d.st_ino),"R58_DIRECTORY_DRIFT")
        return record
    finally:os.close(fd)

def persist(root,record):
    raw=canonical(validate(record));digest=sha(raw)
    first=directory(root);name="F3B4_r58_recovery_"+secrets.token_hex(16)+".json"
    fd=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        d=os.fstat(fd)
        req((d.st_dev,d.st_ino)==(first.st_dev,first.st_ino),"R58_DIRECTORY_DRIFT")
        with os.fdopen(os.open(name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,
                              0o600,dir_fd=fd),"wb") as out:
            out.write(raw);out.flush();os.fsync(out.fileno())
        os.fsync(fd)
        req(read_record(root,name,digest)==record,"R58_RECEIPT_READBACK")
        return name,digest
    finally:os.close(fd)

def collect(root,head,git):
    req(hexval(head,HEX40),"R58_HEAD")
    def command(*args):
        return subprocess.check_output([str(git),"-C",str(root),*args],
                                       stderr=subprocess.DEVNULL,timeout=30)
    req(command("rev-parse","HEAD").decode().strip()==head
        and not command("status","--porcelain","--untracked-files=no"),
        "R58_SOURCE_HEAD")
    command("merge-base","--is-ancestor",CAPTURE,head)
    result={}
    for n in sorted(set(PINS)|{SELF}):
        rel="backend/scripts/"+n;p=root/rel
        raw=command("show",head+":"+rel)
        req(p.is_file() and p.resolve(strict=True)==p and p.read_bytes()==raw
            and 0<len(raw)<=256*1024,"R58_SOURCE_FILE")
        if n in PINS:
            req(blob(raw)==PINS[n] and raw==command("show",CAPTURE+":"+rel),
                "R58_HISTORICAL_PIN")
            result[n]=raw
    return result

def verify_cipher(raw,expected):
    req(type(raw) is bytes and hexval(expected,HEX64)
        and sha(raw)==expected,"R58_CIPHER_HASH")
    return raw

def native(head,name,expected,reference):
    root=Path("/data/data/com.termux/files/home/fr-finance")
    prefix=root.parent.parent/"usr"
    req(Path.cwd()==root and Path.home()==root.parent and
        os.environ.get("PREFIX")==str(prefix) and os.geteuid()!=0
        and sys.stdin.isatty(),"R58_NATIVE_ENV")
    files=collect(root,head,prefix/"bin/git")
    import frfinance_m18_15_f3b4_r6 as wire
    import frfinance_m18_15_f3b4_backup as b
    import frfinance_m18_15_f3b4_r1 as transfer
    import frfinance_m18_15_f3b4_r5 as supervisor
    import frfinance_m18_15_f3b4_r21 as retained
    import frfinance_m18_15_f3b3c_delivery as old
    cap=b.cap;cap.preflight(head)
    req(set(files)==wire.EXPORT_FILES,"R58_TRANSPORT_SCOPE")
    raw=wire.bundle(CAPTURE,files,reconstruct="retained");digest=sha(raw)
    req(wire.decode_bundle(raw,CAPTURE,digest,reconstruct="retained")==files,
        "R58_BUNDLE")
    wire.old_module(files)
    directory=cap.HOME/".local/share/fr-finance/dev-backups"
    def read():
        return verify_cipher(transfer.private_cipher(directory,name,protected=True),expected)
    cipher=read();ref=transfer.private_cipher(directory,reference)
    _,audit=old.downloaded("FR_Finance_Auditoria_OCI_Readonly",old.AUDIT_SHA)
    req(input("Confirme a autorizacao: "+APPROVAL+"\n").strip()==APPROVAL,
        "R58_CONFIRMATION")
    env={"HOME":str(cap.HOME),"PATH":str(prefix/"bin"),"LC_ALL":"C",
         "PGPASSFILE":"/dev/null","PGCONNECT_TIMEOUT":"5",
         "PGOPTIONS":"-c default_transaction_read_only=on -c lock_timeout=5000 -c statement_timeout=120000"}
    age=str(prefix/"bin/age");psql=str(prefix/"bin/psql")
    ver=b.checked([psql,"--version"],env=env,limit=256,
                  reason="R58_PG_VERSION").decode("ascii").strip()
    req(re.fullmatch(r"psql \(PostgreSQL\) 18(?:\.[0-9]+)?(?: .*)?",ver),"R58_PG18")
    print("R58_BACKUP_PASSPHRASE=ENTER_LOCALLY",flush=True)
    plain=b.decrypt(age,cipher,[],env,local_tty=True)
    _,protected=b.unframe(plain,CAPTURE)
    print("R58_REFERENCE_PASSPHRASE=ENTER_LOCALLY",flush=True)
    reference_plain=b.decrypt(age,ref,[],env,local_tty=True)
    _,reference_report=b.unframe(reference_plain,wire.RECONSTRUCTION_CAPTURE)
    retained.content(reference_report,protected)
    with warnings.catch_warnings():
        warnings.simplefilter("error",getpass.GetPassWarning)
        pw=getpass.getpass("Senha PostgreSQL local (oculta): ")
    req(bool(pw),"R58_PASSWORD");env["PGPASSWORD"]=pw
    cmd=[psql,"-X","-w","-qAt","-v","ON_ERROR_STOP=1","-h","127.0.0.1",
         "-p","5433","-U","frc_ai_owner","-d",b.SOURCE]
    try:
        for _ in range(2):
            report=b.report(cmd,"termux",env)
            req(not any(transfer.reuse_differences(reference_plain,
                wire.RECONSTRUCTION_CAPTURE,report).values()),"R58_BACKUP_NOT_CURRENT")
    finally:env.pop("PGPASSWORD",None);del pw
    def preserved():
        cap.preflight(head)
        return (collect(root,head,prefix/"bin/git")==files and read()==cipher
                and transfer.private_cipher(directory,reference)==ref)
    req(preserved(),"R58_LOCAL_DRIFT")
    envelope=wire.canonical({"audit":wire.b64(audit),"bundle":wire.b64(raw)})
    argv=["proot-distro","login","debian","--",wire.DEBIAN,"-I","-B","-u","-c",
          files[wire.SELF].decode("utf-8"),"--debian-retained",CAPTURE,CAPTURE,digest]
    print("R58_DISPATCH=EXISTING_SSH_NO_NETWORK_MUTATION_NO_RETRY",flush=True)
    try:
        with wire.process(argv) as child:
            wire.write_all(child.stdin.fileno(),wire.initial(envelope),time.monotonic()+60)
            offer,nonce,recipient=wire.read_offer(child.stdout.fileno(),CAPTURE,CAPTURE)
            req(supervisor.parse_offer(offer,CAPTURE,CAPTURE)==(nonce,recipient),
                "R58_OFFER")
            packet=supervisor.request(transfer.seal(age,plain,CAPTURE,CAPTURE,
                                                     nonce,recipient,env))
            wire.write_all(child.stdin.fileno(),packet,time.monotonic()+300)
            child.stdin.close()
            req(wire.result(child,reconstruct="retained")==wire.RETAINED_RECEIPT,
                "R58_RESTORE_RESULT")
        req(preserved(),"R58_POST_LOCAL_DRIFT")
        record={"version":1,"source_head":head,"restore_head":CAPTURE,
                "cipher_sha256":sha(cipher),"frame_sha256":sha(plain),
                "reference_sha256":sha(ref),"bundle_sha256":digest,
                "verified_utc":datetime.now(timezone.utc).isoformat(),"result":RESULT}
        receipt,pin=persist(directory,record)
    except BaseException:
        print("R58_REMOTE_STATE=UNCONFIRMED_NO_RETRY",flush=True)
        raise
    print("R58_RESTORE=EXACT_HASH_VERIFIED_NOT_PROMOTED")
    print("R58_RECOVERY_RECEIPT="+receipt)
    print("R58_RECOVERY_RECEIPT_SHA256="+pin)
    print("R58_BACKUP_SHA256="+expected)
    print("R58_DATABASE_AUTHORITY=TERMUX_UNCHANGED")
    print("R58_DB_WRITES=ISOLATED_EXISTING_E6_ONLY")
    print("R58_ORIGINAL_DB_WRITES=NONE")
    print("R58_SERVICE_RESTARTS=NONE_ORIGINAL")
    print("R58_PRODUCTION=BLOCKED")

def main(args):
    resource.setrlimit(resource.RLIMIT_CORE,(0,0));os.umask(0o077)
    req(len(args)==5 and args[0]=="--native-restore-bound","R58_MODE")
    native(*args[1:])

if __name__=="__main__":
    try:main(sys.argv[1:])
    except BaseException as exc:
        value=str(exc) if isinstance(exc,RuntimeError) else ""
        print("R58_REASON="+(value if re.fullmatch(r"[A-Z0-9_]{1,100}",value)
              else "R58_INTERNAL_ERROR"),file=sys.stderr)
        sys.exit(1)
