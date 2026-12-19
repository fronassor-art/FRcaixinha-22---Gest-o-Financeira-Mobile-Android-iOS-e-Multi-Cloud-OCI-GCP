#!/usr/bin/env python3
"""R15: data-only recovery candidate, without executing archive SQL.

Native CLI only inspects the existing encrypted backup offline. The insert
renderer is exercised by the existing isolated PG18 CI, never by the CLI.
No R3 change, no role/policy/sequence changes, no operational DB connection.
"""
import json
import os
import re
import resource
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import frfinance_m18_15_f3b4_r14 as review
import frfinance_m18_15_f3b4_r1 as transfer
b=review.b
req=b.req
MAX_ROWS=100000
MAX_SQL=b.MAX_DUMP
EMPTY=b.sha(b"")
IDENT=rb'(?:[a-z_][a-z0-9_]{0,62}|"[A-Za-z_][A-Za-z0-9_]{0,62}")'
COPY=re.compile(rb'COPY public\.('+IDENT+rb') \(([^()\r\n]+)\) FROM stdin;')
SEQ=re.compile(rb"SELECT pg_catalog\.setval\('public\.("+IDENT+rb")', (-?[0-9]{1,20}), (true|false)\);")
SETTINGS={
 b"SET statement_timeout = 0;",b"SET lock_timeout = 0;",
 b"SET idle_in_transaction_session_timeout = 0;",b"SET transaction_timeout = 0;",
 b"SET client_encoding = 'UTF8';",b"SET standard_conforming_strings = on;",
 b"SELECT pg_catalog.set_config('search_path', '', false);",
 b"SET check_function_bodies = false;",b"SET xmloption = content;",
 b"SET client_min_messages = warning;",b"SET row_security = off;",
 b"SET row_security = on;",b"SET default_tablespace = '';",
 b"SET default_table_access_method = heap;",
}
ESC={ord('b'):8,ord('f'):12,ord('n'):10,ord('r'):13,ord('t'):9,ord('v'):11,92:92}
HEX=b"0123456789abcdefABCDEF"

def name(raw):
    req(type(raw) is bytes and re.fullmatch(IDENT,raw),"R15_IDENTIFIER")
    return raw.strip(b'"').decode("ascii")

def field(raw):
    if raw==br"\N":return None
    out=bytearray();i=0
    while i<len(raw):
        ch=raw[i];i+=1
        if ch!=92:
            req(ch>=32 and ch!=127,"R15_RAW_CONTROL")
            out.append(ch);continue
        req(i<len(raw),"R15_ESCAPE")
        ch=raw[i];i+=1
        if ch in ESC:out.append(ESC[ch]);continue
        if 48<=ch<=55:
            digits=bytes([ch])
            while i<len(raw) and len(digits)<3 and 48<=raw[i]<=55:
                digits+=bytes([raw[i]]);i+=1
            n=int(digits,8);req(n<=255,"R15_ESCAPE");out.append(n);continue
        if ch==120:
            digits=b""
            while i<len(raw) and len(digits)<2 and raw[i] in HEX:
                digits+=bytes([raw[i]]);i+=1
            req(bool(digits),"R15_ESCAPE");out.append(int(digits,16));continue
        raise b.Blocked("R15_ESCAPE")
    value=bytes(out)
    req(b"\0" not in value,"R15_NUL")
    try:value.decode("utf-8","strict")
    except UnicodeError:raise b.Blocked("R15_UTF8") from None
    return value

def parse_data(raw):
    """Extract COPY text and sequence metadata, never execute dump statements."""
    req(type(raw) is bytes and 0<len(raw)<=MAX_SQL and raw.endswith(b"\n"),"R15_DATA_FRAME")
    tables={};seq={};active=None;total=0;restrict=None;restricted=False
    for line in raw.split(b"\n"):
        if active is not None:
            if line==br"\.":
                active=None;continue
            cols,rows=tables[active]
            items=line.split(b"\t")
            req(len(items)==len(cols),"R15_ROW_WIDTH")
            total+=1;req(total<=MAX_ROWS,"R15_ROW_LIMIT")
            rows.append(tuple(field(v) for v in items))
            continue
        if not line or line.startswith(b"--") or line in SETTINGS:continue
        if line.startswith(br"\restrict "):
            req(restrict is None and re.fullmatch(rb"\\restrict [A-Za-z0-9]{1,128}",line),"R15_RESTRICT")
            restrict=line.split(b" ")[1];restricted=True;continue
        if line.startswith(br"\unrestrict "):
            req(restricted and line==br"\unrestrict "+restrict,"R15_RESTRICT")
            restricted=False;continue
        match=COPY.fullmatch(line)
        if match:
            req(restrict is None or restricted,"R15_RESTRICT")
            table=name(match[1]);cols=tuple(name(v) for v in match[2].split(b", "))
            req(table not in tables and len(cols)==len(set(cols)) and 0<len(cols)<=1600,"R15_COPY_SCOPE")
            tables[table]=(cols,[]);active=table;continue
        match=SEQ.fullmatch(line)
        if match:
            req(restrict is None or restricted,"R15_RESTRICT")
            n=name(match[1]);v=int(match[2])
            req(n not in seq and -(2**63)<=v<2**63,"R15_SEQUENCE")
            seq[n]=(v,match[3]==b"true");continue
        raise b.Blocked("R15_UNSUPPORTED_DUMP_STATEMENT")
    req(active is None and not restricted,"R15_TRUNCATED_DATA")
    return tables,seq

