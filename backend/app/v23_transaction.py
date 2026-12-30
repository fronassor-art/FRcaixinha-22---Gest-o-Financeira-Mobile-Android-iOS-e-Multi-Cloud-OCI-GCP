"""V2.3 execution in the original FastAPI / original financial pool.

One mutation per HTTP operation, committed before returning data.
Manual receipt mutations additionally verify the existing receipt projection
inside the same transaction, before the commit.
No legacy custom-GUC context, separate pool, database, startup task or retry.
The release dependency is deliberately denied until the authoritative schema,
executor privileges and custody have been independently accepted.
"""
import os
import re
from datetime import date, datetime
from decimal import Decimal
from urllib.parse import urlsplit
from uuid import UUID
import asyncpg
from fastapi import HTTPException
from .config import settings
from .database import get_db_pool
from .m40800_financial_dsn_guard import FinancialDSNBlocked, require_financial_dsn_shape
from .v23_sql_contract import PRODUCT_SQL
from .v23_member_obligations_read import STATEMENT as R105C215_READ_SQL
from .v23_loan_directory_read import STATEMENT as R105C244_READ_SQL
from .v23_previews_read import MEMBER_STATEMENT as R105C231_MEMBER_READ_SQL, INTEGRITY_STATEMENT as R105C231_INTEGRITY_READ_SQL
from .member_read_contracts import CONTRACT_SQL as R105C138_READ_SQL
from .v23_read_boundary import READ_EXECUTE, R105C138_READ_EXECUTE, R105C174_READ_EXECUTE, verify_v23_read_catalog


# M42854: acknowledgements of the existing financial functions must be
# checked INSIDE the transaction. A malformed result is not a committed
# receipt. The SQL function remains responsible for authorization, locking,
# evidence, idempotency, accounting and all persistent state.
_FINANCIAL_IDS = {
    "SELECT public.fr_v23_record($1,$2,$3,$4,$5,$6,$7,$8,$9) AS receipt_id": "receipt_id",
    "SELECT public.fr_v23_accept_policy($1,$2,$3,$4,$5,$6) AS consent_id": "consent_id",
    "SELECT public.fr_v23_cycle($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14) AS cycle_id": "cycle_id",
    "SELECT public.fr_v23_invite($1,$2,$3,$4,$5,$6,$7) AS invitation_id": "invitation_id",
    "SELECT public.fr_v23_exit_request($1,$2,$3,$4,$5,$6) AS request_id": "request_id",
    "SELECT public.fr_v23_expense_event($1,$2,$3,$4,$5,$6,$7,$8,$9,$10) AS event_id": "event_id",
    "SELECT public.fr_v23_reserve_event($1,$2,$3,$4,$5,$6,$7,$8) AS event_id": "event_id",
}
_FINANCIAL_ADMISSION = "SELECT public.fr_v23_admit($1,$2,$3,$4,$5,$6) AS obligations"
_FINANCIAL_REVIEW = "SELECT public.fr_v23_review($1,$2,$3,$4,$5,$6,$7) AS state"
_FINANCIAL_RECEIPT = "SELECT * FROM public.fr_v23_receipt($1,$2,$3)"
# The SQL replay returns the CURRENT state, not the historical state of
# the original event. A confirmation replay after reversal is REVERSED.
_REVIEW_STATES = {
    "CONFIRM": ("CONFIRMED", "CONTESTED", "REVERSED"),
    "CONTEST": ("CONTESTED", "REVERSED"),
    "REVERSE": ("REVERSED",),
}
_POLICY_PREVIEW = "SELECT public.fr_v23_preview($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13) AS policy_hash"
_INVITE_REVOCATION = "SELECT public.fr_v23_revoke_invite($1,$2,$3,$4) AS state"
_FINANCIAL_STATEMENTS = frozenset((*_FINANCIAL_IDS, _FINANCIAL_ADMISSION,
                                   _FINANCIAL_REVIEW, _FINANCIAL_RECEIPT,
                                   _POLICY_PREVIEW, _INVITE_REVOCATION))
assert _FINANCIAL_STATEMENTS <= PRODUCT_SQL.keys()


def _financial_ack_denied():
    raise HTTPException(503, "Resultado financeiro não confirmado.")


