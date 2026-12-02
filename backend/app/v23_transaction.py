"""V2.3 execution in the original FastAPI / original financial pool.

One stored-function call per HTTP operation, committed before returning data.
No legacy custom-GUC context, separate pool, database, startup task or retry.
The release dependency is deliberately denied until the authoritative schema,
executor privileges and custody have been independently accepted.
"""
from datetime import date
from uuid import UUID
import asyncpg
from fastapi import HTTPException
from .database import get_db_pool
from .v23_sql_contract import PRODUCT_SQL


# M42854: acknowledgements of the existing financial functions must be
# checked INSIDE the transaction. A malformed result is not a committed
# receipt. The SQL function remains responsible for authorization, locking,
# evidence, idempotency, accounting and all persistent state.
_FINANCIAL_IDS = {
    "SELECT public.fr_v23_record($1,$2,$3,$4,$5,$6,$7,$8,$9) AS receipt_id": "receipt_id",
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
_FINANCIAL_STATEMENTS = frozenset((*_FINANCIAL_IDS, _FINANCIAL_ADMISSION,
                                   _FINANCIAL_REVIEW, _FINANCIAL_RECEIPT))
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


async def require_v23_runtime_release():
    # M40840 / issue #5: CI success and a configured DSN are not release.
    # Only the existing isolated integration suite overrides this dependency
    # in-process. No environment switch or request can authorize it.
    raise HTTPException(503, "Integração V2.3 aguarda instalação e aceite da fronteira SQL.")


class V23Transaction:
    """Request-scoped executor; all arguments are bound by the existing routes."""

    def __init__(self):
        self._used = False

    async def fetchrow(self, statement, *args):
        if self._used:
            raise HTTPException(503, "Resultado transacional não confirmado.")
        self._used = True
        if (type(statement) is not str or statement not in PRODUCT_SQL
                or len(args) != PRODUCT_SQL[statement]
                or type(args[0]) is not str or not 32 <= len(args[0]) <= 512
                or not isinstance(args[1], UUID) or args[1].int == 0):
            raise HTTPException(503, "Operação transacional não registrada.")
        try:
            pool = await get_db_pool()
            async with pool.acquire() as conn:
                async with conn.transaction(isolation="read_committed"):
                    # Do not use a DBA, inherited superuser or switched role.
                    if await conn.fetchval("""SELECT current_user=session_user
                        AND NOT r.rolsuper AND NOT r.rolbypassrls
                        AND NOT r.rolcreaterole AND NOT r.rolcreatedb
                        AND current_setting('server_version_num')::int
                            BETWEEN 180000 AND 189999
                        FROM pg_catalog.pg_roles r WHERE r.rolname=current_user""") is not True:
                        raise HTTPException(503, "Executor transacional não autorizado.")
                    row = await conn.fetchrow(statement, *args)
                    _check_financial_ack(statement, args, row)
                # asyncpg commits here, before response serialization.
                return row
        except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, TimeoutError):
            # The router maps SQLSTATE; an unknown outcome must never be retried.
            raise
        except RuntimeError:
            raise HTTPException(503, "Integração transacional indisponível.") from None
