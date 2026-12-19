#!/usr/bin/env python3
"""M42896 exact catalog fence for the existing private installation.

Pure SQL generator. No database client, no execution or permission grants.
The local review is unconditionally blocked and ends in ROLLBACK.
"""
import re
import runpy
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PRIVATE = runpy.run_path(str(ROOT / "backend/scripts/frfinance_m42891_private_install_bundle.py"))
GROUPS = {
    "fr_v23_plan_change_immutable": ("fr_v23_plan_change_quotes",),
    "fr_v23_upgrade_review_immutable": (
        "fr_v23_upgrade_settlement_reviews", "fr_v23_subscription_cancellations",
        "fr_v23_upgrade_applications", "fr_v23_upgrade_segments",
        "fr_v23_upgrade_refunds", "fr_v23_saas_provider_claims"),
    "fr_v23_immutable": (
        "fr_v23_policy", "fr_v23_member_consent", "fr_v23_admission",
        "fr_v23_receipts", "fr_v23_events", "fr_v23_reservation_events",
        "fr_v23_expense_events", "fr_v23_cycle_invites",
        "fr_v23_cycle_invite_revocations", "fr_v23_identity_invite_bindings",
        "fr_v23_admin_invite_bindings"),
}


def catalog_fence(raw, roles, owner, *, installed):
    # Reuse the exact source-blob and role-set guards.
    PRIVATE["build"](raw, roles, owner)
    names = sorted(re.findall(r"(?m)^CREATE TABLE public\.(fr_v23_\w+)\s*\(", raw.decode()))
    if len(names) != 20 or len(set(names)) != 20:
        raise ValueError("M42896_TABLE_INVENTORY")
    expected = [(table, trigger, function, kind)
                for function, tables in GROUPS.items() for table in tables
                for trigger, kind in (("m42863_immutable_row", 27), ("m42863_immutable_truncate", 34))]
    if installed:
        expected += [("ledger_accounts", "fr_v23_account_scope", "fr_v23_ledger_scope_immutable", 19),
                     ("ledger_transactions", "fr_v23_transaction_scope", "fr_v23_ledger_scope_immutable", 19)]
        expected += [(table, "fr_v23_approval_source_version", "fr_v23_approval_source_version", 23)
                     for table in PRIVATE["DEP"]["VERSION_TABLES"]]
    if len(expected) != (45 if installed else 36) or len(set(expected)) != len(expected):
        raise ValueError("M42896_TRIGGER_INVENTORY")
    rows = ",".join("('%s','%s','%s',%s)" % x for x in expected)
    tables = "ARRAY[" + ",".join("'" + n + "'" for n in names) + "]"
    role_array = "ARRAY[" + ",".join("'" + n + "'" for n in roles) + "]"
    columns = [(t, "fr_v23_approval_version", "uuid", "true") for t in PRIVATE["DEP"]["VERSION_TABLES"]]
    columns += [("ledger_accounts", "cycle_id", "uuid", "false"),
                ("ledger_accounts", "cycle_account_kind", "text", "false"),
                ("ledger_transactions", "cycle_id", "uuid", "false")]
    colrows = ",".join("('%s','%s','%s',%s)" % x for x in columns)
    expected_count = len(columns) if installed else 0
    fn_count = 49 if installed else 4
    owner_count = 1 if installed else 0
    return f"""DO $m42896$
BEGIN
 IF (SELECT count(*) FROM pg_roles WHERE rolname='{owner}')<>{owner_count}
 OR (SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
     WHERE n.nspname='public' AND left(p.proname,7)='fr_v23_')<>{fn_count}
 THEN RAISE EXCEPTION 'M42896_PHASE_COLLISION'; END IF;
 IF (SELECT count(*) FROM pg_roles WHERE rolname::text=ANY({role_array}))<>6
 THEN RAISE EXCEPTION 'M42896_ROLE_INVENTORY'; END IF;
 IF (SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
     WHERE n.nspname='public' AND left(c.relname,7)='fr_v23_' AND c.relkind='r')<>20
 OR (SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
     WHERE n.nspname='public' AND c.relname::text=ANY({tables})
     AND c.relkind='r' AND c.relrowsecurity AND c.relforcerowsecurity)<>20
 OR EXISTS(SELECT 1 FROM pg_policy p JOIN pg_class c ON c.oid=p.polrelid
     JOIN pg_namespace n ON n.oid=c.relnamespace
     WHERE n.nspname='public' AND c.relname::text=ANY({tables}))
 OR EXISTS(SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
     CROSS JOIN LATERAL aclexplode(coalesce(c.relacl,acldefault('r',c.relowner))) a
     WHERE n.nspname='public' AND c.relname::text=ANY({tables}) AND a.grantee<>c.relowner)
 OR EXISTS(SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
     CROSS JOIN pg_roles r
     WHERE n.nspname='public' AND c.relname::text=ANY({tables})
     AND r.rolname::text=ANY({role_array})
     AND (has_table_privilege(r.oid,c.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER,MAINTAIN')
       OR has_any_column_privilege(r.oid,c.oid,'SELECT,INSERT,UPDATE,REFERENCES')))
 THEN RAISE EXCEPTION 'M42896_TABLE_BOUNDARY'; END IF;
 IF NOT EXISTS(SELECT 1 FROM pg_constraint
     WHERE conrelid='public.fr_v23_events'::regclass
     AND conname='fr_v23_event_ledger_tenant_fk' AND contype='f' AND convalidated
     AND confrelid='public.ledger_transactions'::regclass
     AND pg_get_constraintdef(oid) IN (
       'FOREIGN KEY (ledger_id, tenant_id) REFERENCES ledger_transactions(id, tenant_id)',
       'FOREIGN KEY (ledger_id, tenant_id) REFERENCES public.ledger_transactions(id, tenant_id)'))
 THEN RAISE EXCEPTION 'M42896_EVENT_FK'; END IF;
 IF EXISTS(
     WITH expected(table_name,trigger_name,function_name,kind) AS (VALUES {rows}),
     actual AS (
       SELECT c.relname::text,t.tgname::text,p.proname::text,t.tgtype::integer
       FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid
       JOIN pg_namespace n ON n.oid=c.relnamespace
       JOIN pg_proc p ON p.oid=t.tgfoid JOIN pg_namespace pn ON pn.oid=p.pronamespace
       WHERE pn.nspname='public' AND left(p.proname,7)='fr_v23_' AND NOT t.tgisinternal
       AND n.nspname='public' AND t.tgenabled='O' AND t.tgnargs=0 AND t.tgqual IS NULL
       AND t.tgconstraint=0 AND NOT p.prosecdef
     )
     (SELECT * FROM expected EXCEPT ALL SELECT * FROM actual)
     UNION ALL
     (SELECT * FROM actual EXCEPT ALL SELECT * FROM expected))
 OR (SELECT count(*) FROM pg_trigger t JOIN pg_proc p ON p.oid=t.tgfoid
     JOIN pg_namespace n ON n.oid=p.pronamespace
     WHERE n.nspname='public' AND left(p.proname,7)='fr_v23_' AND NOT t.tgisinternal)<>{len(expected)}
 THEN RAISE EXCEPTION 'M42896_TRIGGER_BINDING'; END IF;
 IF (SELECT count(*) FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid
     JOIN pg_namespace n ON n.oid=c.relnamespace
     JOIN (VALUES {colrows}) e(tab,col,typ,nn) ON e.tab=c.relname::text AND e.col=a.attname::text
     WHERE n.nspname='public' AND NOT a.attisdropped AND a.attnum>0)<>{expected_count}
 OR (SELECT count(*) FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid
     JOIN pg_namespace n ON n.oid=c.relnamespace
     JOIN (VALUES {colrows}) e(tab,col,typ,nn) ON e.tab=c.relname::text AND e.col=a.attname::text
     WHERE n.nspname='public' AND NOT a.attisdropped AND a.attnum>0
     AND format_type(a.atttypid,a.atttypmod)=e.typ AND a.attnotnull=e.nn
     AND (e.col<>'fr_v23_approval_version' OR EXISTS(
         SELECT 1 FROM pg_attrdef d WHERE d.adrelid=a.attrelid AND d.adnum=a.attnum
         AND pg_get_expr(d.adbin,d.adrelid) IN ('gen_random_uuid()','pg_catalog.gen_random_uuid()'))))<>{expected_count}
 THEN RAISE EXCEPTION 'M42896_DEPENDENCY_COLUMNS'; END IF;
END $m42896$;
"""


def review(raw):
    roles, owner = PRIVATE["DEP"]["LOCAL_ROLES"], PRIVATE["LOCAL_OWNER"]
    body, verify = PRIVATE["build"](raw, roles, owner)
    return ("-- M42896 review only; no original installation authorization.\nBEGIN;\n"
            "DO $$ BEGIN RAISE EXCEPTION 'M42896_REVIEW_ONLY_NOT_AUTHORIZED'; END $$;\n"
            "SET LOCAL search_path=pg_catalog,pg_temp;\n"
            "SET LOCAL lock_timeout='5s';\nSET LOCAL statement_timeout='120s';\n"
            + catalog_fence(raw, roles, owner, installed=False)
            + body + verify + catalog_fence(raw, roles, owner, installed=True)
            + "ROLLBACK;\n")