def _uuid_ack(value):
    # asyncpg returns native UUIDs, including its UUID subclass.
    return isinstance(value, UUID) and value.int != 0


def _check_financial_ack(statement, args, row):
    if statement not in _FINANCIAL_STATEMENTS:
        return
    try:
        # Do not accept arbitrary iterables, strings or duplicate field names.
        if not isinstance(row, (dict, asyncpg.Record)):
            _financial_ack_denied()
        values = dict(row)
        if len(row) != len(values):
            _financial_ack_denied()
        if statement in _FINANCIAL_IDS:
            key = _FINANCIAL_IDS[statement]
            valid = set(values) == {key} and _uuid_ack(values[key])
        elif statement == _POLICY_PREVIEW:
            digest = values.get("policy_hash")
            valid = (set(values) == {"policy_hash"} and type(digest) is str
                     and len(digest) == 64 and all(c in "0123456789abcdef" for c in digest))
        elif statement == _INVITE_REVOCATION:
            valid = (set(values) == {"state"} and type(values["state"]) is str
                     and values["state"] == "REVOKED")
        elif statement == _FINANCIAL_ADMISSION:
            valid = (set(values) == {"obligations"}
                     and type(values["obligations"]) is int
                     and 1 <= values["obligations"] <= 120)
        elif statement == _FINANCIAL_REVIEW:
            valid = (set(values) == {"state"} and type(values["state"]) is str
                     and values["state"] in _REVIEW_STATES.get(args[3], ()))
        else:
            valid = (set(values) == {"receipt_id", "contribution_id", "cycle_id",
                                     "amount_cents", "method", "occurred", "state",
                                     "origin", "bank_reconciled"}
                     and all(_uuid_ack(values[k]) for k in
                             ("receipt_id", "contribution_id", "cycle_id"))
                     and values["receipt_id"] == args[2]
                     and type(values["amount_cents"]) is int
                     and 1 <= values["amount_cents"] <= 100000000
                     and values["method"] in ("DINHEIRO", "PIX_EXTERNO", "TRANSFERENCIA", "DEPOSITO")
                     and type(values["occurred"]) is date
                     and values["state"] in ("PENDING", "CONFIRMED", "CONTESTED", "REVERSED")
                     and values["origin"] == "MANUAL"
                     and values["bank_reconciled"] is False)
    except (KeyError, TypeError, ValueError, AttributeError, IndexError):
        _financial_ack_denied()
    if not valid:
        _financial_ack_denied()


# R105C314: a valid acknowledgement alone is not evidence of a matching
# receipt. Read the same authorized receipt inside the open transaction.
# Do not return the readback, retry the mutation, or claim bank settlement.
_MANUAL_RECORD = "SELECT public.fr_v23_record($1,$2,$3,$4,$5,$6,$7,$8,$9) AS receipt_id"


async def _verify_manual_receipt_readback(conn, statement, args, ack):
    if statement not in (_MANUAL_RECORD, _FINANCIAL_REVIEW):
        return
    receipt_id = ack["receipt_id"] if statement == _MANUAL_RECORD else args[2]
    read_args = (args[0], args[1], receipt_id)
    receipt = await conn.fetchrow(_FINANCIAL_RECEIPT, *read_args)
    _check_financial_ack(_FINANCIAL_RECEIPT, read_args, receipt)
    if statement == _MANUAL_RECORD:
        # Idempotent record replay may return a receipt in a later state.
        # Its original contribution, amount, method and occurrence are immutable.
        expected = (args[3], args[4], args[5], args[6])
        actual = tuple(receipt[k] for k in ("contribution_id", "amount_cents", "method", "occurred"))
        if actual != expected:
            _financial_ack_denied()
    elif receipt["state"] != ack["state"]:
        _financial_ack_denied()


# M42914: bind the existing executor to the actual PostgreSQL session.
# This is an additional rejection boundary, not a release dependency override.
# A local connection shape or CI identity is never evidence of key custody.
def _executor_denied():
    raise HTTPException(503, "Executor transacional não autorizado.")


