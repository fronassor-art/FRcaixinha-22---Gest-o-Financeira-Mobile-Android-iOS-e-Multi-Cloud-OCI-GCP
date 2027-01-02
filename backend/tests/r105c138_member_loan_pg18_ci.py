"""Run only against the disposable PG18 CI catalog after R105C138 candidate SQL.

No Oracle DSN is accepted. Synthetic rows are removed from the disposable
database on exit; this script never calls a payment provider.
"""
import asyncio
from datetime import date
from decimal import Decimal
from hashlib import sha256
import os
from uuid import uuid4

import asyncpg
import httpx
from app.config import settings
from app.main import app as api_app
from app.member_read_contracts import CONTRACT_SQL
from app.v23_transaction import V23ReadTransaction


EXPECTED = {
    "GITHUB_ACTIONS": "true", "FRCAIXINHA_CI_ISOLATED": "1",
    "PGHOST": "127.0.0.1", "PGPORT": "5432", "PGUSER": "postgres",
    "PGDATABASE": "frcaixinha_ci", "FRCAIXINHA_TEST_AUTH": "1",
    "PIX_REAL": "OFF",
    "PAGAMENTOS_REAIS": "OFF", "ATIVACAO_REAL": "OFF",
}


async def denied(connection, token, tenant, cycle):
    try:
        async with connection.transaction(readonly=True):
            await connection.fetchrow(
                "SELECT * FROM public.fr_v23_member_loan_simulation_inputs($1,$2,$3)",
                token, tenant, cycle,
            )
    except asyncpg.InsufficientPrivilegeError:
        return
    raise AssertionError("R105C138_UNAUTHORIZED_READ_ACCEPTED")


