#!/usr/bin/env python3
"""R70: physical offline E6 rollback archive, external Termux custody.

One bounded gzip tar in memory, over existing strict SSH, then age passphrase
encryption and readback locally. No plaintext archive on disk, no DB start,
SQL, restore to a filesystem or write to either PGDATA. No apply mode.
"""
import contextlib
import gzip
import hashlib
import io
import ipaddress
import json
import os
from pathlib import Path, PurePosixPath
import re
import resource
import secrets
import shlex
import stat
import subprocess
import sys
import tarfile
import types

SELF="frfinance_m18_15_f3b4_r70_physical_backup.py"
R69="frfinance_m18_15_f3b4_r69_persistent_review.py"
REVIEW_HEAD="58a12babb08f2b3627f1744f46d3d4e58021321e"
REVIEW_BLOB="573362b13b63f373a861e48f60ec9f118fdd65f7"
CANDIDATE=Path("/var/lib/postgresql/18/.frfinance-e6-e2-a121fb7752e2078f-r1")
ROOT=Path("/data/data/com.termux/files/home/fr-finance")
PREFIX=ROOT.parent.parent/"usr"
LIMIT=16*1024*1024
PLAIN_LIMIT=128*1024*1024
META_LIMIT=4096
MAGIC=b"FRFINANCE-R70-V1\n"
APPROVAL="AUTORIZO_R70_BACKUP_FISICO_E6_CIFRADO_SEM_BANCO_SEM_STARTS"

class Blocked(RuntimeError):pass
def req(ok,reason):
    if not ok:raise Blocked(reason)
def sha(v):return hashlib.sha256(v).hexdigest()
def blob(v):return hashlib.sha1(("blob %d\0"%len(v)).encode()+v).hexdigest()
def canonical(v):return json.dumps(v,sort_keys=True,separators=(",",":"),ensure_ascii=True).encode("ascii")
def pin(v,n=64):return type(v) is str and re.fullmatch("[0-9a-f]{%d}"%n,v) is not None and v!="0"*n

class BoundedBuffer(io.BytesIO):
    def write(self,data):
        req(self.tell()+len(data)<=LIMIT-META_LIMIT,"R70_COMPRESSED_LIMIT")
        return super().write(data)

def relative(name):
    req(type(name) is str and 0<len(name)<=1024 and "\\" not in name
        and not any(ord(c)<32 or ord(c)==127 for c in name),"R70_PATH")
    p=PurePosixPath(name)
    req(not p.is_absolute() and ".." not in p.parts and str(p)==name,"R70_PATH")
    return name

def stat_key(s):
    return (s.st_dev,s.st_ino,s.st_mode,s.st_uid,s.st_gid,s.st_nlink,s.st_size,s.st_mtime_ns,s.st_ctime_ns)

def capture(root):
    req(root.is_absolute() and root.resolve(strict=True)==root,"R70_ROOT")
    base=root.lstat();req(stat.S_ISDIR(base.st_mode),"R70_ROOT")
    output=BoundedBuffer();total=0;count=0
    with gzip.GzipFile(fileobj=output,mode="wb",mtime=0,compresslevel=6) as zipped:
        with tarfile.open(fileobj=zipped,mode="w|",format=tarfile.GNU_FORMAT) as archive:
            for path in [root,*sorted(root.rglob("*"),key=lambda p:p.as_posix())]:
                st=path.lstat();name=relative(str(path.relative_to(root)));count+=1
                req(count<=100000 and st.st_dev==base.st_dev
                    and (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode)),"R70_ENTRY")
                info=tarfile.TarInfo(name);info.mode=stat.S_IMODE(st.st_mode)
                info.uid=st.st_uid;info.gid=st.st_gid;info.mtime=int(st.st_mtime)
                if stat.S_ISDIR(st.st_mode):
                    info.type=tarfile.DIRTYPE;archive.addfile(info)
                else:
                    req(st.st_nlink==1,"R70_HARDLINK")
                    total+=st.st_size;req(total<=PLAIN_LIMIT,"R70_PLAIN_LIMIT")
                    info.size=st.st_size
                    with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),"rb") as f:
                        req(stat_key(os.fstat(f.fileno()))==stat_key(st),"R70_FILE_DRIFT")
                        archive.addfile(info,f)
                        req(stat_key(os.fstat(f.fileno()))==stat_key(st),"R70_FILE_DRIFT")
                req(stat_key(path.lstat())==stat_key(st),"R70_FILE_DRIFT")
    return output.getvalue()

