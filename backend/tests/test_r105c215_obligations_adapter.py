import json
from datetime import date
from decimal import Decimal
from uuid import UUID

import pytest
from fastapi import HTTPException

from app.v23_member_obligations_read import decode_projection

T, U, C, M, P = (UUID(int=n) for n in range(1, 6))


def fixture():
    return {
        "source": "POSTGRESQL_RLS",
        "tenant_id": str(T),
        "user_id": str(U),
        "role": "TENANT_MEMBER",
        "cycle_id": str(C),
        "membership_id": str(M),
        "year": 2026,
        "cycle_start": "2026-12-10",
        "cycle_end": "2027-12-20",
        "contributions": [{
            "id": str(P),
            "tenant_id": str(T),
            "cycle_id": str(C),
            "membership_id": str(M),
            "competence": "2027-01",
            "due_date": "2027-01-10",
            "amount_due": "50.00",
            "amount_paid": "10.00",
            "payment_status": "PARCIAL",
        }],
        "loans": [],
        "installments": [],
    }


def decode(payload, **kwargs):
    args = dict(tenant=T, user=U, role="TENANT_MEMBER", year=2026)
    args.update(kwargs)
    return decode_projection(json.dumps(payload), **args)


def test_exact_money_and_cross_year():
    cycle, member, start, end, rows, loans, installments = decode(fixture())
    assert (cycle, member, start, end) == (C, M, date(2026, 12, 10), date(2027, 12, 20))
    assert rows[0]["amount_due"] == Decimal("50.00")
    assert rows[0]["due_date"] == date(2027, 1, 10)
    assert loans == installments == []


@pytest.mark.parametrize("key,value", [
    ("tenant_id", str(UUID(int=99))),
    ("user_id", str(UUID(int=99))),
    ("role", "MASTER"),
    ("year", True),
    ("source", "UNVERIFIED"),
])
def test_wrong_identity(key, value):
    data = fixture()
    data[key] = value
    with pytest.raises(HTTPException) as err:
        decode(data)
    assert err.value.status_code == 503


@pytest.mark.parametrize("value", [
    "NaN", "Infinity", "-1", "1.001", 50, True,
])
def test_invalid_money(value):
    data = fixture()
    data["contributions"][0]["amount_due"] = value
    with pytest.raises(HTTPException) as err:
        decode(data)
    assert err.value.status_code == 503


@pytest.mark.parametrize("error,status", [
    ("CYCLE_NOT_FOUND", 404),
    ("MEMBER_NOT_FOUND", 404),
    ("AMBIGUOUS_CYCLE", 409),
    ("UNKNOWN", 503),
])
def test_sql_errors(error, status):
    with pytest.raises(HTTPException) as err:
        decode({"error": error})
    assert err.value.status_code == status


def test_duplicate_rejected():
    data = fixture()
    data["contributions"] *= 2
    with pytest.raises(HTTPException) as err:
        decode(data)
    assert err.value.status_code == 503


def test_member_cannot_select_other_member():
    with pytest.raises(HTTPException) as err:
        decode(fixture(), selected_member=M)
    assert err.value.status_code == 403


def test_admin_requires_member():
    with pytest.raises(HTTPException) as err:
        decode(fixture(), role="TENANT_ADMIN")
    assert err.value.status_code == 403


def test_admin_explicit_scope():
    data = fixture()
    data["role"] = "TENANT_ADMIN"
    assert decode(
        data, role="TENANT_ADMIN",
        selected_member=M, selected_cycle=C,
    )[:2] == (C, M)


def test_row_ceiling():
    data = fixture()
    data["contributions"] *= 501
    with pytest.raises(HTTPException) as err:
        decode(data)
    assert err.value.status_code == 503


@pytest.mark.parametrize("key,value", [
    ("cycle_start", "2027-01-01"),
    ("cycle_end", "2026-12-09"),
    ("cycle_end", "not-a-date"),
    ("cycle_start", None),
])
def test_invalid_contractual_window(key, value):
    data = fixture()
    data[key] = value
    with pytest.raises(HTTPException) as err:
        decode(data)
    assert err.value.status_code == 503
