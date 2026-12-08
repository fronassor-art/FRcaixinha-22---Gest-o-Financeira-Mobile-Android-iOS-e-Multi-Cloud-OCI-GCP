#!/usr/bin/env python3
"""R71 local plan: bind the retained R68 frames, physical R70 and fresh reads.

No remote dispatch, new backup, persistent restore, start, cutover or SQL writes.
A match is a point-in-time observation, NOT a freeze or permission to apply.
"""
import getpass
import hashlib
import json
import os
from pathlib import Path
import re
import resource
import subprocess
import sys
import warnings

SELF="frfinance_m18_15_f3b4_r71_restore_plan.py"
ROOT=Path("/data/data/com.termux/files/home/fr-finance")
PREFIX=ROOT.parent.parent/"usr"
BASE="2ddf2c2bf90008e64ff64c545c472c19586fc9ff"
APPROVAL="AUTORIZO_R71_REVISAO_RESTAURACAO_E_LEITURA_TERMUX_SEM_ESCRITA"
PINS={
"frfinance_m18_15_f3b4_r69_persistent_review.py":"cc35142f0336a7cf243c1bb503b25eec10e37602",
"frfinance_m18_15_f3b4_r70_physical_backup.py":"0161ce90060eb20b5c5b4b1e7d0c65a84c0eb211",
"frfinance_m18_15_f3b4_r68_delivery.py":"6d6cb7af534841c5941c937137c5b01e975b1356",
"frfinance_m18_15_f3d_r59_source_executor.py":"9f7b5b733080798788a30bb1af5a7687472f2549",
"frfinance_m18_15_f3b4_backup.py":"2071a451a931c637fd69f132d97160694f1a17ae",
"frfinance_m18_15_f3b4_r63_fresh_compose.py":"33b49d1464f2df6480ffd182da56a35299aadf4d",
"frfinance_m18_15_f3b4_r1.py":"ad47053f206c90d4ef3aa33a2365ecacde1bd2ca",
}
ROLES=("reference","protected","fresh")
ALLOWED={"auth_login_proofs","notification_inbox","sessions"}
class Blocked(RuntimeError):pass
def req(ok,reason):
    if not ok:raise Blocked(reason)
def sha(v):return hashlib.sha256(v).hexdigest()
def blob(v):return hashlib.sha1(("blob %d\0"%len(v)).encode()+v).hexdigest()
def canonical(v):return json.dumps(v,sort_keys=True,separators=(",",":"),ensure_ascii=True).encode("ascii")
def pin(v,n=64):return type(v) is str and re.fullmatch("[0-9a-f]{%d}"%n,v) is not None and v!="0"*n

def verify_frames(record,frames,backup,compose):
    spec=record["remote"]["spec"]
    req(set(frames)==set(ROLES),"R71_FRAME_SCOPE")
    reports={}
    for role in ROLES:
        req(sha(frames[role])==spec["frame_sha256"][role],"R71_FRAME_HASH")
        _,reports[role]=backup.unframe(frames[role],spec["captures"][role])
    changed=compose.plan(*(reports[role] for role in ROLES))
    req(bool(changed) and set(changed)<=ALLOWED,"R71_CHANGE_SCOPE")
    return reports,changed

def verify_physical(frame,review_plan,manifest,entries,r70):
    req(pin(review_plan) and pin(manifest) and type(entries) is int and entries>0,"R71_PHYSICAL_PIN")
    meta,_=r70.unpack(frame,review_plan)
    req(meta["manifest_sha256"]==manifest and meta["entries"]==entries,"R71_PHYSICAL_MANIFEST")
    return meta

