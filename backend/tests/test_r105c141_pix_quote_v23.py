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
