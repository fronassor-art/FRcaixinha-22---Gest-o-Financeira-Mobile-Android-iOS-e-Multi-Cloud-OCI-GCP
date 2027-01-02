"""R105C336: manual-receipt boundary, no operational release.

The HTTP gate is independent of the general V2.3 gate. Its default cannot
authorize anything. The existing transaction still performs SQL identity,
bearer-bound authorization, receipt readback and commit/rollback.
Catalog evidence is deliberately NOT a capability or release token.
"""
from __future__ import annotations

from datetime import date
from uuid import UUID
import hashlib
import json
import re
from fastapi import HTTPException

RECORD = "SELECT public.fr_v23_record($1,$2,$3,$4,$5,$6,$7,$8,$9) AS receipt_id"
REVIEW = "SELECT public.fr_v23_review($1,$2,$3,$4,$5,$6,$7) AS state"
MANUAL_STATEMENTS = frozenset((RECORD, REVIEW))

# R105C335: only these explicit owner column writes were installed.
_WRITES = (
    ("fr_v23_receipts", "INSERT", "tenant_id cycle_id contribution_id request_id actor cents method occurred reference evidence"),
    ("fr_v23_events", "INSERT", "receipt_id tenant_id request_id actor action occurred evidence ledger_id"),
    ("ledger_accounts", "INSERT", "tenant_id cycle_id cycle_account_kind account_code account_name account_type balance_cents"),
    ("ledger_transactions", "INSERT", "tenant_id cycle_id transaction_date description reference_id"),
    ("ledger_entries", "INSERT", "tenant_id transaction_id account_id entry_type amount_cents"),
    ("contributions", "UPDATE", "amount_paid payment_status due_status paid_at"),
    ("ledger_accounts", "UPDATE", "balance_cents"),
)
EXPECTED_WRITES = frozenset((t, c, cmd) for t, cmd, cols in _WRITES for c in cols.split())
EXPECTED_POLICIES = frozenset(
    (t, "r105c319_manual_" + cmd.lower() + "_" + suffix, cmd, kind)
    for t, cmd, _ in _WRITES
    for suffix, kind in (("allow", "PERMISSIVE"), ("limit", "RESTRICTIVE"))
)
TARGETS = tuple(sorted({t for t, _, _ in _WRITES}))
PROTECTED = ("sessions", "users", "tenants", "memberships", "cycles",
             "contributions", "fr_v23_policy", "fr_v23_admission",
             "fr_v23_receipts", "fr_v23_events", "pix_payment_intents",
             "ledger_accounts", "ledger_transactions", "ledger_entries")
assert len(EXPECTED_WRITES) == 40 and len(EXPECTED_POLICIES) == 14

# R105C339: independent Oracle catalog output, reviewed against the frozen R105C322 SQL.
ORACLE_REVIEWED_POLICY_DIGEST = "83a407ea926a367a9559677c601b4f10c6acacabda9894b5a2a3a60cc4b56fa0"
ORACLE_PREDECESSOR_EXECUTE = frozenset({
    "fr_v23_capital_days_scenario(text,uuid,uuid,uuid,date)",
    "fr_v23_closing_basis(text,uuid,uuid,date)",
    "fr_v23_contribution_position(text,uuid,uuid,uuid,date)",
    "fr_v23_cycle_directory(text,uuid,integer)",
    "fr_v23_cycle_summary(text,uuid,uuid)",
    "fr_v23_dashboard(text,uuid)",
    "fr_v23_exit_position(text,uuid,uuid,uuid)",
    "fr_v23_expense_summary(text,uuid,uuid)",
    "fr_v23_financial_integrity_preview(text,uuid,integer)",
    "fr_v23_form_options(text,uuid,uuid,text,integer)",
    "fr_v23_loan_directory(text,uuid)",
    "fr_v23_member_cycle_preview(text,uuid,integer,uuid)",
    "fr_v23_member_loan_simulation_inputs(text,uuid,uuid)",
    "fr_v23_member_obligations(text,uuid,integer,uuid,uuid)",
    "fr_v23_member_summary(text,uuid,uuid)",
    "fr_v23_own_contracts(text,uuid)",
    "fr_v23_quota_directory(text,uuid)",
    "fr_v23_read_policy(text,uuid,uuid)",
    "fr_v23_receipt(text,uuid,uuid)",
    "fr_v23_reconciliation_position(text,uuid,uuid,uuid)",
    "fr_v23_reserves(text,uuid,uuid)",
    "fr_v23_workspace(text,uuid,uuid,integer)",
})
ORACLE_MANUAL_EXECUTE = frozenset({
    "fr_v23_record(text,uuid,uuid,uuid,bigint,text,date,text,text)",
    "fr_v23_review(text,uuid,uuid,text,uuid,date,text)",
})
ORACLE_CRITICAL_HASHES = {
    "fr_v23_actor(text,uuid,boolean)": "a2e1b0e63ede8d93c15df7be99d6af9de397e665cb41325891b94a24bc383d61",
    "fr_v23_record(text,uuid,uuid,uuid,bigint,text,date,text,text)": "16a535cd8758ed86a6fec502c085b55ac853527e49274e014d73f69363de52ac",
    "fr_v23_review(text,uuid,uuid,text,uuid,date,text)": "a901383ca29dc09077b717dffa1c21494d8f818c7988c14936ea31f59ce23b69",
    "fr_v23_receipt(text,uuid,uuid)": "3ef421b0a5da348805400a83d6fb8bf50c585fc5773d91644a7477987c55f386",
    "fr_v23_state(uuid)": "77d8797cab4318078d7c2f5781274e0e13420080b4e279d85403aebf253e74d8",
}
ORACLE_LOCK_WRITES = frozenset((table, "id", "UPDATE") for table in
                               ("sessions", "users", "tenants", "memberships"))



