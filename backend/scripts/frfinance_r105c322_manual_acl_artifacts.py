"""R105C322: immutable candidate SQL pair for owner-only manual ACL.

Offline renderer; no DB connection, no apply function. Operational candidate
files require separate authorization, backup and exact catalog preflight.
"""
from __future__ import annotations

import argparse
from hashlib import sha1, sha256
from pathlib import Path
import runpy

_BASE = runpy.run_path(str(Path(__file__).with_name("frfinance_r105c319_manual_acl_candidate.py")))
OWNER = _BASE["OWNER"]
CI_OWNER = _BASE["CI_OWNER"]
APP = _BASE["APP"]
PREFIX = _BASE["PREFIX"]
VERIFY_PREFIX = "r105c322_verify"
FORWARD = "backend/migrations/candidates/r105c322_manual_receipt_owner_acl.sql"
REVERSE = "backend/migrations/candidates/r105c322_manual_receipt_owner_acl_rollback.sql"
# Read-only inventory installed at R105C297; reject any different app EXECUTE.
READ_EXECUTE = (
    "fr_v23_capital_days_scenario(text,uuid,uuid,uuid,date)",
    "fr_v23_closing_basis(text,uuid,uuid,date)",
    "fr_v23_contribution_position(text,uuid,uuid,uuid,date)",
    "fr_v23_cycle_directory(text,uuid,integer)",
    "fr_v23_dashboard(text,uuid)",
    "fr_v23_cycle_summary(text,uuid,uuid)",
    "fr_v23_exit_position(text,uuid,uuid,uuid)",
    "fr_v23_expense_summary(text,uuid,uuid)",
    "fr_v23_form_options(text,uuid,uuid,text,integer)",
    "fr_v23_member_summary(text,uuid,uuid)",
    "fr_v23_read_policy(text,uuid,uuid)",
    "fr_v23_receipt(text,uuid,uuid)",
    "fr_v23_reconciliation_position(text,uuid,uuid,uuid)",
    "fr_v23_reserves(text,uuid,uuid)",
    "fr_v23_workspace(text,uuid,uuid,integer)",
    "fr_v23_member_loan_simulation_inputs(text,uuid,uuid)",
    "fr_v23_quota_directory(text,uuid)",
    "fr_v23_own_contracts(text,uuid)",
    "fr_v23_member_obligations(text,uuid,integer,uuid,uuid)",
    "fr_v23_member_cycle_preview(text,uuid,integer,uuid)",
    "fr_v23_financial_integrity_preview(text,uuid,integer)",
    "fr_v23_loan_directory(text,uuid)",
)


def expression_check_steps(role: str) -> tuple[str, ...]:
    """Compare live policy expression trees to fresh canonical parse, same OIDs.

    Verification policies are created and dropped inside the outer transaction.
    They are never visible to other sessions as installed policies. Failure
    aborts the transaction; no original policy is modified by the check.
    """
    if role not in (OWNER, CI_OWNER):
        raise ValueError("R105C322_ROLE")
    create = []
    drop = []
    rows = []
    for command, grants in (("INSERT", _BASE["INSERTS"]), ("UPDATE", _BASE["UPDATES"])):
        for table in grants:
            for label in ("allow", "limit"):
                policy = f"{PREFIX}_{command.lower()}_{label}"
                verify = f"{VERIFY_PREFIX}_{command.lower()}_{label}"
                rows.append(f"('{table}','{policy}','{verify}')")
                drop.append(f"DROP POLICY {verify} ON public.{table};")
    for statement in _BASE["acl_steps"](role):
        if statement.startswith("CREATE POLICY "):
            create.append(statement.replace("CREATE POLICY " + PREFIX, "CREATE POLICY " + VERIFY_PREFIX, 1))
    values = ",\n".join(rows)
    check = f"""DO $expressions$
DECLARE t record; actual record; expected record; rel oid;
BEGIN
 FOR t IN SELECT * FROM (VALUES {values}) x(tbl,actual_name,expected_name) LOOP
  rel := to_regclass('public.'||t.tbl);
  SELECT polcmd,polpermissive,polroles,pg_get_expr(polqual,polrelid) AS qual,
     pg_get_expr(polwithcheck,polrelid) AS chk INTO STRICT actual
     FROM pg_policy WHERE polrelid=rel AND polname=t.actual_name;
  SELECT polcmd,polpermissive,polroles,pg_get_expr(polqual,polrelid) AS qual,
     pg_get_expr(polwithcheck,polrelid) AS chk INTO STRICT expected
     FROM pg_policy WHERE polrelid=rel AND polname=t.expected_name;
  IF (actual.polcmd,actual.polpermissive,actual.polroles,actual.qual,actual.chk)
     IS DISTINCT FROM (expected.polcmd,expected.polpermissive,expected.polroles,expected.qual,expected.chk)
  THEN RAISE EXCEPTION 'R105C322_POLICY_EXPRESSION:%:%',t.tbl,t.actual_name; END IF;
 END LOOP;
END $expressions$;"""
    return tuple(create + [check] + drop)


