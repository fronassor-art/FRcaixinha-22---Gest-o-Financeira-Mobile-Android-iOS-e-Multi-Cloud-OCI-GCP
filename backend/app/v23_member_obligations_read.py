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


async def _read_projection(
    *, token, tenant, year, as_of, session,
    selected_cycle=None, selected_member=None,
):
    """Use the existing single attested, read-only SQL transaction."""
    from .routers.member_obligations import _check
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

    return decode_projection(
        row["payload"],
        tenant=tenant,
        user=UUID(session.user_id),
        role=session.role,
        year=year,
        selected_cycle=selected_cycle,
        selected_member=selected_member,
    )


async def read_member_obligations(
    *, token, tenant, year, as_of, session,
    selected_cycle=None, selected_member=None,
):
    """Reuse the original financial algorithm with attested SQL."""
    from .routers.member_obligations import _build_report

    cycle, member, start, end, contributions, loans, installments = await _read_projection(
        token=token, tenant=tenant, year=year, as_of=as_of, session=session,
        selected_cycle=selected_cycle, selected_member=selected_member,
    )
    return _build_report(
        tenant, cycle, member, year, as_of, session,
        contributions, loans, installments, start, end,
    )


def project_registered_receivable(
    projection, *, tenant, year, as_of, session, kind, obligation_id, loan_id=None,
):
    """One registered obligation, not a quote or bank reconciliation."""
    from .routers.member_obligations import _build_report, _cents
    from .member_obligation_audit import DRAFT_LOAN

    cycle, member, start, end, contributions, loans, installments = projection
    if session.role != "TENANT_MEMBER":
        raise HTTPException(403, "Perfil sem permissao.")
    # Reject inconsistency anywhere in the selected member's snapshot, not just
    # the target row. This uses the existing contractual financial algorithm.
    _build_report(tenant, cycle, member, year, as_of, session,
                  contributions, loans, installments, start, end)

    principal_open = interest_open = mora_recorded = fine_recorded = None
    installment_number = competence = older_open = None
    if kind == "CONTRIBUTION" and loan_id is None:
        row = next((r for r in contributions if r["id"] == obligation_id), None)
        if row is None:
            raise HTTPException(404, "Obrigacao inacessivel.")
        due, paid = _cents(row["amount_due"]), _cents(row["amount_paid"])
        status, competence = row["payment_status"], row["competence"]
    elif kind == "LOAN_INSTALLMENT" and loan_id is not None:
        row = next((r for r in installments if r["id"] == obligation_id
                    and r["loan_id"] == loan_id), None)
        loan = next((r for r in loans if r["id"] == loan_id), None)
        if row is None or loan is None or loan["status"] in DRAFT_LOAN:
            raise HTTPException(404, "Obrigacao inacessivel.")
        due = _cents(row["total_due"])
        paid = _cents(row["paid_principal"]) + _cents(row["paid_interest"])
        principal_open = _cents(row["principal_due"] - row["paid_principal"])
        interest_open = _cents(row["interest_due"] - row["paid_interest"])
        mora_recorded, fine_recorded = _cents(row["paid_mora"]), _cents(row["paid_fine"])
        status, installment_number = row["status"], row["installment_number"]
        older_open = any(r["loan_id"] == loan_id
                         and r["installment_number"] < installment_number
                         and r["total_due"] > r["paid_principal"] + r["paid_interest"]
                         for r in installments)
    else:
        raise HTTPException(422, "Tipo ou vinculo invalido.")
    return {
        "source": "POSTGRESQL_RLS_REGISTERED_NOT_BANK_RECONCILED",
        "tenant_id": str(tenant), "cycle_id": str(cycle),
        "membership_id": str(member), "cycle_year": year,
        "obligation_kind": kind, "obligation_id": str(obligation_id),
        "loan_id": str(loan_id) if loan_id is not None else None,
        "competence": competence, "installment_number": installment_number,
        "due_date": row["due_date"].isoformat(), "as_of": as_of.isoformat(),
        "registered_status": status,
        "base_due_cents": due, "base_paid_recorded_cents": paid,
        "base_open_cents": due - paid,
        "principal_open_cents": principal_open, "interest_open_cents": interest_open,
        "paid_mora_recorded_cents": mora_recorded, "paid_fine_recorded_cents": fine_recorded,
        "older_installment_open": older_open,
        "bank_reconciled": False, "pix_payable": False,
        "production_authorized": False, "payment_evidence_verified": False,
        "unverified": ["CURRENT_CYCLE_STATE", "CURRENT_CONTRACT_POLICY",
                       "PSP_SETTLEMENT_AND_FINANCIAL_RELEASE"],
    }


async def read_registered_receivable(
    *, token, tenant, year, as_of, session, cycle_id, kind, obligation_id, loan_id,
):
    if session.role != "TENANT_MEMBER":
        raise HTTPException(403, "Perfil sem permissao.")
    if (type(cycle_id) is not UUID or not cycle_id.int
            or type(obligation_id) is not UUID or not obligation_id.int
            or not ((kind == "CONTRIBUTION" and loan_id is None)
                    or (kind == "LOAN_INSTALLMENT" and type(loan_id) is UUID and loan_id.int))):
        raise HTTPException(422, "Tipo ou vinculo invalido.")
    projection = await _read_projection(
        token=token, tenant=tenant, year=year, as_of=as_of, session=session,
        selected_cycle=cycle_id,
    )
    return project_registered_receivable(
        projection, tenant=tenant, year=year, as_of=as_of, session=session,
        kind=kind, obligation_id=obligation_id, loan_id=loan_id,
    )
