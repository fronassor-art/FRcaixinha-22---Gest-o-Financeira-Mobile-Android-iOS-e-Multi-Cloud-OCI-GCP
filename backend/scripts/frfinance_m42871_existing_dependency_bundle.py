#!/usr/bin/env python3
"""M42871: exact existing V2.3 dependency bundle, no database access.

Produces a hard-blocked review draft and supplies the same additive body
to the existing disposable CI rehearsal. No new business function,
runtime grant, role, data write, legacy constraint removal or runner.
"""
from pathlib import Path
from hashlib import sha1, sha256
import json
import re

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "backend/tests/sql/m41320_v23_candidate_ci_only.sql"
BLOB = "243d7fd1ae841f85f9531118855741956151ad75"
VERSION_TABLES = (
    "sessions", "users", "tenants", "memberships",
    "saas_license_entitlements", "saas_subscription_preparations",
    "saas_payment_intents",
)
FUNCTIONS = (
    "fr_v23_ledger_scope_immutable",
    "fr_v23_approval_source_version",
    "fr_v23_approval_authority_hash",
)
GROUP_ROLES = (
    "frcaixinha_app_role", "frcaixinha_auth_role",
    "frcaixinha_verifier_role",
)
CI_ROLES = GROUP_ROLES + (
    "frcaixinha_pg18_app", "frcaixinha_pg18_auth",
    "frcaixinha_pg18_verifier",
)
LOCAL_ROLES = GROUP_ROLES + ("frc_ai_app", "frc_ai_auth", "frc_ai_verifier")
SIGNATURES = ("()", "()", "(uuid,uuid,uuid)")

def build_body(raw, roles):
    if type(raw) is not bytes or sha1(b"blob "+str(len(raw)).encode()+b"\0"+raw).hexdigest()!=BLOB:
        raise ValueError("M42871_SOURCE_BLOB")
    if roles not in (CI_ROLES, LOCAL_ROLES):
        raise ValueError("M42871_ROLE_SET")
    source=raw.decode("utf-8")
    start="ALTER TABLE public.ledger_accounts ADD COLUMN cycle_id uuid, ADD COLUMN cycle_account_kind text;"
    stop="CREATE FUNCTION public.fr_v23_ledger_scope_immutable()"
    if source.count(start)!=1 or source.count(stop)!=1:
        raise ValueError("M42871_LEDGER_ANCHOR")
    ledger=source[source.index(start):source.index(stop)].strip()
    parts=[ledger]
    for name,sig in zip(FUNCTIONS,SIGNATURES):
        pattern=r"CREATE FUNCTION public\."+name+r"\([\s\S]*?\)\s*RETURNS [\s\S]*?\$\$[\s\S]*?\$\$;"
        matches=re.findall(pattern,source)
        if len(matches)!=1:
            raise ValueError("M42871_FUNCTION_ANCHOR")
        f=matches[0]
        f=f.replace("LANGUAGE plpgsql SET search_path","LANGUAGE plpgsql SECURITY INVOKER SET search_path",1)
        f=f.replace("SET search_path=pg_catalog,public,pg_temp","SET search_path=pg_catalog,pg_temp",1)
        if "SECURITY INVOKER" not in f or "SECURITY DEFINER" in f:
            raise ValueError("M42871_FUNCTION_SECURITY")
        parts.extend((f,f"REVOKE ALL ON FUNCTION public.{name}{sig} FROM PUBLIC,{','.join(roles)};"))
        if name==FUNCTIONS[0]:
            for trg in ("fr_v23_account_scope","fr_v23_transaction_scope"):
                lines=re.findall(r"(?m)^CREATE TRIGGER "+trg+r" [^\n]+;$",source)
                if len(lines)!=1:
                    raise ValueError("M42871_TRIGGER_ANCHOR")
                parts+=lines
        elif name==FUNCTIONS[1]:
            for table in VERSION_TABLES:
                parts.append(f"ALTER TABLE public.{table} ADD COLUMN fr_v23_approval_version uuid NOT NULL DEFAULT gen_random_uuid();")
                parts.append(f"CREATE TRIGGER fr_v23_approval_source_version BEFORE INSERT OR UPDATE ON public.{table} FOR EACH ROW EXECUTE FUNCTION public.fr_v23_approval_source_version();")
    result="\n".join(parts)+"\n"
    if (len(re.findall(r"(?m)^CREATE FUNCTION ",result))!=3
        or len(re.findall(r"(?m)^CREATE TRIGGER ",result))!=9
        or re.search(r"(?im)^\s*(DROP|GRANT|INSERT|UPDATE|DELETE|TRUNCATE|COMMIT)\b",result)
        or "SECURITY DEFINER" in result):
        raise ValueError("M42871_BODY_SCOPE")
    return result

def review_draft(raw):
    return ("-- REVIEW ONLY: NOT AN AUTHORIZED MIGRATION.\nBEGIN;\n"
            "DO $$ BEGIN RAISE EXCEPTION 'M42871_REVIEW_ONLY_NOT_AUTHORIZED'; END $$;\n"
            +build_body(raw,LOCAL_ROLES)+"ROLLBACK;\n")

if __name__=="__main__":
    raw=SOURCE.read_bytes()
    draft=review_draft(raw)
    print(json.dumps({"status":"REVIEW_ONLY","source_blob":BLOB,
        "review_sha256":sha256(draft.encode()).hexdigest(),
        "existing_functions":list(FUNCTIONS),"existing_triggers":9,
        "legacy_columns":10,"database_accessed":False,
        "migration_authorized":False,"production":"BLOCKED"},sort_keys=True))
