#!/usr/bin/env python3
"""F3B4-R9: verified definition-level catalog review, not remediation DDL.

Catalog metadata only, in memory. No operational connection or remote mode.
Do not classify weaker security as equivalent. Exact definition evidence is
required before a separately authorized corrective plan.
"""
import hashlib
import json
import os
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parent))
import frfinance_m18_15_f3b3c_catalog_diagnosis as diag
cap=diag.cap
req=diag.req
SECTIONS=diag.SECTIONS
LIMIT=8*1024*1024
WIDTH={"acl":7,"constraints":7,"indexes":6,"policies":7,"relations":8}

def sql(mode):
    req(mode in ("ci","termux","oracle"),"R9_MODE")
    base=diag.prior.oracle_sql() if mode=="oracle" else cap.sql(mode)
    req(base.endswith("ROLLBACK;\n") and base.count("ROLLBACK;")==1,"R9_BOUNDARY")
    queries=[]
    for name in SECTIONS:
        queries.append("""SELECT jsonb_build_object('section','detail','name','%s',
            'body',coalesce(jsonb_agg(obj ORDER BY obj::text COLLATE "C"),'[]'::jsonb)::text)
            FROM (%s) q;"""%(name,cap.CATALOG[name]))
    return base[:-len("ROLLBACK;\n")]+"\n".join(queries)+"\nROLLBACK;\n"

def parse(raw):
    req(type(raw) is bytes and 0<len(raw)<=LIMIT and raw.endswith(b"\n"),"R9_FRAME")
    aggregate=[];details={}
    for line in raw.decode("utf-8","strict").splitlines():
        row=json.loads(line,object_pairs_hook=cap.unique)
        req(type(row) is dict,"R9_ROW")
        if row.get("section")!="detail":
            req(row.get("section") in ("catalog","context"),"R9_SECTION")
            aggregate.append(cap.canonical(row))
            continue
        req(set(row)=={"section","name","body"} and type(row["name"]) is str
            and row["name"] in SECTIONS and row["name"] not in details
            and type(row["body"]) is str,"R9_DETAIL")
        details[row["name"]]=row["body"]
    context,entries=cap.parse(b"\n".join(aggregate)+b"\n")
    req(set(details)==set(SECTIONS),"R9_COVERAGE")
    groups={}
    for name,body in details.items():
        rows=json.loads(body,object_pairs_hook=cap.unique)
        req(type(rows) is list and len(rows)==entries[name][0]
            and hashlib.sha256(body.encode("utf-8")).hexdigest()==entries[name][1],
            "R9_DEFINITION_BINDING")
        result={}
        for row in rows:
            req(type(row) is list and len(row)==WIDTH[name]
                and all(type(x) is str and 0<len(x)<=4096 for x in row[:SECTIONS[name]]),
                "R9_OBJECT")
            key=tuple(row[:SECTIONS[name]])
            if name=="acl":
                req(row[0] in ("relation","column","function","schema")
                    and all(type(x) is str for x in row[2:6]) and type(row[6]) is bool,"R9_ACL")
            if name=="relations":
                req(type(row[3]) is bool and type(row[4]) is bool and
                    (not row[4] or row[3]),"R9_RLS")
            if name=="constraints":
                req(all(type(x) is bool for x in row[4:7]),"R9_CONSTRAINT")
            result.setdefault(key,[]).append(row)
        req(len(result)<=diag.MAX_GROUPS and
            (name=="acl" or all(len(v)==1 for v in result.values())),"R9_GROUPS")
        groups[name]=result
    return context,entries,groups

def encoded(rows):
    return Counter(cap.canonical(row) for row in rows)

def validation_only(x,y):
    if x[:3]!=y[:3] or x[5:]!=y[5:] or x[4]==y[4]:return False
    if x[3]==y[3]:return True
    weak,strong=(x,y) if not x[4] else (y,x)
    # PG can append the validation marker to the deparsed definition.
    # Only accept this exact difference for CHECK and FOREIGN KEY.
    return weak[2] in ("c","f") and weak[3]==strong[3]+" NOT VALID"

def review(source,target):
    ac,ae,a=parse(source);zc,ze,z=parse(target)
    counts={}
    # Candidate-only/changed definitions are not blindly copied; none of these
    # categories proves implication of SQL predicates or safe effective access.
    for name in SECTIONS:
        summary=Counter()
        for key in a[name].keys()|z[name].keys():
            left=a[name].get(key,[]);right=z[name].get(key,[])
            if encoded(left)==encoded(right):continue
            if not left:summary["candidate_only"]+=1
            elif not right:summary["source_only"]+=1
            elif name=="constraints":
                x,y=left[0],right[0]
                if validation_only(x,y):
                    summary["source_unvalidated" if not x[4] else "candidate_unvalidated"]+=1
                else:summary["definition_changed"]+=1
            elif name=="acl":
                l,h=encoded(left),encoded(right)
                summary["grant_sets_changed"]+=1
                summary["source_only_grant_entries"]+=sum((l-h).values())
                summary["candidate_only_grant_entries"]+=sum((h-l).values())
            elif name=="relations":
                x,y=left[0],right[0]
                if any(y[i] and not x[i] for i in (3,4)):
                    summary["source_rls_weaker"]+=1
                elif any(x[i] and not y[i] for i in (3,4)):
                    summary["candidate_rls_weaker"]+=1
                else:summary["other_relation_change"]+=1
            else:summary["definition_changed"]+=1
        changed=any(encoded(a[name].get(k,[]))!=encoded(z[name].get(k,[]))
                    for k in a[name].keys()|z[name].keys())
        req(changed==(ae[name]!=ze[name]),"R9_AGGREGATE_INCONSISTENT")
        counts[name]=dict(sorted(summary.items()))
    # Explicit relation and policy evidence for credential table, but no
    # identifiers, raw definitions, grants, or digests in the public summary.
    relation=("credentials",)
    def cred(groups):
        rel=groups["relations"].get(relation,[])
        return {"present":bool(rel),"rls":rel[0][3] if rel else None,
                "force":rel[0][4] if rel else None,
                "policies":sum(len(v) for k,v in groups["policies"].items() if k[0]=="credentials")}
    return {"counts":counts,"credentials_source":cred(a),"credentials_candidate":cred(z),
            "other_catalog_differences":sum(ae[k]!=ze[k] for k in ae if k not in SECTIONS),
            "context_differences":sum(ac[k]!=zc[k] for k in ac),
            "repair":"REVIEW_REQUIRED_NO_DDL","restore":"NOT_AUTHORIZED_BY_REVIEW",
            "production":"BLOCKED"}

def main(args):
    req(args==["--review"],"R9_MODE")
    for mode in ("termux","oracle","ci"):sql(mode)
    print("F3B4_R9_DEFINITION_REVIEW=CI_ONLY_NO_OPERATIONAL_CONNECTION")
    print("F3B4_R9_REMEDIATION=NOT_AUTHORIZED")
    print("F3B4_R9_PRODUCTION=BLOCKED")

if __name__=="__main__":
    try:main(sys.argv[1:])
    except Exception:
        print("F3B4_R9_BLOCKED",file=sys.stderr);sys.exit(1)
