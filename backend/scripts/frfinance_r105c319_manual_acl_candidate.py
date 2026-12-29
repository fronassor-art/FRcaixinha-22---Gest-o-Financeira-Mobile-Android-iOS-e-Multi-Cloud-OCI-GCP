"""R105C319: render review-only manual receipt ACL/RLS SQL; no DB connection.

Both operational previews end in ROLLBACK. No apply mode; application
EXECUTE is deliberately excluded. The same DDL builder is exercised in PG18 CI.
"""
from __future__ import annotations

import argparse

OWNER = "frc_ai_v23_owner"
CI_OWNER = "frcaixinha_pg18_v23_owner_ci"
APP = "frc_ai_app"
PREFIX = "r105c319_manual"
TABLES = (
    "sessions", "users", "tenants", "memberships", "cycles", "contributions",
    "fr_v23_policy", "fr_v23_admission", "fr_v23_receipts", "fr_v23_events",
    "pix_payment_intents", "ledger_accounts", "ledger_transactions", "ledger_entries",
)
# Exact owner column grants from R105C317. The policies add row-shape checks,
# not an independent authentication mechanism; the pinned definer owns that.
INSERTS = {
    "fr_v23_receipts": "tenant_id,cycle_id,contribution_id,request_id,actor,cents,method,occurred,reference,evidence",
    "fr_v23_events": "receipt_id,tenant_id,request_id,actor,action,occurred,evidence,ledger_id",
    "ledger_accounts": "tenant_id,cycle_id,cycle_account_kind,account_code,account_name,account_type,balance_cents",
    "ledger_transactions": "tenant_id,cycle_id,transaction_date,description,reference_id",
    "ledger_entries": "tenant_id,transaction_id,account_id,entry_type,amount_cents",
}
UPDATES = {
    "contributions": "amount_paid,payment_status,due_status,paid_at",
    "ledger_accounts": "balance_cents",
}
DIGESTS = {
    "fr_v23_actor(text,uuid,boolean)": "a2e1b0e63ede8d93c15df7be99d6af9de397e665cb41325891b94a24bc383d61",
    "fr_v23_record(text,uuid,uuid,uuid,bigint,text,date,text,text)": "16a535cd8758ed86a6fec502c085b55ac853527e49274e014d73f69363de52ac",
    "fr_v23_review(text,uuid,uuid,text,uuid,date,text)": "a901383ca29dc09077b717dffa1c21494d8f818c7988c14936ea31f59ce23b69",
    "fr_v23_receipt(text,uuid,uuid)": "3ef421b0a5da348805400a83d6fb8bf50c585fc5773d91644a7477987c55f386",
    "fr_v23_state(uuid)": "77d8797cab4318078d7c2f5781274e0e13420080b4e279d85403aebf253e74d8",
}

def _cycle(table: str) -> str:
    return (
        "EXISTS (SELECT 1 FROM public.cycles cy JOIN public.fr_v23_policy p "
        "ON p.cycle_id=cy.id WHERE cy.id=" + table + ".cycle_id "
        "AND cy.tenant_id=" + table + ".tenant_id "
        "AND cy.status='ABERTO' AND p.mode IN ('MANUAL','HYBRID'))"
    )

_ACCOUNT_KIND = (
    "((ledger_accounts.cycle_account_kind='MANUAL_DOCUMENTED' AND ledger_accounts.account_type='ASSET') "
    "OR (ledger_accounts.cycle_account_kind='MEMBER_CAPITAL' AND ledger_accounts.account_type='EQUITY'))"
)
PREDICATES = {
    "fr_v23_receipts": _cycle("fr_v23_receipts") + (
        " AND EXISTS (SELECT 1 FROM public.contributions co WHERE co.id=fr_v23_receipts.contribution_id "
        "AND co.tenant_id=fr_v23_receipts.tenant_id AND co.cycle_id=fr_v23_receipts.cycle_id)"
    ),
    "fr_v23_events": (
        "EXISTS (SELECT 1 FROM public.fr_v23_receipts r WHERE r.id=fr_v23_events.receipt_id "
        "AND r.tenant_id=fr_v23_events.tenant_id)"
    ),
    "ledger_accounts": _cycle("ledger_accounts") + " AND " + _ACCOUNT_KIND,
    "ledger_transactions": _cycle("ledger_transactions") + " AND ledger_transactions.reference_id LIKE 'V23:%'",
    "ledger_entries": (
        "EXISTS (SELECT 1 FROM public.ledger_transactions tx JOIN public.ledger_accounts a "
        "ON a.id=ledger_entries.account_id AND a.tenant_id=tx.tenant_id AND a.cycle_id=tx.cycle_id "
        "WHERE tx.id=ledger_entries.transaction_id AND tx.tenant_id=ledger_entries.tenant_id "
        "AND tx.reference_id LIKE 'V23:%' AND a.cycle_account_kind IN ('MANUAL_DOCUMENTED','MEMBER_CAPITAL'))"
    ),
    "contributions": _cycle("contributions"),
}


