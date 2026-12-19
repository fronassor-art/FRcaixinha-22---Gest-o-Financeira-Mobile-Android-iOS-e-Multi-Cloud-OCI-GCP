#!/usr/bin/env python3
"""Retain the exact protected logical archive tested in an E6 overlay.

Only ciphertext crosses the authenticated transport. Return identity and
durable passphrase remain in native Termux. No new permanent service,
database, role, schema, WAL configuration or authority change.
"""
import os
from pathlib import Path
import stat
import tempfile
import secrets
from contextlib import contextmanager
import frfinance_m18_15_f3b4_backup as b
import frfinance_m18_15_f3b4_r1 as transfer

MARKER="F3B4_R21_PRIVATE_RETAINED_ARCHIVE=VERIFIED_NOT_PROMOTED"
RESTORE_MARKER="F3B4_R21_PRIVATE_EXTERNAL_RESTORE=VERIFIED_NOT_PROMOTED"
FILE="protected-export.age"
req=b.req

def binding(head,nonce,recipient):
    transfer.binding(head,head,nonce,recipient)
    return (head,nonce,recipient)

def content(source,protected,*,oracle=True):
    a,z=b.parse(source),b.parse(protected)
    req(a["data"]==z["data"] and a["sequences"]==z["sequences"],
        "R21_AUTHORITATIVE_CONTENT")
    if oracle:
        req(len(z["data"])==74 and sum(row[0] for row in z["data"].values())==417
            and len(z["sequences"])==2,"R21_CONTENT_SCOPE")
        req(z["context"]["rls_tables"]==74 and z["context"]["forced_rls_tables"]==74,
            "R21_PROTECTED_CONTEXT")

def wrap(age,archive,report,spec,env):
    head,nonce,recipient=binding(*spec)
    return transfer.seal(age,b.frame(head,archive,report),head,head,nonce,recipient,env)

def unwrap(age,cipher,identity,spec,env,source,*,oracle=True):
    head,nonce,recipient=binding(*spec)
    plain=transfer.open_sealed(age,cipher,identity,head,head,nonce,recipient,env)
    _,protected=b.unframe(plain,head)
    content(source,protected,oracle=oracle)
    return plain

def store_cipher(work,cipher):
    req(type(cipher) is bytes and 24<len(cipher)<=b.MAX_CIPHER
        and cipher.startswith(b"age-encryption.org/v1\n"),"R21_CIPHER")
    p=work/FILE
    with p.open("xb") as stream:
        os.fchmod(stream.fileno(),0o600)
        stream.write(cipher);stream.flush();os.fsync(stream.fileno())
    return p

def read_cipher(work):
    p=work/FILE
    fd=os.open(p,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as stream:
        st=os.fstat(stream.fileno())
        req(stat.S_ISREG(st.st_mode) and st.st_uid==os.geteuid()
            and stat.S_IMODE(st.st_mode)==0o600 and st.st_nlink==1
            and 24<st.st_size<=b.MAX_CIPHER,"R21_EXPORT_CUSTODY")
        raw=stream.read(b.MAX_CIPHER+1)
        end=os.fstat(stream.fileno())
    def identity(x):
        return (x.st_dev,x.st_ino,x.st_size,x.st_mode,x.st_uid,x.st_nlink,x.st_ctime_ns)
    req(identity(st)==identity(end)==identity(p.lstat()) and len(raw)==st.st_size
        and raw.startswith(b"age-encryption.org/v1\n"),"R21_EXPORT_DRIFT")
    return raw

@contextmanager
def local_return(directory,head,env):
    b.cap.private_dir(directory,os.geteuid())
    with tempfile.TemporaryDirectory(prefix=".r21-return-",dir=directory) as tmp:
        root=Path(tmp)
        b.cap.private_dir(root,os.geteuid())
        path=root/"return.key"
        keygen=str(b.cap.PREFIX/"bin/age-keygen")
        b.checked([keygen,"-o",str(path)],env=env,limit=4096,reason="R21_KEYGEN")
        st=path.lstat()
        req(stat.S_ISREG(st.st_mode) and st.st_uid==os.geteuid()
            and stat.S_IMODE(st.st_mode)==0o600 and st.st_nlink==1
            and path.resolve(strict=True)==path,"R21_KEY_CUSTODY")
        recipient=b.checked([keygen,"-y",str(path)],env=env,limit=256,
            reason="R21_RECIPIENT").decode("ascii").strip()
        yield path,binding(head,secrets.token_hex(32),recipient)

def retain_local(directory,age,plain,spec,env):
    head,_,_=spec
    b.unframe(plain,head)
    print("R21_NEW_BACKUP_PASSPHRASE=ENTER_LOCALLY",flush=True)
    cipher=b.encrypt(age,plain,["--passphrase"],env,local_tty=True)
    print("R21_NEW_BACKUP_CONFIRM_DECRYPT=ENTER_LOCALLY",flush=True)
    check=b.decrypt(age,cipher,[],env,local_tty=True)
    req(check==plain,"R21_ENCRYPTED_READBACK")
    b.unframe(check,head)
    return b.persist(directory,cipher,kind="protected_backup")

def worker(plain,capture,work,net,mount,spec):
    import frfinance_m18_15_f3b4_r20 as r20
    import frfinance_m18_15_f3b4_r5 as supervisor
    _,source=b.unframe(plain,capture)
    supervisor.tool_custody(supervisor.AGE)
    def retain(archive,report):
        content(source,report)
        cipher=wrap(supervisor.AGE,archive,report,spec,
            {"PATH":"/usr/bin:/bin","LC_ALL":"C"})
        store_cipher(work,cipher)
    r20.worker(plain,capture,work,net,mount,retain=retain,marker=MARKER)


def restore_worker(plain,capture,work,net,mount):
    import frfinance_m18_15_f3b4_r3 as r3
    _,protected=b.unframe(plain,capture)
    content(protected,protected)
    # Exact protected catalog must match before AND after pg_restore.
    r3.worker(plain,capture,work,net,mount,exact_initial=True,marker=RESTORE_MARKER)