async def require_manual_receipt_runtime_release():
    # A flag, DSN, catalog receipt or general dependency override cannot
    # release this gate. Only a separately installed root-custodied permit.
    import os
    from .v23_manual_release import ManualReleaseDenied, peek_manual_release
    try:
        return peek_manual_release(dict(os.environ))
    except ManualReleaseDenied:
        raise HTTPException(503, "Recebimentos manuais aguardam autorização específica.") from None


def _uuid(value):
    return isinstance(value, UUID) and value.int != 0


def _text(value, low, high):
    return type(value) is str and low <= len(value) <= high


def valid_manual_call(statement, args):
    if type(statement) is not str or statement not in MANUAL_STATEMENTS:
        return False
    if len(args) != (9 if statement == RECORD else 7):
        return False
    if not (_text(args[0], 32, 512) and _uuid(args[1]) and _uuid(args[2])):
        return False
    if statement == RECORD:
        return (_uuid(args[3]) and type(args[4]) is int and 1 <= args[4] <= 100000000
                and type(args[5]) is str and args[5] in
                ("DINHEIRO", "PIX_EXTERNO", "TRANSFERENCIA", "DEPOSITO")
                and type(args[6]) is date and _text(args[7], 3, 100)
                and _text(args[8], 3, 160))
    return (type(args[3]) is str and args[3] in ("CONFIRM", "CONTEST", "REVERSE")
            and _uuid(args[4]) and type(args[5]) is date and _text(args[6], 3, 160))


class ManualReceiptTransaction:
    """One request, one exact manual statement, existing transaction only."""
    def __init__(self, transaction):
        self._transaction = transaction
        self._used = False

    async def fetchrow(self, statement, *args):
        if self._used:
            raise HTTPException(503, "Resultado transacional não confirmado.")
        self._used = True
        if not valid_manual_call(statement, args):
            raise HTTPException(503, "Operação manual não registrada.")
        return await self._transaction.fetchrow(statement, *args)


class ManualCatalogDrift(ValueError):
    """Catalog-only error codes; never expose data, evidence or credentials."""


def _need(condition, code):
    if not condition:
        raise ManualCatalogDrift(code)


