from uuid import UUID
from datetime import date, datetime, timedelta, timezone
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


LOAN, INST, OLDER, SID = (UUID(int=n) for n in range(11, 15))


def verified_app(role="TENANT_MEMBER", tenant=T, *, expired=False):
    app = application(role, tenant)
    now = datetime.now(timezone.utc)
    app.dependency_overrides[get_current_session] = lambda: AuthenticatedSession(
        str(U), role, str(tenant), "synthetic@example.invalid", "CI USER", False,
        verified_session_id=str(SID),
        verified_session_at=now - timedelta(minutes=2),
        verified_session_expires_at=now + timedelta(minutes=-1 if expired else 2),
        verification_source="POSTGRES_TOKEN_HASH_REFRESH",
    )
    return app


def installment_projection():
    data = projection("TENANT_MEMBER")
    data["loans"] = [{
        "id": str(LOAN), "tenant_id": str(T), "cycle_id": str(C),
        "borrower_membership_id": str(M), "status": "DESEMBOLSADO",
        "disbursed_at": "2027-01-01T12:00:00+00:00",
    }]
    row = {
        "id": str(INST), "tenant_id": str(T), "loan_id": str(LOAN),
        "installment_number": 2, "due_date": "2027-02-10",
        "principal_due": "100.00", "interest_due": "20.00",
        "total_due": "120.00", "paid_principal": "30.00",
        "paid_interest": "5.00", "paid_mora": "2.00", "paid_fine": "1.00",
        "status": "PARCIAL",
    }
    data["installments"] = [row, {**row, "id": str(OLDER),
                                 "installment_number": 1, "due_date": "2027-01-10"}]
    return data


async def position_request(app, kind="CONTRIBUTION", obligation=P, params=None, headers=None):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                 base_url="http://test") as client:
        return await client.get(
            BASE + f"/me/receivables/{kind}/{obligation}/position",
            params={"cycle_id": str(C)} if params is None else params,
            headers={"Authorization": "Bearer " + TOKEN} if headers is None else headers,
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("kind,obligation,params,expected", [
    ("CONTRIBUTION", P, {"cycle_id": str(C)}, (15000, 7500, 7500)),
    ("LOAN_INSTALLMENT", INST, {"cycle_id": str(C), "loan_id": str(LOAN)}, (12000, 3500, 8500)),
])
async def test_registered_position_exact(monkeypatch, kind, obligation, params, expected):
    calls = []
    async def fetchrow(self, statement, *args):
        calls.append((statement, args))
        return {"payload": json.dumps(installment_projection())}
    monkeypatch.setattr(V23ReadTransaction, "fetchrow", fetchrow)
    response = await position_request(verified_app(), kind, obligation, params)
    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "no-store"
    assert calls == [(STATEMENT, (TOKEN, T, 2027, C, None))]
    data = response.json()
    assert (data["base_due_cents"], data["base_paid_recorded_cents"],
            data["base_open_cents"]) == expected
    assert data["membership_id"] == str(M)
    assert data["obligation_id"] == str(obligation)
    for flag in ("bank_reconciled", "pix_payable", "production_authorized",
                 "payment_evidence_verified"):
        assert data[flag] is False
    if kind == "LOAN_INSTALLMENT":
        assert data["principal_open_cents"] == 7000
        assert data["interest_open_cents"] == 1500
        assert data["paid_mora_recorded_cents"] == 200
        assert data["paid_fine_recorded_cents"] == 100
        assert data["older_installment_open"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize("scenario,expected", [
    ("expired", 401), ("legacy", 401), ("admin", 403), ("other_tenant", 403),
    ("no_bearer", 401), ("duplicate_cycle", 422), ("extra_member", 422),
    ("zero_cycle", 422), ("missing_loan", 422),
])
async def test_registered_position_scope_denies_before_projection(monkeypatch, scenario, expected):
    async def forbidden(*args):
        raise AssertionError("Projection must not execute")
    monkeypatch.setattr(V23ReadTransaction, "fetchrow", forbidden)
    app = (application("TENANT_MEMBER") if scenario == "legacy" else
           verified_app("TENANT_ADMIN" if scenario == "admin" else "TENANT_MEMBER",
                        UUID(int=99) if scenario == "other_tenant" else T,
                        expired=scenario == "expired"))
    params = {"cycle_id": str(C)}
    kind = "CONTRIBUTION"
    if scenario == "duplicate_cycle":
        params = [("cycle_id", str(C)), ("cycle_id", str(C))]
    elif scenario == "extra_member":
        params["membership_id"] = str(M)
    elif scenario == "zero_cycle":
        params["cycle_id"] = str(UUID(int=0))
    elif scenario == "missing_loan":
        kind = "LOAN_INSTALLMENT"
    response = await position_request(app, kind, params=params,
                                     headers={} if scenario == "no_bearer" else None)
    assert response.status_code == expected, response.text
    assert response.headers["Cache-Control"] == "no-store"


@pytest.mark.asyncio
@pytest.mark.parametrize("scenario,expected", [
    ("foreign_id", 404), ("wrong_loan", 404), ("draft", 404),
    ("wrong_actor", 503), ("duplicate_number", 503), ("bad_amount", 503),
])
async def test_registered_position_projection_denials(monkeypatch, scenario, expected):
    data = installment_projection()
    obligation = INST
    loan_id = LOAN
    if scenario == "foreign_id":
        obligation = UUID(int=99)
    elif scenario == "wrong_loan":
        loan_id = UUID(int=99)
    elif scenario == "draft":
        data["loans"][0].update(status="APROVADO", disbursed_at=None)
    elif scenario == "wrong_actor":
        data["user_id"] = str(UUID(int=99))
    elif scenario == "duplicate_number":
        data["installments"][1]["installment_number"] = 2
    elif scenario == "bad_amount":
        data["installments"][1]["paid_principal"] = "101.00"

    async def fetchrow(*args):
        return {"payload": json.dumps(data)}
    monkeypatch.setattr(V23ReadTransaction, "fetchrow", fetchrow)
    response = await position_request(verified_app(), "LOAN_INSTALLMENT", obligation,
                                      {"cycle_id": str(C), "loan_id": str(loan_id)})
    assert response.status_code == expected, response.text
    assert response.headers["Cache-Control"] == "no-store"
