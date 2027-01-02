#!/usr/bin/env python3
"""R17: bind historical R16 evidence and compare current source read-only.
No remote dispatch, restore, changes to roles, sessions, data or authority.
"""
import getpass
import json
import os
import re
import resource
import stat
import sys
import warnings
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import frfinance_m18_15_f3b4_r16 as prior
b=prior.b
r=prior.r
m=prior.m
d=prior.d
req=b.req
R16_HEAD="70b4026b29b13212537a1a2e0ff9bfcc416c728a"
APPROVAL="AUTORIZO_F3B4_R17_LEITURA_FINGERPRINTS_TERMUX"
NAME=re.compile(r"F3B4_recovery_review_[0-9a-f]{32}\.age")
FIELDS={"schema","head","capture","backup_cipher_sha256","evidence_cipher_sha256","target","summary"}
AUTH_NAMES={"credentials","sessions","auth_login_proofs","auth_login_rate_limits","users"}

def read_cipher(directory,name):
    req(type(name) is str and NAME.fullmatch(name),"R17_EVIDENCE_NAME")
    # Reuse the exact reviewed R12 custody implementation, with an explicit
    # additional name scope for this record type; never rename the file.
    root=b.cap.private_dir(directory,os.geteuid())
    fd=os.open(directory,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    def ident(x):return (x.st_dev,x.st_ino,x.st_uid,x.st_mode,x.st_nlink,x.st_size,x.st_mtime_ns,x.st_ctime_ns)
    try:
        st=os.fstat(fd)
        req((st.st_dev,st.st_ino)==(root.st_dev,root.st_ino),"R17_DIRECTORY_DRIFT")
        with os.fdopen(os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd),"rb") as f:
            first=os.fstat(f.fileno())
            req(stat.S_ISREG(first.st_mode) and first.st_uid==os.geteuid()
                and stat.S_IMODE(first.st_mode)==0o600 and first.st_nlink==1
                and 24<first.st_size<=b.MAX_CIPHER,"R17_EVIDENCE_CUSTODY")
            data=f.read(b.MAX_CIPHER+1)
            req(ident(first)==ident(os.fstat(f.fileno()))==ident(os.stat(name,dir_fd=fd,follow_symlinks=False))
                and len(data)==first.st_size and data.startswith(b"age-encryption.org/v1\n"),"R17_EVIDENCE_DRIFT")
        final=directory.lstat()
        req((final.st_dev,final.st_ino)==(st.st_dev,st.st_ino),"R17_DIRECTORY_DRIFT")
        return data
    finally:os.close(fd)

def evidence(raw,bc,ec,source,tables,expected):
    req(type(raw) is bytes and 0<len(raw)<=b.MAX_FRAME,"R17_FRAME")
    record=json.loads(raw,object_pairs_hook=d.unique)
    req(type(record) is dict and set(record)==FIELDS and d.canonical(record)==raw
        and record["schema"]=="FR_FINANCE_R16_V1" and record["head"]==R16_HEAD
        and record["capture"]==m.CAPTURE,"R17_SCOPE")
    req(record["backup_cipher_sha256"]==b.sha(bc) and record["evidence_cipher_sha256"]==b.sha(ec),"R17_CIPHER_BINDING")
    target=d.unb64(record["target"],prior.catalog.LIMIT)
    result=prior.plan(source,tables,target,expected)
    req(result==record["summary"],"R17_SUMMARY_BINDING")
    parsed,meta,role=prior.catalog.parse(target)
    req(role["name"]=="frc_ai_owner","R17_ROLE_SCOPE")
    req(parsed["data"]==source["data"] and parsed["sequences"]==source["sequences"]
        and not result["column_drift"] and result["planner_blocker"] is None,"R17_HISTORICAL_PARITY")
    return parsed,role

def differences(a,z):
    return {key:sorted(n for n in a[key].keys()|z[key].keys()
        if a[key].get(n)!=z[key].get(n)) for key in ("context","catalog","data","sequences")}

def assess(source,target,role,first,second):
    req(role["name"]=="frc_ai_owner","R17_ROLE_SCOPE")
    a=differences(source,first);z=differences(source,second);drift=differences(first,second)
    stable=not any(drift.values())
    matches=not any(a.values()) and not any(z.values())
    target_match=target["data"]==second["data"] and target["sequences"]==second["sequences"]
    privileges=[k for k in ("superuser","bypassrls","createrole") if role[k]]
    return {"source_stable_between_reads":stable,
        "source_matches_backup_both_reads":matches,
        "source_matches_historical_e6_data_sequences":target_match,
        "source_backup_differences":z,"source_between_read_differences":drift,
        "freshness":"MATCH_AT_TWO_READS_NOT_WRITE_FREEZE" if stable and matches else "REVIEW_REQUIRED",
        "backup_replacement":"NOT_NEEDED_AT_OBSERVATION" if stable and matches else "REVIEW_REQUIRED_NO_AUTOMATIC_BACKUP",
        "target_role":role["name"],"target_role_privileges":privileges,
        "target_role_runtime":"NOT_AUTHORIZED",
        "session_policy":"DECISION_REQUIRED_NO_RUNTIME_PROMOTION",
        "authentication_data_drift":sorted(AUTH_NAMES.intersection(z["data"])),
        "historical_e6_parity":"EVIDENCE_ONLY_NOT_CURRENT_REMOTE",
        "restore":"NOT_EXECUTED","rpo_rto":"NOT_PROVEN","production":"BLOCKED"}

