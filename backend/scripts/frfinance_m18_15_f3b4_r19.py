#!/usr/bin/env python3
"""R19: reconstruct archive rows in session-private tables, not public restore.

Existing E6 private overlay only, or the already isolated PG18 CI fixture.
No permanent relation writes, role/policy change, sequence setval, or
archive DDL execution. Not proof of production constraints or RPO/RTO.
"""
import json
import os
from pathlib import Path
import re
import frfinance_m18_15_f3b4_r15 as data
import frfinance_m18_15_f3b4_r16_catalog as meta
import frfinance_m18_15_f3b4_r3 as protected
import frfinance_m18_15_f3b3b_catalog_compare as overlay

b=data.b
req=b.req
CAPTURE="b33daab0a54705e95563bf3197a2f322d320324d"
MARKER="F3B4_R19_PRIVATE_TYPED_DATA_RECONSTRUCTION=VERIFIED_NOT_PROMOTED"
RESULT="E6_TYPED_DATA_RECONSTRUCTION_VERIFIED_NOT_PROMOTED"
SECURITY_DIFF={"acl","policies","relations","constraints","indexes"}

def preflight(source,target,metadata,tables,seq,*,oracle):
    data.coverage(tables,seq,source)
    req(set(tables)==set(metadata)==set(target["data"]),"R19_TABLE_SCOPE")
    req(source["data"]==target["data"] and source["sequences"]==target["sequences"],"R19_TARGET_DATA_DRIFT")
    req(set(source["catalog"])==set(target["catalog"]) and all(
        source["catalog"][k]==target["catalog"][k] for k in source["catalog"]
        if k not in SECURITY_DIFF),"R19_CATALOG_SCOPE")
    req(set(source["context"])==set(target["context"]) and all(
        source["context"][k]==target["context"][k] for k in source["context"]
        if k not in ("rls_tables","forced_rls_tables")),"R19_CONTEXT_SCOPE")
    if oracle:
        req(len(tables)==74 and sum(bool(v[1]) for v in tables.values())==13
            and sum(len(v[1]) for v in tables.values())==417 and len(seq)==2,"R19_INVENTORY")
        req(source["context"]["rls_tables"]==source["context"]["forced_rls_tables"]==73
            and target["context"]["rls_tables"]==target["context"]["forced_rls_tables"]==74
            and all(x["rls"] and x["force"] for x in metadata.values()),"R19_PROTECTED_TARGET")
    for n,(cols,rows) in tables.items():
        req(cols==tuple(c[0] for c in metadata[n]["columns"] if not c[1]),"R19_COLUMN_SCOPE")

def build_sql(tables,metadata,*,oracle):
    req(set(tables)==set(metadata) and 0<len(tables)<=1000,"R19_TABLE_SCOPE")
    if oracle:
        identity=("current_database()='frcaixinha_aistudio_dev' AND current_user='frc_ai_owner' "
            "AND session_user='frc_ai_owner' AND inet_server_addr() IS NULL "
            "AND inet_client_addr() IS NULL AND current_setting('data_directory')="
            "'"+str(overlay.CANDIDATE)+"' AND current_setting('listen_addresses')='' "
            "AND current_setting('archive_mode')='off'")
    else:
        identity=("current_database()='frfinance_f2b_ci' AND current_user='postgres' "
            "AND session_user='postgres' AND inet_server_addr() IS NULL")
    out=bytearray((r"""\set ON_ERROR_STOP on
BEGIN ISOLATION LEVEL REPEATABLE READ READ WRITE;
SET LOCAL search_path=pg_catalog;
SET LOCAL row_security=on;
SET LOCAL statement_timeout='120s';
SET LOCAL lock_timeout='2s';
SET LOCAL TIME ZONE 'UTC';
SET LOCAL DateStyle='ISO, YMD';
SET LOCAL IntervalStyle='iso_8601';
SET LOCAL extra_float_digits=3;
SET LOCAL bytea_output='hex';
SET LOCAL standard_conforming_strings=on;
SELECT ("""+identity+r""") AND current_setting('server_version_num')::int BETWEEN 180000 AND 189999
 AND current_setting('port')='5433' AND current_setting('row_security')='on'
 """+("AND current_setting('default_transaction_read_only')='on'" if oracle else "")+r"""
 AND NOT pg_is_in_recovery() AS scope_ok \gset
\if :scope_ok
\else
SELECT 1/0;
\endif
""").encode("ascii"))
    # Only generated expressions and NOT NULL copied from trusted E6
    # relations. No defaults, indexes, identity, sequences, FK or triggers.
    # All data enters exclusively pg_temp; nothing changes public.
    for i,(n,(cols,rows)) in enumerate(sorted(tables.items())):
        req(cols==tuple(c[0] for c in metadata[n]["columns"] if not c[1]),"R19_COLUMN_SCOPE")
        rel="pg_temp."+data.ident("frfinance_r19_"+str(i))
        source="public."+data.ident(n)
        out.extend(("CREATE TEMP TABLE "+rel+" (LIKE "+source+" INCLUDING GENERATED) ON COMMIT DROP;\n").encode("ascii"))
        prefix="INSERT INTO "+rel+" ("+", ".join(data.ident(c) for c in cols)+") VALUES ("
        for row in rows:
            req(len(row)==len(cols),"R19_ROW_WIDTH")
            out.extend((prefix+", ".join(data.literal(v) for v in row)+");\n").encode("ascii"))
            req(len(out)<=b.MAX_DUMP,"R19_SQL_LIMIT")
        out.extend(("SELECT jsonb_build_object('section','data','name','"+n+"','count',count(*),"
            "'sha256',encode(sha256(convert_to(coalesce(string_agg(h,'' ORDER BY h COLLATE \"C\"),''),'UTF8')),'hex')) "
            "FROM (SELECT encode(sha256(convert_to(to_jsonb(t)::text,'UTF8')),'hex') h FROM ONLY "
            +rel+" t LIMIT 100001) q;\n").encode("ascii"))
        req(len(out)<=b.MAX_DUMP,"R19_SQL_LIMIT")
    out.extend(b"ROLLBACK;\n")
    return bytes(out)

