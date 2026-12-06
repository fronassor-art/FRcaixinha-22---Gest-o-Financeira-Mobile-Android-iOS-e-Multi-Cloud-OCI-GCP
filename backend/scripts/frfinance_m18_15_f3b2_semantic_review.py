#!/usr/bin/env python3
"""F3B2: semantic fingerprint rehearsal, disposable CI only.

No database connection code, operational mode, migration or cutover.
Only synthetic data may be hashed/exported by this prototype.
"""
import json
import os
from pathlib import Path
import re
import sys

LIMIT = 100000
MAX_REPORT = 2 * 1024 * 1024
CATALOG = {
    "relations": """SELECT jsonb_build_array(c.relname,c.relkind,pg_get_userbyid(c.relowner),
        c.relrowsecurity,c.relforcerowsecurity,c.relpersistence,c.relreplident,c.reloptions) obj
        FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND c.relkind IN ('r','p','v','m','S','f')""",
    "columns": """SELECT jsonb_build_array(c.relname,a.attnum,a.attname,format_type(a.atttypid,a.atttypmod),
        a.attnotnull,a.attidentity,a.attgenerated,pg_get_expr(d.adbin,d.adrelid),co.collname) obj
        FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid
        JOIN pg_namespace n ON n.oid=c.relnamespace
        LEFT JOIN pg_attrdef d ON d.adrelid=c.oid AND d.adnum=a.attnum
        LEFT JOIN pg_collation co ON co.oid=a.attcollation
        WHERE n.nspname='public' AND c.relkind IN ('r','p','v','m','f')
        AND a.attnum>0 AND NOT a.attisdropped""",
    "constraints": """SELECT jsonb_build_array(c.relname,k.conname,k.contype,
        pg_get_constraintdef(k.oid,false),k.convalidated,k.condeferrable,k.condeferred) obj
        FROM pg_constraint k JOIN pg_class c ON c.oid=k.conrelid
        JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public'""",
    "indexes": """SELECT jsonb_build_array(c.relname,i.relname,pg_get_indexdef(x.indexrelid),
        x.indisvalid,x.indisready,x.indislive) obj FROM pg_index x
        JOIN pg_class c ON c.oid=x.indrelid JOIN pg_class i ON i.oid=x.indexrelid
        JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public'""",
    "functions": """SELECT jsonb_build_array(p.proname,pg_get_function_identity_arguments(p.oid),
        pg_get_userbyid(p.proowner),pg_get_functiondef(p.oid),p.prosecdef,p.provolatile,
        p.proparallel,p.proleakproof,p.proconfig) obj FROM pg_proc p
        JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='public'
        AND p.prokind IN ('f','p','w')""",
    "policies": """SELECT jsonb_build_array(c.relname,p.polname,p.polcmd,p.polpermissive,
        ARRAY(SELECT role_name FROM (SELECT CASE WHEN u.r=0 THEN 'PUBLIC'
          ELSE pg_get_userbyid(u.r)::text END role_name FROM unnest(p.polroles) u(r)) names
          ORDER BY role_name COLLATE "C"),
        pg_get_expr(p.polqual,p.polrelid),pg_get_expr(p.polwithcheck,p.polrelid)) obj
        FROM pg_policy p JOIN pg_class c ON c.oid=p.polrelid
        JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public'""",
    "triggers": """SELECT jsonb_build_array(c.relname,t.tgname,pg_get_triggerdef(t.oid,false),
        t.tgenabled) obj FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid
        JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND NOT t.tgisinternal""",
    "acl": """SELECT jsonb_build_array(kind,name,owner,
        CASE WHEN a.grantee=0 THEN 'PUBLIC' ELSE pg_get_userbyid(a.grantee)::text END,
        pg_get_userbyid(a.grantor),a.privilege_type,a.is_grantable) obj FROM (
          SELECT 'relation' kind,c.relname::text name,pg_get_userbyid(c.relowner)::text owner,
            coalesce(c.relacl,acldefault(CASE WHEN c.relkind='S' THEN 's'::"char"
              ELSE 'r'::"char" END,c.relowner)) acl
          FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
          WHERE n.nspname='public' AND c.relkind IN ('r','p','v','m','S','f')
          UNION ALL
          SELECT 'column',jsonb_build_array(c.relname,a.attname)::text,pg_get_userbyid(c.relowner)::text,a.attacl
          FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid
          JOIN pg_namespace n ON n.oid=c.relnamespace
          WHERE n.nspname='public' AND a.attnum>0 AND NOT a.attisdropped AND a.attacl IS NOT NULL
          UNION ALL
          SELECT 'function',jsonb_build_array(p.proname,pg_get_function_identity_arguments(p.oid))::text,
            pg_get_userbyid(p.proowner)::text,coalesce(p.proacl,acldefault('f',p.proowner))
          FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='public'
          UNION ALL
          SELECT 'schema',n.nspname::text,pg_get_userbyid(n.nspowner)::text,coalesce(n.nspacl,acldefault('n',n.nspowner))
          FROM pg_namespace n WHERE n.nspname='public'
        ) s CROSS JOIN LATERAL aclexplode(s.acl) a""",
    "roles": """SELECT jsonb_build_array(rolname,rolsuper,rolinherit,rolcreaterole,
        rolcreatedb,rolcanlogin,rolreplication,rolbypassrls,rolconnlimit,rolvaliduntil,rolconfig) obj
        FROM pg_roles WHERE rolname !~ '^pg_'""",
    "memberships": """SELECT jsonb_build_array(pg_get_userbyid(roleid),pg_get_userbyid(member),
        pg_get_userbyid(grantor),admin_option,inherit_option,set_option) obj
        FROM pg_auth_members WHERE pg_get_userbyid(member) !~ '^pg_'""",
    "sequences": """SELECT jsonb_build_array(c.relname,format_type(s.seqtypid,NULL),
        s.seqstart,s.seqincrement,s.seqmax,s.seqmin,s.seqcache,s.seqcycle) obj
        FROM pg_sequence s JOIN pg_class c ON c.oid=s.seqrelid
        JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public'""",
    "views": """SELECT jsonb_build_array(c.relname,pg_get_viewdef(c.oid,false)) obj
        FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND c.relkind IN ('v','m')""",
}
class Blocked(RuntimeError): pass

