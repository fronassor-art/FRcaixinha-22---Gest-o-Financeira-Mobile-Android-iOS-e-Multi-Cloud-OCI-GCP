#!/usr/bin/env python3
"""R13: conservative structural review of the R12 bound evidence.
No arbitrary SQL execution, no operational connections, no restore bypass.
A match is a review candidate, NOT a proof of catalog equivalence.
"""
import difflib
import json
import os
import re
import resource
import sys
from collections import Counter
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import frfinance_m18_15_f3b4_r12 as p
r=p.r
m=p.m
b=p.b
req=b.req
SQL_HASH="e8014601695f7d1be298a5f829b74faeefd0f83fb0ce4ee90883771429d02f82"
LEX=re.compile(r"""'[A-Za-z0-9_.:/ -]{0,128}'|::|<>|!=|<=|>=|[A-Za-z_][A-Za-z0-9_]*|[0-9]+|[(),.\[\]=<>]""")
WORDS={"CHECK","AND","OR","NOT","IS","NULL","TRUE","FALSE","ANY","ALL","ARRAY","IN",
       "CREATE","UNIQUE","INDEX","ON","USING","BTREE","WHERE","PUBLIC",
       "TEXT","VARCHAR","CHARACTER","VARYING","PG_CATALOG","INTEGER","BIGINT","BOOLEAN","UUID"}
class Unsupported(ValueError):pass
def need(ok):
    if not ok:raise Unsupported("RESTRICTED_GRAMMAR")
def lex(value):
    need(type(value) is str and 0<len(value)<=32768 and value.isascii())
    out=[];i=0
    while i<len(value):
        if value[i] in " \t\r\n":i+=1;continue
        t=LEX.match(value,i);need(t is not None)
        out.append(t.group());i=t.end()
        need(len(out)<=4096)
    return out
def keyword(t):
    return t.upper() if t and not t.startswith("'") else t

class Parser:
    def __init__(self,t):
        self.t=t;self.i=0;self.depth=0
    def peek(self):return self.t[self.i] if self.i<len(self.t) else None
    def take(self):
        t=self.peek();need(t is not None);self.i+=1;return t
    def accept(self,t):
        if keyword(self.peek())==t:self.i+=1;return True
        return False
    def expect(self,t):need(self.accept(t))
    def done(self):need(self.peek() is None)
    def nest(self,fn):
        self.depth+=1;need(self.depth<=48)
        try:return fn()
        finally:self.depth-=1
    def expr(self):return self.nest(self.or_expr)
    def or_expr(self):
        a=self.and_expr()
        while self.accept("OR"):a=("or",a,self.and_expr())
        return a
    def and_expr(self):
        a=self.not_expr()
        while self.accept("AND"):a=("and",a,self.not_expr())
        return a
    def not_expr(self):
        if self.accept("NOT"):return ("not",self.nest(self.not_expr))
        return self.compare()
    def compare(self):
        a=self.atom()
        if self.accept("IS"):
            neg=self.accept("NOT")
            t=keyword(self.take());need(t in ("NULL","TRUE","FALSE"))
            return ("is",neg,t,a)
        if self.accept("IN"):
            self.expect("(");items=[self.atom()]
            while self.accept(","):items.append(self.atom())
            self.expect(")")
            return ("in",a,tuple(items))
        op=self.peek()
        if op not in ("=","<>","!=","<",">","<=",">="):return a
        self.take()
        if keyword(self.peek()) in ("ANY","ALL"):
            quant=keyword(self.take());self.expect("(");z=self.expr();self.expect(")")
            return ("quant",op,quant,a,z)
        return ("cmp",op,a,self.atom())
    def atom(self):
        if self.accept("("):
            a=self.expr();self.expect(")")
        elif self.accept("ARRAY"):
            self.expect("[");items=[self.expr()]
            while self.accept(","):items.append(self.expr())
            self.expect("]")
            a=("array",tuple(items))
        else:
            t=self.take();k=keyword(t)
            if t.startswith("'"):a=("literal",t[1:-1])
            elif t.isdecimal():a=("number",t)
            elif k in ("NULL","TRUE","FALSE"):a=("special",k)
            else:
                need(re.fullmatch(r"[a-z_][a-z0-9_]*",t) and k not in WORDS)
                names=[t]
                while self.accept("."):
                    n=self.take();need(re.fullmatch(r"[a-z_][a-z0-9_]*",n) and keyword(n) not in WORDS);names.append(n)
                a=("identifier",tuple(names))
        while self.accept("::"):
            if self.accept("PG_CATALOG"):self.expect(".")
            t=keyword(self.take())
            if t=="CHARACTER":self.expect("VARYING");t="VARCHAR"
            need(t in ("VARCHAR","TEXT","INTEGER","BIGINT","BOOLEAN","UUID"))
            if self.accept("["):self.expect("]");t+="[]"
            a=("cast",t,a)
        return a

