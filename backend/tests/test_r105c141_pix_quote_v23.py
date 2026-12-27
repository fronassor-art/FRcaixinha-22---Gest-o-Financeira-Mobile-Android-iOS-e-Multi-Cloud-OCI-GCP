import json
import uuid
from fastapi import HTTPException, Request
import pytest

from app.dependencies import AuthenticatedSession
from app.routers.pix_automation import contribution_quote


class ReadOnlyWorkspace:
    def __init__(self, payload):
        self.payload = payload
        self.calls = []

    async def fetchrow(self, sql, *args):
        self.calls.append((sql, args))
        return {"payload": json.dumps(self.payload)}


def _workspace(tenant, cycle, user, member, contribution):
    return {
        "tenant_id": str(tenant),
        "user_id": str(user),
        "role": "TENANT_MEMBER",
        "cycle_id": str(cycle),
        "membership_id": str(member),
        "offset": 0,
        "has_more": False,
        "items": [{
            "contribution_id": str(contribution),
            "membership_id": str(member),
            "competence": "2026-12",
            "due_date": "2026-12-31",
            "due_cents": 15000,
            "paid_cents": 2500,
            "payment_status": "PARCIAL",
            "pending_manual_cents": 0,
        }],
        "summary": {
            "cycle_id": str(cycle),
            "membership_id": str(member),
            "obligation_cents": 15000,
            "paid_cents": 2500,
            "manual_pending_cents": 0,
            "contested_receipts": 0,
            "bank_reconciled": False,
        },
        "reserves": None,
    }


def _request():
    return Request({
        "type": "http",
        "method": "GET",
        "path": "/",
        "headers": [(b"authorization", b"Bearer " + b"a" * 40)],
        "query_string": b"",
        "server": ("test", 443),
        "scheme": "https",
        "client": ("127.0.0.1", 1),
    })


@pytest.mark.asyncio
async def test_contribution_quote_uses_attested_workspace_and_never_writes():
    tenant, cycle, user, member, contribution = (uuid.uuid4() for _ in range(5))
    conn = ReadOnlyWorkspace(_workspace(tenant, cycle, user, member, contribution))
    session = AuthenticatedSession(str(user), "TENANT_MEMBER", str(tenant),
                                   "member@example.invalid", "Member", False)
    result = await contribution_quote(
        str(tenant), str(contribution), _request(), cycle, session, conn,
    )
    assert result == {
        "obligation_kind": "CONTRIBUTION",
        "obligation_id": str(contribution),
        "cycle_id": str(cycle),
        "competence": "2026-12",
        "due_date": "2026-12-31",
        "expected_cents": 15000,
        "paid_cents": 2500,
        "open_cents": 12500,
        "payment_status": "PARCIAL",
        "pix_payable": False,
        "bank_reconciled": False,
    }
    assert len(conn.calls) == 1
    sql, args = conn.calls[0]
    assert sql == "SELECT public.fr_v23_workspace($1,$2,$3,$4)::text AS payload"
    assert args == ("a" * 40, tenant, cycle, 0)
    from app.routers.pix_automation import router
    route = next(r for r in router.routes if r.path.endswith("/contributions/{contribution_id}/quote"))
    assert route.__class__.__name__ == "PrivateProductRoute"


@pytest.mark.asyncio
async def test_contribution_quote_hides_cross_member_obligation_as_not_found():
    tenant, cycle, user, member, contribution = (uuid.uuid4() for _ in range(5))
    payload = _workspace(tenant, cycle, user, member, uuid.uuid4())
    conn = ReadOnlyWorkspace(payload)
    session = AuthenticatedSession(str(user), "TENANT_MEMBER", str(tenant),
                                   "member@example.invalid", "Member", False)
    with pytest.raises(HTTPException) as exc:
        await contribution_quote(
            str(tenant), str(contribution), _request(), cycle, session, conn,
        )
    assert exc.value.status_code == 404
    assert len(conn.calls) == 1


@pytest.mark.asyncio
async def test_contribution_quote_rejects_other_tenant_before_sql():
    tenant, other, cycle, user, member, contribution = (uuid.uuid4() for _ in range(6))
    conn = ReadOnlyWorkspace(_workspace(tenant, cycle, user, member, contribution))
    session = AuthenticatedSession(str(user), "TENANT_MEMBER", str(other),
                                   "member@example.invalid", "Member", False)
    with pytest.raises(HTTPException) as exc:
        await contribution_quote(
            str(tenant), str(contribution), _request(), cycle, session, conn,
        )
    assert exc.value.status_code == 403
    assert not conn.calls


# R105C250 — the existing loan projection also serves the two Pix read previews.
from app.routers.pix_automation import installment_quote, payout_preview
from app.v23_loan_directory_read import STATEMENT as LOAN_DIRECTORY_STATEMENT
from app.v23_transaction import V23ReadTransaction


