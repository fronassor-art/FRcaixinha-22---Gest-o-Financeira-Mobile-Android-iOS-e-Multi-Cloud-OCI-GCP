#!/usr/bin/env python3
"""F3B3C object-level diagnosis, CI-only executable; no operational connection.

Keep exact 16-section aggregate comparison. Add five catalog-only grouped
fingerprints in the same transaction, never emit raw definitions or data.
Operational capture/delivery requires a separate reviewed implementation and
explicit authorization. No remediation DDL is generated here.
"""
import json
import os
from pathlib import Path
import re
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import frfinance_m18_15_f3b3b_catalog_compare as prior

cap=prior.cap
SECTIONS={"acl":2,"constraints":2,"indexes":2,"policies":2,"relations":1}
MAX_REPORT=8*1024*1024
MAX_GROUPS=20000

class Blocked(RuntimeError):pass

def req(ok,reason):
    if not ok:raise Blocked(reason)

def sql(mode):
    req(mode in ("ci","termux","oracle"),"MODE")
    baseline=prior.oracle_sql() if mode=="oracle" else cap.sql(mode)
    req(baseline.endswith("ROLLBACK;\n") and baseline.count("ROLLBACK;")==1,"TRANSACTION_ANCHOR")
    statements=[]
    for name,width in SECTIONS.items():
        key="jsonb_build_array("+",".join("obj->"+str(i) for i in range(width))+")"
        statements.append("""SELECT jsonb_build_object('section','object','name','%s','key',k,
            'count',count(*),'sha256',encode(sha256(convert_to(
            jsonb_agg(obj ORDER BY obj::text COLLATE "C")::text,'UTF8')),'hex'))
            FROM (SELECT %s k,obj FROM (%s) q) grouped
            GROUP BY k ORDER BY k::text COLLATE "C";"""%(name,key,cap.CATALOG[name]))
    return baseline[:-len("ROLLBACK;\n")]+"\n".join(statements)+"\nROLLBACK;\n"

def parse(raw):
    req(type(raw) is bytes and 0<len(raw)<=MAX_REPORT and raw.endswith(b"\n"),"REPORT_SIZE")
    aggregates=[]
    groups={s:{} for s in SECTIONS}
    total=0
    for line in raw.decode("utf-8","strict").splitlines():
        row=json.loads(line,object_pairs_hook=cap.unique)
        req(type(row) is dict,"OBJECT")
        if row.get("section")!="object":
            req(row.get("section") in ("context","catalog"),"SCOPE")
            aggregates.append(cap.canonical(row))
            continue
        req(set(row)=={"section","name","key","count","sha256"},"FIELDS")
        name=row["name"]
        req(type(name) is str and name in SECTIONS,"SECTION")
        key=row["key"]
        req(type(key) is list and len(key)==SECTIONS[name] and all(
            type(k) is str and 0<len(k)<=4096 and not any(ord(c)<32 or ord(c)==127 for c in k)
            for k in key),"KEY")
        if name=="acl":req(key[0] in ("relation","column","function","schema"),"ACL_KIND")
        count=row["count"];digest=row["sha256"]
        req(type(count) is int and 1<=count<=100000 and type(digest) is str
            and re.fullmatch("[0-9a-f]{64}",digest),"FINGERPRINT")
        if name!="acl":req(count==1,"NONUNIQUE_OBJECT")
        ident=tuple(key)
        req(ident not in groups[name],"DUPLICATE_OBJECT")
        groups[name][ident]=(count,digest)
        total+=1;req(total<=MAX_GROUPS,"GROUP_LIMIT")
    aggregate=b"\n".join(aggregates)+b"\n"
    context,entries=cap.parse(aggregate)
    for name in SECTIONS:
        req(sum(v[0] for v in groups[name].values())==entries[name][0],"OBJECT_COVERAGE")
    return aggregate,context,entries,groups