def verify_manual_profile_rows(explicit, effective, policies, *, owner, grantor):
    """Validate narrow R105C335 metadata; return expression digest for review.

    The returned digest must be independently pinned before runtime use.
    A matching digest alone never grants execution or proves custody.
    """
    explicit = list(explicit)
    effective = list(effective)
    policies = list(policies)
    _need(all(r["grantor"] == grantor and r["grantee"] == owner
              and r["grantable"] is False for r in explicit), "MANUAL_GRANTOR")
    actual = {(r["table_name"], r["column_name"], r["command"]) for r in explicit}
    _need(len(explicit) == len(actual) and actual == EXPECTED_WRITES, "MANUAL_EXPLICIT_ACL")
    actual = {(r["table_name"], r["column_name"], r["command"]) for r in effective}
    _need(len(effective) == len(actual) and actual == EXPECTED_WRITES, "MANUAL_EFFECTIVE_ACL")
    actual = {(r["tablename"], r["policyname"], r["cmd"], r["permissive"]) for r in policies}
    _need(len(policies) == len(actual) and actual == EXPECTED_POLICIES, "MANUAL_POLICY_SET")
    _need(all(tuple(r["roles"]) == (owner,) for r in policies), "MANUAL_POLICY_ROLES")
    for r in policies:
        is_allow = r["permissive"] == "PERMISSIVE"
        qual, check = r["qual"], r["with_check"]
        _need(type(check) is str and bool(check), "MANUAL_POLICY_CHECK")
        _need((qual is None if r["cmd"] == "INSERT" else type(qual) is str and bool(qual)),
              "MANUAL_POLICY_USING")
        if is_allow:
            _need(check == "true" and (qual is None or qual == "true"), "MANUAL_POLICY_ALLOW")
        else:
            _need(check != "true" and (qual is None or qual != "true"), "MANUAL_POLICY_LIMIT")
    rows = sorted((r["tablename"], r["policyname"], r["cmd"], r["permissive"],
                   r["qual"], r["with_check"]) for r in policies)
    return hashlib.sha256(json.dumps(rows, ensure_ascii=True, separators=(",", ":")).encode()).hexdigest()


def require_reviewed_policy_digest(actual, expected):
    _need(type(expected) is str and re.fullmatch(r"[0-9a-f]{64}", expected) is not None
          and actual == expected, "MANUAL_POLICY_DIGEST_UNATTESTED")


async def inspect_manual_owner_profile(connection, *, disposable_ci=False):
    """SELECT-only report for an existing connection, never a release gate.

    The CI variant uses the existing disposable fixture role names; it is
    not an alternative Oracle identity. The owner-only report deliberately
    does not attest application EXECUTE, entire schema, or operational release.
    """
    return await _inspect_manual_profile(connection, disposable_ci=disposable_ci, runtime=False)


async def _inspect_manual_profile(connection, *, disposable_ci, runtime):
    _need(type(disposable_ci) is bool and type(runtime) is bool and not (disposable_ci and runtime),
          "MANUAL_PROFILE_KIND")
    owner, grantor, app = (
        ("frcaixinha_pg18_v23_owner_ci", "postgres", "frcaixinha_pg18_app")
        if disposable_ci else ("frc_ai_v23_owner", "frc_ai_owner", "frc_ai_app")
    )
    identity = await connection.fetchval("""
        SELECT current_database()=$1 AND session_user::text=$2 AND current_user::text=$2
        AND current_setting('port')::int=$3
        AND current_setting('server_version_num')::int BETWEEN 180000 AND 189999
        AND ($4::boolean OR (
            NOT pg_is_in_recovery() AND (
                (NOT $5::boolean AND inet_server_addr() IS NULL
                 AND current_setting('transaction_read_only')='on')
                OR ($5::boolean AND host(inet_server_addr())='127.0.0.1'
                    AND host(inet_client_addr())='127.0.0.1'
                    AND current_setting('transaction_read_only')='off')
            )
        ))
    """, "frcaixinha_ci" if disposable_ci else "frcaixinha_aistudio_dev",
        app if runtime else grantor, 5432 if disposable_ci else 5433, disposable_ci, runtime)
    _need(identity is True, "MANUAL_CATALOG_IDENTITY")
    roles = await connection.fetchval("""
        SELECT count(*)=2 AND bool_and(
            NOT rolsuper AND NOT rolbypassrls AND NOT rolcreaterole
            AND NOT rolcreatedb AND NOT rolreplication
            AND rolcanlogin=(rolname=$2::name)
        ) AND NOT EXISTS(
            SELECT 1 FROM pg_auth_members m JOIN pg_roles r
            ON r.oid=m.roleid OR r.oid=m.member WHERE r.rolname=$1::name
        ) FROM pg_roles WHERE rolname IN ($1::name,$2::name)
    """, owner, app)
    _need(roles is True, "MANUAL_ROLE_CUSTODY")
    protected = await connection.fetchval("""
        SELECT count(*) FROM pg_class c
        WHERE c.relnamespace='public'::regnamespace AND c.relname=ANY($1::text[])
        AND c.relkind='r' AND c.relrowsecurity AND c.relforcerowsecurity
        AND pg_get_userbyid(c.relowner)=$2
        AND NOT has_table_privilege($3::name,c.oid,'INSERT,UPDATE,DELETE,TRUNCATE,TRIGGER')
        AND NOT has_any_column_privilege($3::name,c.oid,'INSERT,UPDATE,REFERENCES')
    """, list(PROTECTED), grantor, app)
    _need(protected == 14, "MANUAL_PROTECTED_RELATIONS")
    broad = await connection.fetchval("""
        SELECT count(*) FROM pg_class c WHERE c.relnamespace='public'::regnamespace
        AND c.relname=ANY($1::text[])
        AND has_table_privilege($2::name,c.oid,'INSERT,UPDATE,DELETE,TRUNCATE,TRIGGER')
    """, list(TARGETS), owner)
    _need(broad == 0, "MANUAL_TABLE_WRITE")
    explicit = await connection.fetch("""
        SELECT c.relname::text AS table_name,a.attname::text AS column_name,
          x.privilege_type AS command,pg_get_userbyid(x.grantor) AS grantor,
          pg_get_userbyid(x.grantee) AS grantee,x.is_grantable AS grantable
        FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid
        CROSS JOIN LATERAL aclexplode(a.attacl) x
        WHERE c.relnamespace='public'::regnamespace AND c.relname=ANY($1::text[])
        AND a.attnum>0 AND NOT a.attisdropped AND x.grantee=$2::regrole
        AND x.privilege_type IN ('INSERT','UPDATE')
    """, list(TARGETS), owner)
    effective = await connection.fetch("""
        SELECT c.relname::text AS table_name,a.attname::text AS column_name,p.command
        FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid
        CROSS JOIN (VALUES ('INSERT'),('UPDATE')) p(command)
        WHERE c.relnamespace='public'::regnamespace AND c.relname=ANY($1::text[])
        AND a.attnum>0 AND NOT a.attisdropped
        AND has_column_privilege($2::name,c.oid,a.attnum,p.command)
    """, list(TARGETS), owner)
    policies = await connection.fetch("""
        SELECT tablename::text,policyname::text,cmd,permissive,roles::text[],qual,with_check
        FROM pg_policies WHERE schemaname='public'
        AND (starts_with(policyname::text,'r105c319_manual_')
             OR starts_with(policyname::text,'r105c322_verify_'))
    """)
    return verify_manual_profile_rows(explicit, effective, policies, owner=owner, grantor=grantor)