def verify_rows(raw,source):
    req(type(raw) is bytes and 0<len(raw)<=b.MAX_REPORT and raw.endswith(b"\n"),"R19_RESULT_FRAME")
    actual={}
    for line in raw.splitlines():
        x=json.loads(line,object_pairs_hook=b.cap.unique)
        req(type(x) is dict and set(x)=={"section","name","count","sha256"}
            and x["section"]=="data" and x["name"] in source["data"] and x["name"] not in actual
            and type(x["count"]) is int and type(x["sha256"]) is str,"R19_RESULT_ROW")
        actual[x["name"]]=(x["count"],x["sha256"])
    req(actual==source["data"],"R19_ROW_FINGERPRINT_MISMATCH")

def reconstruct(archive,source_raw,psql,restore,env,*,oracle,check):
    check()
    source=b.parse(source_raw)
    def report():
        check()
        raw=b.checked(psql,payload=meta.sql("oracle" if oracle else "ci").encode(),
            env=env,limit=meta.LIMIT,timeout=120,reason="R19_TARGET_REPORT")
        return meta.parse(raw)
    target,metadata,role=report()
    req(role["name"]==("frc_ai_owner" if oracle else "postgres"),"R19_RECOVERY_ROLE")
    tables,seq=data.extract(restore,archive,env)
    preflight(source,target,metadata,tables,seq,oracle=oracle)
    check()
    raw=b.checked(psql,payload=build_sql(tables,metadata,oracle=oracle),
        env=env,limit=b.MAX_REPORT,timeout=180,reason="R19_TEMP_RECONSTRUCTION")
    verify_rows(raw,source)
    check()
    req(report()==(target,metadata,role),"R19_TARGET_CHANGED")
    return {"tables":len(tables),"rows":sum(len(v[1]) for v in tables.values()),
        "sequences_compared_not_restored":len(seq),"public_catalog_and_data":"UNCHANGED",
        "restore":"TYPED_DATA_ONLY_TEMPORARY","production":"BLOCKED"}

def worker(plain,head,work,parent_net,parent_mount):
    req(head==CAPTURE,"R19_CAPTURE")
    archive,source=b.unframe(plain,head)
    def operation(r8,lower,sock,psql):
        def check():protected.assert_overlay(r8,work,lower,sock,parent_mount)
        restore=r8.unprivileged("postgres",r8.r3.PG_BIN/"pg_restore")
        result=reconstruct(archive,source,psql,restore,overlay.ENV,oracle=True,check=check)
        req(result["tables"]==74 and result["rows"]==417 and result["sequences_compared_not_restored"]==2,"R19_RESULT_SCOPE")
    overlay.namespace(work,parent_net,parent_mount,restore_operation=operation,operation_marker=MARKER)

if __name__=="__main__":
    raise SystemExit("R19_NO_DIRECT_OPERATIONAL_CLI")