def inventory(raw):
    """Reconstruct the canonical F2B manifest from every archive member.
    No extraction. Exact mode/uid/gid/size/content hash and tree coverage.
    """
    req(type(raw) is bytes and 0<len(raw)<=LIMIT-META_LIMIT,"R70_COMPRESSED_LIMIT")
    rows={};total=0
    with gzip.GzipFile(fileobj=io.BytesIO(raw),mode="rb") as gz:
        plain=gz.read(PLAIN_LIMIT+1)
        req(len(plain)<=PLAIN_LIMIT and not gz.read(1),"R70_UNCOMPRESSED_LIMIT")
        req(len(plain)%512==0,"R70_TAR_BLOCK")
        with tarfile.open(fileobj=io.BytesIO(plain),mode="r:") as tar:
            for m in tar:
                name=relative(m.name)
                req(name not in rows and len(rows)<100000 and m.type in (tarfile.REGTYPE,tarfile.DIRTYPE)
                    and not m.pax_headers and not m.sparse and not m.linkname
                    and 0<=m.mode<=0o7777 and 0<=m.uid<2**32 and 0<=m.gid<2**32,"R70_TAR_SCOPE")
                req(0<=m.size<=PLAIN_LIMIT,"R70_TAR_SIZE")
                if m.isdir():
                    req(m.size==0,"R70_TAR_DIR")
                    row=[name,stat.S_IFDIR|m.mode,m.uid,m.gid,0]
                else:
                    total+=m.size;req(total<=PLAIN_LIMIT,"R70_PLAIN_LIMIT")
                    f=tar.extractfile(m);req(f is not None,"R70_TAR_FILE")
                    h=hashlib.sha256();count=0
                    with f:
                        for block in iter(lambda:f.read(1024*1024),b""):
                            count+=len(block);h.update(block)
                    req(count==m.size,"R70_TAR_SHORT")
                    row=[name,stat.S_IFREG|m.mode,m.uid,m.gid,m.size,h.hexdigest()]
                rows[name]=row
            req(len(plain)-tar.offset>=1024 and not any(memoryview(plain)[tar.offset:]),
                "R70_TAR_TRAILING")
    req("." in rows and stat.S_ISDIR(rows["."][1]),"R70_TAR_ROOT")
    for n in rows:
        if n!=".":
            parent=str(PurePosixPath(n).parent)
            req(parent in rows and stat.S_ISDIR(rows[parent][1]),"R70_TAR_PARENT")
    h=hashlib.sha256()
    for n in [".",*sorted(k for k in rows if k!=".")]:
        h.update(canonical(rows[n])+b"\n")
    return len(rows),h.hexdigest(),total

def pack(raw,plan,manifest):
    req(pin(plan) and type(manifest) is tuple and len(manifest)==3,"R70_META")
    req(inventory(raw)==manifest,"R70_MANIFEST_MISMATCH")
    meta=canonical({"version":1,"plan":plan,"candidate":"E6_R1","entries":manifest[0],
        "manifest_sha256":manifest[1],"bytes":manifest[2],"archive_sha256":sha(raw),
        "authority":"TERMUX","production":"BLOCKED"})
    frame=MAGIC+meta+b"\n"+raw
    req(len(frame)<=LIMIT,"R70_FRAME_LIMIT")
    return frame

