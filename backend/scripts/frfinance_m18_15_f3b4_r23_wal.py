#!/usr/bin/env python3
"""R23: encrypted WAL custody primitives and separately authorized metadata read.

No archive_command installation, scheduler, WAL switch, deletion, restore,
service start or authority transition. Custody primitives have no operational CLI.
An independently authenticated manifest and external storage/key custody are
required before using these primitives in an operational archiver.
"""
import getpass
import json
import os
from pathlib import Path
import re
import resource
import secrets
import stat
import subprocess
import sys
import warnings
from dataclasses import dataclass

import frfinance_m18_15_f3b4_backup as b

req=b.req
MAGIC=b"FRFINANCE_R23_WAL_V1\n"
WAL=re.compile(r"[0-9A-F]{24}")
HASH=re.compile(r"[0-9a-f]{64}")
RECIPIENT=re.compile(r"age1[qpzry9x8gf2tvdw0s3jn54khce6mua7l]{58}")
SIZES=frozenset(2**n for n in range(20,27))
APPROVAL="AUTORIZO_R23_LEITURA_CONFIGURACAO_WAL_TERMUX"

@dataclass(frozen=True)
class Segment:
    system_id:int
    name:str
    size:int
    digest:str

    def index(self):
        req(type(self.system_id) is int and 0<self.system_id<2**64
            and type(self.size) is int and self.size in SIZES
            and type(self.name) is str and WAL.fullmatch(self.name)
            and type(self.digest) is str and HASH.fullmatch(self.digest),"R23_SEGMENT_SCOPE")
        timeline,log,seg=(int(self.name[i:i+8],16) for i in (0,8,16))
        per=2**32//self.size
        req(timeline>0 and seg<per,"R23_SEGMENT_INDEX")
        return timeline,log*per+seg

    def header(self):
        self.index()
        return MAGIC+("%016x %s %d %s\n"%(self.system_id,self.name,self.size,self.digest)).encode("ascii")

    def filename(self):
        self.index()
        return "R23_WAL_%016x_%s.age"%(self.system_id,self.name)

def chain(items):
    """Continuity of expected manifest entries, NOT proof of WAL validity/PITR.
    Timeline changes/history files are deliberately unsupported, not skipped.
    Caller must independently establish required start/end from base manifest.
    """
    req(type(items) in (tuple,list) and 0<len(items)<=4096,"R23_CHAIN_SIZE")
    req(all(type(x) is Segment for x in items),"R23_CHAIN_TYPE")
    first=items[0];timeline,index=first.index()
    for offset,x in enumerate(items):
        req(x.system_id==first.system_id and x.size==first.size
            and x.index()==(timeline,index+offset),"R23_CHAIN_GAP_OR_SCOPE")
    return len(items)

def frame(seg,raw):
    req(type(seg) is Segment,"R23_SEGMENT_TYPE")
    header=seg.header()
    req(type(raw) is bytes and len(raw)==seg.size and b.sha(raw)==seg.digest,"R23_PLAINTEXT_DIGEST")
    return header+raw

def unframe(seg,plain):
    req(type(seg) is Segment,"R23_SEGMENT_TYPE")
    header=seg.header()
    req(type(plain) is bytes and plain.startswith(header),"R23_FRAME_BINDING")
    raw=plain[len(header):]
    req(frame(seg,raw)==plain,"R23_FRAME_CANONICAL")
    return raw

def seal(age,seg,raw,recipient,env):
    req(type(recipient) is str and RECIPIENT.fullmatch(recipient),"R23_RECIPIENT")
    return b.encrypt(age,frame(seg,raw),["--recipient",recipient],env)

def open_sealed(age,seg,cipher,identity,env):
    req(type(seg) is Segment,"R23_SEGMENT_TYPE")
    seg.index()
    req(isinstance(identity,Path) and identity.is_absolute(),"R23_IDENTITY")
    st=identity.lstat()
    req(identity.resolve(strict=True)==identity and stat.S_ISREG(st.st_mode)
        and st.st_uid==os.geteuid() and stat.S_IMODE(st.st_mode)==0o600 and st.st_nlink==1,
        "R23_IDENTITY_CUSTODY")
    req(type(cipher) is bytes and 24<len(cipher)<=seg.size+1024*1024,"R23_CIPHER_SIZE")
    return unframe(seg,b.decrypt(age,cipher,["--identity",str(identity)],env))

def ident(st):
    return (st.st_dev,st.st_ino,st.st_uid,st.st_mode,st.st_nlink,st.st_size,st.st_mtime_ns,st.st_ctime_ns)

