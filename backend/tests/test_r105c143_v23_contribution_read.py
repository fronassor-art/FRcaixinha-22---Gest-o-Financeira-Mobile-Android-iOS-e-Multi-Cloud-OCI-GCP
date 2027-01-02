from decimal import Decimal
import json
import uuid
from datetime import date

import pytest
from fastapi import HTTPException, Response, Request

from app.dependencies import AuthenticatedSession
from app.routers.contributions import get_member_annual_preview, list_v23_contributions
from app.v23_contribution_read import annual_contribution_totals, v23_contribution_list


def request():
    return Request({
        "type": "http", "method": "GET", "path": "/annual-preview/me",
        "headers": [(b"authorization", b"Bearer " + b"x" * 40)],
        "query_string": b"", "server": ("test", 443), "scheme": "https",
        "client": ("127.0.0.1", 1),
    })


def session(user, tenant, role="TENANT_MEMBER"):
    return AuthenticatedSession(str(user), role, str(tenant),
                                "m@example.invalid", "Membro", False)


def directory(tenant, user, cycle, *, role="TENANT_MEMBER", offset=0,
              has_more=False, items=None):
    return {"tenant_id": str(tenant), "user_id": str(user), "role": role,
            "offset": offset, "has_more": has_more,
            "items": items if items is not None else [{"cycle_id": str(cycle)}]}


def workspace(tenant, user, cycle, member, contribution, *, role="TENANT_MEMBER",
              offset=0, has_more=False, items=None):
    if items is None:
        items = [{"contribution_id": str(contribution),
                  "membership_id": str(member), "competence": "2026-12",
                  "due_date": "2026-12-31", "due_cents": 15000,
                  "paid_cents": 5000, "payment_status": "PARCIAL",
                  "pending_manual_cents": 0}]
    return {"tenant_id": str(tenant), "user_id": str(user), "role": role,
            "cycle_id": str(cycle), "membership_id": str(member),
            "offset": offset, "has_more": has_more, "items": items,
            "summary": {"cycle_id": str(cycle), "membership_id": str(member),
                        "obligation_cents": 15000, "paid_cents": 5000,
                        "manual_pending_cents": 0, "contested_receipts": 0,
                        "bank_reconciled": False}, "reserves": None}


class ReadConnection:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []

    async def fetchrow(self, sql, *args):
        self.calls.append((sql, args))
        value = self.rows.pop(0)
        return {"payload": json.dumps(value)}


@pytest.mark.asyncio
async def test_member_annual_preview_uses_v23_and_returns_exact_totals_no_store():
    tenant, user, cycle, member, contribution = (uuid.uuid4() for _ in range(5))
    s = session(user, tenant)
    conn = ReadConnection([directory(tenant, user, cycle),
                           workspace(tenant, user, cycle, member, contribution)])
    response = Response()
    result = await get_member_annual_preview(str(tenant), request(), response,
                                             2026, s, conn)
    assert result.contribution_count == 1
    assert result.pending_count == 1
    assert str(result.total_due) == "150.00"
    assert str(result.amount_paid_recorded) == "50.00"
    assert response.headers["cache-control"] == "no-store"
    assert len(conn.calls) == 2
    assert all("fr_v23_" in sql for sql, _ in conn.calls)
    assert all(args[0] == "x" * 40 and args[1] == tenant for _, args in conn.calls)


@pytest.mark.asyncio
async def test_v23_annual_summary_rejects_directory_identity_drift_before_workspace():
    tenant, other, user, cycle = (uuid.uuid4() for _ in range(4))
    conn = ReadConnection([directory(other, user, cycle)])
    with pytest.raises(HTTPException) as exc:
        await annual_contribution_totals(conn, request(), tenant, 2026,
                                         session(user, tenant))
    assert exc.value.status_code == 503
    assert len(conn.calls) == 1


