#!/usr/bin/env python3
"""F3B4: encrypted current logical backup, and restore proof in existing PG18 CI.

Native mode only reads the authoritative database and publishes an encrypted
file locally. No remote restore, role change, permanent service or cutover.
CI restore is restricted to the existing synthetic network-none container.
"""
import getpass
import hashlib
import json
import os
from pathlib import Path
import re
import resource
import secrets
import selectors
import stat
import struct
import subprocess
import sys
import time
import warnings
from datetime import datetime, timezone

sys.path.insert(0,str(Path(__file__).resolve().parent))
import frfinance_m18_15_f3b3a_catalog_capture as cap

APPROVAL="AUTORIZO_F3B4_BACKUP_CIFRADO_ATUAL"
MAX_DUMP=64*1024*1024
MAX_REPORT=2*1024*1024
MAX_FRAME=MAX_DUMP+MAX_REPORT+4096
MAX_CIPHER=MAX_FRAME+1024*1024
MAGIC=b"FRFINANCE_F3B4_V1\n"
SNAPSHOT=re.compile(r"[0-9A-Fa-f]{8}-[0-9A-Fa-f]{8}-[0-9]{1,10}")
NAME=re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,62}")
SOURCE="frcaixinha_aistudio_dev"
CI_DB="frfinance_f2b_ci"

class Blocked(RuntimeError):pass
def req(ok,reason):
    if not ok:raise Blocked(reason)

def sha(raw):return hashlib.sha256(raw).hexdigest()

def run(argv,*,payload=None,env=None,limit=MAX_REPORT,timeout=180,toc_only=False,local_tty=False):
    """Bound both directions while running; no plaintext temporary files."""
    req(0<limit<=MAX_CIPHER and 0<timeout<=600,"PROCESS_LIMIT")
    req(payload is None or type(payload) is bytes and len(payload)<=MAX_CIPHER,"INPUT_LIMIT")
    req(not toc_only or "--list" in argv,"TOC_MODE")
    req(not local_tty or sys.stdin.isatty(),"TTY_MODE")
    p=subprocess.Popen(argv,env=env,stdin=subprocess.PIPE if payload is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,stderr=None if local_tty else subprocess.DEVNULL)
    result=bytearray();offset=0;end=time.monotonic()+timeout
    try:
        with selectors.DefaultSelector() as sel:
            os.set_blocking(p.stdout.fileno(),False)
            sel.register(p.stdout,selectors.EVENT_READ)
            if p.stdin is not None:
                os.set_blocking(p.stdin.fileno(),False)
                if payload:sel.register(p.stdin,selectors.EVENT_WRITE)
                else:p.stdin.close()
            while sel.get_map():
                left=end-time.monotonic()
                req(left>0,"PROCESS_TIMEOUT")
                events=sel.select(left)
                req(bool(events),"PROCESS_TIMEOUT")
                for key,event in events:
                    if event==selectors.EVENT_WRITE:
                        try:n=os.write(key.fd,payload[offset:offset+65536])
                        except BlockingIOError:continue
                        except BrokenPipeError:
                            sel.unregister(key.fileobj);p.stdin.close();continue
                        offset+=n
                        if offset==len(payload):
                            sel.unregister(key.fileobj);p.stdin.close()
                    else:
                        try:part=os.read(key.fd,min(65536,limit+1-len(result)))
                        except BlockingIOError:continue
                        if not part:sel.unregister(key.fileobj)
                        else:
                            result.extend(part);req(len(result)<=limit,"OUTPUT_LIMIT")
        rc=p.wait(timeout=max(.01,end-time.monotonic()))
        req(rc!=0 or payload is None or offset==len(payload) or toc_only,"PROCESS_INPUT_CLOSED")
        return rc,bytes(result)
    finally:
        if p.poll() is None:p.kill();p.wait(timeout=10)
        if p.stdin is not None:p.stdin.close()
        p.stdout.close()

def checked(argv,*,reason,**kw):
    rc,out=run(argv,**kw)
    req(rc==0,reason)
    return out

def snapshot_token(p):
    deadline=time.monotonic()+20
    raw=bytearray()
    with selectors.DefaultSelector() as sel:
        sel.register(p.stdout,selectors.EVENT_READ)
        while not raw.endswith(b"\n"):
            left=deadline-time.monotonic()
            req(left>0 and bool(sel.select(left)),"SNAPSHOT_TIMEOUT")
            part=os.read(p.stdout.fileno(),128)
            req(bool(part),"SNAPSHOT_EOF")
            raw.extend(part);req(len(raw)<=128,"SNAPSHOT_FRAME")
    token=raw.decode("ascii").rstrip("\n")
    req(SNAPSHOT.fullmatch(token),"SNAPSHOT_TOKEN")
    return token

def capture_sql(mode,token=None):
    req(mode in ("termux","ci"),"MODE")
    sql=cap.sql(mode)
    if token is not None:
        req(type(token) is str and SNAPSHOT.fullmatch(token),"SNAPSHOT_TOKEN")
        anchor="BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;\n"
        req(sql.count(anchor)==1,"BEGIN_ANCHOR")
        sql=sql.replace(anchor,anchor+"SET TRANSACTION SNAPSHOT '"+token+"';\n")
    req(sql.endswith("ROLLBACK;\n") and sql.count("ROLLBACK;")==1,"ROLLBACK_ANCHOR")
    # row_security=off is PostgreSQL's fail-closed backup setting, NOT a
    # bypass of RLS: insufficient pre-existing privilege raises an error.
    # Never alter a role or policy to make a backup pass.
    return sql[:-len("ROLLBACK;\n")]+r"""
SET LOCAL row_security=off;
SELECT NOT EXISTS (SELECT 1 FROM pg_largeobject_metadata)
    AND NOT EXISTS (SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
      WHERE n.nspname='public' AND (c.relkind IN ('p','f','m') OR c.relispartition
        OR EXISTS (SELECT 1 FROM pg_inherits i WHERE i.inhrelid=c.oid OR i.inhparent=c.oid)))
    AS supported \gset
\if :supported
\else
SELECT 1/0;
\endif
SELECT format($f$
SELECT jsonb_build_object('section','data','name',%L,'count',count(*),
    'sha256',encode(sha256(convert_to(coalesce(string_agg(h,'' ORDER BY h COLLATE "C"),''),'UTF8')),'hex'))
FROM (SELECT encode(sha256(convert_to(to_jsonb(t)::text,'UTF8')),'hex') h
      FROM ONLY %I.%I t LIMIT 100001) q;
$f$,c.relname,n.nspname,c.relname)
FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
WHERE n.nspname='public' AND c.relkind='r'
ORDER BY c.relname::text COLLATE "C" \gexec
SELECT format($f$
SELECT jsonb_build_object('section','sequence','name',%L,
    'last_value',last_value,'is_called',is_called) FROM %I.%I;
$f$,c.relname,n.nspname,c.relname)
FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
WHERE n.nspname='public' AND c.relkind='S'
ORDER BY c.relname::text COLLATE "C" \gexec
ROLLBACK;
"""

def parse(raw):
    req(type(raw) is bytes and 0<len(raw)<=MAX_REPORT and raw.endswith(b"\n"),"REPORT_FRAME")
    aggregate=[];data={};seq={}
    for line in raw.decode("utf-8","strict").splitlines():
        row=json.loads(line,object_pairs_hook=cap.unique)
        req(type(row) is dict,"REPORT_OBJECT")
        section=row.get("section")
        if section in ("context","catalog"):
            aggregate.append(cap.canonical(row));continue
        name=row.get("name")
        req(type(name) is str and NAME.fullmatch(name),"OBJECT_NAME")
        if section=="data":
            req(set(row)=={"section","name","count","sha256"} and name not in data
                and type(row["count"]) is int and 0<=row["count"]<=100000
                and type(row["sha256"]) is str and re.fullmatch("[0-9a-f]{64}",row["sha256"]),"DATA_SCOPE")
            data[name]=(row["count"],row["sha256"])
        elif section=="sequence":
            req(set(row)=={"section","name","last_value","is_called"} and name not in seq
                and type(row["last_value"]) is int and -(2**63)<=row["last_value"]<2**63
                and type(row["is_called"]) is bool,"SEQUENCE_SCOPE")
            seq[name]=(row["last_value"],row["is_called"])
        else:raise Blocked("REPORT_SECTION")
    context,catalog=cap.parse(b"\n".join(aggregate)+b"\n")
    req(context["unsupported_relations"]==context["other_user_schemas"]==0
        and context["tables"]==len(data) and catalog["sequences"][0]==len(seq),"REPORT_COVERAGE")
    return {"context":context,"catalog":catalog,"data":data,"sequences":seq}

