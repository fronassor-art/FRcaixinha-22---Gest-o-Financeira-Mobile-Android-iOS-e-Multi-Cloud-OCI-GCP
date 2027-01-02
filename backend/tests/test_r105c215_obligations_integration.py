import json
from datetime import date
from uuid import UUID

import pytest
from fastapi import HTTPException

from app.dependencies import AuthenticatedSession
from app.v23_member_obligations_read import (
    STATEMENT, read_member_obligations,
)
from app.v23_transaction import V23ReadTransaction

T, U, C, M, P = (UUID(int=n) for n in range(1, 6))
TOKEN = "a" * 64


def session(role="TENANT_MEMBER"):
    return AuthenticatedSession(
        str(U), role, str(T),
        "synthetic@example.invalid", "CI USER", False,
    )


def payload(role="TENANT_MEMBER"):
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
@pytest.mark.parametrize("role,member", [
    ("TENANT_MEMBER", None),
    ("TENANT_ADMIN", M),
])
async def test_original_algorithm(monkeypatch, role, member):
    calls = []

    async def fetchrow(self, statement, *args):
        calls.append((statement, args))
        return {"payload": json.dumps(payload(role))}

    monkeypatch.setattr(V23ReadTransaction, "fetchrow", fetchrow)

    result = await read_member_obligations(
        token=TOKEN, tenant=T, year=2027,
        as_of=date(2027, 1, 11),
        session=session(role),
        selected_cycle=C, selected_member=member,
    )

    assert calls == [(STATEMENT, (TOKEN, T, 2027, C, member))]
    assert result.membership_id == str(M)
    assert result.contribution_due_cents == 15000
    assert result.contribution_paid_recorded_cents == 7500
    assert result.contribution_open_cents == 7500
    assert result.contribution_overdue_count == 1
    assert result.registered_now_open_cents == 7500
    assert result.bank_reconciled is False
    assert result.payout_authorized is False
    assert result.closing_authorized is False
    assert result.profit_eligible is None


@pytest.mark.asyncio
async def test_member_cannot_select_another(monkeypatch):
    async def forbidden(*args):
        raise AssertionError("SQL must not execute")

    monkeypatch.setattr(V23ReadTransaction, "fetchrow", forbidden)

    with pytest.raises(HTTPException) as err:
        await read_member_obligations(
            token=TOKEN, tenant=T, year=2027,
            as_of=date(2027, 1, 11),
            session=session(), selected_member=M,
        )
    assert err.value.status_code == 403


@pytest.mark.asyncio
async def test_invalid_registered_amount(monkeypatch):
    data = payload()
    data["contributions"][0]["amount_paid"] = "151.00"

    async def fetchrow(*args):
        return {"payload": json.dumps(data)}

    monkeypatch.setattr(V23ReadTransaction, "fetchrow", fetchrow)

    with pytest.raises(HTTPException) as err:
        await read_member_obligations(
            token=TOKEN, tenant=T, year=2027,
            as_of=date(2027, 1, 11), session=session(),
        )
    assert err.value.status_code == 503


@pytest.mark.asyncio
async def test_unattested_executor_still_denied(monkeypatch):
    import app.v23_transaction as transaction

    def deny_binding(*args):
        raise HTTPException(503, "Unattested executor")

    monkeypatch.setattr(
        transaction, "_read_executor_binding", deny_binding
    )

    with pytest.raises(HTTPException) as err:
        await read_member_obligations(
            token=TOKEN, tenant=T, year=2027,
            as_of=date(2027, 1, 11), session=session(),
        )
    assert err.value.status_code == 503