def unpack(frame,plan):
    req(type(frame) is bytes and len(frame)<=LIMIT and frame.startswith(MAGIC),"R70_FRAME")
    end=frame.find(b"\n",len(MAGIC),len(MAGIC)+META_LIMIT)
    req(end>0,"R70_META")
    meta=json.loads(frame[len(MAGIC):end]);raw=frame[end+1:]
    manifest=inventory(raw)
    req(pack(raw,plan,manifest)==frame,"R70_FRAME_MISMATCH")
    return meta,raw

def safe_reason(exc):
    value=str(exc)
    if re.fullmatch(r"(?:R69|R70|R59|R27|F2B|R3|R4|R8)_[A-Z0-9_]{1,80}",value):return value
    return "R70_FAILED"

def load_review(code,expected):
    req(pin(expected,40) and blob(code)==expected,"R70_REVIEW_SOURCE")
    module=types.ModuleType("r70_review")
    module.__file__=R69
    exec(compile(code,R69,"exec"),module.__dict__)
    return module

def existing_confirmation(plan,meta,manifest):
    req(type(meta) is dict and set(meta)=={"version","plan","candidate","entries",
        "manifest_sha256","bytes","archive_sha256","authority","production"}
        and type(meta["version"]) is int and meta["version"]==1 and meta["plan"]==plan
        and meta["candidate"]=="E6_R1" and meta["authority"]=="TERMUX"
        and meta["production"]=="BLOCKED" and pin(meta["archive_sha256"])
        and type(meta["entries"]) is int and type(meta["bytes"]) is int
        and (meta["entries"],meta["manifest_sha256"],meta["bytes"])==manifest,
        "R70_EXISTING_MANIFEST_MISMATCH")
    return canonical({"plan":plan,"existing":meta,"result":"LIVE_E6_MANIFEST_MATCH"})

def response(rc,raw,plan,existing=None):
    if rc!=0:
        if type(raw) is bytes and re.fullmatch(rb"R70_FAILURE=[A-Z0-9_]{1,100}\n",raw):
            raise Blocked(safe_reason(Blocked(raw.decode().strip().split("=",1)[1])))
        raise Blocked("R70_REMOTE_UNCONFIRMED")
    if existing is None:unpack(raw,plan)
    else:
        req(raw==existing_confirmation(plan,existing,(existing["entries"],
            existing["manifest_sha256"],existing["bytes"])),"R70_EXISTING_RESULT")
    return raw

def remote(head,plan,code_pin,review_blob,old_sha,raw):
    import base64
    obj=json.loads(raw)
    req(type(obj) is dict and set(obj)=={"bundle","review","existing"} and canonical(obj)==raw,"R70_ENVELOPE")
    review=base64.b64decode(obj["review"],validate=True)
    bundle=base64.b64decode(obj["bundle"],validate=True)
    r=load_review(review,review_blob)
    req(pin(old_sha) and pin(code_pin),"R70_PINS")
    def on_review(first,capacity,observe,r59,files,evidence):
        old_bundle=r59.pack(REVIEW_HEAD,files,evidence)
        approved=r.bind_plan(REVIEW_HEAD,sha(old_bundle),old_sha,first,first)
        req(approved==plan,"R70_REVIEW_DRIFT")
        req(capacity["capacity_scenario_fits"] and first["footprint"][1]<=PLAIN_LIMIT-META_LIMIT,
            "R70_CAPACITY")
        req(first==observe(),"R70_PRE_CAPTURE_DRIFT")
        count,digest=first["candidate_manifest"]
        manifest=(count,digest,first["footprint"][1])
        if obj["existing"] is not None:
            return existing_confirmation(plan,obj["existing"],manifest)
        archive=capture(CANDIDATE)
        frame=pack(archive,plan,manifest)
        req(first==observe(),"R70_POST_CAPTURE_DRIFT")
        return frame
    r.remote(head,sha(bundle),code_pin,bundle,on_review=on_review)