def verify_oracle_manual_functions(rows, *, successor):
    """Exact EXECUTE sets; the proposed successor is never inferred from a count."""
    _need(type(successor) is bool, "MANUAL_EXECUTE_PROFILE")
    indexed = {}
    for row in rows:
        signature = row["signature"].replace(" ", "")
        _need(signature not in indexed, "MANUAL_FUNCTION_DUPLICATE")
        indexed[signature] = row
    legacy = indexed.pop("rls_user_active_tenants(uuid)", None)
    _need(legacy is not None and legacy["owner_execute"] is False,
          "MANUAL_LEGACY_HELPER")
    _need(all(sig.startswith("fr_v23_") for sig in indexed), "MANUAL_FUNCTION_SCOPE")
    _need(all(type(row["app_execute"]) is bool and row["public_execute"] is False
              for row in indexed.values()), "MANUAL_FUNCTION_PUBLIC")
    expected = ORACLE_PREDECESSOR_EXECUTE
    if successor:
        expected = expected | ORACLE_MANUAL_EXECUTE
    _need({sig for sig, row in indexed.items() if row["app_execute"]} == expected,
          "MANUAL_FUNCTION_EXECUTE")
    for signature, digest in ORACLE_CRITICAL_HASHES.items():
        row = indexed.get(signature)
        _need(row is not None and row["sha256"] == digest
              and row["owner"] == "frc_ai_v23_owner"
              and row["security_definer"] is True and row["owner_execute"] is True
              and tuple(row["config"]) == ("search_path=pg_catalog, pg_temp",),
              "MANUAL_FUNCTION_DEFINITION")


def verify_oracle_manual_direct_acl(rows, *, successor):
    """Require the same direct non-grantable grants as the exact SQL cut."""
    _need(type(successor) is bool, "MANUAL_EXECUTE_PROFILE")
    observed = []
    try:
        for row in rows:
            signature = row["signature"].replace(" ", "")
            _need(signature in ORACLE_MANUAL_EXECUTE
                  and row["grantor"] == "frc_ai_v23_owner"
                  and row["privilege_type"] == "EXECUTE"
                  and row["is_grantable"] is False, "MANUAL_DIRECT_EXECUTE")
            observed.append(signature)
    except (KeyError, TypeError, AttributeError):
        raise ManualCatalogDrift("MANUAL_DIRECT_EXECUTE") from None
    expected = ORACLE_MANUAL_EXECUTE if successor else frozenset()
    _need(len(observed) == len(expected) and set(observed) == expected,
          "MANUAL_DIRECT_EXECUTE")


