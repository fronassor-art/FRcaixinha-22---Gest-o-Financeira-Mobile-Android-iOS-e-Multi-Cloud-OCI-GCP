#!/usr/bin/env python3
"""F3B3C private local capture/finalization. No data rows or corrective SQL.

Only called by the exact SHA-pinned delivery after explicit approval. A
successful comparison is diagnostic evidence, never an authority change.
"""
from datetime import datetime,timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import frfinance_m18_15_f3b3c_catalog_diagnosis as diag
import frfinance_m18_15_f3b3c_delivery as delivery
prior=diag.prior
cap=prior.cap

class Blocked(RuntimeError):pass

def req(ok,reason):
    if not ok:raise Blocked(reason)

def capture_source(head,approval):
    req(approval==delivery.APPROVAL,"SPECIFIC_APPROVAL")
    cap.preflight(head)
    env={"HOME":str(cap.HOME),"PATH":str(cap.PREFIX/"bin"),"LC_ALL":"C",
        "PGPASSFILE":"/dev/null","PGCONNECT_TIMEOUT":"5",
        "PGOPTIONS":"-c default_transaction_read_only=on -c statement_timeout=10000 -c lock_timeout=2000"}
    print("F3B3C_TERMUX_PASSWORD=ENTER_LOCALLY_HIDDEN",flush=True)
    rc,raw=delivery.bounded([str(cap.PREFIX/"bin/psql"),"-X","-W","-qAt","-v","ON_ERROR_STOP=1",
        "-h","127.0.0.1","-p","5433","-U","frc_ai_owner","-d","frcaixinha_aistudio_dev","-f","-"],
        payload=diag.sql("termux").encode(),env=env,limit=diag.MAX_REPORT,timeout=180)
    req(rc==0,"SOURCE_CATALOG_CONNECTION")
    diag.parse(raw)
    cap.preflight(head)
    return raw

def receipt_record(head,left,right,history):
    delivery.hexhead(head)
    d=diag.diagnose(left,right,history)
    summary=diag.public_summary(d)
    summary["trial_config_differences"]=d["summary"]["trial_config_differences"]
    summary["source_wal_archiving"]=d["summary"]["source_wal_archiving"]
    summary["source_archive_mode"]=d["summary"]["source_archive_mode"]
    summary["candidate_archive_mode"]=d["summary"]["candidate_archive_mode"]
    summary["rpo"]=summary["rto"]="NOT_ATTESTED"
    key=bytes.fromhex(history["comparison_key_hex"])
    # Store private object identities and observed structural counts, not raw
    # SQL definitions, credentials, row data, or the HMAC key.
    record={"schema":"FR_FINANCE_F3B3C_LOCAL_V1","head":head,
        "captured_utc":datetime.now(timezone.utc).isoformat(),
        "source_context":diag.parse(left)[1],"candidate_context":diag.parse(right)[1],
        "summary":summary,"objects":d["changes"],
        "source_report_hmac":hmac.new(key,b"F3B3C_SOURCE\0"+left,hashlib.sha256).hexdigest(),
        "candidate_report_hmac":hmac.new(key,b"F3B3C_CANDIDATE\0"+right,hashlib.sha256).hexdigest()}
    record["record_hmac"]=hmac.new(key,b"F3B3C_RECORD\0"+cap.canonical(record),hashlib.sha256).hexdigest()
    return record,summary

def validate_record(raw,key):
    req(type(raw) is bytes and 0<len(raw)<=diag.MAX_REPORT and raw.endswith(b"\n"),"RECEIPT_SIZE")
    value=json.loads(raw.decode("ascii"),object_pairs_hook=cap.unique)
    req(type(value) is dict and set(value)=={"schema","head","captured_utc","source_context",
        "candidate_context","summary","objects","source_report_hmac","candidate_report_hmac","record_hmac"}
        and value["schema"]=="FR_FINANCE_F3B3C_LOCAL_V1","RECEIPT_FIELDS")
    actual=value.pop("record_hmac")
    req(type(actual) is str and hmac.compare_digest(actual,hmac.new(key,
        b"F3B3C_RECORD\0"+cap.canonical(value),hashlib.sha256).hexdigest()),"RECEIPT_HMAC")
    value["record_hmac"]=actual
    return value

def persist(directory,record,key):
    owner=os.geteuid()
    before=cap.private_dir(directory,owner)
    raw=cap.canonical(record)+b"\n"
    validate_record(raw,key)
    fd=os.open(directory,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        st=os.fstat(fd)
        req((st.st_dev,st.st_ino)==(before.st_dev,before.st_ino),"RECEIPT_DIRECTORY_DRIFT")
        name="F3B3C_diagnosis_"+secrets.token_hex(16)+".json"
        f=os.open(name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=fd)
        with os.fdopen(f,"wb") as stream:
            stream.write(raw);stream.flush();os.fsync(stream.fileno())
            ident=os.fstat(stream.fileno())
        with os.fdopen(os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd),"rb") as stream:
            st=os.fstat(stream.fileno())
            req(stat.S_ISREG(st.st_mode) and st.st_uid==owner and st.st_nlink==1
                and stat.S_IMODE(st.st_mode)==0o600 and (st.st_dev,st.st_ino)==(ident.st_dev,ident.st_ino)
                and st.st_size==len(raw),"RECEIPT_CUSTODY")
            checked=stream.read(len(raw)+1)
            req(checked==raw,"RECEIPT_READBACK");validate_record(checked,key)
        os.fsync(fd)
        after=directory.lstat()
        req((after.st_dev,after.st_ino)==(before.st_dev,before.st_ino),"RECEIPT_DIRECTORY_DRIFT")
        return name
    finally:os.close(fd)

def finalize(directory,head,left,right,history):
    record,summary=receipt_record(head,left,right,history)
    name=persist(directory,record,bytes.fromhex(history["comparison_key_hex"]))
    return name,summary

def main(args):
    if args==["--review"]:
        print("F3B3C_OPERATIONAL_CAPTURE=IMPLEMENTED_REQUIRES_APPROVED_SHA_AND_SPECIFIC_AUTHORIZATION")
        print("F3B3C_APPLICATION_ROWS=NOT_READ_BY_DESIGN")
        print("F3B3C_DB_AUTHORITY=TERMUX_UNCHANGED")
        print("F3B3C_PRODUCTION=BLOCKED")
    elif len(args)==3 and args[0]=="--ci-wire":
        req(os.environ.get("GITHUB_ACTIONS")=="true","CI_ONLY")
        left,right=diag.read(args[1]),diag.read(args[2])
        parsed=delivery.report(delivery.wire(right),0)
        req(parsed==right,"CI_WIRE")
        d=diag.public_summary(diag.diagnose(left,parsed))
        req(d["catalog_differences"]==sorted(diag.SECTIONS),"CI_FIVE")
        print("F3B3C_OPERATIONAL_WIRE_REAL_PG18=PASS")
    else:raise Blocked("MODE")
    return 0

if __name__=="__main__":
    try:rc=main(sys.argv[1:])
    except Exception as e:
        print("F3B3C_OPERATIONAL_BLOCKED="+type(e).__name__);rc=1
    sys.exit(rc)
