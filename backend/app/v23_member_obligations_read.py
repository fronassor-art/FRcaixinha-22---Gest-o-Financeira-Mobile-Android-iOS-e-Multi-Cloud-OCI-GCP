"""Strict adapter for authenticated V2.3 obligation projections."""
import json
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from fastapi import HTTPException

from .member_obligation_audit import MAX_ROWS

STATEMENT = (
    "SELECT public.fr_v23_member_obligations"
    "($1,$2,$3,$4,$5)::text AS payload"
)

FIELDS = {
    "contributions": frozenset(
        "id tenant_id cycle_id membership_id competence "
        "due_date amount_due amount_paid payment_status".split()
    ),
    "loans": frozenset(
        "id tenant_id cycle_id borrower_membership_id "
        "status disbursed_at".split()
    ),
    "installments": frozenset(
        "id tenant_id loan_id installment_number due_date "
        "principal_due interest_due total_due paid_principal "
        "paid_interest paid_mora paid_fine status".split()
    ),
}

MONEY = frozenset(
    "amount_due amount_paid principal_due interest_due "
    "total_due paid_principal paid_interest paid_mora "
    "paid_fine".split()
)

ENVELOPE = frozenset(
    "source tenant_id user_id role cycle_id membership_id "
    "year cycle_start cycle_end contributions loans installments".split()
)


def _invalid():
    raise HTTPException(
        503, "Projecao autenticada de obrigacoes invalida."
    )


def _uuid(value):
    if type(value) is not str:
        raise ValueError("UUID")
    result = UUID(value)
    if not result.int:
        raise ValueError("UUID")
    return result


def _money(value):
    if type(value) is not str:
        raise ValueError("Money")
    amount = Decimal(value)
    if not amount.is_finite() or amount < 0:
        raise ValueError("Money")
    cents = amount * 100
    if cents != cents.to_integral_value():
        raise ValueError("Precision")
    if cents > 999999999999:
        raise ValueError("Ceiling")
    return amount


def _rows(payload, name, tenant, cycle, member):
    rows = payload[name]
    if type(rows) is not list or len(rows) > MAX_ROWS:
        _invalid()
    result = []
    seen = set()
    for item in rows:
        if type(item) is not dict or set(item) != FIELDS[name]:
            _invalid()
        row = dict(item)
        for key in row:
            if key == "id" or key.endswith("_id"):
                row[key] = _uuid(row[key])
            elif key in MONEY:
                row[key] = _money(row[key])
        if row["tenant_id"] != tenant or row["id"] in seen:
            _invalid()
        seen.add(row["id"])
        if name != "installments" and row["cycle_id"] != cycle:
            _invalid()
        if name == "contributions":
            if row["membership_id"] != member:
                _invalid()
        if name == "loans":
            if row["borrower_membership_id"] != member:
                _invalid()
            value = row["disbursed_at"]
            if value is not None:
                if type(value) is not str:
                    _invalid()
                parsed = datetime.fromisoformat(value)
                if parsed.utcoffset() is None:
                    _invalid()
                row["disbursed_at"] = parsed
        if "due_date" in row:
            value = row["due_date"]
            if type(value) is not str:
                _invalid()
            parsed = date.fromisoformat(value)
            if parsed.isoformat() != value:
                _invalid()
            row["due_date"] = parsed
        if name == "installments":
            number = row["installment_number"]
            if type(number) is not int or not 1 <= number <= 120:
                _invalid()
        result.append(row)
    return result


def decode_projection(
    raw, *, tenant, user, role, year,
    selected_cycle=None, selected_member=None,
):
    """Validate identity, scope, shape and exact monetary precision."""
    if role not in ("TENANT_ADMIN", "TENANT_MEMBER"):
        raise HTTPException(403, "Perfil sem permissao.")
    if (
        (role == "TENANT_MEMBER" and selected_member is not None)
        or (role == "TENANT_ADMIN" and selected_member is None)
    ):
        raise HTTPException(403, "Vinculo sem permissao.")

    try:
        if type(raw) is not str or len(raw) > 4_000_000:
            _invalid()
        payload = json.loads(raw)
        if type(payload) is not dict:
            _invalid()
        if set(payload) == {"error"}:
            error = payload["error"]
            if error in ("CYCLE_NOT_FOUND", "MEMBER_NOT_FOUND"):
                raise HTTPException(404, "Registro inacessivel.")
            if error == "AMBIGUOUS_CYCLE":
                raise HTTPException(409, "Informe o ciclo.")
            _invalid()
        if set(payload) != ENVELOPE:
            _invalid()
        if (
            payload["source"] != "POSTGRESQL_RLS"
            or _uuid(payload["tenant_id"]) != tenant
            or _uuid(payload["user_id"]) != user
            or payload["role"] != role
            or type(payload["year"]) is not int
            or payload["year"] != year
        ):
            _invalid()
        cycle = _uuid(payload["cycle_id"])
        member = _uuid(payload["membership_id"])
        if selected_cycle is not None and cycle != selected_cycle:
            _invalid()
        if selected_member is not None and member != selected_member:
            _invalid()

        boundaries = []
        for key in ("cycle_start", "cycle_end"):
            value = payload[key]
            if type(value) is not str:
                _invalid()
            parsed = date.fromisoformat(value)
            if parsed.isoformat() != value:
                _invalid()
            boundaries.append(parsed)
        cycle_start, cycle_end = boundaries
        if cycle_start.year != year or cycle_end < cycle_start:
            _invalid()

        contributions = _rows(
            payload, "contributions", tenant, cycle, member
        )
        loans = _rows(payload, "loans", tenant, cycle, member)
        installments = _rows(
            payload, "installments", tenant, cycle, member
        )
        loan_ids = {row["id"] for row in loans}
        if any(row["loan_id"] not in loan_ids for row in installments):
            _invalid()
        return cycle, member, cycle_start, cycle_end, contributions, loans, installments
    except HTTPException:
        raise
    except (ValueError, TypeError, KeyError, ArithmeticError):
        _invalid()


async def read_member_obligations(
    *, token, tenant, year, as_of, session,
    selected_cycle=None, selected_member=None,
):
    """Reuse the original financial algorithm with attested SQL."""
    from .routers.member_obligations import _check, _build_report
    from .v23_transaction import V23ReadTransaction
    from .routers.product_v23 import call

    _check(tenant, year, as_of, session)

    if (
        (session.role == "TENANT_MEMBER" and selected_member is not None)
        or (session.role == "TENANT_ADMIN" and selected_member is None)
    ):
        raise HTTPException(403, "Vinculo sem permissao.")

    row = await call(V23ReadTransaction().fetchrow(
        STATEMENT, token, tenant, year,
        selected_cycle, selected_member,
    ))
    if row is None or set(row.keys()) != {"payload"}:
        _invalid()

    cycle, member, cycle_start, cycle_end, contributions, loans, installments = decode_projection(
        row["payload"],
        tenant=tenant,
        user=UUID(session.user_id),
        role=session.role,
        year=year,
        selected_cycle=selected_cycle,
        selected_member=selected_member,
    )
    return _build_report(
        tenant, cycle, member, year, as_of, session,
        contributions, loans, installments,
        cycle_start, cycle_end,
    )