def compare(left,right):
    a,b=parse(left),parse(right)
    return {k:sum(a[k].get(n)!=b[k].get(n) for n in a[k].keys()|b[k].keys())
        for k in ("context","catalog","data","sequences")}

def dump_args(prefix,db,token):
    req(db in (SOURCE,CI_DB) and SNAPSHOT.fullmatch(token),"DUMP_SCOPE")
    # Preserve ownership and ACL. Never --no-owner, --no-acl, or --enable-row-security.
    return [*prefix,"-w","--format=custom","--lock-wait-timeout=5s",
        "--snapshot="+token,"--dbname="+db]

def restore_args(prefix):
    # Deliberately no native/Oracle target in this delivery.
    return [*prefix,"-w","--clean","--if-exists","--single-transaction",
        "--exit-on-error","--dbname="+CI_DB]

def report(psql,mode,env,token=None):
    raw=checked(psql,payload=capture_sql(mode,token).encode(),env=env,
        limit=MAX_REPORT,timeout=180,reason="FINGERPRINT_QUERY")
    parse(raw)
    return raw

def snapshot_backup(psql,dump,mode,env,*,during=None):
    req(mode in ("termux","ci") and (during is None or mode=="ci"),"CAPTURE_MODE")
    db=SOURCE if mode=="termux" else CI_DB
    holder=subprocess.Popen(psql,env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
    try:
        holder.stdin.write(b"BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;\nSELECT pg_export_snapshot();\n")
        holder.stdin.flush()
        token=snapshot_token(holder)
        before=report(psql,mode,env,token)
        if during is not None:during()
        archive=checked(dump_args(dump,db,token),env=env,limit=MAX_DUMP,
            timeout=300,reason="PG_DUMP")
        req(archive.startswith(b"PGDMP"),"DUMP_HEADER")
        after=report(psql,mode,env,token)
        req(not any(compare(before,after).values()),"SNAPSHOT_OR_SEQUENCE_DRIFT")
        holder.stdin.write(b"ROLLBACK;\n\\q\n");holder.stdin.flush();holder.stdin.close()
        req(holder.wait(timeout=15)==0,"SNAPSHOT_EXIT")
        return archive,before
    finally:
        if holder.poll() is None:holder.terminate()
        try:holder.wait(timeout=10)
        except subprocess.TimeoutExpired:holder.kill();holder.wait(timeout=5)
        holder.stdin.close();holder.stdout.close()

def frame(head,archive,raw):
    req(type(head) is str and re.fullmatch("[0-9a-f]{40}",head),"HEAD")
    req(type(archive) is bytes and 5<len(archive)<=MAX_DUMP and archive.startswith(b"PGDMP"),"ARCHIVE")
    parse(raw)
    meta=cap.canonical({"head":head,"archive_sha256":sha(archive),"report_sha256":sha(raw),
        "captured_utc":datetime.now(timezone.utc).isoformat()})
    result=MAGIC+struct.pack(">II",len(meta),len(raw))+meta+raw+archive
    req(len(result)<=MAX_FRAME,"FRAME_LIMIT")
    return result

def unframe(blob,head):
    req(type(blob) is bytes and len(MAGIC)+8<len(blob)<=MAX_FRAME and blob.startswith(MAGIC),"FRAME")
    m,n=struct.unpack(">II",blob[len(MAGIC):len(MAGIC)+8]);offset=len(MAGIC)+8
    req(0<m<=4096 and 0<n<=MAX_REPORT and offset+m+n+5<len(blob),"FRAME_LENGTH")
    meta=json.loads(blob[offset:offset+m].decode("ascii"),object_pairs_hook=cap.unique)
    raw=blob[offset+m:offset+m+n];archive=blob[offset+m+n:]
    req(type(meta) is dict and set(meta)=={"head","archive_sha256","report_sha256","captured_utc"}
        and meta["head"]==head and sha(archive)==meta["archive_sha256"] and sha(raw)==meta["report_sha256"]
        and archive.startswith(b"PGDMP") and len(archive)<=MAX_DUMP,"FRAME_INTEGRITY")
    stamp=datetime.fromisoformat(meta["captured_utc"])
    req(stamp.tzinfo is not None and stamp.utcoffset().total_seconds()==0,"FRAME_TIMESTAMP")
    parse(raw)
    return archive,raw

def encrypt(age,plain,options,env,*,local_tty=False):
    raw=checked([age,*options],payload=plain,env=env,limit=MAX_CIPHER,timeout=300,reason="AGE_ENCRYPT",local_tty=local_tty)
    req(raw.startswith(b"age-encryption.org/v1\n"),"AGE_HEADER")
    return raw

def decrypt(age,cipher,options,env,*,local_tty=False):
    req(type(cipher) is bytes and len(cipher)<=MAX_CIPHER and cipher.startswith(b"age-encryption.org/v1\n"),"AGE_HEADER")
    return checked([age,"--decrypt",*options],payload=cipher,env=env,limit=MAX_FRAME,timeout=300,reason="AGE_DECRYPT",local_tty=local_tty)

def publish_noreplace(fd,partial,name):
    """Atomic publication without replacing an existing backup.

    Android Python can omit os.link (observed in native Termux 3.14.10).
    Use libc renameat2(RENAME_NOREPLACE), not os.rename/os.replace and not a
    check-then-rename race. If the kernel/libc/filesystem cannot guarantee
    no replacement, fail closed before reading the authoritative database.
    """
    link=getattr(os,"link",None)
    if callable(link):
        link(partial,name,src_dir_fd=fd,dst_dir_fd=fd,follow_symlinks=False)
        os.unlink(partial,dir_fd=fd)
        return
    import ctypes
    import errno
    try:
        fn=ctypes.CDLL(None,use_errno=True).renameat2
    except AttributeError:
        raise Blocked("ATOMIC_NOREPLACE_UNAVAILABLE") from None
    fn.argtypes=[ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint]
    fn.restype=ctypes.c_int
    ctypes.set_errno(0)
    if fn(fd,os.fsencode(partial),fd,os.fsencode(name),1)!=0:
        error=ctypes.get_errno()
        if error==errno.EEXIST:raise FileExistsError(error,"BACKUP_NAME_COLLISION")
        if error in (errno.ENOSYS,errno.EINVAL,errno.EOPNOTSUPP):
            raise Blocked("ATOMIC_NOREPLACE_UNAVAILABLE")
        raise OSError(error,"ATOMIC_NOREPLACE_FAILED")


def publication_preflight(directory):
    """Synthetic ciphertext only, on the same filesystem, before SQL."""
    import tempfile
    fixture=b"age-encryption.org/v1\nF3B4 synthetic publication preflight"
    cap.private_dir(directory,os.geteuid())
    with tempfile.TemporaryDirectory(prefix="f3b4-compat-",dir=directory) as tmp:
        path=Path(tmp)
        name=persist(path,fixture)
        req((path/name).read_bytes()==fixture and len(list(path.iterdir()))==1,
            "PUBLICATION_PREFLIGHT_READBACK")
        # Exercise collision behavior on the actual filesystem, without
        # touching an existing operator backup.
        fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:
            partial=".f3b4-collision-probe.partial"
            f=os.open(partial,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=fd)
            with os.fdopen(f,"wb") as stream:
                stream.write(b"synthetic collision");stream.flush();os.fsync(stream.fileno())
            try:publish_noreplace(fd,partial,name)
            except FileExistsError:pass
            else:raise Blocked("PUBLICATION_COLLISION_ACCEPTED")
            req((path/name).read_bytes()==fixture,"PUBLICATION_COLLISION_CHANGED")
        finally:os.close(fd)
    print("F3B4_PUBLICATION_PREFLIGHT=PASS_ATOMIC_NOREPLACE",flush=True)


def persist(directory,cipher,*,kind="backup"):
    req(kind in ("backup","catalog_review","recovery_review","protected_backup"),"PUBLICATION_KIND")
    req(type(cipher) is bytes and 24<len(cipher)<=MAX_CIPHER
        and cipher.startswith(b"age-encryption.org/v1\n"),"AGE_HEADER")
    st=cap.private_dir(directory,os.geteuid())
    fd=os.open(directory,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    partial=".f3b4-"+secrets.token_hex(16)+".partial"
    name="F3B4_"+kind+"_"+secrets.token_hex(16)+".age"
    owned=False
    try:
        d=os.fstat(fd);req((d.st_dev,d.st_ino)==(st.st_dev,st.st_ino),"DIRECTORY_DRIFT")
        f=os.open(partial,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=fd)
        owned=True
        with os.fdopen(f,"wb") as stream:
            stream.write(cipher);stream.flush();os.fsync(stream.fileno())
            orig=os.fstat(stream.fileno())
        with os.fdopen(os.open(partial,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd),"rb") as stream:
            check=os.fstat(stream.fileno())
            req(stat.S_ISREG(check.st_mode) and check.st_uid==os.geteuid()
                and stat.S_IMODE(check.st_mode)==0o600 and check.st_nlink==1
                and (check.st_dev,check.st_ino)==(orig.st_dev,orig.st_ino)
                and stream.read(MAX_CIPHER+1)==cipher,"BACKUP_READBACK")
        publish_noreplace(fd,partial,name);owned=False
        final=os.stat(name,dir_fd=fd,follow_symlinks=False)
        req((final.st_dev,final.st_ino)==(orig.st_dev,orig.st_ino) and final.st_nlink==1,"PUBLICATION")
        os.fsync(fd)
        current=directory.lstat()
        req((current.st_dev,current.st_ino)==(st.st_dev,st.st_ino),"DIRECTORY_DRIFT")
        return name
    finally:
        try:
            if owned:
                try:os.unlink(partial,dir_fd=fd)
                except FileNotFoundError:pass
        finally:os.close(fd)

def native(head):
    cap.preflight(head)
    for name in ("frfinance_m18_15_f3b4_backup.py","frfinance_m18_15_f3b3a_catalog_capture.py","frfinance_m18_15_f3b2_semantic_review.py"):
        rel="backend/scripts/"+name;p=cap.ROOT/rel
        req(p.resolve(strict=True)==p and p.read_bytes()==subprocess.check_output(
            [str(cap.PREFIX/"bin/git"),"show",head+":"+rel],timeout=15),"SOURCE_BLOB")
    directory=cap.HOME/".local/share/fr-finance/dev-backups"
    cap.private_dir(directory,os.geteuid())
    tools={x:str(cap.PREFIX/"bin"/x) for x in ("psql","pg_dump","pg_restore","age")}
    for tool in tools.values():req(Path(tool).is_file() and os.access(tool,os.X_OK),"TOOL_MISSING")
    req(input("Confirme a autorizacao: "+APPROVAL+"\n").strip()==APPROVAL,"SPECIFIC_APPROVAL")
    publication_preflight(directory)
    cap.preflight(head)
    env={"HOME":str(cap.HOME),"PATH":str(cap.PREFIX/"bin"),"LC_ALL":"C","PGPASSFILE":"/dev/null",
        "PGCONNECT_TIMEOUT":"5","PGOPTIONS":"-c default_transaction_read_only=on -c lock_timeout=5000 -c statement_timeout=120000"}
    for tool in ("psql","pg_dump","pg_restore"):
        ver=checked([tools[tool],"--version"],env=env,limit=256,reason="PG_CLIENT_VERSION").decode("ascii").strip()
        req(re.fullmatch(re.escape(tool)+r" \(PostgreSQL\) 18(?:\.[0-9]+)?(?: .*)?",ver),"PG18_CLIENT")
    with warnings.catch_warnings():
        warnings.simplefilter("error",getpass.GetPassWarning)
        pw=getpass.getpass("Senha PostgreSQL local (oculta): ")
    req(bool(pw),"EMPTY_PASSWORD")
    env["PGPASSWORD"]=pw
    psql=[tools["psql"],"-X","-w","-qAt","-v","ON_ERROR_STOP=1","-h","127.0.0.1","-p","5433","-U","frc_ai_owner","-d",SOURCE]
    dump=[tools["pg_dump"],"-h","127.0.0.1","-p","5433","-U","frc_ai_owner"]
    try:
        archive,raw=snapshot_backup(psql,dump,"termux",env)
    finally:
        env.pop("PGPASSWORD",None);del pw
    checked([tools["pg_restore"],"--list"],payload=archive,env=env,limit=MAX_REPORT,reason="ARCHIVE_TOC",toc_only=True)
    cap.preflight(head)
    plain=frame(head,archive,raw)
    # age itself obtains the passphrase from the controlling tty. No
    # passphrase is accepted as an argument, environment variable or file.
    print("F3B4_AGE=ENTER_PASSPHRASE_LOCALLY",flush=True)
    cipher=encrypt(tools["age"],plain,["--passphrase"],env,local_tty=True)
    print("F3B4_AGE=CONFIRM_DECRYPT_LOCALLY",flush=True)
    verified=decrypt(tools["age"],cipher,[],env,local_tty=True)
    req(verified==plain and unframe(verified,head)==(archive,raw),"ENCRYPTED_READBACK")
    cap.preflight(head)
    name=persist(directory,cipher)
    print("F3B4_BACKUP="+name)
    print("F3B4_BACKUP_CUSTODY=0600_ENCRYPTED_READBACK_PASS")
    print("F3B4_TABLES="+str(len(parse(raw)["data"])))
    print("F3B4_SEQUENCE_STABILITY=BRACKETED_NOT_WRITE_FREEZE")
    print("F3B4_RESTORE=NOT_EXECUTED")
    print("F3B4_DB_WRITES=NONE")

def ci(cid,work,head,age,keygen):
    req(os.environ.get("GITHUB_ACTIONS")=="true" and os.geteuid()!=0
        and re.fullmatch("[0-9a-f]{64}",cid),"CI_ONLY")
    req(work.resolve(strict=True)==work and work.parent==Path("/tmp")
        and work.name.startswith("frfinance-f2b-integrated-ci-"),"CI_WORK")
    inspect=checked(["docker","inspect","-f",'{{.HostConfig.NetworkMode}}|{{.HostConfig.Privileged}}|{{.Config.Image}}|{{json .HostConfig.PortBindings}}',cid],
        reason="CI_INSPECT",limit=4096).decode().strip()
    req(inspect in ("none|false|postgres:18|{}","none|false|postgres:18|null"),"CI_CONTAINER")
    prefix=["docker","exec","-i","-u","postgres",cid]
    psql=[*prefix,"psql","-X","-w","-qAt","-v","ON_ERROR_STOP=1","-p","5433","-d",CI_DB]
    dump=[*prefix,"pg_dump","-p","5433"]
    def sql(value):
        checked(psql,payload=value.encode(),reason="CI_SQL")
    sql("""BEGIN READ WRITE;
CREATE TABLE public.f3b4_ci_identity (id bigint GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY, value text NOT NULL);
INSERT INTO public.f3b4_ci_identity(value) VALUES ('alpha'),('beta');
ALTER TABLE public.f3b4_ci_identity OWNER TO frc_ai_auth;
ALTER TABLE public.f3b4_ci_identity ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.f3b4_ci_identity FORCE ROW LEVEL SECURITY;
CREATE POLICY f3b4_ci_deny ON public.f3b4_ci_identity TO frc_ai_app USING (false);
GRANT SELECT ON public.f3b4_ci_identity TO frc_ai_app;
COMMIT;""")
    archive,before=snapshot_backup(psql,dump,"ci",None,during=lambda:sql(
        "BEGIN READ WRITE; UPDATE public.f3b4_ci_identity SET value='writer-after-snapshot' WHERE id=1; COMMIT;"))
    live=report(psql,"ci",None)
    req(compare(before,live)=={"context":0,"catalog":0,"data":1,"sequences":0},"CI_SHARED_SNAPSHOT")
    print("F3B4_CI_SHARED_SNAPSHOT=PASS")
    plain=frame(head,archive,before)
    key=work/"f3b4-ci-key"
    req(not key.exists(),"CI_KEY_EXISTS")
    checked([keygen,"-o",str(key)],reason="CI_KEYGEN")
    recipient=checked([keygen,"-y",str(key)],reason="CI_RECIPIENT").decode().strip()
    req(recipient.startswith("age1"),"CI_RECIPIENT")
    cipher=encrypt(age,plain,["--recipient",recipient],None)
    restored=decrypt(age,cipher,["--identity",str(key)],None)
    req(restored==plain and unframe(restored,head)==(archive,before),"CI_AGE_ROUNDTRIP")
    rc,_=run([age,"--decrypt","--identity",str(key)],payload=cipher[:-16],limit=MAX_FRAME)
    req(rc!=0,"CI_TRUNCATED_CIPHER")
    print("F3B4_CI_ENCRYPTION=PASS_TAMPER_REJECTED")
    # Exercise the recipient-bound transfer core using the same CI age
    # identity and PG18 fixture. No network or additional database.
    import frfinance_m18_15_f3b4_r1 as transfer
    challenge=secrets.token_hex(32)
    wire=transfer.seal(age,plain,head,head,challenge,recipient,None)
    received=transfer.open_sealed(age,wire,key,head,head,challenge,recipient,None)
    req(received==plain,"R1_TRANSFER_CONTENT")
    req(not any(transfer.reuse_differences(received,head,before).values())
        and transfer.reuse_differences(received,head,live)["data"]==1,"R1_REUSE_PROOF")
    for wrong in ("0"*64, "f"*64 if challenge!="f"*64 else "e"*64):
        try:transfer.open_sealed(age,wire,key,head,head,wrong,recipient,None)
        except transfer.backup.Blocked:pass
        else:raise Blocked("R1_WRONG_CHALLENGE_ACCEPTED")
    print("F3B4_R1_CI_BOUND_TRANSFER_REUSE=PASS")
    archive,before=unframe(received,head)
    sql("BEGIN READ WRITE; INSERT INTO public.f3b4_ci_identity(value) VALUES ('sequence-advance'); COMMIT;")
    changed=report(psql,"ci",None)
    req(compare(before,changed)["sequences"]==1,"CI_SEQUENCE_ADVANCE")
    restore=restore_args(["docker","exec","-i","-u","postgres","-e",
        "PGOPTIONS=-c default_transaction_read_only=off -c statement_timeout=120000",cid,"pg_restore","-p","5433"])
    rc,_=run(restore,payload=archive[:len(archive)//2],limit=MAX_REPORT,timeout=180)
    req(rc!=0 and not any(compare(changed,report(psql,"ci",None)).values()),"CI_RESTORE_ROLLBACK")
    print("F3B4_CI_RESTORE_ROLLBACK=PASS")
    # Use the same authenticated receiver/restore gate, with real age and
    # real PG18. No additional container, service, database or network.
    import frfinance_m18_15_f3b4_r2 as gate
    session=gate.Session(head,head,recipient)
    wire=transfer.seal(age,plain,head,head,session.challenge,recipient,None)
    received= session.receive(age,wire,key,sha(wire),None)
    try:session.receive(age,wire,key,sha(wire),None)
    except gate.b.Blocked:pass
    else:raise Blocked("R2_REPLAY_ACCEPTED")
    # Actual pre-existing role drift: must block before invoking restore.
    sql("BEGIN READ WRITE; CREATE ROLE f3b4_ci_r2_drift NOLOGIN; COMMIT;")
    try:
        try:gate.execute_ci(received,head,lambda:report(psql,"ci",None),
            lambda _:req(False,"R2_UNEXPECTED_WRITE"))
        except gate.b.Blocked as exc:req(str(exc)=="R2_GLOBAL_ROLES","R2_DRIFT_REASON")
        else:raise Blocked("R2_ROLE_DRIFT_ACCEPTED")
    finally:sql("BEGIN READ WRITE; DROP ROLE f3b4_ci_r2_drift; COMMIT;")
    gate.execute_ci(received,head,lambda:report(psql,"ci",None),
        lambda raw:checked(restore,payload=raw,limit=MAX_REPORT,timeout=180,reason="CI_RESTORE"))
    print("F3B4_R2_CI_ONE_SHOT_GLOBALS_RESTORE=PASS")
    # R3 uses the same fixture and proves that real RLS drift blocks
    # before a restore callback, and then verifies an exact restored state.
    import frfinance_m18_15_f3b4_r3 as protected
    sql("BEGIN READ WRITE; ALTER TABLE public.f3b4_ci_identity NO FORCE ROW LEVEL SECURITY; COMMIT;")
    weak=report(psql,"ci",None)
    sql("BEGIN READ WRITE; ALTER TABLE public.f3b4_ci_identity FORCE ROW LEVEL SECURITY; COMMIT;")
    try:protected.execute(archive,weak,lambda:report(psql,"ci",None),
        lambda _:req(False,"R3_UNEXPECTED_WRITE"))
    except protected.b.Blocked as exc:req(str(exc)=="R3_RLS_DOWNGRADE","R3_DRIFT_REASON")
    else:raise Blocked("R3_WEAK_RLS_ACCEPTED")
    sql("BEGIN READ WRITE; UPDATE public.f3b4_ci_identity SET value='r3-restore' WHERE id=1; COMMIT;")
    protected.execute(archive,before,lambda:report(psql,"ci",None),
        lambda raw:checked(restore,payload=raw,limit=MAX_REPORT,timeout=180,reason="CI_R3_RESTORE"))
    print("F3B4_R3_CI_PROTECTION_RESTORE=PASS")
    # Real age and real PG18 through the R5 framed receiver. The remote
    # namespace/host checks are not claimed by this CI fixture.
    import frfinance_m18_15_f3b4_r5 as supervisor
    session=gate.Session(head,head,recipient)
    nonce,dest=supervisor.parse_offer(supervisor.offer(head,head,session.challenge,recipient),head,head)
    packet=supervisor.request(transfer.seal(age,plain,head,head,nonce,dest,None))
    sealed,digest=supervisor.decode_request(packet)
    verified=session.receive(age,sealed,key,digest,None)
    a,report_expected=unframe(verified,head)
    sql("BEGIN READ WRITE; UPDATE public.f3b4_ci_identity SET value='r5-wire' WHERE id=1; COMMIT;")
    protected.execute(a,report_expected,lambda:report(psql,"ci",None),
        lambda raw:checked(restore,payload=raw,limit=MAX_REPORT,timeout=180,reason="CI_R5_RESTORE"))
    print("F3B4_R5_CI_FRAMED_RECEIVE_RESTORE=PASS")
    import tempfile as tf
    import frfinance_m18_15_f3b4_r6 as relay
    session=gate.Session(head,head,recipient)
    with tf.TemporaryFile() as channel:
        channel.write(supervisor.offer(head,head,session.challenge,recipient));channel.seek(0)
        _,nonce,dest=relay.read_offer(channel.fileno(),head,head)
    packet=supervisor.request(transfer.seal(age,plain,head,head,nonce,dest,None))
    with tf.TemporaryFile() as channel:
        channel.write(packet);channel.seek(0);transported=relay.read_packet(channel.fileno())
    sealed,digest=supervisor.decode_request(transported)
    verified=session.receive(age,sealed,key,digest,None)
    a,report_expected=unframe(verified,head)
    sql("BEGIN READ WRITE; UPDATE public.f3b4_ci_identity SET value='r6-wire' WHERE id=1; COMMIT;")
    protected.execute(a,report_expected,lambda:report(psql,"ci",None),
        lambda raw:checked(restore,payload=raw,limit=MAX_REPORT,timeout=180,reason="CI_R6_RESTORE"))
    print("F3B4_R6_CI_TRANSPORT_RESTORE=PASS")
    # Definition-level evidence from the same existing PG18 fixture.
    import frfinance_m18_15_f3b4_r9 as definitions
    def detail():
        return checked(psql,payload=definitions.sql("ci").encode(),limit=definitions.LIMIT,
            reason="R9_CI_CATALOG")
    original=detail()
    sql("""BEGIN READ WRITE;
ALTER TABLE public.f3b4_ci_identity ADD CONSTRAINT f3b4_r9_check CHECK (id>0) NOT VALID;
ALTER TABLE public.f3b4_ci_identity NO FORCE ROW LEVEL SECURITY;
ALTER POLICY f3b4_ci_deny ON public.f3b4_ci_identity USING (true);
COMMIT;""")
    try:
        review=definitions.review(original,detail())
        req(review["counts"]["constraints"]=={"candidate_only":1}
            and review["counts"]["relations"]=={"candidate_rls_weaker":1}
            and review["counts"]["policies"]=={"definition_changed":1},"R9_CI_DEFINITION_DELTA")
    finally:
        sql("""BEGIN READ WRITE;
ALTER TABLE public.f3b4_ci_identity DROP CONSTRAINT f3b4_r9_check;
ALTER TABLE public.f3b4_ci_identity FORCE ROW LEVEL SECURITY;
ALTER POLICY f3b4_ci_deny ON public.f3b4_ci_identity USING (false);
COMMIT;""")
    req(not any(definitions.review(original,detail())["counts"].values()),"R9_CI_CLEANUP")
    print("F3B4_R9_CI_DEFINITION_REVIEW=PASS")
    import frfinance_m18_15_f3b4_r10 as catalog_delivery
    from frfinance_m18_15_f3b3c_delivery import wire,report as parse_wire
    actual=detail()
    raw=parse_wire(wire(actual,definitions=True),0,definitions=True)
    req(raw==actual,"R10_CI_WIRE")
    record=catalog_delivery.evidence(head,head,actual,raw)
    req(catalog_delivery.decode_evidence(record,head,head)["production"]=="BLOCKED","R10_CI_EVIDENCE")
    encrypted=encrypt(age,record,["--recipient",recipient],None)
    req(decrypt(age,encrypted,["--identity",str(key)],None)==record,"R10_CI_ENCRYPTED_EVIDENCE")
    print("F3B4_R10_CI_PRIVATE_DEFINITION_DELIVERY=PASS")
    # Exact R11 security correction candidate, synthetic objects only.
    # Same existing isolated PG18, one transaction, no persistence.
    import frfinance_m18_15_f3b4_r12 as repair
    ddl="""BEGIN READ WRITE;
CREATE ROLE frc_ai_owner NOLOGIN NOSUPERUSER NOBYPASSRLS;
CREATE ROLE frcaixinha_verifier_role NOLOGIN NOSUPERUSER NOBYPASSRLS;
GRANT frcaixinha_verifier_role TO frc_ai_verifier;
CREATE TABLE public.credentials (user_id uuid PRIMARY KEY,password_hash text NOT NULL,private_note text);
ALTER TABLE public.credentials OWNER TO frc_ai_owner;
REVOKE ALL ON public.credentials FROM PUBLIC,frc_ai_app,frc_ai_auth,frc_ai_verifier;
INSERT INTO public.credentials VALUES ('aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa','synthetic','not-visible');
GRANT SELECT (user_id,password_hash) ON public.credentials TO frcaixinha_verifier_role;
"""
    for name,arity in repair.SIGNATURES.items():
        sig="public."+name+"("+",".join(["uuid"]*arity)+")"
        ddl+="CREATE FUNCTION "+sig+" RETURNS boolean LANGUAGE sql AS 'SELECT true';\n"
        ddl+="ALTER FUNCTION "+sig+" OWNER TO frc_ai_owner;\nGRANT EXECUTE ON FUNCTION "+sig+" TO PUBLIC;\n"
        if name.startswith("rls_"):ddl+="GRANT EXECUTE ON FUNCTION "+sig+" TO frc_ai_app;\n"
    ddl+=repair.CANDIDATE_SQL+"""
DO $r12$
DECLARE f record;
BEGIN
 FOR f IN SELECT oid,proname FROM pg_proc WHERE pronamespace='public'::regnamespace
 AND proname IN ('ensure_tenant_canonical_ledger_accounts','rls_is_master','rls_is_tenant_admin',
 'rls_user_active_tenants','rls_user_membership_ids','trg_tenant_create_default_ledger_accounts') LOOP
 IF EXISTS (SELECT 1 FROM pg_proc p CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
 WHERE p.oid=f.oid AND a.grantee=0 AND a.privilege_type='EXECUTE') OR
 has_function_privilege('frc_ai_auth',f.oid,'EXECUTE') OR has_function_privilege('frc_ai_verifier',f.oid,'EXECUTE') OR
 has_function_privilege('frc_ai_app',f.oid,'EXECUTE') IS DISTINCT FROM (f.proname LIKE 'rls_%')
 THEN RAISE EXCEPTION 'R12_CI_ACL'; END IF;
 END LOOP;
 IF NOT EXISTS (SELECT 1 FROM pg_class WHERE oid='public.credentials'::regclass AND relrowsecurity AND relforcerowsecurity)
 OR (SELECT count(*) FROM pg_policy WHERE polrelid='public.credentials'::regclass)<>2
 THEN RAISE EXCEPTION 'R12_CI_RLS'; END IF;
END $r12$;
SET LOCAL ROLE frc_ai_owner;
DO $owner$ BEGIN
 IF (SELECT count(*) FROM public.credentials)<>1 THEN RAISE EXCEPTION 'R12_CI_OWNER_SELECT'; END IF;
 UPDATE public.credentials SET password_hash='synthetic-rotated';
 IF NOT FOUND THEN RAISE EXCEPTION 'R12_CI_OWNER_UPDATE'; END IF;
END $owner$;
RESET ROLE;
SET LOCAL ROLE frc_ai_verifier;
DO $verifier$ BEGIN
 IF NOT EXISTS(SELECT 1 FROM public.credentials WHERE password_hash='synthetic-rotated')
 THEN RAISE EXCEPTION 'R12_CI_VERIFIER_READ'; END IF;
 BEGIN PERFORM private_note FROM public.credentials; RAISE EXCEPTION 'R12_CI_EXTRA_COLUMN'; EXCEPTION WHEN insufficient_privilege THEN NULL; END;
 BEGIN UPDATE public.credentials SET password_hash='forbidden'; RAISE EXCEPTION 'R12_CI_VERIFIER_WRITE'; EXCEPTION WHEN insufficient_privilege THEN NULL; END;
END $verifier$;
RESET ROLE;
SET LOCAL ROLE frc_ai_app;
DO $app$ BEGIN
 IF NOT public.rls_is_master(NULL::uuid) THEN RAISE EXCEPTION 'R12_CI_HELPER'; END IF;
 BEGIN PERFORM password_hash FROM public.credentials; RAISE EXCEPTION 'R12_CI_APP_READ'; EXCEPTION WHEN insufficient_privilege THEN NULL; END;
 BEGIN PERFORM public.ensure_tenant_canonical_ledger_accounts(NULL::uuid); RAISE EXCEPTION 'R12_CI_LEDGER_DIRECT'; EXCEPTION WHEN insufficient_privilege THEN NULL; END;
END $app$;
RESET ROLE;
SET LOCAL ROLE frc_ai_auth;
DO $auth$ BEGIN
 BEGIN PERFORM password_hash FROM public.credentials; RAISE EXCEPTION 'R12_CI_AUTH_READ'; EXCEPTION WHEN insufficient_privilege THEN NULL; END;
END $auth$;
RESET ROLE;
ROLLBACK;"""
    baseline=report(psql,"ci",None)
    sql(ddl)
    req(not any(compare(baseline,report(psql,"ci",None)).values()),"R12_CI_ROLLBACK")
    print("F3B4_R12_CI_SECURITY_CANDIDATE_ROLLBACK=PASS")
    # R13: validate the limited typed-array normalization and show that
    # apparently similar predicates can differ. Existing disposable PG18 only.
    import frfinance_m18_15_f3b4_r13 as structural
    a_expr="(status::text = ANY ((ARRAY['OPEN'::varchar,'PENDING'::varchar])::text[]))"
    z_expr="(status::text = ANY (ARRAY['OPEN'::text,'PENDING'::text]))"
    req(structural.check("CHECK ("+a_expr+")")==structural.check("CHECK ("+z_expr+")"),"R13_CI_STRUCTURE")
    baseline=report(psql,"ci",None)
    sql("""BEGIN READ WRITE;
CREATE TEMP TABLE f3b4_r13_values (status varchar(30));
INSERT INTO f3b4_r13_values VALUES (NULL),('OPEN'),('PENDING'),('CLOSED'),('open'),('OPEN '),('');
DO $r13$ BEGIN
 IF EXISTS (SELECT 1 FROM f3b4_r13_values WHERE """+a_expr+" IS DISTINCT FROM "+z_expr+""")
 OR NOT EXISTS (SELECT 1 FROM f3b4_r13_values WHERE """+a_expr+" IS DISTINCT FROM "+z_expr.replace(" = "," <> ")+""")
 THEN RAISE EXCEPTION 'R13_CI_PREDICATE'; END IF;
END $r13$;
CREATE TEMP TABLE f3b4_r13_a (id int,status varchar(30));
CREATE TEMP TABLE f3b4_r13_z (id int,status varchar(30));
CREATE UNIQUE INDEX f3b4_r13_a_idx ON f3b4_r13_a(id) WHERE """+a_expr+""";
CREATE UNIQUE INDEX f3b4_r13_z_idx ON f3b4_r13_z(id) WHERE """+z_expr+""";
INSERT INTO f3b4_r13_a VALUES (1,'OPEN'),(1,'CLOSED'),(1,NULL),(1,'CLOSED');
INSERT INTO f3b4_r13_z SELECT * FROM f3b4_r13_a;
DO $r13idx$ BEGIN
 BEGIN INSERT INTO f3b4_r13_a VALUES(1,'PENDING'); RAISE EXCEPTION 'R13_CI_A_UNIQUENESS'; EXCEPTION WHEN unique_violation THEN NULL; END;
 BEGIN INSERT INTO f3b4_r13_z VALUES(1,'PENDING'); RAISE EXCEPTION 'R13_CI_Z_UNIQUENESS'; EXCEPTION WHEN unique_violation THEN NULL; END;
END $r13idx$;
ROLLBACK;""")
    req(not any(compare(baseline,report(psql,"ci",None)).values()),"R13_CI_ROLLBACK")
    print("F3B4_R13_CI_STRUCTURAL_PREDICATES_INDEX_ROLLBACK=PASS")
    # R14: real PG18 deparser and actual boundary/negative insert tests.
    # Only temporary synthetic tables within the existing CI database.
    import frfinance_m18_15_f3b4_r14 as reason
    baseline=report(psql,"ci",None)
    reason_raw=checked(psql,payload=("""BEGIN READ WRITE;
SET LOCAL search_path=pg_catalog,pg_temp;
CREATE TEMP TABLE f3b4_r14_a (reason text NOT NULL CONSTRAINT r14_rule """+reason.CANONICAL+""");
CREATE TEMP TABLE f3b4_r14_z (reason text NOT NULL CONSTRAINT r14_rule
 CHECK (((length(btrim(reason)) >= 8) AND (length(btrim(reason)) <= 160)) AND (reason = btrim(reason))));
SELECT pg_get_constraintdef(oid,false) FROM pg_constraint
 WHERE conname='r14_rule' AND conrelid IN ('pg_temp.f3b4_r14_a'::regclass,'pg_temp.f3b4_r14_z'::regclass)
 ORDER BY conrelid;
DO $r14$
DECLARE t text; v text; allowed boolean;
BEGIN
 FOREACH t IN ARRAY ARRAY['f3b4_r14_a','f3b4_r14_z'] LOOP
  FOR v,allowed IN SELECT * FROM (VALUES
   ('12345678',true),(repeat('a',160),true),('1234 678',true),(repeat('a',7),false),
   (repeat('a',161),false),(' 12345678',false),('12345678 ',false),('',false),
   ('        ',false),(NULL::text,false)) q(v,allowed) LOOP
   BEGIN
    EXECUTE format('INSERT INTO pg_temp.%I(reason) VALUES ($1)',t) USING v;
    IF NOT allowed THEN RAISE EXCEPTION 'R14_CI_ACCEPTED_INVALID'; END IF;
   EXCEPTION WHEN check_violation OR not_null_violation THEN
    IF allowed THEN RAISE EXCEPTION 'R14_CI_REJECTED_VALID'; END IF;
   END;
  END LOOP;
  IF (SELECT count(*) FROM pg_temp.f3b4_r14_a)>3 OR
     (SELECT count(*) FROM pg_temp.f3b4_r14_z)>3
  THEN RAISE EXCEPTION 'R14_CI_INVALID_COUNT'; END IF;
 END LOOP;
 IF (SELECT count(*) FROM pg_temp.f3b4_r14_a)<>3 OR
    (SELECT count(*) FROM pg_temp.f3b4_r14_z)<>3
 THEN RAISE EXCEPTION 'R14_CI_COUNT'; END IF;
END $r14$;
ROLLBACK;
""").encode(),env=None,limit=MAX_REPORT,timeout=180,reason="R14_CI_REASON")
    lines=reason_raw.decode("ascii").splitlines()
    req(len(lines)==2 and all(reason.matches_rule(x) for x in lines),"R14_CI_DEPARSE")
    req(not any(compare(baseline,report(psql,"ci",None)).values()),"R14_CI_ROLLBACK")
    print("F3B4_R14_CI_REASON_DEPARSE_BOUNDARIES_ROLLBACK=PASS")
    # R15: actual custom archive, COPY decoder and INSERT reconstruction
    # under the existing non-superuser owner with FORCE RLS. No RLS bypass
    # during recovery, no trigger disabling, no sequence edits.
    import frfinance_m18_15_f3b4_r15 as recovery
    initial=report(psql,"ci",None)
    sql("""BEGIN READ WRITE;
CREATE TABLE public.f3b4_r15_parent (id bigint PRIMARY KEY, label text NOT NULL CHECK (length(label)>0));
CREATE TABLE public.f3b4_r15_child (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 parent_id bigint NOT NULL REFERENCES public.f3b4_r15_parent(id), payload text, binary_value bytea);
ALTER TABLE public.f3b4_r15_parent OWNER TO frc_ai_auth;
ALTER TABLE public.f3b4_r15_child OWNER TO frc_ai_auth;
ALTER TABLE public.f3b4_r15_parent ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.f3b4_r15_parent FORCE ROW LEVEL SECURITY;
ALTER TABLE public.f3b4_r15_child ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.f3b4_r15_child FORCE ROW LEVEL SECURITY;
CREATE POLICY f3b4_r15_parent_owner ON public.f3b4_r15_parent TO frc_ai_auth
 USING (true) WITH CHECK (label <> 'blocked');
CREATE POLICY f3b4_r15_child_owner ON public.f3b4_r15_child TO frc_ai_auth USING (true) WITH CHECK (true);
SET LOCAL ROLE frc_ai_auth;
SET LOCAL row_security=on;
INSERT INTO public.f3b4_r15_parent VALUES (1,'ok'),(2,'Belém');
INSERT INTO public.f3b4_r15_child(parent_id,payload,binary_value) VALUES
 (1,E'quote\\' backslash\\\\ tab\\t LF\\n CR\\r',decode('00275c0aff','hex')),
 (2,NULL,NULL),(1,'',decode('','hex'));
COMMIT;""")
    original=report(psql,"ci",None)
    expected=parse(original)
    selected={"f3b4_r15_parent","f3b4_r15_child"}
    archive15=checked([*dump,"-w","--format=custom","--dbname="+CI_DB,
        "--table=public.f3b4_r15_parent","--table=public.f3b4_r15_child",
        "--table=public.f3b4_r15_child_id_seq"],
        limit=MAX_DUMP,timeout=180,reason="R15_CI_ARCHIVE")
    tables,seq=recovery.extract([*prefix,"pg_restore"],archive15)
    subset={"data":{n:expected["data"][n] for n in selected},
        "sequences":{n:v for n,v in expected["sequences"].items() if n=="f3b4_r15_child_id_seq"}}
    recovery.coverage(tables,seq,subset)
    sql("""BEGIN READ WRITE;
SET LOCAL ROLE frc_ai_auth;
SET LOCAL row_security=on;
DELETE FROM public.f3b4_r15_child;
DELETE FROM public.f3b4_r15_parent;
COMMIT;""")
    target=report(psql,"ci",None);current=parse(target)
    load=recovery.plan(expected,current,expected,[("f3b4_r15_child","f3b4_r15_parent")])
    req(load==["f3b4_r15_parent","f3b4_r15_child"],"R15_CI_LOAD_ORDER")
    cols={"f3b4_r15_parent":("id","label"),"f3b4_r15_child":("id","parent_id","payload","binary_value")}
    inserts=recovery.render(tables,load,cols)
    start=b"""BEGIN READ WRITE;
SET LOCAL ROLE frc_ai_auth;
SET LOCAL row_security=on;
SET LOCAL search_path=pg_catalog;
SET LOCAL standard_conforming_strings=on;
SET LOCAL DateStyle='ISO, YMD';
SET LOCAL IntervalStyle='postgres';
SET LOCAL TIME ZONE 'UTC';
DO $r15role$ BEGIN
 IF current_user<>'frc_ai_auth' OR current_setting('row_security')<>'on' OR
 EXISTS (SELECT 1 FROM pg_roles WHERE rolname=current_user AND (rolsuper OR rolbypassrls))
 THEN RAISE EXCEPTION 'R15_CI_ROLE_SCOPE'; END IF;
END $r15role$;
"""
    # Negative real transaction: forbidden row must reject and undo the
    # preceding legitimate insert. No nextval is used in this path.
    bad=b"INSERT INTO public.f3b4_r15_parent (id,label) VALUES (99,'blocked');\n"
    rc,_=run(psql,payload=start+inserts+bad+b"COMMIT;\n",limit=MAX_REPORT)
    req(rc!=0 and not any(compare(target,report(psql,"ci",None)).values()),"R15_CI_RLS_ROLLBACK")
    checked(psql,payload=start+inserts+b"COMMIT;\n",reason="R15_CI_INSERT_RECOVERY")
    recovery.verify(expected,expected,parse(report(psql,"ci",None)))
    # Destroy only the two explicitly created synthetic fixture tables.
    sql("BEGIN READ WRITE; DROP TABLE public.f3b4_r15_child; DROP TABLE public.f3b4_r15_parent; COMMIT;")
    req(not any(compare(initial,report(psql,"ci",None)).values()),"R15_CI_FIXTURE_CLEANUP")
    print("F3B4_R15_CI_DATA_ONLY_RLS_RECOVERY=PASS")
    # R16 fingerprint/metadata capture in the same existing disposable PG18.
    import frfinance_m18_15_f3b4_r16_catalog as loadmeta
    raw=checked(psql,payload=loadmeta.sql("ci").encode(),limit=loadmeta.LIMIT,timeout=180,reason="R16_CI_QUERY")
    captured,metadata,role=loadmeta.parse(raw)
    req(captured==parse(report(psql,"ci",None)) and set(metadata)==set(captured["data"])
        and role["name"]=="postgres" and role["superuser"],"R16_CI_FINGERPRINT")
    req(metadata["f3b4_ci_identity"]["force"] and
        any(c[0]=="id" and c[2]=="d" for c in metadata["f3b4_ci_identity"]["columns"]),"R16_CI_METADATA")
    print("F3B4_R16_CI_READONLY_METADATA_FINGERPRINTS=PASS")
    # R17: independent real PG18 snapshots, detect a committed writer
    # between reads, no claim of a write freeze. Existing synthetic fixture.
    import frfinance_m18_15_f3b4_r17 as freshness
    old=report(psql,"ci",None)
    old_parsed=parse(old)
    role={"name":"frc_ai_owner","superuser":False,"bypassrls":True,"createrole":False}
    first=parse(report(psql,"ci",None));second=parse(report(psql,"ci",None))
    stable=freshness.assess(old_parsed,old_parsed,role,first,second)
    req(stable["source_matches_backup_both_reads"] and stable["source_stable_between_reads"]
        and stable["target_role_privileges"]==["bypassrls"],"R17_CI_STABLE")
    sql("BEGIN READ WRITE; UPDATE public.f3b4_ci_identity SET value='r17-committed-writer' WHERE id=1; COMMIT;")
    changed=parse(report(psql,"ci",None))
    moving=freshness.assess(old_parsed,old_parsed,role,second,changed)
    req(not moving["source_stable_between_reads"] and not moving["source_matches_backup_both_reads"]
        and moving["source_between_read_differences"]["data"]==["f3b4_ci_identity"],"R17_CI_MOVEMENT")
    stale=freshness.assess(old_parsed,old_parsed,role,changed,changed)
    req(stale["source_stable_between_reads"] and not stale["source_matches_backup_both_reads"],"R17_CI_STALE")
    # Reuse the pre-existing authenticated CI restoration fixture only.
    protected.execute(archive,before,lambda:report(psql,"ci",None),
        lambda raw:checked(restore,payload=raw,limit=MAX_REPORT,timeout=180,reason="R17_CI_FIXTURE_RESTORE"))
    req(not any(compare(old,report(psql,"ci",None)).values()),"R17_CI_FIXTURE_PRESERVATION")
    print("F3B4_R17_CI_FRESHNESS_MOVEMENT_STALE=PASS")
    # R18 live runtime-role SQL against actual PostgreSQL 18. The existing
    # synthetic CI logins are reused; all negative privilege mutations roll
    # back. No new role/database, no operational privileges changed.
    import importlib.util
    spec=importlib.util.spec_from_file_location("r18_runtime_role",
        Path(__file__).resolve().parents[1]/"app"/"runtime_role_boundary.py")
    guard=importlib.util.module_from_spec(spec);spec.loader.exec_module(guard)
    baseline=report(psql,"ci",None)
    def probe(change,expected,failed=()):
        # Fixed, CI-only substitutions of the asyncpg parameters.
        q=guard.SQL.replace("$1","'frc_ai_app'").replace("$2","'frcaixinha_app_role'").replace("$3","'"+CI_DB+"'").replace("$4","5433")
        payload=("BEGIN READ WRITE;\n"+change+"\nSET SESSION AUTHORIZATION "+expected+
            ";\nSET LOCAL row_security=on;\nSELECT row_to_json(proof) FROM ("+q+") proof;\nRESET SESSION AUTHORIZATION;\nROLLBACK;\n").encode()
        raw=checked(psql,payload=payload,reason="R18_CI_PROBE")
        value=json.loads(raw)
        req(set(value)==set(guard.FIELDS) and all(value[k] is False for k in failed),"R18_CI_NEGATIVE")
        if not failed:guard.validate(value)
        else:
            try:guard.validate(value)
            except guard.RuntimeRoleBlocked:pass
            else:raise Blocked("R18_CI_ACCEPTED")
        req(not any(compare(baseline,report(psql,"ci",None)).values()),"R18_CI_ROLLBACK")
    probe("","frc_ai_app")
    probe("","frc_ai_auth",("identity_ok",))
    probe("ALTER ROLE frc_ai_app BYPASSRLS;","frc_ai_app",("attributes_ok",))
    probe("GRANT pg_read_all_data TO frc_ai_app;","frc_ai_app",("membership_ok",))
    probe("GRANT frc_ai_auth TO frc_ai_app;","frc_ai_app",("membership_ok",))
    probe("GRANT frc_ai_verifier TO frc_ai_auth; GRANT frc_ai_auth TO frc_ai_app WITH INHERIT FALSE, SET FALSE;",
        "frc_ai_app",("membership_ok",))
    probe("GRANT frc_ai_auth TO frc_ai_app WITH ADMIN OPTION;","frc_ai_app",("admin_ok",))
    probe("ALTER TABLE public.f3b4_ci_identity OWNER TO frc_ai_app;","frc_ai_app",("ownership_ok",))
    print("F3B4_R18_CI_LIVE_ROLE_BOUNDARY_ROLLBACK=PASS")

    # R19 reconstructs the exact original archive into typed temporary tables
    # without changing any public relation, ACL, RLS, trigger or sequence.
    import frfinance_m18_15_f3b4_r19 as reconstruct
    baseline=report(psql,"ci",None)
    result=reconstruct.reconstruct(archive,before,psql,[*prefix,"pg_restore"],None,
        oracle=False,check=lambda:req(os.environ.get("GITHUB_ACTIONS")=="true","R19_CI_ONLY"))
    req(result["tables"]==len(parse(before)["data"]) and
        result["public_catalog_and_data"]=="UNCHANGED","R19_CI_RESULT")
    req(not any(compare(baseline,report(psql,"ci",None)).values()),"R19_CI_PUBLIC_PRESERVATION")
    # Real typed reconstruction with same row count but changed bytes must fail.
    rows,seq=reconstruct.data.extract([*prefix,"pg_restore"],archive,None)
    _,metadata,_=reconstruct.meta.parse(checked(psql,payload=reconstruct.meta.sql("ci").encode(),
        limit=reconstruct.meta.LIMIT,reason="R19_CI_META"))
    name="f3b4_ci_identity"
    cols,values=rows[name]
    changed=list(values[0]);changed[cols.index("value")]=b"wrong-fingerprint"
    rows[name]=(cols,[tuple(changed),*values[1:]])
    raw=checked(psql,payload=reconstruct.build_sql(rows,metadata,oracle=False),
        limit=MAX_REPORT,reason="R19_CI_TAMPER_RECONSTRUCTION")
    try:reconstruct.verify_rows(raw,parse(before))
    except Blocked as exc:req(str(exc)=="R19_ROW_FINGERPRINT_MISMATCH","R19_CI_TAMPER_REASON")
    except reconstruct.b.Blocked as exc:req(str(exc)=="R19_ROW_FINGERPRINT_MISMATCH","R19_CI_TAMPER_REASON")
    else:raise Blocked("R19_CI_TAMPER_ACCEPTED")
    req(not any(compare(baseline,report(psql,"ci",None)).values()),"R19_CI_TAMPER_PRESERVATION")
    print("F3B4_R19_CI_TYPED_DATA_RECONSTRUCTION=PASS")

    # R20: existing isolated PG18, exact protected catalog snapshot and
    # full restore using that archive, never the old archive's DDL.
    import frfinance_m18_15_f3b4_r20 as r20
    def r20report():
        raw=checked(psql,payload=loadmeta.sql("ci").encode(),
            limit=loadmeta.LIMIT,reason="R20_CI_META")
        parsed,m,role=loadmeta.parse(raw)
        base=report(psql,"ci",None)
        req(parse(base)==parsed,"R20_CI_REPORT")
        return base,m,role
    def r20dump():
        return checked([*dump,"-w","--format=custom","--dbname="+CI_DB],
            limit=MAX_DUMP,timeout=120,reason="R20_CI_DUMP")
    def typed_query(payload):
        return checked(psql,payload=payload,limit=MAX_REPORT,timeout=180,reason="R20_CI_TYPED_ARCHIVE")
    import frfinance_m18_15_f3b4_r21 as r21
    retained=[]
    spec=(head,secrets.token_hex(32),recipient)
    import frfinance_m18_15_f3b4_r6 as wire21
    good=wire21.export_challenge(spec,recipient)
    other=(head,"f"*64 if spec[1]!="f"*64 else "e"*64,recipient)
    altered=gate.Session(head,head,recipient,challenge=wire21.export_challenge(other,recipient))
    original=frame(head,archive,before)
    inbound=transfer.seal(age,original,head,head,good,recipient,None)
    try:altered.receive(age,inbound,key,sha(inbound),None)
    except gate.b.Blocked:pass
    else:raise Blocked("R21_CI_RECIPIENT_SUBSTITUTION_ACCEPTED")
    bound=gate.Session(head,head,recipient,challenge=good)
    req(bound.receive(age,inbound,key,sha(inbound),None)==original,"R21_CI_BOUND_INPUT")
    def retain(archive_bytes,protected_report):
        r21.content(before,protected_report,oracle=False)
        retained.append(r21.wrap(age,archive_bytes,protected_report,spec,None))
    result=r20.rehearse(archive,before,r20report,r20dump,
        lambda raw:reconstruct.data.extract([*prefix,"pg_restore"],raw),
        lambda raw:checked(restore,payload=raw,limit=MAX_REPORT,timeout=180,reason="R20_CI_RESTORE"),
        lambda:req(os.environ.get("GITHUB_ACTIONS")=="true","R20_CI_ONLY"),oracle=False,typed_query=typed_query,retain=retain)
    req(result["catalog"]=="EXACT_PROTECTED_BASELINE" and
        not any(compare(baseline,report(psql,"ci",None)).values()),"R20_CI_RESTORE_VERIFY")
    print("F3B4_R20_CI_PROTECTED_LOGICAL_RESTORE=PASS")
    req(len(retained)==1,"R21_CI_RETAIN_COUNT")
    # Same existing CI work directory and key. Persist ciphertext only.
    path=r21.store_cipher(work,retained[0])
    try:
        retained_plain=r21.unwrap(age,r21.read_cipher(work),key,spec,None,before,oracle=False)
        stored,protected_report=unframe(retained_plain,head)
        req(not any(compare(protected_report,report(psql,"ci",None)).values()),"R21_CI_BEFORE")
        r21_restore=lambda raw:checked(restore,payload=raw,limit=MAX_REPORT,timeout=180,reason="R21_CI_RESTORE")
        protected.execute(stored,protected_report,lambda:report(psql,"ci",None),r21_restore)
        req(not any(compare(protected_report,report(psql,"ci",None)).values()),"R21_CI_AFTER")
        try:r21.unwrap(age,retained[0],key,(head,"f"*64 if spec[1]!="f"*64 else "e"*64,recipient),None,before,oracle=False)
        except r21.b.Blocked:pass
        else:raise Blocked("R21_CI_RETURN_BINDING_ACCEPTED")
    finally:path.unlink()
    print("F3B4_R21_CI_ENCRYPTED_EXTERNAL_ARCHIVE_RESTORE=PASS")

    # R20-R2 regression: an actual PG18 typed timestamp field can have
    # distinct text for the same instant. No normalization of arbitrary data.
    # Use existing CI only; create and remove a single synthetic fixture.
    sql("""BEGIN READ WRITE;
        CREATE TABLE public.f3b4_r20_format
        (id integer PRIMARY KEY, stamp timestamptz NOT NULL, label text);
        INSERT INTO public.f3b4_r20_format VALUES
        (1,'2026-12-06 10:00:00+00','first'),(2,'2026-12-06 10:00:00+00',NULL);
        COMMIT;""")
    try:
        source_raw,metadata,role=r20report()
        expected=parse(source_raw)
        name="f3b4_r20_format"
        meta={name:metadata[name]}
        subset={**expected,"data":{name:expected["data"][name]},"sequences":{}}
        columns=("id","stamp","label")
        rows={name:(columns,[(b"1",b"2026-12-06 10:00:00+00",b"first"),(b"2",b"2026-12-06 10:00:00+00",None)])}
        alternate={name:(columns,[(b"2",b"2026-12-06 07:00:00-03",None),(b"1",b"2026-12-06 07:00:00-03",b"first")])}
        check=lambda:req(os.environ.get("GITHUB_ACTIONS")=="true","R20_CI_ONLY")
        req(not r20.rows_match(rows,alternate),"R20_CI_DISTINCT_TEXT")
        req(r20.verify_candidate(alternate,{},subset,subset,meta,rows,{},typed_query,check,oracle=False)
            =="TYPED_FINGERPRINTS_MATCH","R20_CI_FORMAT_EQUIVALENCE")
        print("F3B4_R20_CI_EQUIVALENT_OFFSET=PASS",flush=True)
        for label,bad in (
            ("INSTANT",{name:(columns,[(b"1",b"2026-12-06 07:00:01-03",b"first"),alternate[name][1][0]])}),
            ("TEXT",{name:(columns,[(b"1",b"2026-12-06 07:00:00-03",b"changed"),alternate[name][1][0]])}),
            ("NULL",{name:(columns,[(b"1",b"2026-12-06 07:00:00-03",b"first"),(b"2",b"2026-12-06 07:00:00-03",b"")])}),
        ):
            try:r20.verify_candidate(bad,{},subset,subset,meta,rows,{},typed_query,check,oracle=False)
            # This file runs as __main__; R20 imports it by module name.
            # Catch the exact verifier exception, not an unrelated RuntimeError.
            except r20.b.Blocked as exc:req(str(exc)=="R19_ROW_FINGERPRINT_MISMATCH","R20_CI_BAD_REASON")
            else:raise Blocked("R20_CI_BAD_ACCEPTED")
            print("F3B4_R20_CI_TAMPER_"+label+"=REJECTED",flush=True)
        req(not any(compare(source_raw,report(psql,"ci",None)).values()),"R20_CI_FORMAT_PRESERVATION")
    finally:sql("BEGIN READ WRITE; DROP TABLE public.f3b4_r20_format; COMMIT;")
    req(not any(compare(baseline,report(psql,"ci",None)).values()),"R20_CI_FORMAT_CLEANUP")
    print("F3B4_R20_CI_TYPED_ARCHIVE_EQUIVALENCE=PASS")
    print("F3B4_CI_RESTORE_CATALOG_DATA_SEQUENCE=PASS")
    print("F3B4_CI_ONLY=PASS")

def main(args):
    resource.setrlimit(resource.RLIMIT_CORE,(0,0));os.umask(0o077)
    if args==["--review"]:
        print("F3B4_NATIVE_BACKUP=REQUIRES_APPROVED_SHA_AND_AUTHORIZATION")
        print("F3B4_ORACLE_RESTORE=NOT_IMPLEMENTED")
    elif len(args)==3 and args[:2]==["--termux-backup","--expected-head"]:native(args[2])
    elif len(args)==6 and args[0]=="--ci":ci(args[1],Path(args[2]),args[3],args[4],args[5])
    else:raise Blocked("MODE")
    return 0

if __name__=="__main__":
    try:rc=main(sys.argv[1:])
    except BaseException as e:
        print("F3B4_BLOCKED="+type(e).__name__)
        if isinstance(e,OSError) and isinstance(e.errno,int):print("F3B4_OS_ERRNO="+str(e.errno))
        if isinstance(e,AttributeError) and isinstance(e.name,str) and re.fullmatch("[A-Za-z_][A-Za-z0-9_]*",e.name):print("F3B4_ATTRIBUTE="+e.name)
        if isinstance(e,RuntimeError) and re.fullmatch("[A-Z0-9_]{1,100}",str(e)):print("F3B4_REASON="+str(e))
        rc=1
    print("F3B4_AUTHORITY=TERMUX_UNCHANGED")
    print("F3B4_PRODUCTION=BLOCKED")
    sys.exit(rc)