def req(ok, reason):
    if not ok: raise Blocked(reason)

def sql():
    statements=[r"""\set ON_ERROR_STOP on
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL search_path = pg_catalog;
SET LOCAL statement_timeout = '30s';
SET LOCAL lock_timeout = '3s';
SET LOCAL TIME ZONE 'UTC';
SET LOCAL DateStyle = 'ISO, YMD';
SET LOCAL IntervalStyle = 'iso_8601';
SET LOCAL extra_float_digits = 3;
SET LOCAL bytea_output = 'hex';
SET LOCAL row_security = off;
SELECT current_database()='frfinance_f2b_ci'
    AND current_user='postgres' AND session_user='postgres'
    AND current_setting('server_version_num')::int BETWEEN 180000 AND 189999
    AND current_setting('transaction_read_only')='on'
    AND current_setting('transaction_isolation')='repeatable read'
    AND NOT pg_is_in_recovery() AS scope_ok \gset
\if :scope_ok
\else
SELECT 1/0;
\endif
SELECT NOT EXISTS (
    SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
    WHERE n.nspname='public' AND (c.relkind IN ('p','f','m') OR c.relispartition
      OR EXISTS (SELECT 1 FROM pg_inherits i WHERE i.inhrelid=c.oid OR i.inhparent=c.oid))
) AS data_scope_ok \gset
\if :data_scope_ok
\else
SELECT 1/0;
\endif
SELECT jsonb_build_object('section','meta','name','f3b2_ci_v1','count',count(*),'sha256',repeat('0',64))
FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND c.relkind='r';"""]
    for name,query in CATALOG.items():
        statements.append("""SELECT jsonb_build_object('section','catalog','name','%s','count',count(*),
            'sha256',encode(sha256(convert_to(coalesce(jsonb_agg(obj ORDER BY obj::text COLLATE "C"),'[]'::jsonb)::text,'UTF8')),'hex'))
            FROM (%s) q;"""%(name,query))
    statements.append(r"""SELECT format($f$
SELECT jsonb_build_object('section','data','name',%L,'count',count(*),
    'sha256',encode(sha256(convert_to(coalesce(string_agg(h,'' ORDER BY h COLLATE "C"),''),'UTF8')),'hex'))
FROM (SELECT encode(sha256(convert_to(to_jsonb(t)::text,'UTF8')),'hex') h
      FROM ONLY %I.%I t LIMIT 100001) q;
$f$,c.relname,n.nspname,c.relname)
FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
WHERE n.nspname='public' AND c.relkind='r'
ORDER BY c.relname::text COLLATE "C" \gexec
ROLLBACK;""")
    return "\n".join(statements)+"\n"

