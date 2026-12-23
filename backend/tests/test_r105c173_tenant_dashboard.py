import asyncio
import json
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import HTTPException, Request

from backend.app.dependencies import AuthenticatedSession
from backend.app.routers import tenants
from backend.app.v23_dashboard_read import read_tenant_dashboard
from backend.app.v23_read_boundary import DASHBOARD_PROSRC, EXPECTED_R105C173_DASHBOARD_SOURCE_SHA256
from backend.app.v23_sql_contract import PRODUCT_SQL


def _request(token="a" * 48):
    return Request({"type": "http", "method": "GET", "headers": [(b"authorization", f"Bearer {token}".encode())], "scheme": "https", "server": ("test", 443), "path": "/"})


def _session(role, tenant):
    return AuthenticatedSession(str(uuid4()), role, str(tenant), "person@example.test", "Pessoa", False)


@pytest.mark.parametrize("role,extra", [("TENANT_ADMIN", {"member_count_visible": 3}), ("TENANT_MEMBER", {})])
def test_dashboard_projection_preserves_exact_role_shape_and_bound_auth(role, extra):
    tenant = uuid4()
    session = _session(role, tenant)
    payload = {
        "source": "POSTGRESQL_RLS", "tenant_id": str(tenant), "role": role,
        "quota_count_visible": 2, "contribution_count_visible": 5,
        "loan_count_visible": 1, "financial_operations": "PENDING_BANK_RECONCILIATION",
        **extra,
    }

    class Conn:
        calls = []
        async def fetchrow(self, statement, *args):
            self.calls.append((statement, args))
            return {"payload": json.dumps(payload)}

    conn = Conn()
    result = asyncio.run(read_tenant_dashboard(conn, _request(), tenant, session))
    assert result == payload
    assert conn.calls == [("SELECT public.fr_v23_dashboard($1,$2)::text AS payload", ("a" * 48, tenant))]
    assert PRODUCT_SQL[conn.calls[0][0]] == 2


def test_dashboard_rejects_wrong_scope_and_inexact_projection():
    tenant = uuid4()
    session = _session("TENANT_MEMBER", tenant)

    class Conn:
        async def fetchrow(self, *_):
            return {"payload": json.dumps({"source": "POSTGRESQL_RLS", "tenant_id": str(tenant), "role": "TENANT_MEMBER", "quota_count_visible": 1, "contribution_count_visible": 1, "loan_count_visible": 0, "financial_operations": "PENDING_BANK_RECONCILIATION", "fabricated": 1})}

    with pytest.raises(HTTPException) as error:
        asyncio.run(read_tenant_dashboard(Conn(), _request(), tenant, session))
    assert error.value.status_code == 503


def test_member_list_rejects_before_requesting_financial_connection(monkeypatch):
    tenant = uuid4()
    session = _session("TENANT_MEMBER", tenant)

    def forbidden_connection(*args, **kwargs):
        raise AssertionError("financial connection was requested before role denial")

    monkeypatch.setattr(tenants, "get_rls_db_connection", forbidden_connection)
    dependency = tenants._tenant_admin_connection(str(tenant), _request(), session)
    with pytest.raises(HTTPException) as error:
        asyncio.run(dependency.__anext__())
    assert error.value.status_code == 403


def test_dashboard_candidate_prosrc_matches_attested_source_and_is_reversible():
    root = Path(__file__).resolve().parents[1]
    candidate = (root / "migrations/candidates/r105c173_tenant_dashboard_v23.sql").read_text()
    rollback = (root / "migrations/candidates/r105c173_tenant_dashboard_v23_rollback.sql").read_text()
    source = candidate.split("AS $$", 1)[1].split("$$;", 1)[0]
    assert source == DASHBOARD_PROSRC
    import hashlib
    assert hashlib.sha256(source.encode()).hexdigest() == EXPECTED_R105C173_DASHBOARD_SOURCE_SHA256
    assert "R105C173_IDENTITY_BOUNDARY" in candidate
    assert "R105C173_ROLLBACK_IDENTITY" in rollback
    assert "R105C173_QUOTA_ACL_PRESTATE" in candidate
    assert "GRANT INSERT,UPDATE,DELETE ON public.quotas TO frcaixinha_app_role" in rollback
    assert "acl.grantor<>c.relowner OR acl.is_grantable" in rollback
    assert "DROP FUNCTION public.fr_v23_dashboard(text,uuid)" in rollback
    assert "GRANT ALL PRIVILEGES" not in rollback
    assert "R105C173_ROLLBACK_ACL_RESTORE_FAILED" in rollback
