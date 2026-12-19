#!/usr/bin/env python3
"""R10: current catalog definitions vs encrypted backup and isolated E6.
No data export, restore callback, DDL or permanent database changes.
"""
import os
import sys
import json
import resource
import re
import subprocess
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import frfinance_m18_15_f3b3c_delivery as delivery
import frfinance_m18_15_f3b4_backup as b
import frfinance_m18_15_f3b4_r1 as transfer
import frfinance_m18_15_f3b4_r9 as review

req=b.req
SELF="frfinance_m18_15_f3b4_r10.py"
CAPTURE="b33daab0a54705e95563bf3197a2f322d320324d"

def bind_source(backup_report,left):
    x=b.parse(backup_report)
    ctx,cat,_=review.parse(left)
    req(x["context"]==ctx and x["catalog"]==cat,"R10_SOURCE_CATALOG_DRIFT")

def evidence(head,capture,left,right):
    delivery.hexhead(head);delivery.hexhead(capture)
    summary=review.review(left,right)
    return delivery.canonical({"schema":"FR_FINANCE_F3B4_R10_V1","head":head,
        "capture":capture,"source":delivery.b64(left),"candidate":delivery.b64(right),
        "summary":summary})

def decode_evidence(raw,head,capture):
    req(type(raw) is bytes and 0<len(raw)<=b.MAX_FRAME,"R10_EVIDENCE_SIZE")
    d=json.loads(raw.decode("ascii"),object_pairs_hook=delivery.unique)
    req(type(d) is dict and set(d)=={"schema","head","capture","source","candidate","summary"}
        and d["schema"]=="FR_FINANCE_F3B4_R10_V1" and d["head"]==head
        and d["capture"]==capture,"R10_EVIDENCE_SCOPE")
    left=delivery.unb64(d["source"],review.LIMIT)
    right=delivery.unb64(d["candidate"],review.LIMIT)
    req(evidence(head,capture,left,right)==raw,"R10_EVIDENCE_BINDING")
    return d["summary"]

def native(head,name):
    b.cap.preflight(head)
    cap=b.cap
    def git(*args):
        return subprocess.check_output([str(cap.PREFIX/"bin/git"),"-C",str(cap.ROOT),*args],
            stderr=subprocess.DEVNULL,timeout=20)
    git("merge-base","--is-ancestor",CAPTURE,head)
    def source():
        cap.preflight(head)
        for n in (SELF,delivery.STEM+"f3b4_backup.py",delivery.STEM+"f3b4_r1.py"):
            rel="backend/scripts/"+n;p=cap.ROOT/rel
            req(p.resolve(strict=True)==p and p.is_file() and p.read_bytes()==git("show",head+":"+rel),"R10_LOCAL_PIN")
        return delivery.source_blobs(cap.ROOT,head,cap.PREFIX/"bin/git",definitions=True)
    files=source()
    directory=cap.HOME/".local/share/fr-finance/dev-backups"
    cipher=transfer.private_cipher(directory,name)
    _,audit=delivery.downloaded("FR_Finance_Auditoria_OCI_Readonly",delivery.AUDIT_SHA)
    network=delivery.network_helper()
    req(input("Confirme a autorizacao: "+delivery.DEFINITION_APPROVAL+"\n").strip()==delivery.DEFINITION_APPROVAL,"R10_CONFIRMATION")
    b.publication_preflight(directory)
    env={"HOME":str(cap.HOME),"PATH":str(cap.PREFIX/"bin"),"LC_ALL":"C","PGPASSFILE":"/dev/null",
        "PGCONNECT_TIMEOUT":"5","PGOPTIONS":"-c default_transaction_read_only=on -c statement_timeout=10000 -c lock_timeout=2000"}
    age=str(cap.PREFIX/"bin/age")
    print("R10_BACKUP_PASSWORD=ENTER_LOCALLY",flush=True)
    plain=b.decrypt(age,cipher,[],env,local_tty=True)
    _,backup_report=b.unframe(plain,CAPTURE)
    del plain,_
    print("R10_TERMUX_PASSWORD=ENTER_LOCALLY_HIDDEN",flush=True)
    rc,left=delivery.bounded([str(cap.PREFIX/"bin/psql"),"-X","-W","-qAt","-v","ON_ERROR_STOP=1",
        "-h","127.0.0.1","-p","5433","-U","frc_ai_owner","-d",b.SOURCE,"-f","-"],
        payload=review.sql("termux").encode(),env=env,limit=review.LIMIT,timeout=180)
    req(rc==0,"R10_SOURCE_CONNECTION")
    bind_source(backup_report,left)
    print("R10_SOURCE_BACKUP_CATALOG=MATCH_NOT_DATA_FRESHNESS",flush=True)
    delivery.recover(network)
    req(source()==files and transfer.private_cipher(directory,name)==cipher,"R10_LOCAL_DRIFT")
    envelope=delivery.canonical({"audit":delivery.b64(audit),
        "bundle":delivery.b64(delivery.bundle(head,files,definitions=True))})
    print("R10_ORACLE_DISPATCH=CATALOG_ONLY_NO_RETRY",flush=True)
    try:
        rc,out=delivery.bounded(["proot-distro","login","debian","--",delivery.DEBIAN_PY,
            "-I","-B","-u","-c",files[delivery.SELF].decode("utf-8"),"--debian-definitions",head],
            payload=envelope,limit=delivery.MAX_FRAME,timeout=850)
        right=delivery.report(out,rc,definitions=True)
        review.parse(right)
    except BaseException:
        print("R10_REMOTE_STATE=UNCONFIRMED_REVIEW_NO_RETRY",flush=True);raise
    req(source()==files and transfer.private_cipher(directory,name)==cipher,"R10_POST_LOCAL_DRIFT")
    record=evidence(head,CAPTURE,left,right)
    summary=decode_evidence(record,head,CAPTURE)
    print("R10_ORACLE_CATALOG=PRESERVATION_MARKERS_PASS",flush=True)
    print("R10_EVIDENCE_PASSWORD=ENTER_LOCALLY",flush=True)
    encrypted=b.encrypt(age,record,["--passphrase"],env,local_tty=True)
    req(b.decrypt(age,encrypted,[],env,local_tty=True)==record,"R10_ENCRYPTED_READBACK")
    cap.preflight(head)
    saved=b.persist(directory,encrypted,kind="catalog_review")
    print("R10_PRIVATE_EVIDENCE="+saved)
    print("R10_EVIDENCE_CUSTODY=0600_ENCRYPTED_READBACK_PASS")
    print("R10_PUBLIC_SUMMARY="+delivery.canonical(summary).decode("ascii"))
    print("R10_RESTORE=NOT_EXECUTED")

def main(args):
    resource.setrlimit(resource.RLIMIT_CORE,(0,0));os.umask(0o077)
    req(len(args)==3 and args[0]=="--termux-review","R10_MODE")
    native(delivery.hexhead(args[1]),args[2])
if __name__=="__main__":
    try:main(sys.argv[1:])
    except BaseException as exc:
        print("R10_BLOCKED="+type(exc).__name__)
        if isinstance(exc,RuntimeError) and re.fullmatch("[A-Z0-9_]{1,100}",str(exc)):print("R10_REASON="+str(exc))
        sys.exit(1)
    finally:print("R10_DATABASE_AUTHORITY=TERMUX_UNCHANGED\nR10_PRODUCTION=BLOCKED")