def _executor_binding(dsn, env):
    try:
        require_financial_dsn_shape(dsn, env)
        if env.get("DATABASE_URL") != dsn or any(
            env.get(k) != "OFF" for k in ("PIX_REAL", "PAGAMENTOS_REAIS", "ATIVACAO_REAL")
        ):
            _executor_denied()
        parsed = urlsplit(dsn)
        role, host, port, db = parsed.username, parsed.hostname, parsed.port, parsed.path[1:]
        target = (role, host, port, db)
        local = (env.get("ENVIRONMENT") == "homologation"
                 and env.get("FRCAIXINHA_TERMUX_LOCAL_API") == "1"
                 and env.get("GITHUB_ACTIONS") != "true"
                 and env.get("FRCAIXINHA_CI_ISOLATED") != "1"
                 and target == ("frc_ai_app", "127.0.0.1", 5433, "frcaixinha_aistudio_dev"))
        ci = (env.get("ENVIRONMENT") == "development"
              and env.get("GITHUB_ACTIONS") == "true"
              and env.get("FRCAIXINHA_CI_ISOLATED") == "1"
              and env.get("FRCAIXINHA_TERMUX_LOCAL_API") != "1"
              and target == ("frcaixinha_pg18_app", "127.0.0.1", 5432, "frcaixinha_ci"))
        if not (local or ci):
            _executor_denied()
        return role, db, port, local
    except (FinancialDSNBlocked, ValueError, TypeError, AttributeError):
        _executor_denied()


_EXECUTOR_IDENTITY = """SELECT current_user=session_user
    AND session_user::text=$1::text
    AND pg_catalog.current_database()::text=$2::text
    AND pg_catalog.inet_server_port()=$3::integer
    AND pg_catalog.inet_server_addr() IS NOT NULL
    AND pg_catalog.inet_client_addr() IS NOT NULL
    AND (NOT $4::boolean OR (
        pg_catalog.host(pg_catalog.inet_server_addr())='127.0.0.1'
        AND pg_catalog.host(pg_catalog.inet_client_addr())='127.0.0.1'))
    AND r.rolcanlogin AND NOT r.rolsuper AND NOT r.rolbypassrls
    AND NOT r.rolcreaterole AND NOT r.rolcreatedb AND NOT r.rolreplication
    AND NOT pg_catalog.pg_is_in_recovery()
    AND pg_catalog.current_setting('server_version_num')::int BETWEEN 180000 AND 189999
    FROM pg_catalog.pg_roles r WHERE r.rolname=current_user"""


async def require_v23_runtime_release():
    # M40840 / issue #5: CI success and a configured DSN are not release.
    # Only the existing isolated integration suite overrides this dependency
    # in-process. No environment switch or request can authorize it.
    raise HTTPException(503, "Integração V2.3 aguarda instalação e aceite da fronteira SQL.")


# These are the existing deployed read projections only. Mutations continue
# through require_v23_runtime_release and remain unavailable.
V23_READ_STATEMENTS = frozenset(
    statement for statement in PRODUCT_SQL
    if any(f"public.{signature.split('(', 1)[0]}(" in statement
           for signature in READ_EXECUTE)
)
V23_READ_STATEMENTS_SUCCESSOR = V23_READ_STATEMENTS | frozenset({R105C244_READ_SQL, R105C215_READ_SQL, R105C138_READ_SQL, R105C231_MEMBER_READ_SQL, R105C231_INTEGRITY_READ_SQL, "SELECT public.fr_v23_quota_directory($1,$2)::text AS payload", "SELECT public.fr_v23_own_contracts($1,$2)::text AS payload"})

_READ_SIGNATURE_BY_NAME = {
    signature.split("(", 1)[0]: tuple(item.strip() for item in signature.split("(", 1)[1][:-1].split(","))
    for signature in (*READ_EXECUTE, R105C138_READ_EXECUTE, *R105C174_READ_EXECUTE)
}
# R105C215: exact read-only obligation signature.
# Registration alone does not authorize catalog execution.
_READ_SIGNATURE_BY_NAME["fr_v23_member_obligations"] = (
    "text", "uuid", "integer", "uuid", "uuid",
)
_READ_SIGNATURE_BY_NAME["fr_v23_member_cycle_preview"] = ("text", "uuid", "integer", "uuid")
_READ_SIGNATURE_BY_NAME["fr_v23_financial_integrity_preview"] = ("text", "uuid", "integer")
_READ_SIGNATURE_BY_NAME["fr_v23_loan_directory"] = ("text", "uuid")
_READ_ARGUMENT_TYPES = {"text": str, "uuid": UUID, "integer": int, "date": date}
_READ_BOUND_SIGNATURES = {
    "SELECT public.fr_v23_form_options($1,$2,NULL::uuid,'DOCUMENT',$3)::text AS payload": ("text", "uuid", "integer"),
}