def _read_fence() -> str:
    values = ",".join(f"'{name}'" for name in sorted(READ_EXECUTE))
    return f"""DO $read_fence$
DECLARE actual text[];
BEGIN
 SELECT coalesce(array_agg(sig ORDER BY sig),ARRAY[]::text[]) INTO actual
 FROM (SELECT p.proname||'('||replace(oidvectortypes(p.proargtypes),' ','')||')' AS sig
 FROM pg_proc p WHERE p.pronamespace='public'::regnamespace AND left(p.proname,7)='fr_v23_'
 AND has_function_privilege('{APP}',p.oid,'EXECUTE')) s;
 IF actual IS DISTINCT FROM ARRAY(SELECT name FROM unnest(ARRAY[{values}]::text[]) name ORDER BY name)
 THEN RAISE EXCEPTION 'R105C322_READ_EXECUTE_DRIFT'; END IF;
 IF NOT EXISTS(SELECT 1 FROM pg_proc p WHERE p.pronamespace='public'::regnamespace
 AND p.proname='rls_user_active_tenants')
 OR EXISTS(SELECT 1 FROM pg_proc p WHERE p.pronamespace='public'::regnamespace
 AND p.proname='rls_user_active_tenants' AND has_function_privilege('{OWNER}',p.oid,'EXECUTE'))
 THEN RAISE EXCEPTION 'R105C322_LEGACY_HELPER'; END IF;
END $read_fence$;"""


def _explicit_grants(*, installed: bool) -> str:
    rows = []
    for cmd, mapping in (("INSERT", _BASE["INSERTS"]), ("UPDATE", _BASE["UPDATES"])):
        for table, cols in mapping.items():
            arr = ",".join(f"'{c}'" for c in cols.split(","))
            rows.append(f"('{table}','{cmd}',ARRAY[{arr}]::text[])")
    values = ",\n".join(rows)
    expected = "true" if installed else "false"
    return f"""DO $explicit_acl$
DECLARE t record; r record; actual text[];
BEGIN
 FOR t IN SELECT * FROM (VALUES {values}) x(tbl,cmd,cols) LOOP
  SELECT oid,relowner INTO STRICT r FROM pg_class WHERE oid=to_regclass('public.'||t.tbl);
  IF EXISTS(SELECT 1 FROM pg_attribute a CROSS JOIN LATERAL aclexplode(a.attacl) acl
    WHERE a.attrelid=r.oid AND acl.grantee='{OWNER}'::regrole AND acl.privilege_type=t.cmd
    AND (acl.grantor<>r.relowner OR acl.is_grantable))
  THEN RAISE EXCEPTION 'R105C322_GRANTOR_OR_OPTION:%:%',t.tbl,t.cmd; END IF;
  SELECT coalesce(array_agg(a.attname::text ORDER BY a.attname),ARRAY[]::text[]) INTO actual
    FROM pg_attribute a CROSS JOIN LATERAL aclexplode(a.attacl) acl
    WHERE a.attrelid=r.oid AND a.attnum>0 AND NOT a.attisdropped
    AND acl.grantee='{OWNER}'::regrole AND acl.privilege_type=t.cmd;
  IF actual IS DISTINCT FROM ARRAY(SELECT c FROM unnest(
    CASE WHEN {expected} THEN t.cols ELSE ARRAY[]::text[] END) c ORDER BY c)
  THEN RAISE EXCEPTION 'R105C322_EXPLICIT_ACL:%:%',t.tbl,t.cmd; END IF;
 END LOOP;
END $explicit_acl$;"""


def render_candidate(*, undo: bool = False) -> str:
    """Candidate file bytes only; never passed to a database by this renderer."""
    checks = (_BASE["_preflight"](), _read_fence())
    before = (_BASE["_profile"](installed=undo), _explicit_grants(installed=undo))
    after = (_BASE["_profile"](installed=not undo), _explicit_grants(installed=not undo))
    lock_tables = sorted(set(_BASE["INSERTS"]) | set(_BASE["UPDATES"]))
    lock = "LOCK TABLE " + ", ".join("public." + name for name in lock_tables) + " IN ACCESS EXCLUSIVE MODE;"
    return "\n".join((
        "-- R105C322 CANDIDATE_ONLY: owner ACL/RLS, no application EXECUTE, no financial DML.",
        "-- DO_NOT_APPLY without separately authorized cut, backup/restore proof and catalog review.",
        "BEGIN;", "SET LOCAL search_path=pg_catalog,pg_temp;",
        "SET LOCAL lock_timeout='5s';", "SET LOCAL statement_timeout='60s';",
        *checks, lock, *checks, *before,
        *(expression_check_steps(OWNER) if undo else ()),
        *_BASE["acl_steps"](OWNER, undo=undo),
        *after,
        *(expression_check_steps(OWNER) if not undo else ()),
        *checks, "COMMIT;", "",
    ))


def candidate_pins() -> dict[str, dict[str, str]]:
    result = {}
    for path, undo in ((FORWARD, False), (REVERSE, True)):
        raw = render_candidate(undo=undo).encode("utf-8")
        result[path] = {
            "sha256": sha256(raw).hexdigest(),
            "blob": sha1(b"blob " + str(len(raw)).encode("ascii") + b"\0" + raw).hexdigest(),
        }
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("direction", choices=("forward-candidate", "rollback-candidate"))
    args = parser.parse_args()
    print(render_candidate(undo=args.direction == "rollback-candidate"), end="")
