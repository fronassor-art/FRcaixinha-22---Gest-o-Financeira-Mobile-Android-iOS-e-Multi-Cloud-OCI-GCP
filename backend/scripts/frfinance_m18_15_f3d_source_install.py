#!/usr/bin/env python3
"""F3D source-only installation/rollback engine. No operational CLI.

A future authorized supervisor must own the existing OCI exclusive lock,
verify recovery and service-offline evidence, and pin the exact Git bundle.
No DB, role, service, network, or authority operation exists in this module.
"""
import base64
import ctypes
import errno
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile
import re
import frfinance_m18_15_f3_deployment_trial as trial

r8=trial.r8
req=r8.require
SCOPE=frozenset(("backend/app/database.py","backend/app/dependencies.py",
    "backend/app/routers/auth.py","backend/app/runtime_role_boundary.py"))
NEW="backend/app/runtime_role_boundary.py"
LIMIT=2*1024*1024

def canonical(value):
    return json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=True).encode("ascii")

def pins():
    old=json.loads(r8.regular(trial.HERE/"frfinance_m18_15_f2b_runtime_pins.json"))["files"]
    new=trial.expected()
    req(len(old)==258 and len(new)==259,"F3D_PIN_SCOPE")
    validate_pins(old,new)
    return old,new

def validate_pins(old,new):
    req(set(new)-set(old)=={NEW} and set(old)<=set(new)
        and {n for n in new if new[n]!=old.get(n)}==SCOPE,"F3D_DELTA")
    req(all(r8.safe_rel(n) and re.fullmatch("[0-9a-f]{40}",v)
        for mapping in (old,new) for n,v in mapping.items()),"F3D_PIN_FORMAT")

def extended_attributes(path):
    # Operational custody must remain fail closed. Android's synthetic
    # test adapter is deliberately implemented only in the test module.
    reader=getattr(os,"listxattr",None)
    req(callable(reader),"F3D_XATTR_API_UNAVAILABLE")
    return reader(path,follow_symlinks=False)

def scope(path,uid,*,directory=False,gid=None):
    st=path.lstat()
    req(path.resolve(strict=True)==path and st.st_uid==uid
        and (gid is None or st.st_gid==gid)
        and not st.st_mode&0o6022 and not extended_attributes(path)
        and (stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode) and st.st_nlink==1),
        "F3D_FILE_CUSTODY")
    return st

def syncdir(path):
    fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:os.fsync(fd)
    finally:os.close(fd)

def publish_noreplace(tmp,path):
    req(Path(tmp).parent==path.parent,"F3D_PUBLISH_PARENT")
    link=getattr(os,"link",None)
    if callable(link):
        link(tmp,path,follow_symlinks=False)
        return
    # Same no-replace primitive already proven in R7A native backup.
    fd=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        try:fn=ctypes.CDLL(None,use_errno=True).renameat2
        except AttributeError:raise r8.Blocked("F3D_NOREPLACE_UNAVAILABLE") from None
        fn.argtypes=[ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint]
        fn.restype=ctypes.c_int
        ctypes.set_errno(0)
        if fn(fd,os.fsencode(Path(tmp).name),fd,os.fsencode(path.name),1)!=0:
            error=ctypes.get_errno()
            if error==errno.EEXIST:raise FileExistsError(error,"F3D_NAME_COLLISION")
            if error in (errno.ENOSYS,errno.EINVAL,errno.EOPNOTSUPP):
                raise r8.Blocked("F3D_NOREPLACE_UNAVAILABLE")
            raise OSError(error,"F3D_NOREPLACE_FAILED")
    finally:os.close(fd)

def atomic(path,data,uid,gid,mode,mtime=None,*,create=False):
    fd,tmp=tempfile.mkstemp(prefix=".frfinance-f3d-",dir=path.parent)
    try:
        with os.fdopen(fd,"wb") as out:
            out.write(data);out.flush()
            st=os.fstat(out.fileno())
            if (st.st_uid,st.st_gid)!=(uid,gid):
                os.fchown(out.fileno(),uid,gid)
            st=os.fstat(out.fileno())
            req((st.st_uid,st.st_gid)==(uid,gid),"F3D_TEMP_OWNER")
            os.fchmod(out.fileno(),mode)
            if mtime is not None:
                if os.utime in os.supports_fd:
                    os.utime(out.fileno(),ns=(mtime,mtime))
                else:
                    # Private, exclusively created same-directory temp file.
                    # Never publish if the path no longer identifies our fd.
                    before=os.lstat(tmp)
                    req((before.st_dev,before.st_ino)==(st.st_dev,st.st_ino),"F3D_TEMP_IDENTITY")
                    os.utime(tmp,ns=(mtime,mtime))
                    after=os.lstat(tmp)
                    req((after.st_dev,after.st_ino)==(st.st_dev,st.st_ino),"F3D_TEMP_IDENTITY")
                req(os.fstat(out.fileno()).st_mtime_ns==mtime,"F3D_TEMP_MTIME")
            os.fsync(out.fileno())
        if create:publish_noreplace(tmp,path)
        else:os.replace(tmp,path)
        syncdir(path.parent)
    finally:
        if os.path.lexists(tmp):
            os.unlink(tmp);syncdir(path.parent)