def debian(head,plan,code_pin,review_blob,old_sha,raw):
    import base64
    req(Path(sys.executable).resolve()==Path("/root/.venvs/oci-cli/bin/python").resolve()
        and not sys.stdin.isatty() and not sys.stdout.isatty(),"R70_DEBIAN_ENV")
    obj=json.loads(raw)
    req(type(obj) is dict and set(obj)=={"audit","bundle","review","code","existing"} and canonical(obj)==raw,"R70_ENVELOPE")
    dec=lambda n:base64.b64decode(obj[n],validate=True)
    code=dec("code");review=dec("review");bundle=dec("bundle")
    req(sha(code)==code_pin and len(code)<=64*1024,"R70_CODE_PIN")
    r=load_review(review,review_blob)
    r59,files,_=r.bundle_parts(bundle,head,sha(bundle));old=r59.old_module(files)
    audit=old["load_verified"](dec("audit"),old["AUDIT_SHA"],"r70_locator","verified_audit.py")
    payload=canonical({"bundle":obj["bundle"],"review":obj["review"],"existing":obj["existing"]})
    attempts=[];results=[];failures=[]
    def once(dest):
        try:
            req(not attempts,"R70_NO_RETRY");attempts.append(True)
            dest=str(ipaddress.IPv4Address(dest))
            old["custody"](old["KEY"],{0o400,0o600});old["custody"](old["KNOWN"],{0o400,0o600,0o644})
            rc,_=old["bounded"](["/usr/bin/ssh-keygen","-F",dest,"-f",str(old["KNOWN"])],limit=16384,timeout=10)
            req(rc==0,"R70_KNOWN_HOST")
            command="sudo -n /usr/bin/python3 -I -B -u -c "+shlex.quote(code.decode())+" --remote "+" ".join(
                shlex.quote(v) for v in (head,plan,code_pin,review_blob,old_sha))
            argv=["/usr/bin/ssh","-F","/dev/null","-T","-o","StrictHostKeyChecking=yes",
                "-o","UserKnownHostsFile="+str(old["KNOWN"]),"-o","GlobalKnownHostsFile=/dev/null",
                "-o","IdentitiesOnly=yes","-o","PreferredAuthentications=publickey","-o","PasswordAuthentication=no",
                "-o","KbdInteractiveAuthentication=no","-o","ClearAllForwardings=yes","-o","ForwardAgent=no",
                "-o","ForwardX11=no","-o","ConnectTimeout=12","-o","ServerAliveInterval=10","-o","ServerAliveCountMax=3",
                "-i",str(old["KEY"]),"ubuntu@"+dest,command]
            rc,out=old["bounded"](argv,payload=payload,limit=LIMIT,timeout=720)
            results.append(response(rc,out,plan,obj["existing"]));return 0
        except Exception as exc:
            failures.append(safe_reason(exc));raise
    audit["ssh_audit"]=once;audit["https_status"]=lambda *a,**kw:None
    with open(os.devnull,"w") as sink,contextlib.redirect_stdout(sink):
        try:rc=audit["debian"]()
        except SystemExit as exc:rc=exc.code
        except Exception:
            if failures:raise Blocked(failures[0]) from None
            raise
    if failures:raise Blocked(failures[0])
    req(rc in (None,0) and attempts==[True] and len(results)==1,"R70_DEBIAN_RESULT")
    sys.stdout.buffer.write(results[0]);sys.stdout.buffer.flush()

def existing_name(plan):
    req(pin(plan),"R70_PLAN")
    return "F3B4_r70_physical_"+plan+".age"

