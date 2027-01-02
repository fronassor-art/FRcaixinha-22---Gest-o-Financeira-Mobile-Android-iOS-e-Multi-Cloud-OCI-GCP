#!/usr/bin/env python3
"""R24 authenticated encrypted WAL envelope; CI-only PG adapter.

The receipt and ciphertext are published together. HMAC authenticates the
shared-key trust domain, not an independent witness. Operational key custody,
external destination, independent manifest, history files and base backup
retention are not provisioned here. No operational archive or restore CLI.
"""
import fcntl
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys
import tempfile

import frfinance_m18_15_f3b4_r23_wal as r
b=r.b
req=b.req
MAGIC=b"FRFINANCE_R24_WAL_V1\n"
LIMIT=64*1024*1024+1024*1024+2048

def canonical(x):
    return json.dumps(x,sort_keys=True,separators=(",",":"),ensure_ascii=True).encode("ascii")

def key_check(key):
    req(type(key) is bytes and len(key)==32,"R24_KEY_SCOPE")

def name(seg):
    seg.index()
    return seg.filename()+".r24"

def encode(seg,cipher,key,recipient):
    key_check(key);seg.index()
    req(type(recipient) is str and r.RECIPIENT.fullmatch(recipient),"R24_RECIPIENT")
    req(type(cipher) is bytes and 24<len(cipher)<=seg.size+1024*1024
        and cipher.startswith(b"age-encryption.org/v1\n"),"R24_CIPHER")
    head=canonical({"system":seg.system_id,"name":seg.name,"size":seg.size,
        "plain_sha256":seg.digest,"cipher_sha256":b.sha(cipher),"recipient":recipient})
    payload=MAGIC+len(head).to_bytes(4,"big")+head+cipher
    req(len(payload)+32<=LIMIT,"R24_ENVELOPE_LIMIT")
    return payload+hmac.digest(key,payload,"sha256")

def decode(raw,key,system,wal,size):
    key_check(key)
    req(type(raw) is bytes and len(MAGIC)+4+32<len(raw)<=LIMIT
        and raw.startswith(MAGIC),"R24_ENVELOPE")
    payload,tag=raw[:-32],raw[-32:]
    req(hmac.compare_digest(hmac.digest(key,payload,"sha256"),tag),"R24_AUTHENTICATION")
    pos=len(MAGIC);n=int.from_bytes(payload[pos:pos+4],"big")
    req(0<n<=1024 and pos+4+n<len(payload),"R24_HEADER")
    head=payload[pos+4:pos+4+n];cipher=payload[pos+4+n:]
    x=json.loads(head,object_pairs_hook=b.cap.unique)
    req(type(x) is dict and set(x)=={"system","name","size","plain_sha256","cipher_sha256","recipient"}
        and canonical(x)==head,"R24_HEADER")
    seg=r.Segment(x["system"],x["name"],x["size"],x["plain_sha256"]);seg.index()
    req(type(system) is int and type(size) is int and (seg.system_id,seg.name,seg.size)==(system,wal,size),"R24_BINDING")
    req(x["cipher_sha256"]==b.sha(cipher) and encode(seg,cipher,key,x["recipient"])==raw,"R24_CIPHER_DIGEST")
    return seg,cipher,x["recipient"]

def read_at(fd,filename):
    with os.fdopen(os.open(filename,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd),"rb") as f:
        st=os.fstat(f.fileno())
        req(stat.S_ISREG(st.st_mode) and st.st_uid==os.geteuid() and stat.S_IMODE(st.st_mode)==0o600
            and st.st_nlink==1 and 0<st.st_size<=LIMIT,"R24_CUSTODY")
        raw=f.read(LIMIT+1)
        req(len(raw)==st.st_size and r.ident(st)==r.ident(os.fstat(f.fileno()))==
            r.ident(os.stat(filename,dir_fd=fd,follow_symlinks=False)),"R24_DRIFT")
        return raw

def load(directory,system,wal,size,key):
    slot=r.Segment(system,wal,size,"0"*64);fd=r.directory_fd(directory)
    try:
        fcntl.flock(fd,fcntl.LOCK_SH)
        raw=read_at(fd,name(slot));result=decode(raw,key,system,wal,size)
        r.preserved(directory,fd);return result
    finally:os.close(fd)

def store(directory,seg,plain,recipient,key,age,env):
    """A replay verifies the existing authenticated receipt, never re-encrypts.
    All participating writers hold the same directory lock. Orphans/tamper
    fail closed. A successful return follows fsync and readback.
    """
    key_check(key);r.frame(seg,plain)
    req(type(recipient) is str and r.RECIPIENT.fullmatch(recipient),"R24_RECIPIENT")
    fd=r.directory_fd(directory);partial=".r24-"+secrets.token_hex(16)+".partial";owned=False
    try:
        fcntl.flock(fd,fcntl.LOCK_EX)
        filename=name(seg)
        try:old=read_at(fd,filename)
        except FileNotFoundError:old=None
        if old is not None:
            existing,_,old_recipient=decode(old,key,seg.system_id,seg.name,seg.size)
            req(existing==seg and old_recipient==recipient,"R24_REPLAY_CONFLICT")
            os.fsync(fd);r.preserved(directory,fd);return "REPLAY_VERIFIED"
        cipher=r.seal(age,seg,plain,recipient,env)
        raw=encode(seg,cipher,key,recipient)
        f=os.open(partial,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=fd);owned=True
        with os.fdopen(f,"wb") as stream:
            stream.write(raw);stream.flush();os.fsync(stream.fileno())
        req(read_at(fd,partial)==raw,"R24_READBACK")
        b.publish_noreplace(fd,partial,filename);owned=False
        req(read_at(fd,filename)==raw,"R24_PUBLICATION")
        os.fsync(fd);r.preserved(directory,fd);return "PUBLISHED"
    finally:
        try:
            if owned:os.unlink(partial,dir_fd=fd)
        finally:os.close(fd)