@pytest.mark.asyncio
async def test_v23_annual_summary_rejects_workspace_identity_drift():
    tenant, user, cycle, member, contribution = (uuid.uuid4() for _ in range(5))
    altered = workspace(tenant, uuid.uuid4(), cycle, member, contribution)
    conn = ReadConnection([directory(tenant, user, cycle), altered])
    with pytest.raises(HTTPException) as exc:
        await annual_contribution_totals(conn, request(), tenant, 2026,
                                         session(user, tenant))
    assert exc.value.status_code == 503
    assert len(conn.calls) == 2


@pytest.mark.asyncio
async def test_v23_annual_summary_rejects_duplicate_cycle_without_double_counting():
    tenant, user, cycle = (uuid.uuid4() for _ in range(3))
    first_ids = [uuid.uuid4() for _ in range(50)]
    page = directory(tenant, user, cycle, has_more=True,
                     items=[{"cycle_id": str(value)} for value in first_ids])
    second = directory(tenant, user, cycle, offset=50)
    second["items"] = [{"cycle_id": str(first_ids[0])}]
    conn = ReadConnection([page, second])
    with pytest.raises(HTTPException) as exc:
        await annual_contribution_totals(conn, request(), tenant, 2026,
                                         session(user, tenant))
    assert exc.value.status_code == 503
    assert len(conn.calls) == 2


@pytest.mark.asyncio
async def test_non_member_cannot_use_member_annual_preview():
    tenant, user, cycle = (uuid.uuid4() for _ in range(3))
    conn = ReadConnection([])
    with pytest.raises(HTTPException) as exc:
        await get_member_annual_preview(str(tenant), request(), Response(), 2026,
                                        session(user, tenant, "TENANT_ADMIN"), conn)
    assert exc.value.status_code == 403
    assert conn.calls == []


def test_annual_preview_route_is_bound_to_attested_read_transaction():
    import inspect
    from app.routers.contributions import get_member_annual_preview, list_v23_contributions, get_admin_annual_preview
    from app.routers.product_v23 import read_only_transaction

    for route in (get_member_annual_preview, get_admin_annual_preview):
        parameter = inspect.signature(route).parameters["conn"]
        assert parameter.default.dependency is read_only_transaction


def test_projection_sql_is_limited_to_v23_projections():
    from app.v23_contribution_read import _DIRECTORY, _WORKSPACE

    assert _DIRECTORY == "SELECT public.fr_v23_cycle_directory($1,$2,$3)::text AS payload"
    assert _WORKSPACE == "SELECT public.fr_v23_workspace($1,$2,$3,$4)::text AS payload"
    for statement in (_DIRECTORY, _WORKSPACE):
        assert "contributions " not in statement.lower()
        assert "memberships " not in statement.lower()


@pytest.mark.asyncio
async def test_admin_annual_summary_uses_admin_workspace_and_does_not_expose_other_tenant():
    from app.routers.contributions import get_admin_annual_preview

    tenant, user, cycle, member, contribution = (uuid.uuid4() for _ in range(5))
    admin_session = session(user, tenant, "TENANT_ADMIN")
    admin_workspace = workspace(tenant, user, cycle, member, contribution,
                                role="TENANT_ADMIN")
    admin_workspace["membership_id"] = None
    admin_workspace["summary"] = {
        "cycle_id": str(cycle), "obligation_cents": 15000, "paid_cents": 5000,
        "manual_pending_cents": 0, "contested_receipts": 0,
        "bank_reconciled": False, "manual_documented_cents": 5000,
        "member_capital_documented_cents": 5000,
    }
    admin_workspace["reserves"] = {
        "documented_cents": 5000, "contested_cents": 0, "reserved_cents": 0,
        "unreserved_documented_cents": 5000, "reserve_deficit_cents": 0,
        "bank_available_cents": 0, "bank_reconciled": False,
        "payout_authorized": False,
    }
    conn = ReadConnection([directory(tenant, user, cycle, role="TENANT_ADMIN"),
                           admin_workspace])
    response = Response()
    result = await get_admin_annual_preview(str(tenant), request(), response,
                                            2026, admin_session, conn)
    assert result.contribution_count == 1
    assert result.total_due == Decimal("150.00")
    assert result.amount_paid_recorded == Decimal("50.00")
    assert response.headers["cache-control"] == "no-store"
    assert len(conn.calls) == 2


