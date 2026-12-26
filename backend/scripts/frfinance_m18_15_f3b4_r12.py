#!/usr/bin/env python3
"""R12: exact, offline security delta plan from R10A evidence.
No SQL execution or operational database connection. The fixed candidate is
rehearsed ONLY by the existing isolated PG18 CI fixture. Not a migration.
"""
import json
import os
import re
import resource
import stat
import sys
from collections import Counter
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import frfinance_m18_15_f3b4_r10 as m
import frfinance_m18_15_f3b4_r9 as r
b=m.b
req=b.req
REVIEW_HEAD="9fb43c3273ee612bd33be68fd8a8997ba26a82ba"
OWNER="frc_ai_owner"
VERIFIER="frcaixinha_verifier_role"
SIGNATURES={
    "ensure_tenant_canonical_ledger_accounts":1,
    "rls_is_master":1,
    "rls_is_tenant_admin":2,
    "rls_user_active_tenants":1,
    "rls_user_membership_ids":2,
    "trg_tenant_create_default_ledger_accounts":0,
}
EXPECTED_POLICIES=[
    ["credentials","m18_credentials_existing_owner","*",True,[OWNER],"true","true"],
    ["credentials","m18_credentials_verifier_select","r",True,[VERIFIER],"true",None],
]
NAME=re.compile(r"F3B4_catalog_review_[0-9a-f]{32}\.age")
# SQL text comes only from reviewed literals, never from catalog input.
CANDIDATE_SQL="\n".join(
    "REVOKE EXECUTE ON FUNCTION public."+name+"("+",".join(["uuid"]*arity)+") FROM PUBLIC RESTRICT;"
    for name,arity in sorted(SIGNATURES.items())
)+"""
ALTER TABLE public.credentials ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.credentials FORCE ROW LEVEL SECURITY;
CREATE POLICY m18_credentials_existing_owner ON public.credentials FOR ALL TO frc_ai_owner USING (true) WITH CHECK (true);
CREATE POLICY m18_credentials_verifier_select ON public.credentials FOR SELECT TO frcaixinha_verifier_role USING (true);
"""

def signature(value):
    pair=json.loads(value,object_pairs_hook=r.cap.unique)
    req(type(pair) is list and len(pair)==2 and all(type(x) is str for x in pair),"R12_SIGNATURE")
    name,args=pair
    req(name in SIGNATURES,"R12_FUNCTION_SCOPE")
    items=[] if not args else args.split(", ")
    req(len(items)==SIGNATURES[name] and all(re.fullmatch(r"(?:[a-z_][a-z0-9_]* )?(?:pg_catalog\.)?uuid",x) for x in items),"R12_ARGUMENT_SCOPE")
    return name

def changed(a,z):
    return {k for k in a.keys()|z.keys() if r.encoded(a.get(k,[]))!=r.encoded(z.get(k,[]))}

# Classify presentation differences only, never authorize semantic equality.
# PostgreSQL literals with escaped quotes are indivisible tokens.
TOKEN=re.compile(r"""(?:'[^\']*(?:''[^\']*)*'|"(?:[^"]|"")*"|::|[a-zA-Z_][a-zA-Z0-9_$]*|[0-9]+(?:\.[0-9]+)?|[(),.\[\]{}=<>!~+*/%&|^-])""")
def tokens(value):
    if type(value) is not str:return None
    out=[];i=0
    while i<len(value):
        if value[i].isspace():i+=1;continue
        match=TOKEN.match(value,i)
        if not match:return None
        out.append(match.group());i=match.end()
    return out

def strip_text_casts(value):
    t=tokens(value)
    if t is None:return None
    result=[];i=0
    while i<len(t):
        if t[i]=="::":
            j=i+1
            if t[j:j+2]==["pg_catalog","."]:j+=2
            if t[j:j+2]==["character","varying"]:j+=2
            elif j<len(t) and t[j] in ("varchar","text"):j+=1
            else:result.append(t[i]);i+=1;continue
            if t[j:j+2]==["[","]"]:j+=2
            result.append("<text-family-cast>");i=j
        else:result.append(t[i]);i+=1
    return result

def representation(x,y):
    a,z=tokens(x),tokens(y)
    if a is None or z is None:return "unparsed"
    if a==z:return "token_equal_review"
    if strip_text_casts(x)==strip_text_casts(y):return "text_family_cast_spelling_review"
    if [v for v in a if v.startswith("'")]==[v for v in z if v.startswith("'")]:
        return "same_literal_order_other_tokens_review"
    return "literal_or_structure_change_review"

