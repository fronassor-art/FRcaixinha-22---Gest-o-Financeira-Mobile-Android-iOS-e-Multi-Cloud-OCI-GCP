"""Authenticated V2.3 projection for the established quota list API."""
from uuid import UUID

from fastapi import HTTPException, Request

from .dependencies import AuthenticatedSession, bearer_token
from .routers.product_v23 import readback_payload

_QUOTAS = "SELECT public.fr_v23_quota_directory($1,$2)::text AS payload"


def _invalid():
    raise HTTPException(503, "Cotas indisponíveis ou inconsistentes.",
                        headers={"Cache-Control": "no-store"})


async def read_tenant_quotas(conn, request: Request, tenant_id: UUID,
                             session: AuthenticatedSession):
    if (type(tenant_id) is not UUID or type(session) is not AuthenticatedSession
            or session.role not in ("TENANT_ADMIN", "TENANT_MEMBER")
            or session.tenant_id != str(tenant_id)):
        raise HTTPException(403, "Consulta fora do escopo autorizado.",
                            headers={"Cache-Control": "no-store"})
    row = await conn.fetchrow(_QUOTAS, bearer_token(request), tenant_id)
    data = readback_payload(row)
    if set(data) != {"source", "tenant_id", "role", "items"}:
        _invalid()
    if (data["source"] != "POSTGRESQL_RLS" or data["tenant_id"] != str(tenant_id)
            or data["role"] != session.role or type(data["items"]) is not list
            or len(data["items"]) > 400):
        _invalid()
    required = {"id", "tenant_id", "membership_id", "quota_number",
                "value_brl", "status", "created_at"}
    for item in data["items"]:
        if type(item) is not dict or set(item) != required:
            _invalid()
        if (item["tenant_id"] != str(tenant_id) or type(item["quota_number"]) is not int
                or item["quota_number"] < 1 or type(item["value_brl"]) not in (int, float, str)):
            _invalid()
    return data["items"]
