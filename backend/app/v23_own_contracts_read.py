"""Authenticated V2.3 projection for a member's own contract acceptances."""
from uuid import UUID

from fastapi import HTTPException, Request

from .dependencies import AuthenticatedSession, bearer_token
from .routers.product_v23 import readback_payload

_CONTRACTS = "SELECT public.fr_v23_own_contracts($1,$2)::text AS payload"
_REQUIRED = {"id", "document_id", "kind", "version", "sha256",
             "source_reference", "accepted_at"}


async def read_own_tenant_contracts(conn, request: Request, tenant_id: UUID,
                                    session: AuthenticatedSession):
    if (type(tenant_id) is not UUID or type(session) is not AuthenticatedSession
            or session.role not in ("TENANT_ADMIN", "TENANT_MEMBER")
            or session.tenant_id != str(tenant_id)):
        raise HTTPException(403, "Consulta fora do escopo autorizado.",
                            headers={"Cache-Control": "no-store"})
    row = await conn.fetchrow(_CONTRACTS, bearer_token(request), tenant_id)
    data = readback_payload(row)
    if (type(data) is not dict or set(data) != {"source", "tenant_id", "contracts"}
            or data["source"] != "POSTGRESQL_RLS" or data["tenant_id"] != str(tenant_id)
            or type(data["contracts"]) is not list or len(data["contracts"]) > 100):
        raise HTTPException(503, "Contratos indisponíveis ou inconsistentes.",
                            headers={"Cache-Control": "no-store"})
    for item in data["contracts"]:
        if (type(item) is not dict or set(item) != _REQUIRED
                or type(item["sha256"]) is not str or len(item["sha256"]) != 64
                or type(item["accepted_at"]) is not str):
            raise HTTPException(503, "Contratos indisponíveis ou inconsistentes.",
                                headers={"Cache-Control": "no-store"})
    return data["contracts"]