def extract(argv,archive,env=None):
    req(type(archive) is bytes and archive.startswith(b"PGDMP") and len(archive)<=b.MAX_DUMP,"R15_ARCHIVE")
    # pg_restore renders locally to stdout; no --dbname, no SQL execution.
    raw=b.checked([*argv,"--data-only","--file=-"],payload=archive,env=env,
        limit=MAX_SQL,timeout=300,reason="R15_ARCHIVE_DATA")
    return parse_data(raw)

def coverage(tables,seq,expected):
    req(set(tables)==set(expected["data"]),"R15_TABLE_COVERAGE")
    req(seq==expected["sequences"],"R15_SEQUENCE_COVERAGE")
    req(all(len(rows)==expected["data"][n][0] for n,(_,rows) in tables.items()),"R15_ROW_COUNTS")
    req(all(v[0]!=0 or v[1]==EMPTY for v in expected["data"].values()),"R15_EMPTY_HASH")

def order(load,dependencies,all_tables):
    req(type(dependencies) in (list,tuple),"R15_DEPENDENCIES")
    edges={n:set() for n in load}
    for edge in dependencies:
        req(type(edge) in (list,tuple) and len(edge)==2 and all(n in all_tables for n in edge),"R15_DEPENDENCY_SCOPE")
        child,parent=edge
        if child in edges and parent in edges:edges[child].add(parent)
    result=[]
    while edges:
        ready=sorted(n for n,p in edges.items() if not p)
        req(bool(ready),"R15_DEPENDENCY_CYCLE")
        result+=ready
        for n in ready:del edges[n]
        for p in edges.values():p.difference_update(ready)
    return result

def plan(source,target,expected_target,dependencies):
    """Pure planner. Existing data must match exactly or be absent.
    No automatic overwrite, deletion, sequence adjustment or schema drift.
    The actual target baseline must come from independently pinned evidence.
    """
    req(target["context"]==expected_target["context"] and
        target["catalog"]==expected_target["catalog"],"R15_TARGET_CATALOG_DRIFT")
    req(set(source["catalog"])==set(target["catalog"]) and all(
        source["catalog"][k]==target["catalog"][k] for k in source["catalog"]
        if k not in {"acl","policies","relations","constraints","indexes"}),"R15_SOURCE_CATALOG_SCOPE")
    req(set(source["context"])==set(target["context"]) and all(
        source["context"][k]==target["context"][k] for k in source["context"]
        if k not in {"rls_tables","forced_rls_tables"}),"R15_SOURCE_CONTEXT_SCOPE")
    req(set(source["data"])==set(target["data"]),"R15_TARGET_TABLES")
    req(source["sequences"]==target["sequences"],"R15_SEQUENCE_DRIFT")
    load=set()
    for n,v in source["data"].items():
        t=target["data"][n]
        req(b.NAME.fullmatch(n) and (v[0]!=0 or v[1]==EMPTY) and (t[0]!=0 or t[1]==EMPTY),"R15_TABLE_METADATA")
        if t==v:continue
        req(t==(0,EMPTY) and v[0]>0,"R15_TARGET_DATA_CONFLICT")
        load.add(n)
    return order(load,dependencies,set(source["data"]))

def ident(v):
    req(type(v) is str and b.NAME.fullmatch(v),"R15_IDENTIFIER")
    return '"'+v+'"'

def literal(v):
    if v is None:return "NULL"
    req(type(v) is bytes and b"\0" not in v,"R15_VALUE")
    try:v.decode("utf-8","strict")
    except UnicodeError:raise b.Blocked("R15_UTF8") from None
    # Every byte is represented by an escape, including quote/backslash/LF.
    # SQL statements and psql metacommands cannot escape a value.
    return "E'"+''.join("\\x%02x"%c for c in v)+"'"