def _ci_read_diagnostic(stage, exc=None):
    """Emit only a stage and exception class/SQLSTATE in isolated CI logs."""
    if os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("FRCAIXINHA_CI_ISOLATED") != "1":
        return
    code = getattr(exc, "sqlstate", None) if exc is not None else None
    kind = type(exc).__name__ if exc is not None else None
    reason = getattr(exc, "args", (None,))[0] if exc is not None and getattr(exc, "args", ()) else None
    if type(reason) is not str or re.fullmatch(r"V23_READ_[A-Z_]+", reason) is None:
        reason = None
    print(f"R105C127_READ_STAGE={{\"stage\":\"{stage}\",\"exception\":{kind!r},\"sqlstate\":{code!r},\"reason\":{reason!r}}}", flush=True)

def _valid_call_shape(statement, args, *, read_only):
    """Validate count and scalar structure before indexing any argument."""
    expected = PRODUCT_SQL.get(statement) if type(statement) is str else None
    if statement == R105C244_READ_SQL:
        if not read_only:
            return False
        expected = 2
    if read_only and statement == R105C138_READ_SQL:
        expected = 3
    if statement == R105C215_READ_SQL:
        if not read_only:
            return False
        expected = 5
    if statement == R105C231_MEMBER_READ_SQL:
        if not read_only:
            return False
        expected = 4
    if statement == R105C231_INTEGRITY_READ_SQL:
        if not read_only:
            return False
        expected = 3
    if expected is None or len(args) != expected or expected < 2:
        return False
    token, tenant = args[0], args[1]
    if type(token) is not str or not 32 <= len(token) <= 512:
        return False
    if not isinstance(tenant, UUID) or tenant.int == 0:
        return False
    if not read_only:
        return all(value is None or type(value) in (str, int, bool, float, Decimal, date, datetime, UUID) for value in args)
    match = re.search(r"public\.(fr_v23_[a-z_]+)\(", statement)
    signature = _READ_SIGNATURE_BY_NAME.get(match.group(1)) if match else None
    signature = _READ_BOUND_SIGNATURES.get(statement, signature)
    if signature is None or len(signature) != len(args):
        return False
    if statement in (R105C215_READ_SQL, R105C231_MEMBER_READ_SQL, R105C231_INTEGRITY_READ_SQL):
        year_index = 2
        if type(args[year_index]) is not int or not 2020 <= args[year_index] <= 2100:
            return False
    for index, (type_name, value) in enumerate(zip(signature, args)):
        if ((statement == R105C215_READ_SQL and index in (3, 4) or
             statement == R105C231_MEMBER_READ_SQL and index == 3) and value is None):
            continue
        if (type_name == "uuid" and value is None and index == 2
                and ("form_options" in statement or "member_loan_simulation_inputs" in statement)):
            continue
        expected_type = _READ_ARGUMENT_TYPES.get(type_name)
        if expected_type is None:
            return False
        if expected_type is int and type(value) is not int:
            return False
        if expected_type is date and type(value) is not date:
            return False
        if expected_type is UUID and (not isinstance(value, UUID) or value.int == 0):
            return False
        if expected_type not in (int, date, UUID) and type(value) is not expected_type:
            return False
    return True


