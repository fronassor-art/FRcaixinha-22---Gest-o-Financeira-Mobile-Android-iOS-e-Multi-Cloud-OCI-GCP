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


async def require_manual_receipt_runtime_release():
    # Deliberately no environment flag, DSN, catalog receipt or general
    # dependency override can release this gate. CI overrides this exact
    # dependency only inside its existing disposable application.
    raise HTTPException(503, "Recebimentos manuais aguardam autorização específica.")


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
    _need(type(disposable_ci) is bool, "MANUAL_PROFILE_KIND")
    owner, grantor, app = (
        ("frcaixinha_pg18_v23_owner_ci", "postgres", "frcaixinha_pg18_app")
        if disposable_ci else ("frc_ai_v23_owner", "frc_ai_owner", "frc_ai_app")
    )
    identity = await connection.fetchval("""
        SELECT current_database()=$1 AND session_user::text=$2 AND current_user::text=$2
        AND current_setting('port')::int=$3
        AND current_setting('server_version_num')::int BETWEEN 180000 AND 189999
        AND ($4::boolean OR (
            inet_server_addr() IS NULL AND current_setting('transaction_read_only')='on'
        ))
    """, "frcaixinha_ci" if disposable_ci else "frcaixinha_aistudio_dev",
        grantor, 5432 if disposable_ci else 5433, disposable_ci)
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