def diagnose(left,right,historical=None):
    a,ac,ae,ag=parse(left);b,bc,be,bg=parse(right)
    # Preserve aggregate verdict; if fingerprints disagree with the grouped
    # explanation, block rather than treating the result as equivalent.
    result=prior.compare(prior.ci_fixture(a),b,operator=False)
    changes={}
    for name in SECTIONS:
        missing=sorted(ag[name].keys()-bg[name].keys())
        extra=sorted(bg[name].keys()-ag[name].keys())
        changed=sorted(k for k in ag[name].keys()&bg[name].keys() if ag[name][k]!=bg[name][k])
        req(bool(missing or extra or changed)==(name in result["catalog_differences"]),
            "AGGREGATE_GROUP_INCONSISTENT")
        changes[name]={"missing":missing,"extra":extra,"changed":changed}
    if historical is None:
        history="NOT_CHECKED"
    else:
        h=prior.compare(historical,a)
        history=("MATCH_HISTORICAL_CATALOG" if not(h["catalog_differences"] or
            h["context_differences"] or h["trial_config_differences"]) else "SOURCE_DRIFT_REVIEW_REQUIRED")
    return {"summary":result,"changes":changes,"historical_source":history,
            "operational_authorization":"SPECIFIC_REQUIRED","repair":"NOT_AUTHORIZED"}

def public_summary(result):
    return {"catalog_differences":result["summary"]["catalog_differences"],
            "context_differences":result["summary"]["context_differences"],
            "groups":{s:{k:len(v) for k,v in changes.items()}
                for s,changes in result["changes"].items()},
            "historical_source":result["historical_source"],
            "authority":"TERMUX_UNCHANGED","data_equivalence":"NOT_ATTESTED",
            "freshness":"NOT_ATTESTED","repair":"NOT_AUTHORIZED","cutover":"NOT_AUTHORIZED",
            "production":"BLOCKED"}

def read(path):
    with Path(path).open("rb") as f:return f.read(MAX_REPORT+1)

def main(args):
    if args==["--review"]:
        for mode in ("ci","termux","oracle"):sql(mode)
        print("F3B3C_GROUP_SECTIONS=5")
        print("F3B3C_OPERATIONAL_CAPTURE=NOT_IMPLEMENTED_NOT_AUTHORIZED")
        print("F3B3C_PRODUCTION=BLOCKED")
    elif args==["--ci-sql"]:
        req(os.environ.get("GITHUB_ACTIONS")=="true","CI_ONLY")
        print(sql("ci"),end="")
    elif len(args)==4 and args[0]=="--ci-compare":
        req(os.environ.get("GITHUB_ACTIONS")=="true","CI_ONLY")
        d=diagnose(read(args[1]),read(args[2]))
        public=public_summary(d)
        if args[3]=="match":
            req(not public["catalog_differences"] and not public["context_differences"]
                and all(not any(v.values()) for v in public["groups"].values()),"EXPECTED_MATCH")
        elif args[3]=="five":
            req(public["catalog_differences"]==sorted(SECTIONS)
                and public["context_differences"]==["forced_rls_tables"]
                and all(any(v.values()) for v in public["groups"].values()),"EXPECTED_FIVE")
            req(public["groups"]["constraints"]["extra"]==1 and public["groups"]["indexes"]["extra"]==1
                and public["groups"]["policies"]["changed"]==1
                and public["groups"]["relations"]["changed"]==1
                and public["groups"]["acl"]["changed"]==1,"EXPECTED_OBJECTS")
        else:raise Blocked("EXPECTATION")
        print("F3B3C_CI_"+args[3].upper()+"=PASS")
        print("F3B3C_CI_COUNTS="+json.dumps(public,sort_keys=True))
    else:raise Blocked("MODE")
    return 0

if __name__=="__main__":
    try:rc=main(sys.argv[1:])
    except Exception as e:
        print("F3B3C_BLOCKED="+type(e).__name__)
        if isinstance(e,Blocked):print("F3B3C_REASON="+str(e))
        rc=1
    sys.exit(rc)
