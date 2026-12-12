#!/usr/bin/env python3
"""Existing V2.3 private installation body; no original DB runner.
Only CI invokes build() inside the existing disposable rollback.
The original review draft has an unconditional hard stop.
"""
import hashlib
import json
import re
import runpy
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEP = runpy.run_path(str(ROOT / "backend/scripts/frfinance_m42871_existing_dependency_bundle.py"))
INSTALLED = frozenset(("fr_v23_plan_change_immutable", "fr_v23_upgrade_review_immutable",
                       "fr_v23_immutable", "fr_v23_capacity_usage"))
CI_OWNER = "frcaixinha_pg18_v23_private_ci"
LOCAL_OWNER = "frc_ai_v23_owner"

def require(ok, msg):
    if not ok:
        raise ValueError("M42891_" + msg)

def build(raw, roles, owner):
    require((roles, owner) in ((DEP["CI_ROLES"], CI_OWNER),
                              (DEP["LOCAL_ROLES"], LOCAL_OWNER)), "ROLE_SET")
    dep = DEP["build_body"](raw, roles)
    source = raw.decode("utf-8")
    matches = list(re.finditer(
        r"(?m)^CREATE FUNCTION public\.(fr_v23_\w+)\s*\(([\s\S]*?)\)\s*RETURNS\s+([\s\S]*?)\bAS\s+\$\$([\s\S]*?)\$\$;", source))
    require(len(matches) == len({m[1] for m in matches}) == 49, "SOURCE_COUNT")
    require(INSTALLED <= {m[1] for m in matches}, "INSTALLED_NAMES")
    role_sql = ",".join(roles)
    role_array = "ARRAY[" + ",".join("'" + x + "'" for x in roles) + "]"
    types_map = {"int": "integer", "timestamptz": "timestamp with time zone"}
    done = INSTALLED | set(DEP["FUNCTIONS"])
    parts = [dep]
    transfers = []
    rows = []
    for m in matches:
        name, args, header, body = m.groups()
        types = [a.strip().split()[-1] for a in args.split(",")] if args.strip() else []
        require(all(t in ("uuid", "text", "boolean", "date", "bigint", "int", "timestamptz")
                    for t in types), "ARG_TYPE")
        sig = "public." + name + "(" + ",".join(types) + ")"
        definer = "SECURITY DEFINER" in header
        rows.append("('%s','%s','%s',%s)" % (
            name, ", ".join(types_map.get(t, t) for t in types),
            hashlib.md5(body.encode()).hexdigest(), "true" if definer else "false"))
        if name not in done:
            ddl = m[0].replace("SET search_path=pg_catalog,public,pg_temp",
                               "SET search_path=pg_catalog,pg_temp", 1)
            require(ddl != m[0], "SEARCH_PATH")
            parts.extend((ddl, "REVOKE ALL ON FUNCTION " + sig + " FROM PUBLIC," + role_sql + ";"))
        if definer:
            require(name not in done, "UNEXPECTED_INSTALLED_DEFINER")
            transfers.append("ALTER FUNCTION " + sig + " OWNER TO " + owner + ";")
    require(len(transfers) == 41, "DEFINER_COUNT")
    body = "\n".join([
        "SET LOCAL search_path=pg_catalog,pg_temp;",
        "SET LOCAL check_function_bodies=on;",
        "CREATE ROLE " + owner + " NOLOGIN NOSUPERUSER NOBYPASSRLS NOINHERIT NOCREATEROLE NOCREATEDB NOREPLICATION;",
        "GRANT USAGE,CREATE ON SCHEMA public TO " + owner + ";",
        *parts, *transfers,
        "REVOKE CREATE ON SCHEMA public FROM " + owner + ";",
    ]) + "\n"
    require(len(re.findall(r"(?m)^CREATE FUNCTION public\.", body)) == 45, "FUNCTION_COUNT")
    require(len(re.findall(r"(?m)^CREATE TRIGGER ", body)) == 9, "DEPENDENCY_TRIGGER_COUNT")
    require(not re.search(r"(?im)^\s*(DROP|COMMIT|TRUNCATE)\b", body), "DESTRUCTIVE_DDL")
    values = ",".join(rows)
    verify = f"""DO $private49$
DECLARE o oid; n integer;
BEGIN
 SELECT oid INTO STRICT o FROM pg_roles WHERE rolname='{owner}'
 AND NOT rolcanlogin AND NOT rolsuper AND NOT rolbypassrls AND NOT rolinherit
 AND NOT rolcreaterole AND NOT rolcreatedb AND NOT rolreplication;
 IF EXISTS(SELECT 1 FROM pg_auth_members WHERE roleid=o OR member=o)
 OR has_schema_privilege(o,'public','CREATE')
 OR NOT has_schema_privilege(o,'public','USAGE')
 OR EXISTS(SELECT 1 FROM pg_class c JOIN pg_namespace s ON s.oid=c.relnamespace
  WHERE s.nspname='public'
  AND CASE WHEN c.relkind IN ('r','p','v','m','f') THEN
    (has_table_privilege(o,c.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER,MAINTAIN')
     OR has_any_column_privilege(o,c.oid,'SELECT,INSERT,UPDATE,REFERENCES'))
    ELSE false END)
 OR EXISTS(SELECT 1 FROM pg_class c JOIN pg_namespace s ON s.oid=c.relnamespace
  WHERE s.nspname='public'
  AND CASE WHEN c.relkind='S' THEN
    has_sequence_privilege(o,c.oid,'USAGE,SELECT,UPDATE')
    ELSE false END)
 THEN RAISE EXCEPTION 'M42891_OWNER_BOUNDARY'; END IF;
 IF (SELECT count(*) FROM pg_proc p JOIN pg_namespace s ON s.oid=p.pronamespace
 WHERE s.nspname='public' AND left(p.proname,7)='fr_v23_')<>49
 OR (SELECT count(*) FROM pg_proc p JOIN pg_namespace s ON s.oid=p.pronamespace
 JOIN (VALUES {values}) e(name,argtypes,digest,definer) ON e.name=p.proname::text
 WHERE s.nspname='public' AND oidvectortypes(p.proargtypes)=e.argtypes
 AND md5(p.prosrc)=e.digest AND p.prosecdef=e.definer
 AND p.proconfig=ARRAY['search_path=pg_catalog, pg_temp']
 AND p.proowner=CASE WHEN e.definer THEN o ELSE (SELECT oid FROM pg_roles WHERE rolname=current_user) END)<>49
 THEN RAISE EXCEPTION 'M42891_FUNCTION_CATALOG'; END IF;
 IF EXISTS(SELECT 1 FROM pg_proc p JOIN pg_namespace s ON s.oid=p.pronamespace
 CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
 WHERE s.nspname='public' AND left(p.proname,7)='fr_v23_' AND a.grantee<>p.proowner)
 OR EXISTS(SELECT 1 FROM pg_roles r CROSS JOIN pg_proc p JOIN pg_namespace s ON s.oid=p.pronamespace
 WHERE r.rolname::text=ANY({role_array}) AND s.nspname='public'
 AND left(p.proname,7)='fr_v23_' AND has_function_privilege(r.oid,p.oid,'EXECUTE'))
 THEN RAISE EXCEPTION 'M42891_PRIVATE_ACL'; END IF;
 IF (SELECT count(*) FROM pg_trigger t JOIN pg_proc p ON p.oid=t.tgfoid
 JOIN pg_namespace s ON s.oid=p.pronamespace
 WHERE s.nspname='public' AND left(p.proname,7)='fr_v23_' AND NOT t.tgisinternal AND t.tgenabled='O')<>45
 OR EXISTS(SELECT 1 FROM pg_trigger t JOIN pg_proc p ON p.oid=t.tgfoid
 JOIN pg_namespace s ON s.oid=p.pronamespace
 WHERE s.nspname='public' AND left(p.proname,7)='fr_v23_' AND NOT t.tgisinternal AND p.prosecdef)
 THEN RAISE EXCEPTION 'M42891_TRIGGER_BOUNDARY'; END IF;
 IF (SELECT count(*) FROM pg_class c JOIN pg_namespace s ON s.oid=c.relnamespace
 WHERE s.nspname='public' AND c.relkind='r' AND left(c.relname,7)='fr_v23_'
 AND c.relrowsecurity AND c.relforcerowsecurity)<>20
 THEN RAISE EXCEPTION 'M42891_RLS_BOUNDARY'; END IF;
END $private49$;
"""
    return body, verify

def review(raw):
    body, verify = build(raw, DEP["LOCAL_ROLES"], LOCAL_OWNER)
    return ("-- M42891 review only; original authorization not issued.\nBEGIN;\n"
            "DO $$ BEGIN RAISE EXCEPTION 'M42891_REVIEW_ONLY_NOT_AUTHORIZED'; END $$;\n"
            + body + verify + "ROLLBACK;\n")

if __name__ == "__main__":
    raw = DEP["SOURCE"].read_bytes()
    draft = review(raw)
    print(json.dumps({"checkpoint":"M42891", "review_sha256":hashlib.sha256(draft.encode()).hexdigest(),
        "pending_functions":45, "private_definers":41, "dependency_columns":10,
        "dependency_triggers":9, "operational_triggers_deferred":9,
        "runtime_grants":0, "database_accessed":False, "migration_authorized":False,
        "production":"BLOCKED"},sort_keys=True))
