"""R105C244 — existing loan-list shape from an authenticated SQL projection."""
import json
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from fastapi import HTTPException

STATEMENT = "SELECT public.fr_v23_loan_directory($1,$2)::text AS payload"
SIGNATURE = "fr_v23_loan_directory(text,uuid)"
SOURCE_SHA256 = "7fc6a30f0879ad62cfeb172e4e4573eae98ea6997aa38bfaa39d7a079c89a9be"
DEFINITION_SHA256 = "efd67cdcbe37f576756f0baefcd7b633790e1600d9c16a7997dbb006054deffc"
REQUIRED_COLUMNS = {
    "sessions": frozenset("active_role token_hash active_tenant_id user_id revoked_at expires_at".split()),
    "loans": frozenset("id tenant_id cycle_id borrower_membership_id is_admin_loan principal monthly_rate term_months monthly_payment last_payment total_interest status created_at disbursed_at".split()),
    "memberships": frozenset("id tenant_id user_id role status".split()),
    "users": frozenset("id full_name".split()),
    "loan_installments": frozenset("id tenant_id loan_id installment_number due_date principal_due interest_due total_due paid_principal paid_interest paid_mora paid_fine status".split()),
}
LOAN_FIELDS = frozenset("id tenant_id cycle_id borrower_membership_id borrower_name is_admin_loan principal monthly_rate term_months monthly_payment last_payment total_interest status created_at disbursed_at".split())
INSTALLMENT_FIELDS = frozenset("id tenant_id loan_id installment_number due_date principal_due interest_due total_due paid_principal paid_interest paid_mora paid_fine status".split())
MONEY = frozenset("principal monthly_payment last_payment total_interest principal_due interest_due total_due paid_principal paid_interest paid_mora paid_fine".split())

def _invalid():
    raise HTTPException(503, "Consulta de empréstimos indisponível.", headers={"Cache-Control": "no-store"})

def _uuid(value):
    if type(value) is not str:
        raise ValueError("uuid")
    result = UUID(value)
    if not result.int:
        raise ValueError("uuid")
    return result

def _money(value, *, rate=False):
    if type(value) is not str or len(value) > 40:
        raise ValueError("decimal")
    number = Decimal(value)
    if not number.is_finite() or number < 0:
        raise ValueError("decimal")
    if rate:
        if number > 1:
            raise ValueError("rate")
    elif number > Decimal("9999999999.99") or number*100 != (number*100).to_integral_value():
        raise ValueError("cents")
    return number

def _timestamp(value):
    if type(value) is not str:
        raise ValueError("timestamp")
    return datetime.fromisoformat(value)

def decode_loan_directory(raw, *, tenant, user, role):
    if role not in ("TENANT_ADMIN", "TENANT_MEMBER"):
        raise HTTPException(403, "Perfil sem permissão.")
    try:
        if type(raw) is not str or len(raw) > 8_000_000:
            _invalid()
        data = json.loads(raw)
        if type(data) is not dict or set(data) != {"source","tenant_id","user_id","role","loans","installments"}:
            _invalid()
        if (data["source"] != "POSTGRESQL_RLS" or _uuid(data["tenant_id"]) != tenant
                or _uuid(data["user_id"]) != user or data["role"] != role):
            _invalid()
        if type(data["loans"]) is not list or len(data["loans"]) > 500 or type(data["installments"]) is not list or len(data["installments"]) > 6000:
            _invalid()
        loans, grouped, seen = [], {}, set()
        for item in data["loans"]:
            if type(item) is not dict or set(item) != LOAN_FIELDS:
                _invalid()
            row = dict(item)
            for key in ("id","tenant_id","cycle_id","borrower_membership_id"):
                row[key] = _uuid(row[key])
            if row["tenant_id"] != tenant or row["id"] in grouped:
                _invalid()
            if type(row["is_admin_loan"]) is not bool or type(row["term_months"]) is not int or not 1 <= row["term_months"] <= 120:
                _invalid()
            if ((row["borrower_name"] is not None and type(row["borrower_name"]) is not str)
                    or type(row["status"]) is not str):
                _invalid()
            for key in MONEY.intersection(row):
                row[key] = _money(row[key])
            row["monthly_rate"] = _money(row["monthly_rate"], rate=True)
            row["created_at"] = _timestamp(row["created_at"])
            if row["disbursed_at"] is not None:
                row["disbursed_at"] = _timestamp(row["disbursed_at"])
            grouped[row["id"]] = []
            loans.append(row)
        for item in data["installments"]:
            if type(item) is not dict or set(item) != INSTALLMENT_FIELDS:
                _invalid()
            row = dict(item)
            for key in ("id","tenant_id","loan_id"):
                row[key] = _uuid(row[key])
            number = row["installment_number"]
            if (row["tenant_id"] != tenant or row["loan_id"] not in grouped
                    or row["id"] in seen or type(number) is not int or not 1 <= number <= 120
                    or type(row["status"]) is not str):
                _invalid()
            if any(x["installment_number"] == number for x in grouped[row["loan_id"]]):
                _invalid()
            seen.add(row["id"])
            day = row["due_date"]
            row["due_date"] = date.fromisoformat(day)
            if row["due_date"].isoformat() != day:
                _invalid()
            for key in MONEY.intersection(row):
                row[key] = _money(row[key])
            grouped[row["loan_id"]].append(row)
        return [(row, sorted(grouped[row["id"]], key=lambda item: item["installment_number"])) for row in loans]
    except HTTPException:
        raise
    except (ValueError, TypeError, KeyError, ArithmeticError, AttributeError):
        _invalid()

async def read_loan_directory(conn, token, tenant, session):
    from .routers.product_v23 import call
    row = await call(conn.fetchrow(STATEMENT, token, tenant))
    if set(row) != {"payload"}:
        _invalid()
    return decode_loan_directory(row["payload"], tenant=tenant, user=UUID(session.user_id), role=session.role)