async def main():
    if any(os.getenv(key) != value for key, value in EXPECTED.items()):
        raise RuntimeError("R105C138_DISPOSABLE_PG18_ONLY")
    owner = await asyncpg.connect(host="127.0.0.1", port=5432,
                                  database="frcaixinha_ci", user="postgres")
    app = None
    ids = {}
    try:
        identity = await owner.fetchrow(
            "SELECT current_database() AS db, current_user AS role, "
            "inet_server_port() AS port, "
            "current_setting('server_version_num')::int AS version"
        )
        if (identity["db"], identity["role"], identity["port"]) != (
                "frcaixinha_ci", "postgres", 5432) or not 180000 <= identity["version"] < 190000:
            raise RuntimeError("R105C138_WRONG_DATABASE")
        if not await owner.fetchval(
            "SELECT EXISTS (SELECT 1 FROM pg_proc WHERE oid="
            "'public.fr_v23_member_loan_simulation_inputs(text,uuid,uuid)'::regprocedure)"
        ):
            raise RuntimeError("R105C138_CONTRACT_NOT_INSTALLED")

        users = [uuid4() for _ in range(4)]
        tenants = [uuid4(), uuid4()]
        cycles = [uuid4(), uuid4()]
        tokens = [uuid4().hex + uuid4().hex for _ in range(2)]
        admin_tokens = [uuid4().hex + uuid4().hex for _ in range(2)]
        ids = {"users": users, "tenants": tenants, "cycles": cycles}
        for i, user in enumerate(users):
            await owner.execute(
                "INSERT INTO public.users(id,email,full_name,cpf,phone,status) "
                "VALUES($1,$2,'CI R105C138',$3,'+550000000000','ACTIVE')",
                user, f"ci-r105c138-{user}@example.invalid", user.hex[:14],
            )
        for index, tenant in enumerate(tenants):
            admin, member = users[index * 2:index * 2 + 2]
            await owner.execute(
                "INSERT INTO public.tenants(id,display_name,contracting_party_id,admin_user_id,status) "
                "VALUES($1,'CI R105C138',$2,$3,'ATIVO')",
                tenant, str(tenant), admin,
            )
            for user, role in ((admin, "TENANT_ADMIN"), (member, "TENANT_MEMBER")):
                await owner.execute(
                    "INSERT INTO public.memberships(tenant_id,user_id,role,status,joined_at) "
                    "VALUES($1,$2,$3,'ATIVA','2026-12-10')",
                    tenant, user, role,
                )
            await owner.execute(
                "INSERT INTO public.cycles(id,tenant_id,year,start_date,end_date,settlement_date,status) "
                "VALUES($1,$2,2027,'2027-01-01','2027-12-31','2027-12-31','ABERTO')",
                cycles[index], tenant,
            )
            await owner.execute(
                "INSERT INTO public.policies(tenant_id,cycle_id,version,monthly_interest_rate,"
                "max_installments,contribution_per_quota,status) "
                "VALUES($1,$2,1,0.15,3,150.00,'ACTIVE')",
                tenant, cycles[index],
            )
            await owner.execute(
                "INSERT INTO public.sessions(token_hash,user_id,active_role,active_tenant_id,expires_at) "
                "VALUES($1,$2,'TENANT_MEMBER',$3,now()+interval '30 minutes')",
                sha256(tokens[index].encode()).hexdigest(), member, tenant,
            )
            await owner.execute(
                "INSERT INTO public.sessions(token_hash,user_id,active_role,active_tenant_id,expires_at) "
                "VALUES($1,$2,'TENANT_ADMIN',$3,now()+interval '30 minutes')",
                sha256(admin_tokens[index].encode()).hexdigest(), admin, tenant,
            )

        app = await asyncpg.connect(host="127.0.0.1", port=5432,
                                    database="frcaixinha_ci", user="frcaixinha_pg18_app")
        async with app.transaction(readonly=True):
            assert await app.fetchval("SELECT current_user") == "frcaixinha_pg18_app"
            row = await app.fetchrow(
                "SELECT * FROM public.fr_v23_member_loan_simulation_inputs($1,$2,$3)",
                tokens[0], tenants[0], cycles[0],
            )
            assert row["cycle_id"] == cycles[0]
            assert row["monthly_interest_rate"] == Decimal("0.15")
            assert row["max_installments"] == 3
            assert row["start_date"] == date(2027, 1, 1)
            assert row["end_date"] == date(2027, 12, 31)
        # Exercise the original attested READ ONLY pool, not only raw SQL.
        readback = await V23ReadTransaction().fetchrow(
            CONTRACT_SQL, tokens[0], tenants[0], cycles[0],
        )
        assert readback["cycle_id"] == cycles[0]
        assert readback["monthly_interest_rate"] == Decimal("0.15")
        implicit_cycle = await V23ReadTransaction().fetchrow(
            CONTRACT_SQL, tokens[0], tenants[0], None,
        )
        assert implicit_cycle["cycle_id"] == cycles[0]
        try:
            await V23ReadTransaction().fetchrow(
                CONTRACT_SQL, tokens[0], tenants[1], cycles[1],
            )
        except asyncpg.InsufficientPrivilegeError:
            pass
        else:
            raise AssertionError("R105C138_V23_CROSS_TENANT_ACCEPTED")
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api_app),
                                     base_url="http://ci.invalid") as client:
            url = f"{settings.API_V1_STR}/tenants/{tenants[0]}/loans/simulate"
            payload = {"principal": "500.00", "term_months": 3,
                       "cycle_id": str(cycles[0])}
            response = await client.post(
                url, json=payload, headers={"Authorization": "Bearer " + tokens[0]},
            )
            assert response.status_code == 200, ("own_simulation", response.status_code)
            assert response.json()["cycle_id"] == str(cycles[0])
            automatic = await client.post(
                url, json={"principal": "500.00", "term_months": 3},
                headers={"Authorization": "Bearer " + tokens[0]},
            )
            assert automatic.status_code == 200
            assert automatic.json()["cycle_id"] == str(cycles[0])
            admin_response = await client.post(
                url, json=payload,
                headers={"Authorization": "Bearer " + admin_tokens[0]},
            )
            assert admin_response.status_code == 200
            wrong = await client.post(
                f"{settings.API_V1_STR}/tenants/{tenants[1]}/loans/simulate",
                json=payload, headers={"Authorization": "Bearer " + tokens[0]},
            )
            assert wrong.status_code == 403
        await denied(app, tokens[0], tenants[1], cycles[1])
        await denied(app, "x" * 64, tenants[0], cycles[0])
        await denied(app, tokens[0], tenants[0], cycles[1])
        try:
            async with app.transaction(readonly=True):
                await app.fetchval("SELECT count(*) FROM public.policies")
        except asyncpg.InsufficientPrivilegeError:
            pass
        else:
            raise AssertionError("R105C138_DIRECT_POLICY_READ_ACCEPTED")
        await owner.execute(
            "UPDATE public.sessions SET revoked_at=now() WHERE token_hash=$1",
            sha256(tokens[0].encode()).hexdigest(),
        )
        await denied(app, tokens[0], tenants[0], cycles[0])
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api_app),
                                     base_url="http://ci.invalid") as client:
            revoked = await client.post(
                f"{settings.API_V1_STR}/tenants/{tenants[0]}/loans/simulate",
                json={"principal": "500.00", "term_months": 3},
                headers={"Authorization": "Bearer " + tokens[0]},
            )
            assert revoked.status_code == 401
        print("R105C138_PG18_READ_ONLY_AUTH_ISOLATION=PASS")
    finally:
        if app is not None:
            await app.close()
        # The whole cluster is disposable, but leave no synthetic rows even
        # when a test fails. Reverse FK order; preserve the original failure.
        if ids:
            for table, key, values in (
                ("sessions", "active_tenant_id", ids["tenants"]),
                ("policies", "cycle_id", ids["cycles"]),
                ("cycles", "id", ids["cycles"]),
                ("memberships", "tenant_id", ids["tenants"]),
                ("tenants", "id", ids["tenants"]),
                ("users", "id", ids["users"]),
            ):
                await owner.execute(
                    f"DELETE FROM public.{table} WHERE {key}=ANY($1::uuid[])", values,
                )
        await owner.close()


if __name__ == "__main__":
    asyncio.run(main())
