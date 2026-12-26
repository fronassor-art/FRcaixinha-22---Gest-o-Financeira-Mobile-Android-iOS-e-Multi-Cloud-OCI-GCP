"""Authenticated V2.3 projection for the existing tenant dashboard contract."""
from uuid import UUID

from fastapi import HTTPException, Request

from .dependencies import AuthenticatedSession, bearer_token
from .routers.product_v23 import readback_payload

_DASHBOARD = "SELECT public.fr_v23_dashboard($1,$2)::text AS payload"


def _invalid():
    raise HTTPException(503, "Painel indisponível ou inconsistente.",
                        headers={"Cache-Control": "no-store"})


async def read_tenant_dashboard(conn, request: Request, tenant_id: UUID,
                                session: AuthenticatedSession):
    if (type(tenant_id) is not UUID or type(session) is not AuthenticatedSession
            or session.role not in ("TENANT_ADMIN", "TENANT_MEMBER")
            or session.tenant_id != str(tenant_id)):
        raise HTTPException(403, "Consulta fora do escopo autorizado.",
                            headers={"Cache-Control": "no-store"})
    row = await conn.fetchrow(_DASHBOARD, bearer_token(request), tenant_id)
    data = readback_payload(row)
    required = {"source", "tenant_id", "role", "quota_count_visible",
                "contribution_count_visible", "loan_count_visible",
                "financial_operations"}
    if session.role == "TENANT_ADMIN":
        required.add("member_count_visible")
    if set(data) != required:
        _invalid()
    if (data["source"] != "POSTGRESQL_RLS"
            or data["tenant_id"] != str(tenant_id)
            or data["role"] != session.role
            or data["financial_operations"] != "PENDING_BANK_RECONCILIATION"):
        _invalid()
    for key in ("quota_count_visible", "contribution_count_visible", "loan_count_visible"):
        if type(data[key]) is not int or not 0 <= data[key] <= 2**63 - 1:
            _invalid()
    if session.role == "TENANT_ADMIN":
        if (type(data["member_count_visible"]) is not int
                or not 0 <= data["member_count_visible"] <= 2**63 - 1):
            _invalid()
    return data
