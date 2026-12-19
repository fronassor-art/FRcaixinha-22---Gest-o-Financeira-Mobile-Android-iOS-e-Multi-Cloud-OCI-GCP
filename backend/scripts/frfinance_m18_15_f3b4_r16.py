#!/usr/bin/env python3
"""R16 inventory reconciliation: read-only E6, no backup transfer or restore."""
import json
import os
import re
import resource
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import frfinance_m18_15_f3b4_r15 as recovery
import frfinance_m18_15_f3b4_r16_catalog as catalog
b=recovery.b
r=recovery.review
m=r.m
d=m.delivery
req=b.req
AUTH_TABLES={"credentials","sessions","auth_login_proofs","auth_login_rate_limits","users"}
def plan(source,tables,target_raw,expected_target):
    target,meta,role=catalog.parse(target_raw)
    req(target["context"]==expected_target["context"] and target["catalog"]==expected_target["catalog"],"R16_TARGET_CATALOG_DRIFT")
    req(set(source["data"])==set(target["data"])==set(tables),"R16_SCOPE")
    match=[];empty=[];conflict=[]
    for n,v in sorted(source["data"].items()):
        t=target["data"][n]
        if v==t:match.append(n)
        elif t==(0,recovery.EMPTY) and v[0]>0:empty.append(n)
        else:conflict.append(n)
    col_drift=[];privilege=[];triggers=[];disabled=[]
    for n,(cols,rows) in tables.items():
        x=meta[n]
        if cols!=tuple(c[0] for c in x["columns"] if not c[1]):col_drift.append(n)
        if n in empty:
            if not x["rls"] or not x["force"] or not all(c[3] for c in x["columns"] if not c[1]):privilege.append(n)
            if any(not t[2] and t[3] for t in x["triggers"]):triggers.append(n)
            if any(t[1]!="O" and t[1]!="A" for t in x["triggers"]):disabled.append(n)
    deps=[(n,edge[1]) for n,x in meta.items() for edge in x["dependencies"]]
    load=[];blocked=None
    try:load=recovery.plan(source,target,expected_target,deps)
    except b.Blocked as exc:blocked=str(exc)
    privileged=role["superuser"] or role["bypassrls"] or role["createrole"]
    seq_drift=source["sequences"]!=target["sequences"]
    return {"tables":len(tables),"matching_tables":len(match),"empty_load_candidates":empty,
        "conflicting_tables":conflict,"column_drift":sorted(col_drift),"rls_or_insert_review":sorted(privilege),
        "insert_trigger_review":sorted(triggers),"disabled_trigger_review":sorted(disabled),
        "sequence_drift":seq_drift,"load_order_candidate":load,"planner_blocker":blocked,
        "target_role_privileged":privileged,"authentication_load_review":sorted(AUTH_TABLES.intersection(empty)),
        "session_policy":"DECISION_REQUIRED_NO_RUNTIME_PROMOTION",
        "source_freshness":"NOT_ATTESTED","semantic_equivalence":"NOT_PROVEN",
        "restore":"NOT_AUTHORIZED","production":"BLOCKED"}

