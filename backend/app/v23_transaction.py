"""V2.3 execution in the original FastAPI / original financial pool.

One stored-function call per HTTP operation, committed before returning data.
No legacy custom-GUC context, separate pool, database, startup task or retry.
The release dependency is deliberately denied until the authoritative schema,
executor privileges and custody have been independently accepted.
"""
from uuid import UUID
import asyncpg
from fastapi import HTTPException
from .database import get_db_pool
from .v23_sql_contract import PRODUCT_SQL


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
                # asyncpg commits here, before response serialization.
                return row
        except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, TimeoutError):
            # The router maps SQLSTATE; an unknown outcome must never be retried.
            raise
        except RuntimeError:
            raise HTTPException(503, "Integração transacional indisponível.") from None