def acl_steps(role: str, *, undo: bool = False) -> tuple[str, ...]:
    """Fixed role mapping, no arbitrary identifiers; no execution or app grants."""
    if role not in (OWNER, CI_OWNER):
        raise ValueError("R105C319_ROLE")
    statements = []
    for command, grants in (("INSERT", INSERTS), ("UPDATE", UPDATES)):
        for table, columns in grants.items():
            # The permissive role-specific policy is unconditional, just as
            # the existing definer SELECT/lock policies are. The paired
            # restrictive policy is mandatory for every row. In PostgreSQL
            # the permissive policies are ORed and restrictive policies ANDed:
            # (true OR legacy) AND scope. This removes the dependency on
            # legacy GUC helper execution, not the scope check. Never install
            # the permissive half alone; both are in one transactional preview.
            for restrictive in (False, True):
                name = f"{PREFIX}_{command.lower()}_{'limit' if restrictive else 'allow'}"
                if undo:
                    statements.append(f"DROP POLICY {name} ON public.{table};")
                else:
                    predicate = PREDICATES[table] if restrictive else 'true'
                    using = f" USING ({predicate})" if command == "UPDATE" else ""
                    mode = "RESTRICTIVE" if restrictive else "PERMISSIVE"
                    statements.append(
                        f"CREATE POLICY {name} ON public.{table} AS {mode} FOR {command} "
                        f"TO {role}{using} WITH CHECK ({predicate});"
                    )
            verb, direction = ("REVOKE", "FROM") if undo else ("GRANT", "TO")
            statements.append(f"{verb} {command} ({columns}) ON public.{table} {direction} {role};")
    return tuple(statements)


def _preflight() -> str:
    functions = ",\n".join(
        f"('public.{sig}','{digest}')" for sig, digest in DIGESTS.items()
    )
    tables = ",".join(f"'{table}'" for table in TABLES)
    return f"""DO $guard$
DECLARE f record; r record; expected record; v23 oid; app oid;
BEGIN
 IF current_database()<>'frcaixinha_aistudio_dev' OR session_user<>'frc_ai_owner'
 OR current_user<>'frc_ai_owner' OR current_setting('port')<>'5433'
 OR inet_server_addr() IS NOT NULL OR current_setting('server_version_num')::int NOT BETWEEN 180000 AND 189999
 THEN RAISE EXCEPTION 'R105C319_IDENTITY'; END IF;
 SELECT oid INTO STRICT v23 FROM pg_roles WHERE rolname='{OWNER}'
 AND NOT rolcanlogin AND NOT rolsuper AND NOT rolbypassrls AND NOT rolcreaterole
 AND NOT rolcreatedb AND NOT rolreplication;
 SELECT oid INTO STRICT app FROM pg_roles WHERE rolname='{APP}'
 AND rolcanlogin AND NOT rolsuper AND NOT rolbypassrls AND NOT rolcreaterole
 AND NOT rolcreatedb AND NOT rolreplication;
 IF EXISTS(SELECT 1 FROM pg_auth_members WHERE roleid=v23 OR member=v23)
 THEN RAISE EXCEPTION 'R105C319_CUSTODY'; END IF;
 FOR expected IN SELECT * FROM (VALUES {functions}) x(sig,digest) LOOP
  SELECT p.* INTO STRICT f FROM pg_proc p WHERE p.oid=to_regprocedure(expected.sig);
  IF f.proowner<>v23 OR NOT f.prosecdef
  OR encode(sha256(convert_to(pg_get_functiondef(f.oid),'UTF8')),'hex')<>expected.digest
  OR has_function_privilege(app,f.oid,'EXECUTE') IS DISTINCT FROM (f.proname='fr_v23_receipt')
  OR EXISTS (SELECT 1 FROM aclexplode(coalesce(f.proacl,acldefault('f',f.proowner))) a WHERE a.grantee=0)
  THEN RAISE EXCEPTION 'R105C319_FUNCTION:%',expected.sig; END IF;
 END LOOP;
 FOR expected IN SELECT unnest(ARRAY[{tables}]) AS name LOOP
  SELECT c.* INTO STRICT r FROM pg_class c WHERE c.oid=to_regclass('public.'||expected.name);
  IF r.relkind<>'r' OR pg_get_userbyid(r.relowner)<>'frc_ai_owner'
  OR NOT r.relrowsecurity OR NOT r.relforcerowsecurity
  OR has_table_privilege(app,r.oid,'INSERT,UPDATE,DELETE,TRUNCATE,TRIGGER')
  OR has_any_column_privilege(app,r.oid,'INSERT,UPDATE,REFERENCES')
  OR has_table_privilege(v23,r.oid,'DELETE,TRUNCATE,TRIGGER')
  OR (expected.name NOT IN ('fr_v23_receipts','fr_v23_events','ledger_accounts','ledger_transactions','ledger_entries')
      AND has_any_column_privilege(v23,r.oid,'INSERT'))
  OR (expected.name NOT IN ('sessions','users','tenants','memberships','contributions','ledger_accounts')
      AND has_any_column_privilege(v23,r.oid,'UPDATE'))
  THEN RAISE EXCEPTION 'R105C319_RELATION:%',expected.name; END IF;
 END LOOP;
END $guard$;"""


