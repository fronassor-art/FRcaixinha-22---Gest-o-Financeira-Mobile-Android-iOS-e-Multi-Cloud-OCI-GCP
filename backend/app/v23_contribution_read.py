"""Authenticated V2.3 contribution summary projection."""
from __future__ import annotations

from decimal import Decimal
import re
from uuid import UUID

from fastapi import HTTPException

from .dependencies import AuthenticatedSession, bearer_token
from .routers.product_v23 import V23ReadTransaction, _financial_workspace, readback_payload

_DIRECTORY = "SELECT public.fr_v23_cycle_directory($1,$2,$3)::text AS payload"
_WORKSPACE = "SELECT public.fr_v23_workspace($1,$2,$3,$4)::text AS payload"
_PAGE = 50
_MAX_CONTRIBUTIONS = 10_000
# Recorded amounts are not a new-cycle pricing decision.
# Historical records retain their documented nominal value.


def _validate_contribution_amount(item):
    due = item["due_cents"]
    paid = item["paid_cents"]
    status = item["payment_status"]
    if (type(due) is not int or type(paid) is not int
            or due <= 0
            or not 0 <= paid <= due
            or status not in ("PENDENTE", "PARCIAL", "QUITADA")
            or (status == "QUITADA") != (paid == due)
            or (status == "PENDENTE" and paid != 0)
            or (status == "PARCIAL" and not 0 < paid < due)):
        _blocked()


def _blocked():
    raise HTTPException(503, "Consulta V2.3 indisponível ou inconsistente.",
                        headers={"Cache-Control": "no-store"})

def _ci_stage(stage, exc=None):
    """Emit only fixed stage/type metadata in isolated CI, never query data."""
    import os
    if os.environ.get("GITHUB_ACTIONS") == "true" and os.environ.get("FRCAIXINHA_CI_ISOLATED") == "1":
        state = getattr(exc, "sqlstate", None) if exc is not None else None
        kind = type(exc).__name__ if exc is not None else None
        status = getattr(exc, "status_code", None) if exc is not None else None
        print(f"R105C144_CONTRIBUTION_READ={{\"stage\":{stage!r},\"exception\":{kind!r},\"sqlstate\":{state!r},\"status\":{status!r}}}", flush=True)


def _read_executor(conn):
    """Use a fresh one-call V23ReadTransaction for each SQL projection."""
    return V23ReadTransaction() if isinstance(conn, V23ReadTransaction) else conn


def _directory_page(value, tenant_id, session, offset):
    if (type(value) is not dict or value.get("tenant_id") != str(tenant_id)
            or value.get("user_id") != session.user_id
            or value.get("role") != session.role
            or type(value.get("offset")) is not int or value["offset"] != offset
            or type(value.get("has_more")) is not bool
            or type(value.get("items")) is not list
            or len(value["items"]) > _PAGE
            or value["has_more"] and len(value["items"]) != _PAGE):
        _blocked()
    return value


async def v23_contribution_list(conn, request, tenant_id: UUID,
                               session: AuthenticatedSession):
    """Return a bounded list from authenticated, attested V2.3 reads.

    Only fields supplied by the workspace contract are exposed. This does not
    synthesize quota rows, member names, due status, or receipt timestamps.
    """
    if (type(tenant_id) is not UUID or type(session) is not AuthenticatedSession
            or session.role not in ("TENANT_ADMIN", "TENANT_MEMBER")
            or session.tenant_id != str(tenant_id)):
        raise HTTPException(403, "Consulta fora do escopo autorizado.",
                            headers={"Cache-Control": "no-store"})
    token = bearer_token(request)
    cycles, seen_cycles = [], set()
    offset = 0
    stage = "directory_read"
    while True:
        try:
            raw = await _read_executor(conn).fetchrow(_DIRECTORY, token, tenant_id, offset)
            stage = "directory_contract"
            page = _directory_page(readback_payload(raw), tenant_id, session, offset)
            for item in page["items"]:
                if type(item) is not dict or type(item.get("cycle_id")) is not str:
                    _blocked()
                cycle = UUID(item["cycle_id"])
                if cycle in seen_cycles:
                    _blocked()
                seen_cycles.add(cycle)
                cycles.append(cycle)
            if len(cycles) > 200:
                _blocked()
            if not page["has_more"]:
                break
            offset += _PAGE
            if offset > 10_000:
                _blocked()
        except HTTPException as exc:
            _ci_stage(stage, exc)
            if not exc.headers or exc.headers.get("Cache-Control") != "no-store":
                raise HTTPException(exc.status_code, exc.detail,
                                    headers={**(exc.headers or {}), "Cache-Control": "no-store"}) from None
            raise
        except Exception as exc:
            _ci_stage(stage, exc)
            _blocked()

    rows, seen_rows = [], set()
    for cycle in cycles:
        offset = 0
        while True:
            try:
                stage = "workspace_read"
                raw = await _read_executor(conn).fetchrow(_WORKSPACE, token, tenant_id, cycle, offset)
                stage = "workspace_contract"
                workspace = _financial_workspace(readback_payload(raw), tenant_id,
                                                  cycle, offset)
                if (workspace.get("user_id") != session.user_id
                        or workspace.get("role") != session.role):
                    _blocked()
                for item in workspace["items"]:
                    _validate_contribution_amount(item)
                    ident = item["contribution_id"]
                    if ident in seen_rows or len(rows) >= _MAX_CONTRIBUTIONS:
                        _blocked()
                    seen_rows.add(ident)
                    rows.append({
                        "tenant_id": str(tenant_id), "cycle_id": str(cycle),
                        "contribution_id": ident,
                        "membership_id": item["membership_id"],
                        "competence": item["competence"],
                        "due_date": item["due_date"],
                        "due_cents": item["due_cents"],
                        "paid_cents": item["paid_cents"],
                        "payment_status": item["payment_status"],
                    })
                if not workspace["has_more"]:
                    break
                offset += _PAGE
                if offset > 10_000:
                    _blocked()
            except HTTPException as exc:
                _ci_stage(stage, exc)
                if not exc.headers or exc.headers.get("Cache-Control") != "no-store":
                    raise HTTPException(exc.status_code, exc.detail,
                                        headers={**(exc.headers or {}), "Cache-Control": "no-store"}) from None
                raise
            except Exception as exc:
                _ci_stage(stage, exc)
                _blocked()
    return {"source": "POSTGRESQL_V23_ATTESTED", "consistency": "PER_ATTESTED_READ",
            "tenant_id": str(tenant_id), "user_id": session.user_id,
            "role": session.role, "items": rows}