def read_cipher(directory,name,backup):
    st=backup.cap.private_dir(directory,os.geteuid())
    fd=os.open(directory,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        d=os.fstat(fd);req((d.st_dev,d.st_ino)==(st.st_dev,st.st_ino),"R70_DIRECTORY_DRIFT")
        with os.fdopen(os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd),"rb") as f:
            before=os.fstat(f.fileno())
            req(stat.S_ISREG(before.st_mode) and before.st_uid==os.geteuid()
                and stat.S_IMODE(before.st_mode)==0o600 and before.st_nlink==1
                and 0<before.st_size<=backup.MAX_CIPHER,"R70_CUSTODY")
            value=f.read(backup.MAX_CIPHER+1)
            req(len(value)==before.st_size and stat_key(os.fstat(f.fileno()))==stat_key(before),"R70_CIPHER_DRIFT")
        req(stat_key(os.stat(name,dir_fd=fd,follow_symlinks=False))==stat_key(before)
            and value.startswith(b"age-encryption.org/v1\n"),"R70_CIPHER_DRIFT")
        req((directory.lstat().st_dev,directory.lstat().st_ino)==(d.st_dev,d.st_ino),"R70_DIRECTORY_DRIFT")
        return value
    finally:os.close(fd)

def publish(directory,name,cipher,backup):
    st=backup.cap.private_dir(directory,os.geteuid())
    fd=os.open(directory,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    partial=".r70-"+secrets.token_hex(16)+".partial";owned=False
    try:
        d=os.fstat(fd);req((d.st_dev,d.st_ino)==(st.st_dev,st.st_ino),"R70_DIRECTORY_DRIFT")
        f=os.open(partial,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=fd);owned=True
        with os.fdopen(f,"wb") as stream:
            stream.write(cipher);stream.flush();os.fsync(stream.fileno())
        req(read_cipher(directory,partial,backup)==cipher,"R70_READBACK")
        req((directory.lstat().st_dev,directory.lstat().st_ino)==(d.st_dev,d.st_ino),"R70_DIRECTORY_DRIFT")
        backup.publish_noreplace(fd,partial,name);owned=False;os.fsync(fd)
        req(read_cipher(directory,name,backup)==cipher,"R70_FINAL_READBACK")
    finally:
        if owned:os.unlink(partial,dir_fd=fd)
        os.close(fd)

def native(head,reference,protected,fresh,receipt_name,receipt_pin,plan):
    import frfinance_m18_15_f3b4_r69_persistent_review as r
    import frfinance_m18_15_f3b4_backup as backup
    import frfinance_m18_15_f3b3c_delivery as delivery
    req(pin(head,40) and pin(plan),"R70_PINS")
    git=PREFIX/"bin/git"
    def show(rev,name):
        return subprocess.check_output([str(git),"-C",str(ROOT),"show",rev+":backend/scripts/"+name],timeout=30)
    old=show(REVIEW_HEAD,R69);req(blob(old)==REVIEW_BLOB,"R70_REVIEW_HISTORY")
    subprocess.check_call([str(git),"-C",str(ROOT),"merge-base","--is-ancestor",REVIEW_HEAD,head],
        stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=30)
    code=show(head,SELF)
    req((ROOT/"backend/scripts"/SELF).read_bytes()==code,"R70_SOURCE")
    def ready(head,review,bundle,audit,preserved,directory):
        req((ROOT/"backend/scripts"/R69).read_bytes()==review and show(head,R69)==review,"R70_SOURCE")
        name=existing_name(plan)
        age=str(PREFIX/"bin/age")
        req(Path(age).is_file() and os.access(age,os.X_OK),"R70_AGE")
        env={"HOME":str(ROOT.parent),"PATH":str(PREFIX/"bin"),"LC_ALL":"C"}
        req(input("Confirme a autorizacao: "+APPROVAL+":"+plan+"\n").strip()==APPROVAL+":"+plan,"R70_APPROVAL")
        preserved()
        # Reuse exact R70 archive if present; never overwrite or create a
        # second archive for the same reviewed plan. Historical F1/E6
        # formats without an equivalent pinned manifest are not substitutes.
        existing=None
        if os.path.lexists(directory/name):
            cipher=read_cipher(directory,name,backup)
            frame=backup.decrypt(age,cipher,[],env,local_tty=True)
            existing,_=unpack(frame,plan)
        else:
            backup.publication_preflight(directory)
            fs=os.statvfs(directory);req(fs.f_bavail*fs.f_frsize>=2*LIMIT+1024*1024,"R70_LOCAL_CAPACITY")
        envelope=canonical({"audit":r.b64(audit),"bundle":r.b64(bundle),"review":r.b64(review),
            "code":r.b64(code),"existing":existing})
        args=["proot-distro","login","debian","--",r.DEBIAN,"-I","-B","-u","-c",code.decode(),
            "--debian",head,plan,sha(code),blob(review),sha(old)]
        print("R70_DISPATCH=EXISTING_SSH_SINGLE_ATTEMPT",flush=True)
        try:
            rc,out=delivery.bounded(args,payload=envelope,limit=LIMIT,timeout=850)
            response(rc,out,plan,existing);preserved()
        except BaseException:
            print("R70_REMOTE_STATE=UNCONFIRMED_NO_RETRY",flush=True);raise
        if existing is not None:
            meta=existing
            state="EXISTING_READBACK_LIVE_MANIFEST_VERIFIED"
        else:
            frame=out;meta,_=unpack(frame,plan)
            print("R70_AGE=ENTER_NEW_PASSPHRASE_LOCALLY",flush=True)
            cipher=backup.encrypt(age,frame,["--passphrase"],env,local_tty=True)
            print("R70_AGE=VERIFY_PASSPHRASE_LOCALLY",flush=True)
            verified=backup.decrypt(age,cipher,[],env,local_tty=True)
            req(verified==frame and unpack(verified,plan)[0]==meta,"R70_DECRYPT_READBACK")
            preserved()
            publish(directory,name,cipher,backup)
            state="NEW_EXTERNAL_CIPHER_VERIFIED"
        preserved()
        req(read_cipher(directory,name,backup)==cipher,"R70_FINAL_CUSTODY")
        print("R70_BACKUP="+name)
        print("R70_BACKUP_SHA256="+sha(cipher))
        print("R70_PLAN_SHA256="+plan)
        print("R70_MANIFEST_SHA256="+meta["manifest_sha256"])
        print("R70_ENTRIES="+str(meta["entries"]))
        print("R70_BACKUP_STATE="+state)
        print("R70_RECONSTRUCTION=MANIFEST_VERIFIED_NO_EXTRACTION")
        print("R70_CUSTODY=TERMUX_EXTERNAL_0600")
        print("R70_PHYSICAL_RESTORE=NOT_EXECUTED")
        print("R70_DB_CONNECTIONS=NONE\nR70_DB_WRITES=NONE\nR70_SERVICE_STARTS=NONE\nR70_DATABASE_AUTHORITY=TERMUX_UNCHANGED\nR70_PRODUCTION=BLOCKED")
    r.native(head,reference,protected,fresh,receipt_name,receipt_pin,on_ready=ready)

def main(args):
    resource.setrlimit(resource.RLIMIT_CORE,(0,0));os.umask(0o077)
    if len(args)==8 and args[0]=="--native-backup":native(*args[1:])
    elif len(args)==6 and args[0]=="--debian":debian(*args[1:],sys.stdin.buffer.read(2*1024*1024+1))
    elif len(args)==6 and args[0]=="--remote":remote(*args[1:],sys.stdin.buffer.read(2*1024*1024+1))
    else:raise Blocked("R70_BACKUP_ONLY")
if __name__=="__main__":
    try:main(sys.argv[1:])
    except Exception as exc:
        reason=safe_reason(exc)
        if len(sys.argv)>1 and sys.argv[1] in ("--remote","--debian"):
            print("R70_FAILURE="+reason,flush=True)
        else:print("R70_REASON="+reason,file=sys.stderr)
        sys.exit(1)