def unique(pairs):
    result={}
    for k,v in pairs:
        req(k not in result,"DUPLICATE_JSON_KEY")
        result[k]=v
    return result

def parse(raw):
    req(isinstance(raw,bytes) and 0<len(raw)<=MAX_REPORT and raw.endswith(b"\n"),"REPORT_SIZE_OR_TRUNCATED")
    report={}
    for line in raw.decode("utf-8","strict").splitlines():
        row=json.loads(line,object_pairs_hook=unique)
        req(type(row) is dict and set(row)=={"section","name","count","sha256"},"ROW_SCOPE")
        sec,name,count,digest=(row[k] for k in ("section","name","count","sha256"))
        req(sec in ("meta","catalog","data") and type(name) is str and
            0<len(name)<=128 and not any(ord(c)<32 or ord(c)==127 for c in name),"SECTION")
        req(type(count) is int and 0<=count<=LIMIT,"COUNT_OR_LIMIT")
        req(type(digest) is str and re.fullmatch("[0-9a-f]{64}",digest),"HASH")
        key=(sec,name)
        req(key not in report,"DUPLICATE_SECTION")
        report[key]=(count,digest)
    data={n for s,n in report if s=="data"}
    req(bool(data) and report.get(("meta","f3b2_ci_v1"))==(len(data),"0"*64)
        and {n for s,n in report if s=="meta"}=={"f3b2_ci_v1"},"META_OR_DATA_SCOPE")
    req({n for s,n in report if s=="catalog"}==set(CATALOG),"CATALOG_SCOPE")
    return report

def compare(left,right):
    a,b=parse(left),parse(right)
    keys=set(a)|set(b)
    scope=set(a)!=set(b)
    catalog=sum(a.get(k)!=b.get(k) for k in keys if k[0]=="catalog")
    data=sum(a.get(k)!=b.get(k) for k in keys if k[0]=="data")
    return {"scope_drift":scope,"catalog_drift":catalog,"data_drift":data,
        "result":"MATCH_REVIEW_REQUIRED" if not(scope or catalog or data) else "DIVERGENCE_REVIEW_REQUIRED",
        "authority":"TERMUX_UNCHANGED","cutover":"NOT_AUTHORIZED","production":"BLOCKED"}

def main(args):
    if args==["--review"]:
        print("F3B2_CATALOG_SECTIONS="+str(len(CATALOG)))
        print("F3B2_OPERATIONAL_SQL=NOT_AUTHORIZED")
        print("F3B2_CUTOVER=NOT_AUTHORIZED")
        print("F3B2_PRODUCTION=BLOCKED")
    elif args==["--ci-sql"]:
        req(os.environ.get("GITHUB_ACTIONS")=="true","CI_ONLY")
        print(sql(),end="")
    elif len(args)==4 and args[0]=="--ci-compare":
        req(os.environ.get("GITHUB_ACTIONS")=="true","CI_ONLY")
        def read(p):
            with Path(p).open("rb") as f:return f.read(MAX_REPORT+1)
        result=compare(read(args[1]),read(args[2]))
        expected=args[3]
        if expected=="match":
            req(result["result"]=="MATCH_REVIEW_REQUIRED","EXPECTED_MATCH")
        elif expected=="data":
            req(not result["scope_drift"] and result["catalog_drift"]==0
                and result["data_drift"]==1,"EXPECTED_DATA_DRIFT")
        elif expected=="catalog":
            req(not result["scope_drift"] and result["catalog_drift"]==2
                and result["data_drift"]==0,"EXPECTED_ACL_POLICY_DRIFT")
        else:raise Blocked("EXPECTED_MODE")
        print("F3B2_CI_"+expected.upper()+"=PASS")
        print("F3B2_CI_RESULT="+json.dumps(result,sort_keys=True))
    else:raise Blocked("MODE")
    return 0

if __name__=="__main__":
    try:rc=main(sys.argv[1:])
    except Exception as exc:
        print("F3B2_BLOCKED="+type(exc).__name__,file=sys.stderr)
        if isinstance(exc,Blocked):print("F3B2_REASON="+str(exc),file=sys.stderr)
        rc=1
    sys.exit(rc)