async def annual_contribution_totals(conn, request, tenant_id: UUID, year: int,
                                     session: AuthenticatedSession):
    if (type(tenant_id) is not UUID or type(year) is not int
            or not 2020 <= year <= 2100
            or type(session) is not AuthenticatedSession):
        raise HTTPException(422, "Consulta anual inválida.",
                            headers={"Cache-Control": "no-store"})
    if (session.role not in ("TENANT_ADMIN", "TENANT_MEMBER")
            or session.tenant_id != str(tenant_id)):
        raise HTTPException(403, "Consulta fora do escopo autorizado.",
                            headers={"Cache-Control": "no-store"})
    token = bearer_token(request)
    cycles, seen = [], set()
    offset = 0
    while True:
        try:
            raw = await _read_executor(conn).fetchrow(_DIRECTORY, token, tenant_id, offset)
            page = _directory_page(readback_payload(raw), tenant_id, session, offset)
            for item in page["items"]:
                if type(item) is not dict or type(item.get("cycle_id")) is not str:
                    _blocked()
                cycle = UUID(item["cycle_id"])
                if cycle in seen:
                    _blocked()
                seen.add(cycle)
                cycles.append(cycle)
            if len(cycles) > 200:
                _blocked()
            if not page["has_more"]:
                break
            offset += _PAGE
            if offset > 10_000:
                _blocked()
        except HTTPException:
            raise
        except Exception:
            _blocked()

    seen_items = set()
    count = pending = due = paid = rows_seen = 0
    for cycle in cycles:
        offset = 0
        while True:
            try:
                raw = await _read_executor(conn).fetchrow(_WORKSPACE, token, tenant_id, cycle, offset)
                workspace = _financial_workspace(readback_payload(raw), tenant_id,
                                                  cycle, offset)
                if (workspace.get("user_id") != session.user_id
                        or workspace.get("role") != session.role):
                    _blocked()
                for item in workspace["items"]:
                    competence = item["competence"]
                    if (type(competence) is not str
                            or re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", competence) is None):
                        _blocked()
                    _validate_contribution_amount(item)
                    ident = item["contribution_id"]
                    if ident in seen_items:
                        _blocked()
                    seen_items.add(ident)
                    rows_seen += 1
                    if rows_seen > 100_000:
                        _blocked()
                    if not competence.startswith(f"{year:04d}-"):
                        continue
                    count += 1
                    pending += int(item["payment_status"] != "QUITADA")
                    due += item["due_cents"]
                    paid += item["paid_cents"]
                if not workspace["has_more"]:
                    break
                offset += _PAGE
                if offset > 10_000:
                    _blocked()
            except HTTPException:
                raise
            except Exception:
                _blocked()
    if not 0 <= pending <= count <= 100_000 or paid > due:
        _blocked()
    return {"contribution_count": count, "pending_count": pending,
            "total_due": Decimal(due) / Decimal(100),
            "amount_paid_recorded": Decimal(paid) / Decimal(100)}
