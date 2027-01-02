#!/usr/bin/env python3
"""R78-B2-P2: exact B2 report -> no-apply protection plan; disposable guard rehearsal.
No live executor, service manager, package installation, network, DB or OCI API.
The fixture root is generated internally; no caller-supplied host root is accepted.
"""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import types

BASE="9edc6bcc92e12593e1b57bbd278abbf71a60a9d7"
EXECUTOR="6eb8ed336d8e563eb0787d3798343a900a661f279b75df18c23afa0c94025aaa"
OBSERVATION="1dd33793611c484f5ed58483ec1c28f021f1194eb9bd5074e9fd0b3ca7119170"
UNITS=("caddy.service","caddy-api.service","fr-finance-staging-api.service")
MAINTENANCE=("apt-daily.timer","apt-daily-upgrade.timer","unattended-upgrades.service")
MASKS=tuple("etc/systemd/system/"+u for u in UNITS)
POLICY="usr/sbin/policy-rc.d"
POLICY_BYTES=b"#!/bin/sh\nexit 101\n"
LOCKS=("var/lib/dpkg/lock-frontend","var/lib/dpkg/lock")
LIMIT=65536

class Blocked(RuntimeError): pass

def require(ok,code):
    if not ok: raise Blocked(code)

def canonical(obj):
    return json.dumps(obj,sort_keys=True,separators=(",",":"),ensure_ascii=True,allow_nan=False).encode("ascii")

def sha(raw): return hashlib.sha256(raw).hexdigest()

def historical():
    path=Path(__file__).with_name("frfinance_m18_15_f3b4_r78b_package_review.py")
    raw=path.read_bytes()
    require(sha(raw)==EXECUTOR,"P2_HISTORICAL_EXECUTOR")
    mod=types.ModuleType("verified_r78b_p1")
    mod.__file__=str(path)
    exec(compile(raw,str(path),"exec"),mod.__dict__)
    return mod

def build_plan(raw):
    b=historical()
    obj=b.parse(raw,LIMIT)
    require(type(obj) is dict and obj.get("result")==b.B2_RESULT,"P2_REPORT_TYPE")
    require(sha(canonical(obj.get("b2_preinstall")))==OBSERVATION,"P2_OBSERVATION_DRIFT")
    prior=b.verify_r3_transcription()
    ev={"approved":prior["restore_plan_sha256"],
        "receipt":{"candidate_manifest":prior["candidate_manifest"]}}
    obj=b.verify_exchange_result(None,None,raw,BASE,ev,EXECUTOR)
    expected={"preexisting_paths":[],"existing_caddy_account":False,
        "application_units_not_inactive":[],"package_maintenance_observed_active":list(MAINTENANCE)}
    require(obj["conflicts"]==expected,"P2_CONFLICT_SCOPE")
    return {"schema":"FR_FINANCE_R78_B2_P2_NO_APPLY_V1","prior_head":BASE,
        "prior_executor_sha256":EXECUTOR,"prior_report_sha256":sha(raw),
        "observation_sha256":OBSERVATION,"package_plan":obj["package_plan"],
        "helper_hashes":obj["b2_preinstall"]["helpers"],
        "guards":{"persistent_masks":["/"+p for p in MASKS],
            "mask_target":"/dev/null","policy_path":"/"+POLICY,
            "policy_sha256":sha(POLICY_BYTES),"policy_mode":"0755","policy_exit":101,
            "maintenance_original":{n:obj["b2_preinstall"]["units"][n] for n in MAINTENANCE},
            "package_locks":["/"+p for p in LOCKS]},
        "ordered_gates":[
            "REVIEW_EXACT_HELPERS_TRIGGERS_AND_ALL_PAYLOAD_PATHS",
            "PROVE_ENCRYPTED_FULL_OS_RECOVERY_AND_ROLLBACK",
            "REOBSERVE_HOST_AND_SEPARATELY_AUTHORIZE_MAINTENANCE_WINDOW",
            "QUIESCE_MAINTENANCE_AND_PRESERVE_ORIGINAL_STATES",
            "INSTALL_PERSISTENT_MASKS_AND_POLICY_BEFORE_PACKAGE_TRANSACTION",
            "PROVE_PACKAGE_MANAGER_EXCLUSION_AND_NO_DIRECT_START_PATH",
            "SEPARATE_EXACT_PACKAGE_INSTALL_ACCOUNT_AND_RELOAD_AUTHORIZATION",
            "VERIFY_MASKS_POLICY_NO_LISTENERS_AND_RESTORE_MAINTENANCE"],
        "lock_model":"FIXTURE_POSIX_CONTENTION_ONLY_NOT_APT_TRANSACTION_PROOF",
        "guard_state":"NOT_APPLIED_ON_OCI","rollback":"NOT_PROVEN_ON_OCI",
        "maintenance_changes":"NONE","package_installations":"NONE",
        "install_authorized":False,"start_authorized":False,"production_authorized":False,
        "authority":"TERMUX_UNCHANGED","production":"BLOCKED"}

