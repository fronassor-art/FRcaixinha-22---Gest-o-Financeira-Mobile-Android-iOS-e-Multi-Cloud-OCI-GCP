"""Authenticated SQL adapters for the existing member and integrity previews."""
import json
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from fastapi import HTTPException

MEMBER_STATEMENT = "SELECT public.fr_v23_member_cycle_preview($1,$2,$3,$4)::text AS payload"
INTEGRITY_STATEMENT = "SELECT public.fr_v23_financial_integrity_preview($1,$2,$3)::text AS payload"
MEMBER_SIGNATURE = "fr_v23_member_cycle_preview(text,uuid,integer,uuid)"
INTEGRITY_SIGNATURE = "fr_v23_financial_integrity_preview(text,uuid,integer)"
EXPECTED_MEMBER_SOURCE_SHA256 = "8e609e589b113362036afbe3290d542c41689be6ae4e2faac6ba75beeeb5b736"
EXPECTED_INTEGRITY_SOURCE_SHA256 = "f4ab1532b98d9f3072b164a4dbf6ca0a5b44e281be18af40f8d65f97725c64a2"


def _invalid():
    raise HTTPException(503, "Projeção autenticada da prévia inválida.")


def _object(raw):
    try:
        if type(raw) is not str or len(raw) > 4_000_000:
            _invalid()
        value = json.loads(raw)
        if type(value) is not dict:
            _invalid()
        if set(value) == {"error"}:
            if value["error"] in ("CYCLE_NOT_FOUND", "MEMBER_NOT_FOUND"):
                raise HTTPException(404, "Registro inacessível.")
            _invalid()
        return value
    except HTTPException:
        raise
    except (ValueError, TypeError, KeyError):
        _invalid()


def _uid(value):
    if type(value) is not str:
        raise ValueError("uuid")
    result = UUID(value)
    if not result.int:
        raise ValueError("uuid")
    return result


def _day(value):
    if type(value) is not str:
        raise ValueError("date")
    result = date.fromisoformat(value)
    if result.isoformat() != value:
        raise ValueError("date")
    return result


def _decimal(value):
    if type(value) is not str:
        raise ValueError("money")
    result = Decimal(value)
    if not result.is_finite() or result < 0 or result * 100 != (result * 100).to_integral_value():
        raise ValueError("money")
    return result


def decode_member_preview(raw, *, tenant, year, member, user, role):
    data = _object(raw)
    expected = {"source", "tenant_id", "user_id", "role", "cycle", "membership", "contributions"}
    try:
        if set(data) != expected or data["source"] != "POSTGRESQL_RLS":
            _invalid()
        if (_uid(data["tenant_id"]) != tenant or _uid(data["user_id"]) != user
                or data["role"] != role):
            _invalid()
        cycle = data["cycle"]
        if type(cycle) is not dict or set(cycle) != {"id", "year", "start_date", "end_date", "owner_box"}:
            _invalid()
        cycle_id = _uid(cycle["id"])
        start, end = _day(cycle["start_date"]), _day(cycle["end_date"])
        if cycle["year"] != year or start.year != year or end < start or type(cycle["owner_box"]) is not bool:
            _invalid()
        membership = data["membership"]
        if type(membership) is not dict or set(membership) != {"id", "tenant_id", "user_id", "role", "status"}:
            _invalid()
        member_id = _uid(membership["id"])
        if (_uid(membership["tenant_id"]) != tenant or (member is not None and member_id != member)
                or membership["role"] != "TENANT_MEMBER"
                or (role == "TENANT_MEMBER" and (_uid(membership["user_id"]) != user or membership["status"] != "ATIVA"))):
            _invalid()
        rows = data["contributions"]
        fields = {"id", "competence", "due_date", "amount_due", "amount_paid", "payment_status", "paid_at"}
        if type(rows) is not list or len(rows) > 120:
            _invalid()
        seen = set()
        result = []
        for item in rows:
            if type(item) is not dict or set(item) != fields:
                _invalid()
            row = dict(item)
            row["id"] = _uid(row["id"])
            if row["id"] in seen or type(row["competence"]) is not str or len(row["competence"]) != 7:
                _invalid()
            seen.add(row["id"])
            row["due_date"] = _day(row["due_date"])
            row["amount_due"] = _decimal(row["amount_due"])
            row["amount_paid"] = _decimal(row["amount_paid"])
            if row["paid_at"] is not None:
                row["paid_at"] = datetime.fromisoformat(row["paid_at"])
                if row["paid_at"].utcoffset() is None:
                    _invalid()
            result.append(row)
        return cycle_id, member_id, start, end, cycle["owner_box"], result
    except HTTPException:
        raise
    except (ValueError, TypeError, KeyError, ArithmeticError):
        _invalid()


def decode_integrity_preview(raw, *, tenant, user, year):
    data = _object(raw)
    expected = {"source", "tenant_id", "user_id", "role", "cycle", "members", "contributions", "policies", "account_codes", "ledger"}
    try:
        if set(data) != expected or data["source"] != "POSTGRESQL_RLS" or data["role"] != "TENANT_ADMIN":
            _invalid()
        if _uid(data["tenant_id"]) != tenant or _uid(data["user_id"]) != user:
            _invalid()
        cycle = data["cycle"]
        if type(cycle) is not dict or set(cycle) != {"id", "year", "status", "start_date", "end_date"} or cycle["year"] != year:
            _invalid()
        cycle_id = _uid(cycle["id"])
        start, end = _day(cycle["start_date"]), _day(cycle["end_date"])
        if start.year != year or end < start:
            _invalid()
        for name in ("members", "contributions", "policies", "account_codes", "ledger"):
            if type(data[name]) is not list or len(data[name]) > 500:
                _invalid()
        return cycle_id, cycle["status"], start, end, data
    except HTTPException:
        raise
    except (ValueError, TypeError, KeyError, ArithmeticError):
        _invalid()


async def read_member_preview(*, token, tenant, year, selected_member, user, role):
    """Run the attested read transaction and validate its scoped payload."""
    from .routers.product_v23 import call
    from .v23_transaction import V23ReadTransaction

    row = await call(V23ReadTransaction().fetchrow(
        MEMBER_STATEMENT, token, tenant, year, selected_member,
    ))
    if set(row) != {"payload"}:
        _invalid()
    return decode_member_preview(
        row["payload"], tenant=tenant, year=year, member=selected_member,
        user=user, role=role,
    )


async def read_integrity_preview(*, token, tenant, year, user):
    """Run the attested read transaction and validate its scoped payload."""
    from .routers.product_v23 import call
    from .v23_transaction import V23ReadTransaction

    row = await call(V23ReadTransaction().fetchrow(
        INTEGRITY_STATEMENT, token, tenant, year,
    ))
    if set(row) != {"payload"}:
        _invalid()
    return decode_integrity_preview(
        row["payload"], tenant=tenant, user=user, year=year,
    )