def recover(directory,system,wal,size,key,age,identity,env):
    seg,cipher,_=load(directory,system,wal,size,key)
    return r.open_sealed(age,seg,cipher,identity,env)

ENV={"PATH":"/usr/bin:/bin","LC_ALL":"C"}
AGE="/usr/bin/age"
SIZE=16*1024*1024

def ci_root(value):
    root=Path(value)
    req(os.environ.get("GITHUB_ACTIONS")=="true" and Path("/.dockerenv").is_file()
        and os.geteuid()!=0 and root.parent==Path("/tmp")
        and re.fullmatch(r"frfinance-r24-ci-[A-Za-z0-9]{8}",root.name),"R24_CI_ONLY")
    b.cap.private_dir(root,os.geteuid())
    return root

def ci_key(root):
    path=root/"receipt.key";st=path.lstat()
    req(stat.S_ISREG(st.st_mode) and st.st_uid==os.geteuid() and stat.S_IMODE(st.st_mode)==0o600
        and st.st_nlink==1 and path.resolve(strict=True)==path and st.st_size==32,"R24_CI_KEY")
    key=path.read_bytes();key_check(key);return key

def ci_export(root,system,target):
    req(r.WAL.fullmatch(target),"R24_CI_TARGET")
    source=root/"archive";vault=root/"vault";vault.mkdir(mode=0o700)
    key=secrets.token_bytes(32)
    with (root/"receipt.key").open("xb") as f:
        os.fchmod(f.fileno(),0o600);f.write(key);f.flush();os.fsync(f.fileno())
    identity=root/"recovery.key"
    b.checked(["/usr/bin/age-keygen","-o",str(identity)],env=ENV,limit=4096,reason="R24_KEYGEN")
    recipient=b.checked(["/usr/bin/age-keygen","-y",str(identity)],env=ENV,limit=256,reason="R24_RECIPIENT").decode().strip()
    items=[]
    for path in sorted(source.iterdir()):
        if not r.WAL.fullmatch(path.name):continue
        req(path.is_file() and not path.is_symlink() and path.stat().st_size==SIZE,"R24_CI_SEGMENT")
        raw=path.read_bytes();seg=r.Segment(system,path.name,SIZE,b.sha(raw));items.append(seg)
        req(store(vault,seg,raw,recipient,key,AGE,ENV)=="PUBLISHED","R24_CI_PUBLICATION")
        req(store(vault,seg,raw,recipient,key,AGE,ENV)=="REPLAY_VERIFIED","R24_CI_REPLAY")
        req(recover(vault,system,path.name,SIZE,key,AGE,identity,ENV)==raw,"R24_CI_READBACK")
    r.chain(items);req(target in {x.name for x in items},"R24_CI_TARGET_MISSING")
    print("R24_CI_REAL_WAL_ENCRYPTED=PASS")
    print("R24_CI_AUTHENTICATED_REPLAY=PASS")

def ci_restore(root,system,wal,dest):
    req(r.WAL.fullmatch(wal),"R24_CI_WAL_NAME")
    recovery=root/"recovery";pgwal=recovery/"pg_wal"
    path=Path(dest)
    if not path.is_absolute():path=recovery/path
    req(path.parent.resolve(strict=True)==pgwal and path.name=="RECOVERYXLOG"
        and not path.is_symlink(),"R24_CI_RESTORE_DEST")
    raw=recover(root/"vault",system,wal,SIZE,ci_key(root),AGE,root/"recovery.key",ENV)
    # Plaintext only in the disposable PostgreSQL recovery path.
    fd,tmp=tempfile.mkstemp(prefix=".r24-",dir=pgwal)
    try:
        with os.fdopen(fd,"wb") as f:
            f.write(raw);f.flush();os.fsync(f.fileno())
        os.replace(tmp,path)
    finally:
        if os.path.lexists(tmp):os.unlink(tmp)

if __name__=="__main__":
    try:
        os.umask(0o077)
        req(len(sys.argv) in (5,6),"R24_CI_MODE")
        root=ci_root(sys.argv[2]);system=int(sys.argv[3])
        if len(sys.argv)==5 and sys.argv[1]=="--ci-export":ci_export(root,system,sys.argv[4])
        elif len(sys.argv)==6 and sys.argv[1]=="--ci-restore":ci_restore(root,system,sys.argv[4],sys.argv[5])
        else:raise b.Blocked("R24_CI_MODE")
    except Exception:
        print("R24_CI_OPERATION=BLOCKED",file=sys.stderr);sys.exit(1)