def bind(head,receipt_pin,record,review_plan,physical_pin,meta,changed,report,code_pin,observed):
    req(pin(head,40) and all(pin(v) for v in (receipt_pin,review_plan,physical_pin,code_pin)),
        "R71_PINS")
    req(sha(canonical(record))==receipt_pin and meta["plan"]==review_plan
        and pin(meta["manifest_sha256"]) and pin(meta["archive_sha256"])
        and type(meta["entries"]) is int and meta["entries"]>0
        and set(changed) and set(changed)<=ALLOWED,"R71_BIND_SCOPE")
    from datetime import datetime,timezone
    stamp=datetime.fromisoformat(observed)
    req(stamp.tzinfo is not None and stamp.utcoffset()==timezone.utc.utcoffset(stamp),"R71_TIME")
    return {"version":1,"head":head,"code_sha256":code_pin,"r68_receipt_sha256":receipt_pin,
        "r68_frames":record["remote"]["spec"]["frame_sha256"],
        "r69_plan_sha256":review_plan,"r70_cipher_sha256":physical_pin,
        "r70_manifest_sha256":meta["manifest_sha256"],"r70_archive_sha256":meta["archive_sha256"],
        "r70_entries":meta["entries"],"changed_tables":sorted(changed),
        "fresh_report_sha256":sha(report),"observed_utc":observed,
        "operation":"PERSISTENT_E6_REVIEW_ONLY","target":"EXISTING_E6_CANDIDATE",
        "authority":"TERMUX_UNCHANGED","freshness":"TWO_READS_NOT_WRITE_FREEZE",
        "remote_recheck":"REQUIRED","physical_restore":"NOT_EXECUTED",
        "write_exclusion":"NOT_ATTESTED","apply":"NOT_AUTHORIZED","production":"BLOCKED"}

def verify_observations(backup,expected,read):
    for _ in range(2):
        delta=backup.compare(expected,read())
        req(set(delta)=={"context","catalog","data","sequences"}
            and all(type(v) is int and v==0 for v in delta.values()),"R71_FRESH_DRIFT")