@pytest.mark.asyncio
async def test_annual_preview_uses_one_executor_per_read_call(monkeypatch):
    from app.routers.product_v23 import V23ReadTransaction
    tenant, user, cycle, member, contribution = (uuid.uuid4() for _ in range(5))
    queued = [directory(tenant, user, cycle),
              workspace(tenant, user, cycle, member, contribution)]
    executors = []
    async def single_use(self, sql, *args):
        if self._used:
            raise AssertionError("read executor reused")
        self._used = True
        executors.append(self)
        return {"payload": json.dumps(queued.pop(0))}
    monkeypatch.setattr(V23ReadTransaction, "fetchrow", single_use)
    result = await annual_contribution_totals(V23ReadTransaction(), request(), tenant,
                                              2026, session(user, tenant))
    assert result["contribution_count"] == 1
    assert len(executors) == 2 and len({id(item) for item in executors}) == 2


@pytest.mark.asyncio
async def test_v23_contribution_list_returns_only_attested_workspace_fields_for_member():
    tenant, user, cycle, member, contribution = (uuid.uuid4() for _ in range(5))
    conn = ReadConnection([directory(tenant, user, cycle),
                           workspace(tenant, user, cycle, member, contribution)])
    result = await v23_contribution_list(conn, request(), tenant, session(user, tenant))
    assert result == {"source": "POSTGRESQL_V23_ATTESTED", "consistency": "PER_ATTESTED_READ",
                      "tenant_id": str(tenant), "user_id": str(user),
                      "role": "TENANT_MEMBER", "items": [{
        "tenant_id": str(tenant), "cycle_id": str(cycle),
        "contribution_id": str(contribution), "membership_id": str(member),
        "competence": "2026-12", "due_date": "2026-12-31",
        "due_cents": 15000, "paid_cents": 5000, "payment_status": "PARCIAL"}]}
    assert len(conn.calls) == 2 and all("fr_v23_" in sql for sql, _ in conn.calls)
    assert all(args[0] == "x" * 40 for _, args in conn.calls)


@pytest.mark.asyncio
async def test_v23_contribution_list_uses_one_executor_per_read_call(monkeypatch):
    from app.routers.product_v23 import V23ReadTransaction
    tenant, user, cycle, member, contribution = (uuid.uuid4() for _ in range(5))
    queued = [directory(tenant, user, cycle),
              workspace(tenant, user, cycle, member, contribution)]
    executors = []
    async def single_use(self, sql, *args):
        if self._used:
            raise AssertionError("read executor reused")
        self._used = True
        executors.append(self)
        return {"payload": json.dumps(queued.pop(0))}
    monkeypatch.setattr(V23ReadTransaction, "fetchrow", single_use)
    result = await v23_contribution_list(V23ReadTransaction(), request(), tenant,
                                         session(user, tenant))
    assert len(result["items"]) == 1
    assert len(executors) == 2 and len({id(item) for item in executors}) == 2


@pytest.mark.asyncio
async def test_v23_contribution_list_rejects_tenant_or_role_mismatch_before_sql():
    tenant, other, user = (uuid.uuid4() for _ in range(3))
    conn = ReadConnection([])
    with pytest.raises(HTTPException) as exc:
        await v23_contribution_list(conn, request(), tenant,
                                    session(user, other, "TENANT_MEMBER"))
    assert exc.value.status_code == 403 and conn.calls == []