def _profile(*, installed: bool) -> str:
    # Validate exact per-column DML profile for changed relations, plus the
    # names, role and restrictive/permissive shape of the candidate policies.
    grants = []
    policies = []
    for cmd, mapping in (("INSERT", INSERTS), ("UPDATE", UPDATES)):
        for table, cols in mapping.items():
            arr = ",".join(f"'{col}'" for col in cols.split(","))
            grants.append(f"('{table}','{cmd}',ARRAY[{arr}]::text[])")
            for restrictive in (False, True):
                name = f"{PREFIX}_{cmd.lower()}_{'limit' if restrictive else 'allow'}"
                policies.append(f"('{table}','{name}','{cmd}',{'false' if restrictive else 'true'})")
    gv = ",\n".join(grants)
    pv = ",\n".join(policies)
    state = "true" if installed else "false"
    return f"""DO $profile$
DECLARE target record; rel oid; actual text[]; n integer;
BEGIN
 FOR target IN SELECT * FROM (VALUES {gv}) x(tbl,cmd,cols) LOOP
  rel := to_regclass('public.'||target.tbl);
  IF has_table_privilege('{OWNER}',rel,target.cmd)
  THEN RAISE EXCEPTION 'R105C319_TABLE_GRANT:%:%',target.tbl,target.cmd; END IF;
  SELECT coalesce(array_agg(a.attname::text ORDER BY a.attname),ARRAY[]::text[]) INTO actual
  FROM pg_attribute a WHERE a.attrelid=rel AND a.attnum>0 AND NOT a.attisdropped
    AND has_column_privilege('{OWNER}',rel,a.attnum,target.cmd);
  IF actual IS DISTINCT FROM ARRAY(SELECT c FROM unnest(CASE WHEN {state} THEN target.cols ELSE ARRAY[]::text[] END) c ORDER BY c)
  THEN RAISE EXCEPTION 'R105C319_COLUMN_GRANT:%:%',target.tbl,target.cmd; END IF;
 END LOOP;
 FOR target IN SELECT * FROM (VALUES {pv}) x(tbl,policy,cmd,permissive) LOOP
  SELECT count(*) INTO n FROM pg_policies WHERE schemaname='public' AND tablename=target.tbl
    AND policyname=target.policy;
  IF n <> (CASE WHEN {state} THEN 1 ELSE 0 END)
  THEN RAISE EXCEPTION 'R105C319_POLICY_STATE:%:%',target.tbl,target.policy; END IF;
  IF {state} AND NOT EXISTS(SELECT 1 FROM pg_policies WHERE schemaname='public'
    AND tablename=target.tbl AND policyname=target.policy AND cmd=target.cmd
    AND roles=ARRAY['{OWNER}']::name[] AND permissive=CASE WHEN target.permissive THEN 'PERMISSIVE' ELSE 'RESTRICTIVE' END)
  THEN RAISE EXCEPTION 'R105C319_POLICY_PROFILE:%:%',target.tbl,target.policy; END IF;
 END LOOP;
END $profile$;"""


def render_review(*, undo: bool = False) -> str:
    """Non-applying review artifact; rollback preview expects candidate installed."""
    return "\n".join((
        "-- R105C319 REVIEW ONLY — no operational authorization; no application EXECUTE.",
        "-- Require independent full catalog/ACL/policy review and restore-tested backup.",
        "BEGIN;",
        "SET LOCAL search_path=pg_catalog,pg_temp;",
        "SET LOCAL lock_timeout='5s';",
        "SET LOCAL statement_timeout='60s';",
        _preflight(), _profile(installed=undo),
        *acl_steps(OWNER, undo=undo),
        _preflight(), _profile(installed=not undo),
        "ROLLBACK;", "",
    ))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("direction", choices=("forward-review", "rollback-review"))
    args = parser.parse_args()
    print(render_review(undo=args.direction == "rollback-review"), end="")


if __name__ == "__main__":
    main()