def canonical(node):
    # Only explicitly typed ASCII string constants and arrays thereof can
    # collapse text-family coercions; column casts are never discarded.
    k=node[0]
    if k in ("literal","number","special","identifier"):return node
    if k=="cast":
        typ=node[1];x=canonical(node[2])
        if typ in ("TEXT","VARCHAR") and (x[0]=="literal" or
            (x[0]=="typed_literal" and x[1] in ("TEXT","VARCHAR"))):
            return ("typed_literal",typ,x[-1])
        if typ in ("TEXT[]","VARCHAR[]"):
            if x[0]=="typed_array" and x[1] in ("TEXT[]","VARCHAR[]"):
                return ("typed_array",typ,x[2])
            if x[0]=="array" and x[1] and all(i[0]=="typed_literal" and i[1] in ("TEXT","VARCHAR") for i in x[1]):
                return ("typed_array",typ,tuple(i[2] for i in x[1]))
        return ("cast",typ,x)
    if k=="array":
        items=tuple(canonical(i) for i in node[1])
        if items and all(i[0]=="typed_literal" and i[1]==items[0][1] for i in items):
            return ("typed_array",items[0][1]+"[]",tuple(i[2] for i in items))
        return ("array",items)
    if k in ("and","or"):return (k,canonical(node[1]),canonical(node[2]))
    if k=="not":return (k,canonical(node[1]))
    if k=="is":return node[:3]+(canonical(node[3]),)
    if k=="in":return (k,canonical(node[1]),tuple(canonical(i) for i in node[2]))
    if k=="cmp":return node[:2]+(canonical(node[2]),canonical(node[3]))
    if k=="quant":return node[:3]+(canonical(node[3]),canonical(node[4]))
    raise Unsupported("UNKNOWN_NODE")

def check(value):
    q=Parser(lex(value));q.expect("CHECK");q.expect("(");node=q.expr();q.expect(")");q.done()
    return canonical(node)

def index(value):
    t=lex(value)
    # Preserve the full index prefix byte-for-token. Restrict to a unique
    # single-table btree index with a WHERE expression; no prefix rewrite.
    need(len(t)>8 and [keyword(x) for x in t[:3]]==["CREATE","UNIQUE","INDEX"])
    depth=0;where=[]
    for i,v in enumerate(t):
        if v=="(":depth+=1
        elif v==")":depth-=1;need(depth>=0)
        elif keyword(v)=="WHERE" and depth==0:where.append(i)
    need(depth==0 and len(where)==1)
    i=where[0]
    need(i>3)
    q=Parser(t[i+1:]);node=q.expr();q.done()
    return tuple(t[:i]),canonical(node)

def classification(x,y,kind):
    try:
        f=check if kind=="constraint" else index
        return "restricted_structure_match_review" if f(x)==f(y) else "restricted_structure_diff_review"
    except (Unsupported,RecursionError):return "unsupported_review"