def _read_executor_binding(dsn, env):
    """Bind either the authoritative staging target or one exact disposable PG18 CI target."""
    from .runtime_role_boundary import RuntimeRoleBlocked, scope

    try:
        if (type(dsn) is not str or env.get("DATABASE_URL") != dsn
                or any(env.get(k) != "OFF" for k in
                       ("PIX_REAL", "PAGAMENTOS_REAIS", "ATIVACAO_REAL"))):
            _executor_denied()
        parsed = urlsplit(dsn)
        target = (parsed.username, parsed.hostname, parsed.port, parsed.path[1:])
        ci = (env.get("ENVIRONMENT") == "development"
              and env.get("GITHUB_ACTIONS") == "true"
              and env.get("FRCAIXINHA_CI_ISOLATED") == "1"
              and env.get("FRCAIXINHA_TERMUX_LOCAL_API") != "1"
              and target == ("frcaixinha_pg18_app", "127.0.0.1", 5432, "frcaixinha_ci"))
        if ci:
            return dsn
        local = (env.get("ENVIRONMENT") in ("homologation", "homologacao", "staging")
                 and env.get("GITHUB_ACTIONS") != "true"
                 and env.get("FRCAIXINHA_CI_ISOLATED") != "1"
                 and target == ("frc_ai_app", "127.0.0.1", 5433, "frcaixinha_aistudio_dev"))
        if not local:
            _executor_denied()
        scope(dsn, "frc_ai_app", env)
        return dsn
    except (RuntimeRoleBlocked, ValueError, TypeError, AttributeError):
        _executor_denied()

_READ_EXECUTOR_IDENTITY = """SELECT current_user=session_user
    AND session_user::text=$1::text
    AND pg_catalog.current_database()::text=$2::text
    AND pg_catalog.inet_server_port()=$3::integer
    AND pg_catalog.host(pg_catalog.inet_server_addr())='127.0.0.1'
    AND pg_catalog.host(pg_catalog.inet_client_addr())='127.0.0.1'
    AND r.rolcanlogin AND NOT r.rolsuper AND NOT r.rolbypassrls
    AND NOT r.rolcreaterole AND NOT r.rolcreatedb AND NOT r.rolreplication
    AND NOT pg_catalog.pg_is_in_recovery()
    AND pg_catalog.current_setting('server_version_num')::int BETWEEN 180000 AND 189999
    FROM pg_catalog.pg_roles r WHERE r.rolname=current_user"""

# Docker CI uses a private bridge address; it must remain non-null and bound
# to the exact CI DSN, while loopback remains mandatory for the Oracle binding.
_READ_EXECUTOR_IDENTITY_CI = _READ_EXECUTOR_IDENTITY.replace(
    "    AND pg_catalog.host(pg_catalog.inet_server_addr())='127.0.0.1'\n"
    "    AND pg_catalog.host(pg_catalog.inet_client_addr())='127.0.0.1'\n",
    "    AND pg_catalog.inet_server_addr() IS NOT NULL\n"
    "    AND pg_catalog.inet_client_addr() IS NOT NULL\n",
)


# R105C345: deployment-selected READ compatibility, not write authorization.
# Default preserves every historical profile; the two opt-in values are
# restricted to the existing staging consultation perimeter and exact DSN.
_READ_PROFILE_KEY = "FRFINANCE_V23_READ_EXECUTE_PROFILE"


def _staging_read_profile(dsn, env):
    value = env.get(_READ_PROFILE_KEY)
    if value is None:
        return "LEGACY"
    if value not in ("R105C342_TRANSITION", "R105C342_SUCCESSOR"):
        _executor_denied()
    from .member_readonly_pilot import pilot_configured
    if (env.get("ENVIRONMENT") != "staging"
            or env.get("FRCAIXINHA_TERMUX_LOCAL_API") == "1"
            or env.get("GITHUB_ACTIONS") == "true"
            or env.get("FRCAIXINHA_CI_ISOLATED") == "1"
            or not pilot_configured(env)):
        _executor_denied()
    _read_executor_binding(dsn, env)
    return value


