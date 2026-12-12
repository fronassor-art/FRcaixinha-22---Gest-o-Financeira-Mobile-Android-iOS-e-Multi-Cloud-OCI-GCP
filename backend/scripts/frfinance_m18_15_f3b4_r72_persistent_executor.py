#!/usr/bin/env python3
"""R72 persistent recovery transaction core, no operational CLI.

A trusted future supervisor must own the host lock, validate the R70
physical backup and live PGDATA, provide private mount/network isolation,
authenticate the transport, and supply independent live observations.
Callbacks are not themselves evidence of any of these properties.
Never use this module to promote the candidate or restart host units.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import stat

import frfinance_m18_15_f3b4_r71_restore_plan as review
import frfinance_m18_15_f3b4_r63_fresh_compose as compose
import frfinance_m18_15_f3b4_backup as backup

TOKEN="AUTORIZO_R72_RESTAURAR_CANDIDATO_E6_SEM_CUTOVER"
PHASES=("INTENT","STARTING","TRANSACTION","VERIFIED","STOPPING","OFFLINE_VERIFIED","COMPLETE")
class Blocked(RuntimeError):pass
def req(ok,reason):
    if not ok:raise Blocked(reason)
def canonical(v):return review.canonical(v)
def sha(v):return hashlib.sha256(v).hexdigest()
def pin(v,n=64):return review.pin(v,n)

def validate_review(plan,digest,*,record,receipt_pin,physical_frame,physical_pin,
                    frames,head,code_pin,r70):
    """Rebuild R71 from actual authenticated plaintext and ciphertext pins.

    The caller MUST separately authenticate and re-read ciphertext bytes
    against physical_pin and the R68 receipt. No transport or source DB here.
    """
    req(type(plan) is dict and pin(digest) and sha(canonical(plan))==digest,"R72_REVIEW_DIGEST")
    req(pin(head,40) and pin(code_pin) and plan.get("head")==head,"R72_REVIEW_SOURCE")
    meta=review.verify_physical(physical_frame,plan["r69_plan_sha256"],
        plan["r70_manifest_sha256"],plan["r70_entries"],r70)
    reports,changed=review.verify_frames(record,frames,backup,compose)
    actual=review.bind(head,receipt_pin,record,plan["r69_plan_sha256"],physical_pin,
        meta,changed,reports["fresh"],code_pin,plan["observed_utc"])
    req(plan==actual,"R72_REVIEW_BINDING")
    return reports,changed

def apply_plan(reviewed,review_digest,source_head,code_pin,host):
    """Host observation is supplied by the independent remote supervisor."""
    req(type(reviewed) is dict and pin(review_digest) and sha(canonical(reviewed))==review_digest
        and pin(source_head,40) and pin(code_pin),"R72_PLAN_PIN")
    req(reviewed.get("operation")=="PERSISTENT_E6_REVIEW_ONLY"
        and reviewed.get("target")=="EXISTING_E6_CANDIDATE"
        and reviewed.get("apply")=="NOT_AUTHORIZED"
        and reviewed.get("authority")=="TERMUX_UNCHANGED"
        and reviewed.get("production")=="BLOCKED"
        and reviewed.get("write_exclusion")=="NOT_ATTESTED","R72_REVIEW_SCOPE")
    req(type(host) is dict and set(host)=={"original_manifest","candidate_manifest",
        "source_manifest","journal_sha256","host_sha256","rollback_cipher_sha256",
        "target_start_exclusion","capacity","source_freshness","physical_backup_verified"},
        "R72_HOST_SCOPE")
    for k in ("original_manifest","candidate_manifest","source_manifest","journal_sha256",
              "host_sha256","rollback_cipher_sha256"):
        req(pin(host[k]),"R72_HOST_PIN")
    req(host["target_start_exclusion"]=="COOPERATIVE_WINDOW_ATTESTED"
        and host["capacity"]=="REMEASURED_PASS"
        and host["source_freshness"]=="RECHECKED_NOT_FREEZE"
        and host["physical_backup_verified"]=="EXACT_CANDIDATE_MATCH",
        "R72_HOST_GATE")
    req(host["original_manifest"]!=host["candidate_manifest"],"R72_PGDATA_ALIAS")
    req(host["candidate_manifest"]==reviewed.get("r70_manifest_sha256")
        and host["rollback_cipher_sha256"]==reviewed.get("r70_cipher_sha256"),"R72_ROLLBACK_BINDING")
    return {"version":1,"review_sha256":review_digest,"source_head":source_head,
        "executor_sha256":code_pin,"host":dict(host),"operation":"RESTORE_EXISTING_E6_ONLY",
        "authority":"TERMUX_UNCHANGED","cutover":"NOT_AUTHORIZED","production":"BLOCKED"}

class Journal:
    """One attempt, create exclusively before any PG start; never delete.

    The parent directory is existing private custody under the remote
    supervisor (root on OCI). A partial or completed journal blocks replay.
    """
    def __init__(self,path,digest):
        self.path=Path(path);self.digest=digest;self.index=0;self.fd=None;self.parent=None;self.size=0
        req(pin(digest) and self.path.is_absolute(),"R72_JOURNAL_PIN")
    def __enter__(self):
        p=self.path.parent
        st=p.lstat()
        req(p.resolve(strict=True)==p and stat.S_ISDIR(st.st_mode)
            and st.st_uid==os.geteuid() and not st.st_mode&0o077,"R72_JOURNAL_PARENT")
        self.parent=os.open(p,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:
            d=os.fstat(self.parent);req((d.st_dev,d.st_ino)==(st.st_dev,st.st_ino),"R72_JOURNAL_PARENT")
            self.fd=os.open(self.path.name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,
                0o600,dir_fd=self.parent)
            self.mark("INTENT");os.fsync(self.parent)
        except BaseException:
            if self.fd is not None:os.close(self.fd)
            os.close(self.parent);raise
        return self
    def mark(self,phase):
        req(self.fd is not None and self.index<len(PHASES) and phase==PHASES[self.index],
            "R72_JOURNAL_PHASE")
        st=os.fstat(self.fd)
        current=os.stat(self.path.name,dir_fd=self.parent,follow_symlinks=False)
        req(stat.S_ISREG(st.st_mode) and st.st_nlink==1 and st.st_uid==os.geteuid()
            and stat.S_IMODE(st.st_mode)==0o600 and st.st_size==self.size
            and (st.st_dev,st.st_ino)==(current.st_dev,current.st_ino),
            "R72_JOURNAL_DRIFT")
        raw=canonical({"plan":self.digest,"phase":phase})+b"\n"
        req(os.write(self.fd,raw)==len(raw),"R72_JOURNAL_WRITE")
        os.fsync(self.fd);self.index+=1;self.size+=len(raw)
    def __exit__(self,*args):
        try:os.close(self.fd)
        finally:os.close(self.parent)

def execute(plan,digest,token,journal_path,*,reviewed,observe,guard,start,transaction,verify,stop,offline):
    """Persistent transaction lifecycle, not a restore transport.

    observe: fresh offline host evidence before start, including rollback.
    guard: independent private namespace and target binding checks.
    start/stop: private candidate only, stop MUST handle partial startup.
    transaction: protected R63 one-transaction compose/restore.
    verify: independent complete catalog/data postcondition while running.
    offline: controlled stop, original unchanged, candidate physical checksums
      and live source freshness recheck; must fail if not proved.
    Any error after intent keeps the journal and requires explicit review.
    """
    req(pin(digest) and type(plan) is dict and sha(canonical(plan))==digest
        and plan==apply_plan(reviewed,plan["review_sha256"],plan["source_head"],plan["executor_sha256"],plan["host"]),
        "R72_PLAN_DIGEST")
    req(token==TOKEN+":"+digest,"R72_APPROVAL")
    req(observe()==plan["host"],"R72_PRESTART_DRIFT")
    with Journal(journal_path,digest) as journal:
        req(observe()==plan["host"],"R72_PRESTART_DRIFT")
        journal.mark("STARTING")
        # Even start() may have created a process before raising.
        try:
            start()
            guard()
            journal.mark("TRANSACTION")
            transaction()
            guard();verify();guard()
            journal.mark("VERIFIED")
        finally:
            # Do not skip controlled stop even if the journal write fails.
            try:
                if journal.index==4:journal.mark("STOPPING")
            finally:stop()
        req(journal.index==5,"R72_INCOMPLETE")
        offline()
        journal.mark("OFFLINE_VERIFIED")
        journal.mark("COMPLETE")
    return {"result":"PERSISTENT_CANDIDATE_VERIFIED_NOT_PROMOTED",
        "authority":"TERMUX_UNCHANGED","production":"BLOCKED","plan_sha256":digest}

def restore_transaction(reference,protected,fresh,protected_archive,fresh_archive,
                        extract,render,read_report,restore,guard,*,read_metadata,typed_query):
    """Production composition path: exactly the retained R63 engine."""
    return compose.rehearse(reference,protected,fresh,protected_archive,fresh_archive,
        extract,render,read_report,restore,guard,read_metadata=read_metadata,typed_query=typed_query)

if __name__=="__main__":
    raise SystemExit("R72_NO_OPERATIONAL_CLI")