def native(head,backup,review_name,recovery_name):
    cap=b.cap;cap.preflight(head)
    directory=cap.HOME/".local/share/fr-finance/dev-backups"
    bc=prior.recovery.transfer.private_cipher(directory,backup)
    ec=r.p.read_cipher(directory,review_name)
    rc=read_cipher(directory,recovery_name)
    env={"HOME":str(cap.HOME),"PATH":str(cap.PREFIX/"bin"),"LC_ALL":"C",
         "PGPASSFILE":"/dev/null","PGCONNECT_TIMEOUT":"5",
         "PGOPTIONS":"-c default_transaction_read_only=on -c lock_timeout=2000 -c statement_timeout=120000"}
    age=str(cap.PREFIX/"bin/age");tool=str(cap.PREFIX/"bin/pg_restore");psql=str(cap.PREFIX/"bin/psql")
    for path,name in ((tool,"pg_restore"),(psql,"psql")):
        ver=b.checked([path,"--version"],env=env,limit=256,reason="R17_PG_VERSION").decode("ascii").strip()
        req(re.fullmatch(re.escape(name)+r" \(PostgreSQL\) 18(?:\.[0-9]+)?(?: .*)?",ver),"R17_PG18")
    print("R17_CATALOG_EVIDENCE_PASSWORD=ENTER_LOCALLY",flush=True)
    raw=b.decrypt(age,ec,[],env,local_tty=True)
    m.decode_evidence(raw,r.p.REVIEW_HEAD,m.CAPTURE)
    record=json.loads(raw,object_pairs_hook=d.unique)
    left=d.unb64(record["source"],r.r.LIMIT);right=d.unb64(record["candidate"],r.r.LIMIT)
    req(r.review(left,right)["structure_candidates"]==52,"R17_REVIEW_SCOPE")
    ctx,cat,_=r.r.parse(right)
    print("R17_BACKUP_PASSWORD=ENTER_LOCALLY",flush=True)
    archive,report=b.unframe(b.decrypt(age,bc,[],env,local_tty=True),m.CAPTURE)
    m.bind_source(report,left)
    source=b.parse(report);tables,seq=prior.recovery.extract([tool],archive,env)
    prior.recovery.coverage(tables,seq,source)
    req(len(tables)==74 and sum(bool(rows) for _,rows in tables.values())==13
        and sum(len(rows) for _,rows in tables.values())==417 and len(seq)==2,"R17_INVENTORY")
    print("R17_RECOVERY_EVIDENCE_PASSWORD=ENTER_LOCALLY",flush=True)
    target,role=evidence(b.decrypt(age,rc,[],env,local_tty=True),bc,ec,source,tables,{"context":ctx,"catalog":cat})
    print("R17_HISTORICAL_PARITY=PASS",flush=True)
    print("R17_TARGET_ROLE_FLAGS="+d.canonical({k:role[k] for k in ("name","superuser","bypassrls","createrole")}).decode("ascii"),flush=True)
    req(input("Confirme a autorizacao: "+APPROVAL+"\n").strip()==APPROVAL,"R17_CONFIRMATION")
    cap.preflight(head)
    with warnings.catch_warnings():
        warnings.simplefilter("error",getpass.GetPassWarning)
        pw=getpass.getpass("Senha PostgreSQL local (oculta): ")
    req(bool(pw),"R17_PASSWORD")
    env["PGPASSWORD"]=pw
    cmd=[psql,"-X","-w","-qAt","-v","ON_ERROR_STOP=1","-h","127.0.0.1","-p","5433","-U","frc_ai_owner","-d",b.SOURCE]
    try:
        first=b.parse(b.report(cmd,"termux",env))
        second=b.parse(b.report(cmd,"termux",env))
    finally:
        env.pop("PGPASSWORD",None);del pw
    cap.preflight(head)
    req(prior.recovery.transfer.private_cipher(directory,backup)==bc and
        r.p.read_cipher(directory,review_name)==ec and read_cipher(directory,recovery_name)==rc,"R17_LOCAL_DRIFT")
    print("R17_RESULT="+d.canonical(assess(source,target,role,first,second)).decode("ascii"))
    print("R17_SOURCE_READS=2_READONLY_SNAPSHOTS")
    print("R17_BACKUP_AND_EVIDENCE=PRESERVED")
def main(args):
    os.umask(0o077);resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    req(len(args)==5 and args[0]=="--readonly-freshness","R17_MODE")
    native(d.hexhead(args[1]),args[2],args[3],args[4])
if __name__=="__main__":
    try:main(sys.argv[1:])
    except Exception as exc:
        print("R17_BLOCKED="+type(exc).__name__)
        if re.fullmatch("[A-Z0-9_]{1,100}",str(exc)):print("R17_REASON="+str(exc))
        sys.exit(1)
    finally:print("R17_DB_WRITES=NONE\nR17_ORACLE_CHANGES=NONE\nR17_RESTORE=NOT_EXECUTED\nR17_PRODUCTION=BLOCKED")