def plan(left,right):
    ac,ae,a=r.parse(left);zc,ze,z=r.parse(right)
    req({k for k in ac if ac[k]!=zc[k]}=={"rls_tables","forced_rls_tables"}
        and all(zc[k]==ac[k]+1 for k in ("rls_tables","forced_rls_tables")),"R12_CONTEXT")
    req(all(ae[k]==ze[k] for k in ae if k not in r.SECTIONS),"R12_OTHER_CATALOG")
    keys=changed(a["acl"],z["acl"]);seen=set()
    req(len(keys)==6,"R12_ACL_SCOPE")
    for key in keys:
        l,h=r.encoded(a["acl"].get(key,[])),r.encoded(z["acl"].get(key,[]))
        removed=l-h
        req(not h-l and sum(removed.values())==1 and key[0]=="function","R12_ACL_DIRECTION")
        row=json.loads(next(iter(removed)))
        name=signature(row[1])
        req(name not in seen and row[2:]==[OWNER,"PUBLIC",OWNER,"EXECUTE",False],"R12_ACL_ENTRY")
        seen.add(name)
    req(seen==set(SIGNATURES),"R12_ACL_COVERAGE")
    req(changed(a["relations"],z["relations"])=={("credentials",)},"R12_RELATION_SCOPE")
    x=a["relations"][("credentials",)][0];y=z["relations"][("credentials",)][0]
    req(x[:3]==["credentials","r",OWNER] and x[3:5]==[False,False]
        and y==x[:3]+[True,True]+x[5:],"R12_RELATION_DELTA")
    req(not any(k[0]=="credentials" for k in a["policies"]),"R12_SOURCE_POLICY")
    pol=changed(a["policies"],z["policies"])
    req(pol=={tuple(x[:2]) for x in EXPECTED_POLICIES} and
        all(k not in a["policies"] and z["policies"][k]==[next(x for x in EXPECTED_POLICIES if tuple(x[:2])==k)] for k in pol),"R12_POLICY_DELTA")
    constraints=changed(a["constraints"],z["constraints"])
    indexes=changed(a["indexes"],z["indexes"])
    req(len(constraints)==51 and indexes=={("saas_payment_intents","saas_one_open_payment_per_preparation")},"R12_REMAINING_SCOPE")
    counts=Counter()
    for k in constraints:
        x=a["constraints"].get(k,[]);y=z["constraints"].get(k,[])
        req(len(x)==len(y)==1 and x[0][:3]==y[0][:3] and x[0][2]=="c" and x[0][4:]==y[0][4:]==[True,False,False],"R12_CONSTRAINT_SCOPE")
        counts[representation(x[0][3],y[0][3])]+=1
    k=next(iter(indexes));x=a["indexes"].get(k,[]);y=z["indexes"].get(k,[])
    req(len(x)==len(y)==1 and x[0][3:]==y[0][3:]==[True,True,True],"R12_INDEX_SCOPE")
    import hashlib
    return {"candidate_security_groups":9,"remaining_groups":52,
        "constraint_representation":dict(sorted(counts.items())),
        "index_representation":representation(x[0][2],y[0][2]),
        "candidate_sql_sha256":hashlib.sha256(CANDIDATE_SQL.encode()).hexdigest(),
        "semantic_equivalence":"NOT_PROVEN","apply":"NOT_AUTHORIZED",
        "restore":"NOT_AUTHORIZED","production":"BLOCKED"}

def read_cipher(directory,name):
    req(type(name) is str and NAME.fullmatch(name),"R12_EVIDENCE_NAME")
    root=b.cap.private_dir(directory,os.geteuid())
    fd=os.open(directory,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    def ident(x):return (x.st_dev,x.st_ino,x.st_uid,x.st_mode,x.st_nlink,x.st_size,x.st_mtime_ns,x.st_ctime_ns)
    try:
        d=os.fstat(fd)
        req((d.st_dev,d.st_ino)==(root.st_dev,root.st_ino),"R12_DIRECTORY_DRIFT")
        with os.fdopen(os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd),"rb") as f:
            st=os.fstat(f.fileno())
            req(stat.S_ISREG(st.st_mode) and st.st_uid==os.geteuid() and stat.S_IMODE(st.st_mode)==0o600
                and st.st_nlink==1 and 24<st.st_size<=b.MAX_CIPHER,"R12_EVIDENCE_CUSTODY")
            data=f.read(b.MAX_CIPHER+1)
            req(ident(st)==ident(os.fstat(f.fileno()))==ident(os.stat(name,dir_fd=fd,follow_symlinks=False)) and len(data)==st.st_size,"R12_EVIDENCE_DRIFT")
        final=directory.lstat()
        req((final.st_dev,final.st_ino)==(d.st_dev,d.st_ino),"R12_DIRECTORY_DRIFT")
        return data
    finally:os.close(fd)

def native(head,name):
    b.cap.preflight(head)
    directory=b.cap.HOME/".local/share/fr-finance/dev-backups"
    cipher=read_cipher(directory,name)
    env={"HOME":str(b.cap.HOME),"PATH":str(b.cap.PREFIX/"bin"),"LC_ALL":"C"}
    print("R12_EVIDENCE_PASSWORD=ENTER_LOCALLY",flush=True)
    raw=b.decrypt(str(b.cap.PREFIX/"bin/age"),cipher,[],env,local_tty=True)
    m.decode_evidence(raw,REVIEW_HEAD,m.CAPTURE)
    d=json.loads(raw,object_pairs_hook=m.delivery.unique)
    result=plan(m.delivery.unb64(d["source"],r.LIMIT),m.delivery.unb64(d["candidate"],r.LIMIT))
    b.cap.preflight(head)
    req(read_cipher(directory,name)==cipher,"R12_EVIDENCE_DRIFT")
    print("R12_PLAN="+m.delivery.canonical(result).decode("ascii"))
    print("R12_SQL=REVIEW_ONLY_NOT_EXECUTED")

def main(args):
    os.umask(0o077);resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    req(len(args)==3 and args[0]=="--offline-plan","R12_MODE")
    native(m.delivery.hexhead(args[1]),args[2])
if __name__=="__main__":
    try:main(sys.argv[1:])
    except Exception as exc:
        print("R12_BLOCKED="+type(exc).__name__)
        if re.fullmatch("[A-Z0-9_]{1,100}",str(exc)):print("R12_REASON="+str(exc))
        sys.exit(1)
    finally:print("R12_DB_CONNECTIONS=NONE\nR12_DB_WRITES=NONE\nR12_ORACLE_CHANGES=NONE\nR12_PRODUCTION=BLOCKED")