def render(tables,load,approved_columns):
    req(type(load) is list and len(load)==len(set(load))
        and set(load)<=set(tables) and set(load)==set(approved_columns),"R15_LOAD_SCOPE")
    result=bytearray()
    for n in load:
        cols,rows=tables[n]
        req(type(cols) is tuple and cols==approved_columns[n] and len(cols)==len(set(cols))
            and bool(rows),"R15_COLUMNS")
        prefix="INSERT INTO public."+ident(n)+" ("+", ".join(ident(c) for c in cols)+") OVERRIDING SYSTEM VALUE VALUES ("
        for row in rows:
            req(len(row)==len(cols),"R15_ROW_WIDTH")
            line=(prefix+", ".join(literal(v) for v in row)+");\n").encode("ascii")
            req(len(result)+len(line)<=MAX_SQL,"R15_INSERT_LIMIT")
            result.extend(line)
    return bytes(result)

def verify(source,baseline,actual):
    req(actual["context"]==baseline["context"] and actual["catalog"]==baseline["catalog"],"R15_POST_CATALOG")
    req(actual["data"]==source["data"],"R15_POST_DATA")
    req(actual["sequences"]==source["sequences"],"R15_POST_SEQUENCE")

def native(head,backup,evidence):
    m=review.m;p=review.p;cap=b.cap
    cap.preflight(head)
    directory=cap.HOME/".local/share/fr-finance/dev-backups"
    bc=transfer.private_cipher(directory,backup);ec=p.read_cipher(directory,evidence)
    env={"HOME":str(cap.HOME),"PATH":str(cap.PREFIX/"bin"),"LC_ALL":"C"}
    tool=str(cap.PREFIX/"bin/pg_restore")
    ver=b.checked([tool,"--version"],env=env,limit=256,reason="R15_PG_VERSION").decode("ascii").strip()
    req(re.fullmatch(r"pg_restore \(PostgreSQL\) 18(?:\.[0-9]+)?(?: .*)?",ver),"R15_PG18")
    age=str(cap.PREFIX/"bin/age")
    print("R15_EVIDENCE_PASSWORD=ENTER_LOCALLY",flush=True)
    raw=b.decrypt(age,ec,[],env,local_tty=True)
    m.decode_evidence(raw,p.REVIEW_HEAD,m.CAPTURE)
    d=json.loads(raw,object_pairs_hook=m.delivery.unique)
    left=m.delivery.unb64(d["source"],review.r.LIMIT)
    right=m.delivery.unb64(d["candidate"],review.r.LIMIT)
    req(review.review(left,right)["structure_candidates"]==52,"R15_REVIEW_SCOPE")
    print("R15_BACKUP_PASSWORD=ENTER_LOCALLY",flush=True)
    archive,report=b.unframe(b.decrypt(age,bc,[],env,local_tty=True),m.CAPTURE)
    m.bind_source(report,left)
    tables,seq=extract([tool],archive,env);expected=b.parse(report)
    coverage(tables,seq,expected)
    cap.preflight(head)
    req(transfer.private_cipher(directory,backup)==bc and p.read_cipher(directory,evidence)==ec,"R15_LOCAL_DRIFT")
    summary={"tables":len(tables),"nonempty_tables":sum(bool(rows) for _,rows in tables.values()),
        "nonempty_table_names":sorted(n for n,(_,rows) in tables.items() if rows),
        "rows_total":sum(len(rows) for _,rows in tables.values()),"sequences":len(seq),
        "archive_data_coverage":"PASS_COUNTS_AND_SEQUENCE_VALUES",
        "row_fingerprint_restore":"PENDING","target_data_plan":"PENDING_CURRENT_E6",
        "freshness":"NOT_ATTESTED","restore":"NOT_AUTHORIZED_BY_R15","production":"BLOCKED"}
    print("R15_BACKUP_INVENTORY="+m.delivery.canonical(summary).decode("ascii"))

def main(args):
    os.umask(0o077);resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    req(len(args)==4 and args[0]=="--offline-inventory","R15_MODE")
    native(review.m.delivery.hexhead(args[1]),args[2],args[3])
if __name__=="__main__":
    try:main(sys.argv[1:])
    except Exception as exc:
        print("R15_BLOCKED="+type(exc).__name__)
        if re.fullmatch("[A-Z0-9_]{1,100}",str(exc)):print("R15_REASON="+str(exc))
        sys.exit(1)
    finally:print("R15_DB_CONNECTIONS=NONE\nR15_DB_WRITES=NONE\nR15_ORACLE_CHANGES=NONE\nR15_PRODUCTION=BLOCKED")
