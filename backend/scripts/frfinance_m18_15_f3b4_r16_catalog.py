#!/usr/bin/env python3
"""R16 private read-only fingerprints plus load prerequisites. No raw rows."""
import json
import re
import frfinance_m18_15_f3b4_backup as b
import frfinance_m18_15_f3b4_r2 as gate
req=b.req
LIMIT=8*1024*1024
def sql(mode):
    req(mode in ("oracle","ci"),"R16_MODE")
    value=gate.oracle_capture_sql() if mode=="oracle" else b.capture_sql("ci")
    req(value.endswith("ROLLBACK;\n"),"R16_SQL_BOUNDARY")
    # The inherited read-only capture uses row_security=off solely to
    # fail if visibility would be filtered. No privilege change or bypass.
    return value[:-len("ROLLBACK;\n")]+r"""
SELECT jsonb_build_object('section','r16_table','name',c.relname,
 'columns',(SELECT coalesce(jsonb_agg(jsonb_build_array(a.attname,a.attgenerated::text,
 a.attidentity::text,has_column_privilege(current_user,c.oid,a.attnum,'INSERT'))
 ORDER BY a.attnum),'[]'::jsonb) FROM pg_attribute a WHERE a.attrelid=c.oid AND a.attnum>0 AND NOT a.attisdropped),
 'rls',c.relrowsecurity,'force',c.relforcerowsecurity,
 'insert',has_table_privilege(current_user,c.oid,'INSERT'),
 'triggers',(SELECT coalesce(jsonb_agg(jsonb_build_array(t.tgname,t.tgenabled::text,
 t.tgisinternal,(t.tgtype::int & 4)<>0) ORDER BY t.tgname::text COLLATE "C"),'[]'::jsonb)
 FROM pg_trigger t WHERE t.tgrelid=c.oid),
 'dependencies',(SELECT coalesce(jsonb_agg(jsonb_build_array(pn.nspname,p.relname)
 ORDER BY con.conname::text COLLATE "C"),'[]'::jsonb) FROM pg_constraint con
 JOIN pg_class p ON p.oid=con.confrelid JOIN pg_namespace pn ON pn.oid=p.relnamespace
 WHERE con.conrelid=c.oid AND con.contype='f'))
FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
WHERE n.nspname='public' AND c.relkind='r' ORDER BY c.relname::text COLLATE "C";
SELECT jsonb_build_object('section','r16_role','name',current_user,
 'superuser',rolsuper,'bypassrls',rolbypassrls,'createrole',rolcreaterole)
 FROM pg_roles WHERE rolname=current_user;
ROLLBACK;
"""
def parse(raw):
    req(type(raw) is bytes and 0<len(raw)<=LIMIT and raw.endswith(b"\n"),"R16_FRAME")
    baseline=[];tables={};role=None
    for line in raw.splitlines():
        v=json.loads(line,object_pairs_hook=b.cap.unique)
        req(type(v) is dict,"R16_ROW")
        section=v.get("section")
        if section in ("context","catalog","data","sequence"):
            baseline.append(line);continue
        if section=="r16_role":
            req(role is None and set(v)=={"section","name","superuser","bypassrls","createrole"}
                and v["name"] in ("postgres","frc_ai_owner") and all(type(v[k]) is bool for k in ("superuser","bypassrls","createrole")),"R16_ROLE")
            role=v;continue
        req(section=="r16_table" and set(v)=={"section","name","columns","rls","force","insert","triggers","dependencies"},"R16_TABLE")
        n=v["name"]
        req(type(n) is str and b.NAME.fullmatch(n) and n not in tables
            and all(type(v[k]) is bool for k in ("rls","force","insert")) and (not v["force"] or v["rls"]),"R16_TABLE")
        cols=v["columns"]
        req(type(cols) is list and 0<len(cols)<=1600,"R16_COLUMNS")
        for c in cols:
            req(type(c) is list and len(c)==4 and type(c[0]) is str and b.NAME.fullmatch(c[0])
                and c[1] in ("","s","v") and c[2] in ("","a","d") and type(c[3]) is bool,"R16_COLUMN")
        req(len({c[0] for c in cols})==len(cols),"R16_DUP_COLUMN")
        ts=v["triggers"];deps=v["dependencies"]
        req(type(ts) is list and len(ts)<=4096 and type(deps) is list and len(deps)<=4096,"R16_METADATA")
        for t in ts:
            req(type(t) is list and len(t)==4 and type(t[0]) is str and b.NAME.fullmatch(t[0])
                and t[1] in ("O","D","R","A") and type(t[2]) is bool and type(t[3]) is bool,"R16_TRIGGER")
        req(len({t[0] for t in ts})==len(ts),"R16_DUP_TRIGGER")
        for edge in deps:
            req(type(edge) is list and len(edge)==2 and edge[0]=="public" and type(edge[1]) is str and b.NAME.fullmatch(edge[1]),"R16_FK_SCOPE")
        tables[n]=v
    parsed=b.parse(b"\n".join(baseline)+b"\n")
    req(role is not None and set(tables)==set(parsed["data"]),"R16_COVERAGE")
    req(sum(v["rls"] for v in tables.values())==parsed["context"]["rls_tables"]
        and sum(v["force"] for v in tables.values())==parsed["context"]["forced_rls_tables"],"R16_RLS_COUNTS")
    req(all(edge[1] in tables for v in tables.values() for edge in v["dependencies"]),"R16_FK_TARGET")
    return parsed,tables,role