@pytest.mark.asyncio
async def test_v23_contribution_list_rejects_duplicate_across_workspace_pages():
    tenant, user, cycle, member, contribution = (uuid.uuid4() for _ in range(5))
    first_items = [{"contribution_id": str(contribution if n == 0 else uuid.uuid4()),
                    "membership_id": str(member), "competence": f"2026-{n % 12 + 1:02d}",
                    "due_date": "2026-12-31", "due_cents": 15000,
                    "paid_cents": 5000, "payment_status": "PARCIAL",
                    "pending_manual_cents": 0} for n in range(50)]
    first = workspace(tenant, user, cycle, member, contribution,
                      has_more=True, items=first_items)
    second = workspace(tenant, user, cycle, member, contribution, offset=50,
                       items=[first_items[0]])
    conn = ReadConnection([directory(tenant, user, cycle), first, second])
    with pytest.raises(HTTPException) as exc:
        await v23_contribution_list(conn, request(), tenant, session(user, tenant))
    assert exc.value.status_code == 503 and len(conn.calls) == 3


def test_v23_contribution_route_uses_attested_read_transaction():
    import inspect
    from app.routers.product_v23 import read_only_transaction
    assert inspect.signature(list_v23_contributions).parameters["conn"].default.dependency is read_only_transaction


@pytest.mark.asyncio
async def test_v23_contribution_route_rejects_master_before_database_and_no_store():
    tenant, user = uuid.uuid4(), uuid.uuid4()
    conn, response = ReadConnection([]), Response()
    with pytest.raises(HTTPException) as exc:
        await list_v23_contributions(tenant, request(), response,
            AuthenticatedSession(str(user), "MASTER", None, "m@example.invalid", "Master", True), conn)
    assert exc.value.status_code == 403
    assert exc.value.headers["Cache-Control"] == "no-store"
    assert conn.calls == []


@pytest.mark.asyncio
async def test_v23_contribution_route_is_no_store_and_returns_scoped_projection():
    tenant, user, cycle, member, contribution = (uuid.uuid4() for _ in range(5))
    conn = ReadConnection([directory(tenant, user, cycle),
                           workspace(tenant, user, cycle, member, contribution)])
    response = Response()
    result = await list_v23_contributions(tenant, request(), response,
                                          session(user, tenant), conn)
    assert response.headers["cache-control"] == "no-store"
    assert result["tenant_id"] == str(tenant)
    assert result["items"][0]["membership_id"] == str(member)


@pytest.mark.parametrize("due,paid,status", [
    (0, 0, "PENDENTE"),
    (-1, 0, "PENDENTE"),
    (15000, 1, "PENDENTE"),
    (15000, 0, "PARCIAL"),
    (15000, 15000, "PARCIAL"),
    (15000, 14999, "QUITADA"),
    (15000, 15001, "QUITADA"),
    (15000, -1, "PARCIAL"),
    (True, 0, "PENDENTE"),
])
def test_r105c206_invalid_contribution_amount(due, paid, status):
    from app.v23_contribution_read import _validate_contribution_amount
    with pytest.raises(HTTPException) as exc:
        _validate_contribution_amount({
            "due_cents": due,
            "paid_cents": paid,
            "payment_status": status,
        })
    assert exc.value.status_code == 503


@pytest.mark.parametrize("due,paid,status", [
    (15000, 0, "PENDENTE"),
    (15000, 5000, "PARCIAL"),
    (15000, 15000, "QUITADA"),
    (25000, 0, "PENDENTE"),
    (5000, 0, "PENDENTE"),
    (5000, 2500, "PARCIAL"),
    (5000, 5000, "QUITADA"),
    (14999, 0, "PENDENTE"),
])
def test_r105c206_valid_contribution_amount(due, paid, status):
    from app.v23_contribution_read import _validate_contribution_amount
    _validate_contribution_amount({
        "due_cents": due,
        "paid_cents": paid,
        "payment_status": status,
    })


@pytest.mark.asyncio
async def test_r105c206_annual_rejects_cross_tenant_before_sql():
    tenant, other, user = (uuid.uuid4() for _ in range(3))
    conn = ReadConnection([])
    with pytest.raises(HTTPException) as exc:
        await annual_contribution_totals(
            conn, request(), tenant, 2026,
            session(user, other)
        )
    assert exc.value.status_code == 403
    assert conn.calls == []