def native(head,backup,evidence):
    cap=b.cap;cap.preflight(head)
    directory=cap.HOME/".local/share/fr-finance/dev-backups"
    bc=recovery.transfer.private_cipher(directory,backup);ec=r.p.read_cipher(directory,evidence)
    env={"HOME":str(cap.HOME),"PATH":str(cap.PREFIX/"bin"),"LC_ALL":"C"}
    age=str(cap.PREFIX/"bin/age");tool=str(cap.PREFIX/"bin/pg_restore")
    ver=b.checked([tool,"--version"],env=env,limit=256,reason="R16_PG_VERSION").decode("ascii").strip()
    req(re.fullmatch(r"pg_restore \(PostgreSQL\) 18(?:\.[0-9]+)?(?: .*)?",ver),"R16_PG18")
    def code():
        cap.preflight(head)
        return d.source_blobs(cap.ROOT,head,cap.PREFIX/"bin/git",definitions="recovery")
    files=code()
    print("R16_EVIDENCE_PASSWORD=ENTER_LOCALLY",flush=True)
    raw=b.decrypt(age,ec,[],env,local_tty=True)
    m.decode_evidence(raw,r.p.REVIEW_HEAD,m.CAPTURE)
    record=json.loads(raw,object_pairs_hook=d.unique)
    left=d.unb64(record["source"],r.r.LIMIT);right=d.unb64(record["candidate"],r.r.LIMIT)
    req(r.review(left,right)["structure_candidates"]==52,"R16_REVIEW_SCOPE")
    ctx,cat,_=r.r.parse(right);expected={"context":ctx,"catalog":cat}
    print("R16_BACKUP_PASSWORD=ENTER_LOCALLY",flush=True)
    archive,report=b.unframe(b.decrypt(age,bc,[],env,local_tty=True),m.CAPTURE)
    m.bind_source(report,left)
    source=b.parse(report);tables,seq=recovery.extract([tool],archive,env)
    recovery.coverage(tables,seq,source)
    req(len(tables)==74 and sum(bool(rows) for _,rows in tables.values())==13 and
        sum(len(rows) for _,rows in tables.values())==417 and len(seq)==2,"R16_INVENTORY_SCOPE")
    _,audit=d.downloaded("FR_Finance_Auditoria_OCI_Readonly",d.AUDIT_SHA);network=d.network_helper()
    req(input("Confirme a autorizacao: "+d.RECOVERY_APPROVAL+"\n").strip()==d.RECOVERY_APPROVAL,"R16_CONFIRMATION")
    b.publication_preflight(directory)
    d.recover(network)
    req(code()==files and recovery.transfer.private_cipher(directory,backup)==bc
        and r.p.read_cipher(directory,evidence)==ec,"R16_LOCAL_DRIFT")
    envelope=d.canonical({"audit":d.b64(audit),"bundle":d.b64(d.bundle(head,files,definitions="recovery"))})
    print("R16_DISPATCH=FINGERPRINTS_ONLY_NO_RETRY",flush=True)
    try:
        rc,out=d.bounded(["proot-distro","login","debian","--",d.DEBIAN_PY,"-I","-B","-u","-c",
            files[d.SELF].decode("utf-8"),"--debian-recovery",head],payload=envelope,limit=d.MAX_FRAME,timeout=850)
        target=d.report(out,rc,definitions="recovery");catalog.parse(target)
    except BaseException:
        print("R16_REMOTE_STATE=UNCONFIRMED_REVIEW_NO_RETRY",flush=True);raise
    req(code()==files and recovery.transfer.private_cipher(directory,backup)==bc
        and r.p.read_cipher(directory,evidence)==ec,"R16_POST_LOCAL_DRIFT")
    result=plan(source,tables,target,expected)
    private=d.canonical({"schema":"FR_FINANCE_R16_V1","head":head,"capture":m.CAPTURE,
        "backup_cipher_sha256":b.sha(bc),"evidence_cipher_sha256":b.sha(ec),
        "target":d.b64(target),"summary":result})
    print("R16_PRIVATE_EVIDENCE_PASSWORD=ENTER_LOCALLY",flush=True)
    encrypted=b.encrypt(age,private,["--passphrase"],env,local_tty=True)
    req(b.decrypt(age,encrypted,[],env,local_tty=True)==private,"R16_READBACK")
    cap.preflight(head)
    saved=b.persist(directory,encrypted,kind="recovery_review")
    print("R16_EVIDENCE="+saved)
    print("R16_EVIDENCE_CUSTODY=0600_ENCRYPTED_READBACK_PASS")
    print("R16_ORACLE_PRESERVATION=PASS")
    print("R16_PLAN="+d.canonical(result).decode("ascii"))
def main(args):
    resource.setrlimit(resource.RLIMIT_CORE,(0,0));os.umask(0o077)
    req(len(args)==4 and args[0]=="--readonly-plan","R16_MODE")
    native(d.hexhead(args[1]),args[2],args[3])
if __name__=="__main__":
    try:main(sys.argv[1:])
    except Exception as exc:
        print("R16_BLOCKED="+type(exc).__name__)
        if re.fullmatch("[A-Z0-9_]{1,100}",str(exc)):print("R16_REASON="+str(exc))
        sys.exit(1)
    finally:print("R16_RESTORE=NOT_EXECUTED\nR16_DB_WRITES=NONE\nR16_DATABASE_AUTHORITY=TERMUX_UNCHANGED\nR16_PRODUCTION=BLOCKED")
