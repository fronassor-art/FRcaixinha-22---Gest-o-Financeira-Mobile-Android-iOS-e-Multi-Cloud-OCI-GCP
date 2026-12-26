from uuid import UUID
from datetime import date
import json

import httpx
import pytest
from fastapi import FastAPI

from app.dependencies import (
    AuthenticatedSession, get_current_session,
)
from app.routers.member_obligations import router
from app.v23_transaction import V23ReadTransaction
from app.v23_member_obligations_read import STATEMENT

T, U, C, M, P = (UUID(int=n) for n in range(1, 6))
TOKEN = "a" * 64
BASE = f"/tenants/{T}/cycles/2027/member-obligations"


def application(role, tenant=T):
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_current_session] = lambda: (
        AuthenticatedSession(
            str(U), role, str(tenant),
            "synthetic@example.invalid", "CI USER", False,
        )
    )
    return app


def projection(role):
    return {
        "source": "POSTGRESQL_RLS",
        "tenant_id": str(T),
        "user_id": str(U),
        "role": role,
        "cycle_id": str(C),
        "membership_id": str(M),
        "year": 2027,
        "cycle_start": "2027-01-01",
        "cycle_end": "2027-12-31",
        "contributions": [{
            "id": str(P),
            "tenant_id": str(T),
            "cycle_id": str(C),
            "membership_id": str(M),
            "competence": "2027-01",
            "due_date": "2027-01-10",
            "amount_due": "150.00",
            "amount_paid": "75.00",
            "payment_status": "PARCIAL",
        }],
        "loans": [],
        "installments": [],
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("role,path,member", [
    ("TENANT_MEMBER", "/me", None),
    ("TENANT_ADMIN", f"/members/{M}", M),
])
async def test_http_authenticated_projection(
    monkeypatch, role, path, member,
):
    calls = []

    async def fetchrow(self, statement, *args):
        calls.append((statement, args))
        return {"payload": json.dumps(projection(role))}

    monkeypatch.setattr(V23ReadTransaction, "fetchrow", fetchrow)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=application(role)),
        base_url="http://test",
    ) as client:
        response = await client.get(
            BASE + path,
            params={
                "as_of": "2027-01-11",
                "cycle_id": str(C),
            },
            headers={"Authorization": "Bearer " + TOKEN},
        )

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    assert calls == [(STATEMENT, (TOKEN, T, 2027, C, member))]
    data = response.json()
    assert data["membership_id"] == str(M)
    assert data["registered_now_open_cents"] == 7500
    assert data["bank_reconciled"] is False
    assert data["payout_authorized"] is False
    assert data["profit_eligible"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize("role,path,tenant", [
    ("TENANT_MEMBER", f"/members/{M}", T),
    ("TENANT_ADMIN", "/me", T),
    ("MASTER", "/me", T),
    ("TENANT_MEMBER", "/me", UUID(int=99)),
])
async def test_http_scope_denied_before_sql(
    monkeypatch, role, path, tenant,
):
    async def forbidden(*args):
        raise AssertionError("SQL must not execute")

    monkeypatch.setattr(V23ReadTransaction, "fetchrow", forbidden)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(
            app=application(role, tenant)
        ),
        base_url="http://test",
    ) as client:
        response = await client.get(
            BASE + path,
            headers={"Authorization": "Bearer " + TOKEN},
        )

    assert response.status_code == 403
    assert response.headers["Cache-Control"] == "no-store"


@pytest.mark.asyncio
@pytest.mark.parametrize("error,status", [
    ("CYCLE_NOT_FOUND", 404),
    ("MEMBER_NOT_FOUND", 404),
    ("AMBIGUOUS_CYCLE", 409),
])
async def test_http_projection_errors(monkeypatch, error, status):
    async def fetchrow(*args):
        return {"payload": json.dumps({"error": error})}

    monkeypatch.setattr(V23ReadTransaction, "fetchrow", fetchrow)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(
            app=application("TENANT_MEMBER")
        ),
        base_url="http://test",
    ) as client:
        response = await client.get(
            BASE + "/me",
            headers={"Authorization": "Bearer " + TOKEN},
        )

    assert response.status_code == status
    assert response.headers["Cache-Control"] == "no-store"


@pytest.mark.asyncio
async def test_missing_bearer_denied(monkeypatch):
    async def forbidden(*args):
        raise AssertionError("SQL must not execute")

    monkeypatch.setattr(V23ReadTransaction, "fetchrow", forbidden)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(
            app=application("TENANT_MEMBER")
        ),
        base_url="http://test",
    ) as client:
        response = await client.get(BASE + "/me")

    assert response.status_code == 401
    assert response.headers["Cache-Control"] == "no-store"