async def _attest_reviewed_oracle_profile(connection, *, successor):
    """Catalog checks on the supplied transaction, no pool acquisition or release."""
    _need(connection.is_in_transaction(), "MANUAL_TRANSACTION_REQUIRED")
    mode = await connection.fetchval("""
        SELECT current_setting('transaction_isolation')='repeatable read'
          AND current_setting('search_path')='pg_catalog, pg_temp'
    """)
    _need(mode is True, "MANUAL_TRANSACTION_MODE")
    digest = await _inspect_manual_profile(connection, disposable_ci=False, runtime=successor)
    require_reviewed_policy_digest(digest, ORACLE_REVIEWED_POLICY_DIGEST)
    broad = await connection.fetchval("""
        SELECT count(*) FROM pg_class c
        WHERE c.relnamespace='public'::regnamespace AND c.relname=ANY($1::text[])
        AND has_table_privilege('frc_ai_v23_owner',c.oid,'INSERT,UPDATE,DELETE,TRUNCATE,TRIGGER')
    """, list(PROTECTED))
    _need(broad == 0, "MANUAL_PROTECTED_TABLE_WRITE")
    writes = await connection.fetch("""
        SELECT c.relname::text AS table_name,a.attname::text AS column_name,p.command
        FROM pg_class c JOIN pg_attribute a ON a.attrelid=c.oid
        CROSS JOIN (VALUES ('INSERT'),('UPDATE')) p(command)
        WHERE c.relnamespace='public'::regnamespace AND c.relname=ANY($1::text[])
        AND a.attnum>0 AND NOT a.attisdropped
        AND has_column_privilege('frc_ai_v23_owner',c.oid,a.attnum,p.command)
    """, list(PROTECTED))
    actual = {(row["table_name"],row["column_name"],row["command"]) for row in writes}
    _need(len(writes) == len(actual) and actual == EXPECTED_WRITES | ORACLE_LOCK_WRITES,
          "MANUAL_PROTECTED_COLUMN_WRITE")
    functions = await connection.fetch("""
        SELECT p.proname||'('||oidvectortypes(p.proargtypes)||')' AS signature,
          pg_get_userbyid(p.proowner) AS owner,p.prosecdef AS security_definer,
          coalesce(p.proconfig,ARRAY[]::text[]) AS config,
          encode(sha256(convert_to(pg_get_functiondef(p.oid),'UTF8')),'hex') AS sha256,
          has_function_privilege('frc_ai_app',p.oid,'EXECUTE') AS app_execute,
          has_function_privilege('frc_ai_v23_owner',p.oid,'EXECUTE') AS owner_execute,
          EXISTS(SELECT 1 FROM aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
                 WHERE a.grantee=0 AND a.privilege_type='EXECUTE') AS public_execute
        FROM pg_proc p WHERE p.pronamespace='public'::regnamespace
        AND (starts_with(p.proname::text,'fr_v23_') OR p.proname='rls_user_active_tenants')
    """)
    verify_oracle_manual_functions(functions, successor=successor)
    direct = await connection.fetch("""
        SELECT p.proname||'('||oidvectortypes(p.proargtypes)||')' AS signature,
               pg_get_userbyid(a.grantor) AS grantor,
               a.privilege_type,a.is_grantable
        FROM pg_proc p
        CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
        WHERE p.pronamespace='public'::regnamespace
        AND (p.proname||'('||replace(oidvectortypes(p.proargtypes),' ','')||')')=ANY($1::text[])
        AND a.grantee='frc_ai_app'::regrole
        AND a.privilege_type='EXECUTE'
    """, sorted(ORACLE_MANUAL_EXECUTE))
    verify_oracle_manual_direct_acl(direct, successor=successor)


async def attest_oracle_manual_predecessor(connection):
    """Reviewed 22-EXECUTE Oracle profile: existing owner read-only transaction."""
    await _attest_reviewed_oracle_profile(connection, successor=False)


async def attest_oracle_manual_successor(connection):
    """Proposed 24-EXECUTE profile: app transaction, still NO-GO.

    The staging transaction adapter is gated independently; catalog evidence
    never authorizes a runtime call or replaces operational approval.
    """
    await _attest_reviewed_oracle_profile(connection, successor=True)