class V23ReadTransaction:
    """Single existing SQL read projection in a pinned read-only PG18 transaction."""

    def __init__(self):
        self._used = False

    async def fetchrow(self, statement, *args):
        if (self._used or type(statement) is not str
                or statement not in V23_READ_STATEMENTS_SUCCESSOR
                or not _valid_call_shape(statement, args, read_only=True)):
            _ci_read_diagnostic("shape")
            raise HTTPException(503, "Authenticated read not registered.")
        self._used = True
        try:
            dsn = settings.DATABASE_URL
            try:
                env = dict(os.environ)
                binding = _read_executor_binding(dsn, env)
                profile = _staging_read_profile(dsn, env)
            except Exception as exc:
                _ci_read_diagnostic("binding", exc)
                raise
            ci_catalog = (env.get("GITHUB_ACTIONS") == "true"
                          and env.get("FRCAIXINHA_CI_ISOLATED") == "1")
            pool = await get_db_pool()
            async with pool.acquire() as conn:
                async with conn.transaction(isolation="serializable", readonly=True, deferrable=True):
                    parsed = urlsplit(binding)
                    identity_args = (parsed.username, parsed.path[1:], parsed.port)
                    identity_sql = _READ_EXECUTOR_IDENTITY_CI if ci_catalog else _READ_EXECUTOR_IDENTITY
                    try:
                        current_env = dict(os.environ)
                        identity_ok = (_read_executor_binding(settings.DATABASE_URL, current_env) == binding
                                       and _staging_read_profile(settings.DATABASE_URL, current_env) == profile
                                       and await conn.fetchval(identity_sql, *identity_args) is True)
                    except Exception as exc:
                        _ci_read_diagnostic("identity", exc)
                        raise
                    if not identity_ok:
                        _ci_read_diagnostic("identity_false")
                        _executor_denied()
                    try:
                        profile_kwargs = {}
                        if profile == "R105C342_TRANSITION":
                            profile_kwargs["manual_transition"] = True
                        elif profile == "R105C342_SUCCESSOR":
                            profile_kwargs["manual_successor"] = True
                        await verify_v23_read_catalog(
                            conn,
                            owner_name=("frcaixinha_pg18_v23_owner_ci" if ci_catalog else "frc_ai_v23_owner"),
                            relation_owner=("postgres" if ci_catalog else "frc_ai_owner"),
                            disposable_ci=ci_catalog,
                            require_obligations=(statement == R105C215_READ_SQL or profile != "LEGACY"),
                            **profile_kwargs,
                        )
                        current_env = dict(os.environ)
                        if (_read_executor_binding(settings.DATABASE_URL, current_env) != binding
                                or _staging_read_profile(settings.DATABASE_URL, current_env) != profile):
                            _executor_denied()
                    except Exception as exc:
                        _ci_read_diagnostic("attestation", exc)
                        raise
                    try:
                        row = await conn.fetchrow(statement, *args)
                    except Exception as exc:
                        _ci_read_diagnostic("sql", exc)
                        raise
                    if row is None:
                        _ci_read_diagnostic("empty_readback")
                        raise HTTPException(503, "Authenticated read unavailable.")
                    if statement == _FINANCIAL_RECEIPT:
                        _check_financial_ack(statement, args, row)
                return row
        except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, TimeoutError):
            raise
        except HTTPException:
            raise
        except (RuntimeError, ValueError, TypeError, AttributeError) as exc:
            _ci_read_diagnostic("readback_or_runtime", exc)
            raise HTTPException(503, "Authenticated read unavailable.") from None

class V23Transaction:
    """Request-scoped executor; all arguments are bound by the existing routes."""

    def __init__(self):
        self._used = False

    async def fetchrow(self, statement, *args):
        if self._used:
            raise HTTPException(503, "Resultado transacional não confirmado.")
        self._used = True
        if (type(statement) is not str or statement not in PRODUCT_SQL
                or not _valid_call_shape(statement, args, read_only=False)):
            raise HTTPException(503, "Operação transacional não registrada.")
        try:
            try:
                binding = _executor_binding(settings.DATABASE_URL, dict(os.environ))
            except Exception as exc:
                _ci_read_diagnostic("transaction_binding", exc)
                raise
            pool = await get_db_pool()
            async with pool.acquire() as conn:
                async with conn.transaction(isolation="read_committed"):
                    # Validate the authenticated SQL identity before the product
                    # call, inside the exact transaction and without SET ROLE.
                    try:
                        identity_ok = (_executor_binding(settings.DATABASE_URL, dict(os.environ)) == binding
                                       and await conn.fetchval(_EXECUTOR_IDENTITY, *binding) is True)
                    except Exception as exc:
                        _ci_read_diagnostic("transaction_identity", exc)
                        raise
                    if not identity_ok:
                        _ci_read_diagnostic("transaction_identity_false")
                        _executor_denied()
                    try:
                        row = await conn.fetchrow(statement, *args)
                    except Exception as exc:
                        _ci_read_diagnostic("transaction_sql", exc)
                        raise
                    try:
                        _check_financial_ack(statement, args, row)
                        await _verify_manual_receipt_readback(conn, statement, args, row)
                    except Exception as exc:
                        _ci_read_diagnostic("transaction_ack", exc)
                        raise
                # asyncpg commits here, before response serialization.
                return row
        except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, TimeoutError):
            # The router maps SQLSTATE; an unknown outcome must never be retried.
            raise
        except RuntimeError:
            raise HTTPException(503, "Integração transacional indisponível.") from None