def shape(value):
    # Only token categories and fixed SQL keywords; never actual literals,
    # identifiers, predicates or raw definitions.
    t=p.tokens(value)
    if t is None:return ["UNPARSED"]
    out=[]
    for v in t:
        if v.startswith("'"):out.append("LITERAL")
        elif v.startswith('"'):out.append("QUOTED_IDENTIFIER")
        elif re.fullmatch("[0-9]+(?:\\.[0-9]+)?",v):out.append("NUMBER")
        elif v.upper() in WORDS:out.append(v.upper())
        elif re.fullmatch("[A-Za-z_][A-Za-z0-9_$]*",v):out.append("IDENTIFIER")
        elif v in ("::","(",")","[","]",",",".","=","<",">","!","~","+","-","*","/","%","&","|","^","{","}"):out.append(v)
        else:out.append("OTHER")
    return out

def pattern(x,y):
    a,z=shape(x),shape(y)
    if max(len(a),len(z))>4096:return "LARGE"
    edits=[]
    for op,i,j,k,l in difflib.SequenceMatcher(None,a,z,autojunk=False).get_opcodes():
        if op!="equal":edits.append([op,a[i:j][:16],z[k:l][:16],j-i,l-k])
        if len(edits)>12:return "MANY_EDITS"
    return json.dumps(edits,separators=(",",":"))

def review(left,right):
    plan=p.plan(left,right)
    req(plan["candidate_sql_sha256"]==SQL_HASH,"R13_R12_SQL_BINDING")
    _,_,a=r.parse(left);_,_,z=r.parse(right)
    counts=Counter();patterns=Counter();unresolved=[]
    for section,kind in (("constraints","constraint"),("indexes","index")):
        for key in sorted(p.changed(a[section],z[section])):
            x,y=a[section][key][0],z[section][key][0]
            i=3 if kind=="constraint" else 2
            status=classification(x[i],y[i],kind)
            counts[kind+"_"+status]+=1
            patterns[pattern(x[i],y[i])]+=1
            if status!="restricted_structure_match_review":
                unresolved.append([kind,*[v if re.fullmatch(r"[a-z_][a-z0-9_]{0,127}",v) else "PRIVATE" for v in key],status])
    req(sum(counts.values())==52,"R13_COVERAGE")
    return {"groups":52,"security_candidates":9,"classification":dict(sorted(counts.items())),
        "shape_patterns":[{"pattern":k,"count":v} for k,v in sorted(patterns.items(),key=lambda kv:(-kv[1],kv[0]))[:12]],
        "unresolved":unresolved,"semantic_equivalence":"NOT_PROVEN",
        "apply":"NOT_AUTHORIZED","restore":"NOT_AUTHORIZED","production":"BLOCKED"}

def native(head,name):
    b.cap.preflight(head)
    directory=b.cap.HOME/".local/share/fr-finance/dev-backups"
    cipher=p.read_cipher(directory,name)
    env={"HOME":str(b.cap.HOME),"PATH":str(b.cap.PREFIX/"bin"),"LC_ALL":"C"}
    print("R13_EVIDENCE_PASSWORD=ENTER_LOCALLY",flush=True)
    raw=b.decrypt(str(b.cap.PREFIX/"bin/age"),cipher,[],env,local_tty=True)
    m.decode_evidence(raw,p.REVIEW_HEAD,m.CAPTURE)
    d=json.loads(raw,object_pairs_hook=m.delivery.unique)
    result=review(m.delivery.unb64(d["source"],r.LIMIT),m.delivery.unb64(d["candidate"],r.LIMIT))
    b.cap.preflight(head)
    req(p.read_cipher(directory,name)==cipher,"R13_EVIDENCE_DRIFT")
    print("R13_REVIEW="+m.delivery.canonical(result).decode("ascii"))
    print("R13_CATALOG_REWRITE=NONE")

def main(args):
    os.umask(0o077);resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    req(len(args)==3 and args[0]=="--offline-review","R13_MODE")
    native(m.delivery.hexhead(args[1]),args[2])
if __name__=="__main__":
    try:main(sys.argv[1:])
    except Exception as exc:
        print("R13_BLOCKED="+type(exc).__name__)
        if re.fullmatch("[A-Z0-9_]{1,100}",str(exc)):print("R13_REASON="+str(exc))
        sys.exit(1)
    finally:print("R13_DB_CONNECTIONS=NONE\nR13_DB_WRITES=NONE\nR13_ORACLE_CHANGES=NONE\nR13_PRODUCTION=BLOCKED")