class ReadOnlyLoanDirectory(V23ReadTransaction):
    def __init__(self, payload):
        super().__init__()
        self.payload = payload
        self.calls = []

    async def fetchrow(self, sql, *args):
        self.calls.append((sql, args))
        assert sql == LOAN_DIRECTORY_STATEMENT
        return {"payload": json.dumps(self.payload)}


def _loan_fixture(role="TENANT_MEMBER"):
    tenant, user, cycle, member, loan, installment = (
        uuid.uuid4() for _ in range(6)
    )
    payload = {
        "source": "POSTGRESQL_RLS", "tenant_id": str(tenant),
        "user_id": str(user), "role": role,
        "loans": [{
            "id": str(loan), "tenant_id": str(tenant),
            "cycle_id": str(cycle), "borrower_membership_id": str(member),
            "borrower_name": "Synthetic", "is_admin_loan": False,
            "principal": "100.00", "monthly_rate": "0.20",
            "term_months": 1, "monthly_payment": "120.00",
            "last_payment": "120.00", "total_interest": "20.00",
            "status": "DESEMBOLSADO", "created_at": "2026-12-01T12:00:00Z",
            "disbursed_at": "2026-12-01T12:00:00Z",
        }],
        "installments": [{
            "id": str(installment), "tenant_id": str(tenant),
            "loan_id": str(loan), "installment_number": 1,
            "due_date": "2027-01-10", "principal_due": "100.00",
            "interest_due": "20.00", "total_due": "120.00",
            "paid_principal": "10.00", "paid_interest": "5.00",
            "paid_mora": "0.00", "paid_fine": "0.00", "status": "PARCIAL",
        }],
    }
    session = AuthenticatedSession(str(user), role, str(tenant),
                                   "member@example.invalid", "Synthetic", False)
    return tenant, loan, installment, session, payload


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["TENANT_MEMBER", "TENANT_ADMIN"])
async def test_pix_loan_previews_reuse_attested_directory(role):
    tenant, loan, installment, session, payload = _loan_fixture(role)
    conn = ReadOnlyLoanDirectory(payload)
    result = await installment_quote(
        str(tenant), str(loan), str(installment), session, conn, _request()
    )
    assert result == {
        "obligation_kind": "LOAN_INSTALLMENT", "obligation_id": str(installment),
        "loan_id": str(loan), "installment_number": 1, "due_date": "2027-01-10",
        "payment_status": "PARCIAL", "interest_open_cents": 1500,
        "principal_open_cents": 9000, "base_open_cents": 10500,
        "pix_payable": False, "bank_reconciled": False,
    }
    assert conn.calls == [(LOAN_DIRECTORY_STATEMENT, ("a" * 40, tenant))]
    conn = ReadOnlyLoanDirectory(payload)
    result = await payout_preview(str(tenant), str(loan), session, conn, _request())
    assert result == {
        "loan_id": str(loan), "status": "DESEMBOLSADO", "principal_cents": 10000,
        "destination_registered": False, "destination_masked": None,
        "reservation_confirmed": False, "pix_out_available": False,
        "external_transfer_confirmed": False,
    }
    assert conn.calls == [(LOAN_DIRECTORY_STATEMENT, ("a" * 40, tenant))]


@pytest.mark.asyncio
async def test_pix_loan_previews_deny_hidden_loan_and_wrong_tenant():
    tenant, loan, installment, session, payload = _loan_fixture()
    conn = ReadOnlyLoanDirectory(payload)
    with pytest.raises(HTTPException) as exc:
        await installment_quote(str(tenant), str(uuid.uuid4()), str(installment),
                                session, conn, _request())
    assert exc.value.status_code == 404
    assert len(conn.calls) == 1
    conn = ReadOnlyLoanDirectory(payload)
    with pytest.raises(HTTPException) as exc:
        await payout_preview(str(uuid.uuid4()), str(loan), session, conn, _request())
    assert exc.value.status_code == 403
    assert not conn.calls


@pytest.mark.asyncio
async def test_pix_loan_previews_fail_closed_on_bad_projection_and_overpayment():
    tenant, loan, installment, session, payload = _loan_fixture()
    payload["installments"][0]["paid_interest"] = "21.00"
    conn = ReadOnlyLoanDirectory(payload)
    with pytest.raises(HTTPException) as exc:
        await installment_quote(str(tenant), str(loan), str(installment),
                                session, conn, _request())
    assert exc.value.status_code == 503
    assert len(conn.calls) == 1
    payload["user_id"] = str(uuid.uuid4())
    conn = ReadOnlyLoanDirectory(payload)
    with pytest.raises(HTTPException) as exc:
        await payout_preview(str(tenant), str(loan), session, conn, _request())
    assert exc.value.status_code == 503
    assert len(conn.calls) == 1


def test_pix_loan_routes_use_existing_opt_in_dependency():
    from app.routers.loans import loan_simulation_connection
    from app.routers.pix_automation import router

    for endpoint in (installment_quote, payout_preview):
        route = next(r for r in router.routes if r.endpoint is endpoint)
        assert any(d.call is loan_simulation_connection for d in route.dependant.dependencies)