async def _execute_attested_oracle_manual_call(connection, statement, *args):
    """Prepared same-transaction path, with an independently denied release.

    The Oracle adapter must obtain separate authorization before calling.
    Catalog and acknowledgement checks share the caller's transaction. This
    helper cannot create a pool, change identity, commit, or retry a request.
    """
    from .v23_manual_boundary import (
        valid_manual_call, attest_oracle_manual_successor, require_manual_receipt_runtime_release,
    )
    if not valid_manual_call(statement, args):
        _executor_denied()
    await require_manual_receipt_runtime_release()
    await attest_oracle_manual_successor(connection)
    await verify_v23_read_catalog(
        connection, owner_name="frc_ai_v23_owner",
        relation_owner="frc_ai_owner", disposable_ci=False,
        require_obligations=True, manual_successor=True,
    )
    row = await connection.fetchrow(statement, *args)
    _check_financial_ack(statement, args, row)
    await _verify_manual_receipt_readback(connection, statement, args, row)
    return row


def _manual_oracle_binding(dsn, env):
    """Bind only the explicit 24-EXECUTE staging read profile, not a release."""
    from .runtime_role_boundary import scope, RuntimeRoleBlocked
    try:
        if _staging_read_profile(dsn, env) != "R105C342_SUCCESSOR":
            _executor_denied()
        return scope(dsn, "frc_ai_app", env)
    except RuntimeRoleBlocked:
        _executor_denied()


class OracleManualReceiptTransaction:
    """Dormant staging adapter: one allowed call on the original pool.

    The independent root-custodied permit and shared maintenance lock
    are checked immediately before commit; the lock spans commit. No retry on serialization errors
    or ambiguous commit. No role switch or custom session-context GUC.
    """
    def __init__(self):
        self._used = False

    async def fetchrow(self, statement, *args):
        from .v23_manual_boundary import (
            valid_manual_call, require_manual_receipt_runtime_release, RECORD,
        )
        from .v23_manual_release import hold_manual_release
        from .runtime_role_boundary import verify as verify_runtime_role
        if self._used:
            _executor_denied()
        self._used = True
        if not valid_manual_call(statement, args):
            _executor_denied()
        # Even a direct invocation or an HTTP dependency override must pass
        # the independent gate before acquiring the existing pool.
        permit = await require_manual_receipt_runtime_release()
        try:
            dsn = settings.DATABASE_URL
            env = dict(os.environ)
            binding = _manual_oracle_binding(dsn, env)
            tenant, action = args[1], "RECORD" if statement == RECORD else args[3]
            with hold_manual_release(env, tenant=tenant, action=action, expected=permit) as lease:
                pool = await get_db_pool()
                async with pool.acquire() as conn:
                    async with conn.transaction(isolation="repeatable_read", readonly=False):
                        if (settings.DATABASE_URL != dsn or
                                _manual_oracle_binding(dsn, dict(os.environ)) != binding):
                            _executor_denied()
                        await conn.execute("SET LOCAL search_path=pg_catalog, pg_temp")
                        await conn.execute("SET LOCAL lock_timeout='5s'")
                        await conn.execute("SET LOCAL statement_timeout='25s'")
                        await verify_runtime_role(conn, binding)
                        row = await _execute_attested_oracle_manual_call(conn, statement, *args)
                        # Recheck the identical scope and permit before commit;
                        # release the host lock only after transaction exit.
                        current_env = dict(os.environ)
                        if (settings.DATABASE_URL != dsn or
                                _manual_oracle_binding(dsn, current_env) != binding):
                            _executor_denied()
                        if await require_manual_receipt_runtime_release() != permit:
                            _executor_denied()
                        lease.recheck(current_env, tenant, action)
                    return row
        except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, TimeoutError):
            raise  # Router maps SQLSTATE. No automatic retry.
        except HTTPException:
            raise
        except (RuntimeError, ValueError, TypeError, AttributeError):
            raise HTTPException(503, "Integração manual indisponível.") from None