def read_at(fd,name,limit):
    with os.fdopen(os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd),"rb") as f:
        st=os.fstat(f.fileno())
        req(stat.S_ISREG(st.st_mode) and st.st_uid==os.geteuid()
            and stat.S_IMODE(st.st_mode)==0o600 and st.st_nlink==1
            and 24<st.st_size<=limit,"R23_CIPHER_CUSTODY")
        raw=f.read(limit+1)
        req(ident(st)==ident(os.fstat(f.fileno()))==ident(os.stat(name,dir_fd=fd,follow_symlinks=False))
            and len(raw)==st.st_size and raw.startswith(b"age-encryption.org/v1\n"),"R23_CIPHER_DRIFT")
    return raw

def directory_fd(directory):
    root=b.cap.private_dir(directory,os.geteuid())
    fd=os.open(directory,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        st=os.fstat(fd)
        req((root.st_dev,root.st_ino)==(st.st_dev,st.st_ino),"R23_DIRECTORY_DRIFT")
        return fd
    except BaseException:
        os.close(fd);raise

def preserved(directory,fd):
    a,z=os.fstat(fd),directory.lstat()
    req((a.st_dev,a.st_ino)==(z.st_dev,z.st_ino) and z.st_uid==os.geteuid()
        and stat.S_ISDIR(z.st_mode) and not z.st_mode&0o077,"R23_DIRECTORY_DRIFT")

def read_cipher(directory,seg,cipher_digest):
    """Expected ciphertext hash must come from trusted independent evidence."""
    name=seg.filename()
    req(type(cipher_digest) is str and HASH.fullmatch(cipher_digest),"R23_EXPECTED_CIPHER_DIGEST")
    fd=directory_fd(directory)
    try:
        raw=read_at(fd,name,seg.size+1024*1024)
        req(b.sha(raw)==cipher_digest,"R23_CIPHER_DIGEST")
        preserved(directory,fd)
        return raw
    finally:os.close(fd)

def publish(directory,seg,cipher):
    """Immutable ciphertext publication; only byte-identical replay succeeds.
    Newly randomized encryption for the same segment requires separate review,
    not an overwrite or a fabricated archive success.
    """
    name=seg.filename();limit=seg.size+1024*1024
    req(type(cipher) is bytes and 24<len(cipher)<=limit
        and cipher.startswith(b"age-encryption.org/v1\n"),"R23_CIPHER")
    fd=directory_fd(directory);partial=".r23-"+secrets.token_hex(16)+".partial";owned=False
    try:
        f=os.open(partial,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=fd);owned=True
        with os.fdopen(f,"wb") as stream:
            stream.write(cipher);stream.flush();os.fsync(stream.fileno())
        req(read_at(fd,partial,limit)==cipher,"R23_PUBLICATION_READBACK")
        try:b.publish_noreplace(fd,partial,name);owned=False
        except FileExistsError:pass
        req(read_at(fd,name,limit)==cipher,"R23_EXISTING_CIPHER_CONFLICT")
        os.fsync(fd);preserved(directory,fd)
        return b.sha(cipher)
    finally:
        try:
            if owned:os.unlink(partial,dir_fd=fd)
        finally:os.close(fd)

# Only metadata; do not print archive_command/library, LSN, paths, role data,
# system identifier, WAL names, counts of financial rows or private timestamps.
SQL=b"""BEGIN READ ONLY;
SELECT json_build_object(
 'scope', current_database()='frcaixinha_aistudio_dev'
    AND current_user='frc_ai_owner' AND inet_server_addr()='127.0.0.1'::inet
    AND inet_server_port()=5433 AND current_setting('server_version_num')::int BETWEEN 180000 AND 189999
    AND NOT pg_is_in_recovery(),
 'wal_level',current_setting('wal_level'),
 'archive_mode',current_setting('archive_mode'),
 'archive_timeout_seconds',(SELECT setting::int FROM pg_settings WHERE name='archive_timeout'),
 'wal_segment_bytes',pg_size_bytes(current_setting('wal_segment_size')),
 'archive_visible', (SELECT count(setting)=2 FROM pg_settings WHERE name IN ('archive_command','archive_library')),
 'archive_configured',coalesce((SELECT bool_or(setting<>'') FROM pg_settings
       WHERE name IN ('archive_command','archive_library')),false),
 'recent_archive',coalesce(last_archived_time<=clock_timestamp() AND last_archived_time>=clock_timestamp()-interval '15 minutes',false),
 'later_failure',coalesce(last_failed_time>last_archived_time,last_failed_time IS NOT NULL))
FROM pg_stat_archiver;
ROLLBACK;
"""
FIELDS={"scope","wal_level","archive_mode","archive_timeout_seconds","wal_segment_bytes",
        "archive_visible","archive_configured","recent_archive","later_failure"}

def assess(raw):
    req(type(raw) is bytes and 0<len(raw)<=2048,"R23_METADATA_SIZE")
    x=json.loads(raw,object_pairs_hook=b.cap.unique)
    req(type(x) is dict and set(x)==FIELDS and x["scope"] is True
        and x["wal_level"] in ("minimal","replica","logical") and x["archive_mode"] in ("off","on","always")
        and type(x["archive_timeout_seconds"]) is int and 0<=x["archive_timeout_seconds"]<=2**31-1
        and type(x["wal_segment_bytes"]) is int and x["wal_segment_bytes"] in SIZES
        and all(type(x[k]) is bool for k in ("archive_visible","archive_configured","recent_archive","later_failure")),
        "R23_METADATA_SCOPE")
    return {"R23_WAL_LEVEL":x["wal_level"],"R23_ARCHIVE_MODE":x["archive_mode"],
        "R23_WAL_SEGMENT_BYTES":x["wal_segment_bytes"],
        "R23_ARCHIVE_TIMEOUT_LE_15_MIN":str(0<x["archive_timeout_seconds"]<=900).upper(),
        "R23_ARCHIVE_HANDLER":("CONFIGURED_NOT_VERIFIED" if x["archive_configured"] else "NOT_CONFIGURED") if x["archive_visible"] else "NOT_VISIBLE",
        "R23_LAST_ARCHIVE_WITHIN_15_MIN":str(x["recent_archive"]).upper(),
        "R23_LATER_ARCHIVE_FAILURE":str(x["later_failure"]).upper(),
        "R23_EXTERNAL_WAL_CUSTODY":"NOT_ATTESTED","R23_RETENTION_35_DAYS":"NOT_ATTESTED",
        "R23_OPERATIONAL_RPO_RTO":"NOT_ATTESTED","R23_PRODUCTION":"BLOCKED"}

def inspect(head):
    cap=b.cap;cap.preflight(head)
    rel="backend/scripts/"+Path(__file__).name
    def pin():
        cap.preflight(head)
        path=cap.ROOT/rel
        raw=subprocess.check_output([str(cap.PREFIX/"bin/git"),"-C",str(cap.ROOT),"show",head+":"+rel],
              stderr=subprocess.DEVNULL,timeout=15)
        req(path.resolve(strict=True)==path and path.read_bytes()==raw,"R23_SOURCE_PIN")
    pin()
    req(input("Confirme a autorizacao: "+APPROVAL+"\n").strip()==APPROVAL,"R23_CONFIRMATION")
    with warnings.catch_warnings():
        warnings.simplefilter("error",getpass.GetPassWarning)
        pw=getpass.getpass("Senha PostgreSQL local (oculta): ")
    req(bool(pw),"R23_PASSWORD")
    env={"HOME":str(cap.HOME),"PATH":str(cap.PREFIX/"bin"),"LC_ALL":"C",
        "PGPASSFILE":"/dev/null","PGCONNECT_TIMEOUT":"5","PGPASSWORD":pw,
        "PGOPTIONS":"-c default_transaction_read_only=on -c statement_timeout=10000 -c lock_timeout=2000"}
    del pw
    try:
        psql=str(cap.PREFIX/"bin/psql")
        raw=b.checked([psql,"-X","-w","-qAt","-v","ON_ERROR_STOP=1","-h","127.0.0.1","-p","5433","-U","frc_ai_owner","-d",b.SOURCE],
            payload=SQL,env=env,limit=2048,timeout=20,reason="R23_METADATA_READ")
    finally:env.pop("PGPASSWORD",None)
    result=assess(raw);pin()
    for k,v in result.items():print(k+"="+str(v))
    print("R23_METADATA=READONLY_OBSERVED_NOT_RECOVERY_PROOF")
    print("R23_DB_WRITES=NONE")
    print("R23_SERVICE_RESTARTS=NONE")

if __name__=="__main__":
    try:
        resource.setrlimit(resource.RLIMIT_CORE,(0,0));os.umask(0o077)
        req(len(sys.argv)==3 and sys.argv[1]=="--inspect-termux","R23_MODE")
        inspect(sys.argv[2])
    except BaseException:
        print("R23_STATUS=BLOCKED_METADATA_REVIEW",file=sys.stderr)
        sys.exit(1)