class SourceTransaction:
    def __init__(self,base,journal,old,new,payload,uid,gid,journal_gid):
        validate_pins(old,new)
        req(base.is_absolute() and journal.is_absolute() and not journal.is_relative_to(base),
            "F3D_PATH_SCOPE")
        req(set(payload)==SCOPE and all(type(v) is bytes and r8.blob(v)==new[n]
            for n,v in payload.items()),"F3D_PAYLOAD")
        self.base=base;self.journal=journal;self.old=dict(old);self.new=dict(new)
        self.payload=dict(payload);self.uid=uid;self.gid=gid;self.jgid=journal_gid
        self.binding=hashlib.sha256(canonical([str(base),old,new,uid,gid,journal_gid])).hexdigest()

    def parents(self):
        for p in (self.base,self.base/"backend",self.base/"backend/app",self.base/"backend/app/routers",
                  self.journal.parent):
            scope(p,self.uid,directory=True)
        req(stat.S_IMODE(self.journal.parent.lstat().st_mode)&0o077==0,"F3D_JOURNAL_PARENT")

    def current(self):
        self.parents()
        actual={}
        for n in sorted(SCOPE):
            p=self.base/n
            if n==NEW and not os.path.lexists(p):continue
            scope(p,self.uid,gid=self.gid)
            value=r8.blob(r8.regular(p))
            req(value in (self.old.get(n),self.new[n]),"F3D_UNEXPECTED_SOURCE")
            actual[n]=value
        mixed=dict(self.old);mixed.update(actual)
        if NEW not in actual:mixed.pop(NEW,None)
        trial.verify_files(self.base,mixed)
        for n in mixed:scope(self.base/n,self.uid,gid=self.gid)
        return actual

    def make_journal(self):
        req(not os.path.lexists(self.journal),"F3D_JOURNAL_EXISTS")
        req(self.current()=={n:self.old[n] for n in SCOPE if n!=NEW},"F3D_NOT_OLD")
        rows={}
        for n in sorted(SCOPE-{NEW}):
            p=self.base/n;st=scope(p,self.uid,gid=self.gid)
            raw=r8.regular(p);req(r8.blob(raw)==self.old[n],"F3D_OLD_DRIFT")
            rows[n]={"data":base64.b64encode(raw).decode("ascii"),
                "mode":stat.S_IMODE(st.st_mode),"mtime":st.st_mtime_ns}
        value=canonical({"binding":self.binding,"old":rows})
        req(len(value)<=LIMIT,"F3D_JOURNAL_LIMIT")
        atomic(self.journal,value,self.uid,self.jgid,0o600,create=True)
        req(self.read_journal()==rows,"F3D_JOURNAL_READBACK")
        return rows

    def read_journal(self):
        self.parents()
        st=scope(self.journal,self.uid,gid=self.jgid)
        req(stat.S_IMODE(st.st_mode)==0o600,"F3D_JOURNAL_MODE")
        raw=r8.regular(self.journal,LIMIT)
        obj=json.loads(raw,object_pairs_hook=trial.d.unique)
        req(canonical(obj)==raw and set(obj)=={"binding","old"}
            and obj["binding"]==self.binding and set(obj["old"])==SCOPE-{NEW},"F3D_JOURNAL_BINDING")
        for n,row in obj["old"].items():
            req(type(row) is dict and set(row)=={"data","mode","mtime"}
                and type(row["mode"]) is int and 0<=row["mode"]<=0o777
                and not row["mode"]&0o022 and type(row["mtime"]) is int
                and row["mtime"]>=0,"F3D_JOURNAL_METADATA")
            data=base64.b64decode(row["data"],validate=True)
            req(r8.blob(data)==self.old[n],"F3D_JOURNAL_OLD_HASH")
        return obj["old"]

    def rollback(self):
        rows=self.read_journal()
        actual=self.current() # reject unknown bytes anywhere before first write
        for n in sorted(SCOPE):
            p=self.base/n
            if n==NEW:
                if n in actual:
                    req(r8.blob(r8.regular(p))==self.new[n],"F3D_ROLLBACK_NEW_DRIFT")
                    p.unlink();syncdir(p.parent)
                continue
            row=rows[n]
            if actual[n]==self.new[n]:
                atomic(p,base64.b64decode(row["data"],validate=True),
                    self.uid,self.gid,row["mode"],row["mtime"])
            st=scope(p,self.uid,gid=self.gid)
            req(stat.S_IMODE(st.st_mode)==row["mode"] and st.st_mtime_ns==row["mtime"],
                "F3D_ROLLBACK_METADATA")
        req(self.current()=={n:self.old[n] for n in SCOPE if n!=NEW},"F3D_ROLLBACK_VERIFY")
        # Journal is preserved as evidence, not silently overwritten/removed.
        return "OLD_SOURCE_RESTORED_JOURNAL_PRESERVED"

    def install(self):
        rows=self.make_journal()
        try:
            for n in sorted(SCOPE):
                p=self.base/n
                if n==NEW:req(not os.path.lexists(p),"F3D_NEW_EXISTS")
                else:req(r8.blob(r8.regular(p))==self.old[n],"F3D_INSTALL_DRIFT")
                atomic(p,self.payload[n],self.uid,self.gid,
                    0o440 if n==NEW else rows[n]["mode"],create=n==NEW)
            req(self.current()=={n:self.new[n] for n in SCOPE},"F3D_INSTALL_VERIFY")
            self.read_journal()
        except BaseException:
            # No blind retry. Unknown state stops rollback; journal remains.
            self.rollback()
            raise
        return "NEW_SOURCE_VERIFIED_JOURNAL_PRESERVED"

def oracle_plan(payload):
    """Pure plan only; no installation entrypoint is exposed."""
    old,new=pins()
    req(set(payload)==SCOPE and all(r8.blob(v)==new[n] for n,v in payload.items()),"F3D_PAYLOAD")
    return {"old_manifest":len(old),"new_manifest":len(new),"changed":sorted(SCOPE),
        "database":"NOT_ACCESSED","services":"NOT_STARTED","apply":"NOT_AUTHORIZED",
        "recovery":"REQUIRED","production":"BLOCKED"}

if __name__=="__main__":
    raise SystemExit("F3D_NO_OPERATIONAL_CLI")
