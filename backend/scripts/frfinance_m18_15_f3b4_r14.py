#!/usr/bin/env python3
"""R14: pin the sole unresolved reservation reason predicate to its V2.3 rule.
Offline only. Restricted AST comparison; no dynamic SQL or release authority.
"""
import json
import os
import re
import resource
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import frfinance_m18_15_f3b4_r13 as base
p=base.p
r=base.r
m=base.m
b=base.b
req=b.req
KEY=("fr_v23_reservation_events","fr_v23_reservation_events_reason_check")
CANONICAL="CHECK (length(btrim(reason)) BETWEEN 8 AND 160 AND reason = btrim(reason))"
EXPECTED_CLASS={"constraint_restricted_structure_match_review":50,
                "constraint_unsupported_review":1,"index_restricted_structure_match_review":1}

class ReasonParser(base.Parser):
    """Only this one known text-column rule. No arbitrary functions or casts."""
    def atom(self):
        t=self.peek()
        if t=="pg_catalog" or t in ("length","btrim"):
            if self.accept("PG_CATALOG"):self.expect(".")
            name=self.take()
            base.need(name in ("length","btrim"))
            self.expect("(")
            x=self.expr()
            self.expect(")")
            return ("builtin",name,x)
        return super().atom()
    def compare(self):
        a=self.atom()
        if self.accept("BETWEEN"):
            lo=self.atom()
            self.expect("AND")
            hi=self.atom()
            return ("and",("cmp",">=",a,lo),("cmp","<=",a,hi))
        op=self.peek()
        if op in ("=","<>","!=","<",">","<=",">="):
            self.take()
            return ("cmp",op,a,self.atom())
        return a

def terms(node):
    # Flatten AND only; do not commute or remove terms.
    if node[0]=="and":return terms(node[1])+terms(node[2])
    return (node,)

def parse_reason(value):
    q=ReasonParser(base.lex(value))
    q.expect("CHECK");q.expect("(")
    node=q.expr();q.expect(")");q.done()
    return terms(node)

REASON=("identifier",("reason",))
TRIM=("builtin","btrim",REASON)
LENGTH=("builtin","length",TRIM)
EXPECTED=(("cmp",">=",LENGTH,("number","8")),
          ("cmp","<=",LENGTH,("number","160")),
          ("cmp","=",REASON,TRIM))

def matches_rule(value):
    try:return parse_reason(value)==EXPECTED
    except (base.Unsupported,RecursionError):return False

def review(left,right):
    prior=base.review(left,right)
    req(prior["classification"]==EXPECTED_CLASS and
        prior["unresolved"]==[["constraint",*KEY,"unsupported_review"]],
        "R14_R13_SCOPE")
    _,_,a=r.parse(left);_,_,z=r.parse(right)
    x=a["constraints"][KEY][0];y=z["constraints"][KEY][0]
    req(x[:3]==y[:3]==[*KEY,"c"] and x[4:]==y[4:]==[True,False,False],"R14_REASON_METADATA")
    source=matches_rule(x[3]);candidate=matches_rule(y[3])
    return {"groups":52,"previous_structure_candidates":51,
        "reservation_source_matches_v23_rule":source,
        "reservation_candidate_matches_v23_rule":candidate,
        "structure_candidates":51+int(source and candidate),
        "unresolved_groups":int(not(source and candidate)),
        "security_candidates":9,
        "semantic_equivalence":"NOT_PROVEN",
        "exact_restore_gate":"UNCHANGED_R3",
        "apply":"NOT_AUTHORIZED","restore":"NOT_AUTHORIZED","production":"BLOCKED"}

def native(head,name):
    b.cap.preflight(head)
    directory=b.cap.HOME/".local/share/fr-finance/dev-backups"
    cipher=p.read_cipher(directory,name)
    env={"HOME":str(b.cap.HOME),"PATH":str(b.cap.PREFIX/"bin"),"LC_ALL":"C"}
    print("R14_EVIDENCE_PASSWORD=ENTER_LOCALLY",flush=True)
    raw=b.decrypt(str(b.cap.PREFIX/"bin/age"),cipher,[],env,local_tty=True)
    m.decode_evidence(raw,p.REVIEW_HEAD,m.CAPTURE)
    d=json.loads(raw,object_pairs_hook=m.delivery.unique)
    result=review(m.delivery.unb64(d["source"],r.LIMIT),m.delivery.unb64(d["candidate"],r.LIMIT))
    b.cap.preflight(head)
    req(p.read_cipher(directory,name)==cipher,"R14_EVIDENCE_DRIFT")
    print("R14_REVIEW="+m.delivery.canonical(result).decode("ascii"))
    print("R14_CATALOG_REWRITE=NONE")

def main(args):
    os.umask(0o077);resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    req(len(args)==3 and args[0]=="--offline-review","R14_MODE")
    native(m.delivery.hexhead(args[1]),args[2])
if __name__=="__main__":
    try:main(sys.argv[1:])
    except Exception as exc:
        print("R14_BLOCKED="+type(exc).__name__)
        if re.fullmatch("[A-Z0-9_]{1,100}",str(exc)):print("R14_REASON="+str(exc))
        sys.exit(1)
    finally:print("R14_DB_CONNECTIONS=NONE\nR14_DB_WRITES=NONE\nR14_ORACLE_CHANGES=NONE\nR14_PRODUCTION=BLOCKED")