class GuardFixture:
    """Rehearse exclusive creation and ownership-checked removal, only in a new temp root.
    No production path parameter and no operational CLI. Parent paths belong to fixture.
    """
    def __init__(self):
        self._temp=tempfile.TemporaryDirectory(prefix="frfinance-r78-p2-")
        self.root=Path(self._temp.name)
        self.created={}
        for rel in (*MASKS,POLICY,*LOCKS):
            (self.root/rel).parent.mkdir(parents=True,exist_ok=True)
    def close(self): self._temp.cleanup()
    def __enter__(self): return self
    def __exit__(self,*exc): self.close()
    def _path(self,rel):
        require(rel in (*MASKS,POLICY,*LOCKS),"P2_FIXTURE_SCOPE")
        p=self.root/rel
        require(p.parent.resolve(strict=True)==p.parent,"P2_FIXTURE_PARENT_DRIFT")
        return p
    def _identity(self,rel):
        p=self._path(rel)
        st=p.lstat()
        if rel in MASKS:
            require(stat.S_ISLNK(st.st_mode) and os.readlink(p)=="/dev/null","P2_MASK_DRIFT")
            content="/dev/null"
        else:
            require(stat.S_ISREG(st.st_mode) and st.st_nlink==1 and stat.S_IMODE(st.st_mode)==0o755
                and p.read_bytes()==POLICY_BYTES,"P2_POLICY_DRIFT")
            content=sha(POLICY_BYTES)
        return st.st_dev,st.st_ino,st.st_uid,st.st_gid,st.st_mode,st.st_ctime_ns,content
    def apply(self):
        require(not self.created,"P2_ALREADY_CREATED")
        require(not any(os.path.lexists(self._path(p)) for p in (*MASKS,POLICY)),"P2_COLLISION")
        for rel in MASKS:
            self._path(rel).symlink_to("/dev/null")
            self.created[rel]=self._identity(rel)
        fd=os.open(self._path(POLICY),os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o700)
        with os.fdopen(fd,"wb") as f:
            f.write(POLICY_BYTES)
            f.flush()
            os.fchmod(f.fileno(),0o755)
            os.fsync(f.fileno())
        self.created[POLICY]=self._identity(POLICY)
        self.verify()
    def verify(self):
        require(set(self.created)==set((*MASKS,POLICY)),"P2_INCOMPLETE_GUARDS")
        for rel,identity in self.created.items():
            try: current=self._identity(rel)
            except FileNotFoundError: raise Blocked("P2_GUARD_MISSING") from None
            require(current==identity,"P2_GUARD_REPLACED")
    def rollback(self):
        # All four must still be the exact objects created here before any deletion.
        self.verify()
        for rel in reversed(tuple(self.created)):
            require(self._identity(rel)==self.created[rel],"P2_GUARD_REPLACED")
            self._path(rel).unlink()
        self.created.clear()
    def acquire_fixture_locks(self):
        """POSIX record locks on synthetic lockfiles, not flock or actual APT."""
        handles=[]
        try:
            for rel in LOCKS:
                fd=os.open(self._path(rel),os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600)
                f=os.fdopen(fd,"r+b")
                handles.append(f)
                require(stat.S_ISREG(os.fstat(fd).st_mode),"P2_LOCK_TYPE")
                fcntl.lockf(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            return handles
        except BaseException:
            for f in reversed(handles): f.close()
            raise

def main():
    require(sys.argv[1:]==["--review"],"P2_MODE")
    line=sys.stdin.buffer.readline(LIMIT+2)
    require(line.endswith(b"\n") and len(line)<=LIMIT+1,"P2_INPUT")
    plan=canonical(build_plan(line[:-1]))
    print("R78B2P2_PLAN="+plan.decode("ascii"))
    print("R78B2P2_PLAN_SHA256="+sha(plan))
    print("R78B2P2_SCOPE=OFFLINE_PLAN_ONLY\nR78B2P2_OCI_GUARDS=NOT_APPLIED\nR78B2P2_INSTALLATION=NOT_AUTHORIZED\nR78B2P2_PRODUCTION=BLOCKED")

if __name__=="__main__":
    try: main()
    except Exception:
        print("R78B2P2_BLOCKED=INPUT_OR_EVIDENCE_REVIEW_REQUIRED",file=sys.stderr)
        sys.exit(2)