def native(head,reference,protected,fresh,receipt_name,receipt_pin,review_plan,physical_pin,manifest,entries):
    req(pin(head,40) and all(pin(v) for v in (receipt_pin,review_plan,physical_pin,manifest))
        and re.fullmatch("[1-9][0-9]{0,5}",entries) is not None,"R71_ARGS")
    req(Path.cwd()==ROOT and Path.home()==ROOT.parent and os.environ.get("PREFIX")==str(PREFIX)
        and os.geteuid()!=0 and sys.stdin.isatty(),"R71_NATIVE_ENV")
    git=str(PREFIX/"bin/git")
    def cmd(*args):
        return subprocess.check_output([git,"-C",str(ROOT),*args],stderr=subprocess.DEVNULL,timeout=30)
    def sources():
        req(cmd("rev-parse","HEAD").decode().strip()==head
            and not cmd("status","--porcelain","--untracked-files=no"),"R71_SOURCE_HEAD")
        cmd("merge-base","--is-ancestor",BASE,head)
        files={}
        for name in sorted(set(PINS)|{SELF}):
            rel="backend/scripts/"+name
            path=ROOT/rel;raw=cmd("show",head+":"+rel)
            req(path.resolve(strict=True)==path and path.is_file() and path.read_bytes()==raw,"R71_SOURCE")
            if name in PINS:req(blob(raw)==PINS[name],"R71_SOURCE_PIN")
            files[name]=raw
        return files
    source=sources()
    import frfinance_m18_15_f3b4_r69_persistent_review as r69
    import frfinance_m18_15_f3b4_r70_physical_backup as r70
    import frfinance_m18_15_f3b4_backup as backup
    import frfinance_m18_15_f3b4_r1 as transfer
    import frfinance_m18_15_f3b4_r63_fresh_compose as compose
    def ready(head,review,bundle,audit,preserved,directory):
        _,_,evidence=r69.bundle_parts(bundle,head,sha(bundle))
        record=evidence["record"]
        req(evidence["receipt_sha256"]==receipt_pin,"R71_RECEIPT")
        names=dict(zip(ROLES,(reference,protected,fresh)))
        name=r70.existing_name(review_plan)
        def physical():
            cipher=r70.read_cipher(directory,name,backup)
            req(sha(cipher)==physical_pin,"R71_PHYSICAL_CIPHER")
            return cipher
        def logical(role):
            raw=transfer.private_cipher(directory,names[role],protected=role=="protected")
            req(sha(raw)==record["cipher_sha256"][role],"R71_LOGICAL_CIPHER")
            return raw
        cipher=physical()
        req(input("Confirme a autorizacao: "+APPROVAL+"\n").strip()==APPROVAL,"R71_APPROVAL")
        env={"HOME":str(ROOT.parent),"PATH":str(PREFIX/"bin"),"LC_ALL":"C",
            "PGPASSFILE":"/dev/null","PGCONNECT_TIMEOUT":"5",
            "PGOPTIONS":"-c default_transaction_read_only=on -c lock_timeout=5000 -c statement_timeout=120000"}
        age=str(PREFIX/"bin/age");psql=str(PREFIX/"bin/psql")
        print("R71_R70_PASSPHRASE=ENTER_LOCALLY",flush=True)
        meta=verify_physical(backup.decrypt(age,cipher,[],env,local_tty=True),
            review_plan,manifest,int(entries),r70)
        frames={}
        for role in ROLES:
            print("R71_"+role.upper()+"_PASSPHRASE=ENTER_LOCALLY",flush=True)
            frames[role]=backup.decrypt(age,logical(role),[],env,local_tty=True)
        reports,changed=verify_frames(record,frames,backup,compose)
        del frames
        req(sources()==source and physical()==cipher,"R71_LOCAL_DRIFT");preserved()
        version=backup.checked([psql,"--version"],env=env,limit=256,reason="R71_PG_VERSION").decode("ascii").strip()
        req(re.fullmatch(r"psql \(PostgreSQL\) 18(?:\.[0-9]+)?(?: .*)?",version),"R71_PG18")
        with warnings.catch_warnings():
            warnings.simplefilter("error",getpass.GetPassWarning)
            pw=getpass.getpass("Senha PostgreSQL local (oculta): ")
        req(bool(pw),"R71_PASSWORD")
        env["PGPASSWORD"]=pw;del pw
        query=[psql,"-X","-w","-qAt","-v","ON_ERROR_STOP=1","-h","127.0.0.1",
            "-p","5433","-U","frc_ai_owner","-d",backup.SOURCE]
        try:
            verify_observations(backup,reports["fresh"],lambda:backup.report(query,"termux",env))
        finally:env.pop("PGPASSWORD",None)
        req(sources()==source and physical()==cipher,"R71_LOCAL_DRIFT");preserved()
        from datetime import datetime,timezone
        plan=bind(head,receipt_pin,record,review_plan,physical_pin,meta,changed,reports["fresh"],
            sha(source[SELF]),datetime.now(timezone.utc).isoformat())
        # Canonical non-secret-by-design witness is printed only to operator.
        # No receipt or backup is created, no frame, row or password emitted.
        print("R71_PHASE=LOCAL_REVIEW_ONLY")
        print("R71_PLAN="+canonical(plan).decode("ascii"))
        print("R71_PLAN_SHA256="+sha(canonical(plan)))
        print("R71_R68_FRAMES=AUTHENTICATED")
        print("R71_R70_CIPHER_MANIFEST=VERIFIED")
        print("R71_FRESHNESS=TWO_READS_MATCH_NOT_WRITE_FREEZE")
        print("R71_REMOTE_RECHECK=REQUIRED")
        print("R71_DB_CONNECTIONS=TERMUX_READ_ONLY")
        print("R71_DB_WRITES=NONE\nR71_SERVICE_STARTS=NONE\nR71_NEW_BACKUP=NONE")
        print("R71_DATABASE_AUTHORITY=TERMUX_UNCHANGED\nR71_APPLY=NOT_AUTHORIZED\nR71_PRODUCTION=BLOCKED")
    r69.native(head,reference,protected,fresh,receipt_name,receipt_pin,on_ready=ready)

def main(args):
    resource.setrlimit(resource.RLIMIT_CORE,(0,0));os.umask(0o077)
    if len(args)==11 and args[0]=="--native-review":native(*args[1:])
    else:raise Blocked("R71_REVIEW_ONLY")
if __name__=="__main__":
    try:main(sys.argv[1:])
    except Exception as exc:
        value=str(exc)
        reason=value if re.fullmatch(r"(?:R71|R69|R70|R68|R63|R59|R27|R1|F2B)_[A-Z0-9_]{1,80}",value) else "R71_FAILED"
        print("R71_REASON="+reason,file=sys.stderr);sys.exit(1)
