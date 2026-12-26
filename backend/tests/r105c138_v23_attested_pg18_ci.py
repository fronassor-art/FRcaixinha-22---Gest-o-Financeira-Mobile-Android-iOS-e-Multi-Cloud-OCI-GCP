"""Attest the R105C138 successor catalog on disposable PostgreSQL 18 only."""
import asyncio
import os

import asyncpg

from app.v23_read_boundary import (
    READ_EXECUTE, R105C138_READ_EXECUTE, R105C138_READ_RELATIONS, DASHBOARD_SIGNATURE,
    _RELATION_ATTESTATION_SQL, v23_relation_diagnostics,
    V23ReadAttestationError, verify_v23_read_catalog,
)


EXPECTED = {
    "GITHUB_ACTIONS": "true", "FRCAIXINHA_CI_ISOLATED": "1",
    "PGHOST": "127.0.0.1", "PGPORT": "5432", "PGUSER": "postgres",
    "PGDATABASE": "frcaixinha_ci", "PIX_REAL": "OFF",
    "PAGAMENTOS_REAIS": "OFF", "ATIVACAO_REAL": "OFF",
}


async def main():
    if any(os.getenv(key) != value for key, value in EXPECTED.items()):
        raise RuntimeError("R105C138_DISPOSABLE_PG18_ONLY")
    owner = await asyncpg.connect(host="127.0.0.1", port=5432,
                                  database="frcaixinha_ci", user="postgres")
    app = None
    try:
        identity = await owner.fetchrow(
            "SELECT current_database() AS db,current_user AS role,"
            "inet_server_port() AS port,current_setting('server_version_num')::int AS version"
        )
        if (identity["db"], identity["role"], identity["port"]) != (
                "frcaixinha_ci", "postgres", 5432) or not 180000 <= identity["version"] < 190000:
            raise RuntimeError("R105C138_WRONG_DATABASE")
        rows = await owner.fetch(
            "SELECT p.proname AS name,pg_catalog.oidvectortypes(p.proargtypes) AS args,"
            "pg_catalog.format('public.%I(%s)',p.proname,"
            "pg_catalog.oidvectortypes(p.proargtypes)) AS full_signature,"
            "pg_catalog.has_function_privilege('frcaixinha_pg18_app',p.oid,'EXECUTE') AS allowed "
            "FROM pg_catalog.pg_proc p JOIN pg_catalog.pg_namespace n ON n.oid=p.pronamespace "
            "WHERE n.nspname='public' AND p.proname LIKE 'fr_v23_%'"
        )
        assert len(rows) == 50
        # This rehearsal runs after C173/C174 rollback; their reads are optional in other profiles.
        allowed = (READ_EXECUTE - {DASHBOARD_SIGNATURE}) | {R105C138_READ_EXECUTE}
        def signature(row):
            return row["name"] + "(" + row["args"].replace(", ", ",") + ")"
        assert {signature(row) for row in rows if signature(row) in allowed} == allowed
        removed = [row["full_signature"] for row in rows
                   if row["allowed"] and signature(row) not in allowed]
        assert len(removed) in (0, 11)  # Fresh fixture or idempotent local rerun.
        if removed:
            await owner.execute(
                "REVOKE EXECUTE ON FUNCTION " + ",".join(removed) + " FROM frcaixinha_pg18_app"
            )
        app = await asyncpg.connect(host="127.0.0.1", port=5432,
                                    database="frcaixinha_ci", user="frcaixinha_pg18_app")
        async with app.transaction(readonly=True):
            try:
                await verify_v23_read_catalog(
                    app, owner_name="frcaixinha_pg18_v23_owner_ci",
                    relation_owner="postgres", disposable_ci=True,
                )
            except V23ReadAttestationError:
                relations = await app.fetch(
                    _RELATION_ATTESTATION_SQL, sorted(R105C138_READ_RELATIONS),
                    "frcaixinha_pg18_v23_owner_ci",
                )
                print("R105C138_RELATION_DIAGNOSTIC=", v23_relation_diagnostics(
                    relations, R105C138_READ_RELATIONS, relation_owner="postgres",
                    expected_relations=R105C138_READ_RELATIONS,
                ))
                raise
        print("R105C138_PG18_V23_SUCCESSOR_ATTESTATION=PASS")
    finally:
        if app is not None:
            await app.close()
        await owner.close()


if __name__ == "__main__":
    asyncio.run(main())
