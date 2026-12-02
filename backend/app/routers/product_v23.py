"""V2.3 transactional API; default runtime has no authorized provider.
CI overrides only in its isolated test application, never in production.
"""
import json
from datetime import date
from typing import Annotated, Literal
from uuid import UUID
import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import AwareDatetime, BaseModel, BeforeValidator, ConfigDict, Field
from ..dependencies import bearer_token
from ..v23_transaction import V23Transaction, require_v23_runtime_release

class PrivateProductRoute(APIRoute):
    """Do not echo evidence references or cache private V2.3 responses."""
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def guarded(request):
            try:
                response = await handler(request)
            except RequestValidationError:
                raise HTTPException(422, "Dados financeiros inválidos.",
                                    headers={"Cache-Control": "no-store"}) from None
            except HTTPException as exc:
                raise HTTPException(exc.status_code, exc.detail,
                                    headers={**(exc.headers or {}), "Cache-Control": "no-store"}) from None
            response.headers["Cache-Control"] = "no-store"
            return response
        return guarded


router=APIRouter(prefix="/tenants/{tenant_id}/v23",tags=["FR Finance V2.3"],
                 route_class=PrivateProductRoute)

async def unreleased_transaction(_release=Depends(require_v23_runtime_release)):
    # The original application owns the pool and commits each SQL operation.
    # No pool is acquired while the release gate denies execution.
    return V23Transaction()

class Strict(BaseModel):
    model_config=ConfigDict(extra="forbid")

class PolicyInput(Strict):
    request_id: UUID
    start: date
    first_due: date
    last_due: date
    closing: date
    quota_cents: int=Field(strict=True,gt=0,le=100000000)
    admin_bps: int=Field(strict=True,ge=0,le=10000)
    late_days: int=Field(strict=True,ge=1,le=3650)
    late_competences: int=Field(strict=True,ge=1,le=120)
    mode: Literal["MANUAL","MERCADO_PAGO","HYBRID"]
    document_id: UUID

def explicit_acceptance(value):
    if value is not True:
        raise ValueError("Aceite exige confirmação booleana explícita.")
    return value

Accepted=Annotated[Literal[True],BeforeValidator(explicit_acceptance)]

class CycleInput(PolicyInput):
    policy_hash: str=Field(pattern=r"^[0-9a-f]{64}$")
    accepted: Accepted

class ConsentInput(Strict):
    policy_hash: str=Field(pattern=r"^[0-9a-f]{64}$")
    joined: date
    quotas: int=Field(strict=True,ge=1,le=400)
    accepted: Accepted

class CycleInvitationInput(Strict):
    membership_id: UUID
    joined: date
    quotas: int=Field(strict=True,ge=1,le=400)
    expires_at: AwareDatetime

class AdmissionInput(Strict):
    membership_id: UUID
    joined: date
    quotas: int=Field(strict=True,ge=1,le=400)

class ReceiptInput(Strict):
    request_id: UUID
    contribution_id: UUID
    cents: int=Field(strict=True,gt=0,le=100000000)
    method: Literal["DINHEIRO","PIX_EXTERNO","TRANSFERENCIA","DEPOSITO"]
    occurred: date
    reference: str=Field(min_length=3,max_length=100)
    evidence_ref: str=Field(min_length=3,max_length=160)

class ReservationInput(Strict):
    request_id: UUID
    action: Literal["HOLD","RELEASE"]
    cents: int=Field(strict=True,gt=0,le=100000000000)
    related_hold: UUID|None=None
    reason: str=Field(min_length=8,max_length=160)

class ExpenseInput(Strict):
    request_id: UUID
    action: Literal["RECORD","CONFIRM","REVERSE"]
    original_id: UUID|None=None
    cents: int=Field(strict=True,gt=0,le=100000000)
    occurred: date
    reference: str=Field(min_length=3,max_length=100)
    evidence_ref: str=Field(min_length=3,max_length=160)
    accepted: Accepted

class ExitInput(Strict):
    request_id: UUID
    policy_hash: str=Field(pattern=r"^[0-9a-f]{64}$")
    accepted: Accepted

class ReviewInput(Strict):
    request_id: UUID
    occurred: date
    evidence_ref: str=Field(min_length=3,max_length=160)

async def call(operation):
    try:
        result=await operation
    except asyncpg.PostgresError as exc:
        if exc.sqlstate=="42501": raise HTTPException(403,"Operação fora do escopo autorizado.") from None
        if exc.sqlstate in ("23505","23514","P0001"): raise HTTPException(409,"Conflito ou pendência financeira.") from None
        if exc.sqlstate=="22023": raise HTTPException(422,"Dados incompatíveis com a política do ciclo.") from None
        raise HTTPException(503,"Integração transacional indisponível.") from None
    except (OSError, TimeoutError, asyncpg.InterfaceError):
        # A transport failure may follow an unknown commit outcome. Never retry here.
        raise HTTPException(503,"Resultado transacional não confirmado.") from None
    if result is None: raise HTTPException(503,"Resultado transacional não confirmado.")
    try:
        return dict(result)
    except (TypeError, ValueError):
        raise HTTPException(503,"Resultado transacional não confirmado.") from None


def readback_payload(row):
    """Return only an object from SQL readback; never leak a malformed payload."""
    try:
        value = json.loads(row["payload"])
        if type(value) is not dict:
            raise ValueError("invalid readback")
        return value
    except (KeyError, TypeError, ValueError):
        raise HTTPException(503,"Resultado transacional não confirmado.") from None

@router.get("/capabilities")
async def capabilities(tenant_id:UUID):
    return {"contract":"FR_FINANCE_V23_TRANSACTION_V1","available":False,"manual_receipts_enabled":False,
            "cycle_writes_enabled":False,"real_payments_enabled":False,"production_authorized":False}

@router.post("/policies/preview")
async def preview_policy(tenant_id:UUID,p:PolicyInput,request:Request,conn=Depends(unreleased_transaction)):
    return await call(conn.fetchrow("SELECT public.fr_v23_preview($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13) AS policy_hash",
        bearer_token(request),tenant_id,p.request_id,p.start,p.first_due,p.last_due,p.closing,p.quota_cents,p.admin_bps,p.late_days,p.late_competences,p.mode,p.document_id))

@router.get("/cycles/{cycle_id}/policy")
async def read_policy(tenant_id:UUID,cycle_id:UUID,request:Request,conn=Depends(unreleased_transaction)):
    return await call(conn.fetchrow("SELECT * FROM public.fr_v23_read_policy($1,$2,$3)",bearer_token(request),tenant_id,cycle_id))

@router.post("/cycles/{cycle_id}/policy-acceptance")
async def accept_policy(tenant_id:UUID,cycle_id:UUID,p:ConsentInput,request:Request,conn=Depends(unreleased_transaction)):
    return await call(conn.fetchrow("SELECT public.fr_v23_accept_policy($1,$2,$3,$4,$5,$6) AS consent_id",
        bearer_token(request),tenant_id,cycle_id,p.policy_hash,p.joined,p.quotas))

@router.post("/cycles")
async def create_cycle(tenant_id:UUID,p:CycleInput,request:Request,conn=Depends(unreleased_transaction)):
    return await call(conn.fetchrow("SELECT public.fr_v23_cycle($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14) AS cycle_id",
        bearer_token(request),tenant_id,p.request_id,p.start,p.first_due,p.last_due,p.closing,p.quota_cents,p.admin_bps,p.late_days,p.late_competences,p.mode,p.document_id,p.policy_hash))

@router.post("/cycles/{cycle_id}/admissions")
async def admit(tenant_id:UUID,cycle_id:UUID,p:AdmissionInput,request:Request,conn=Depends(unreleased_transaction)):
    return await call(conn.fetchrow("SELECT public.fr_v23_admit($1,$2,$3,$4,$5,$6) AS obligations",
        bearer_token(request),tenant_id,cycle_id,p.membership_id,p.joined,p.quotas))

@router.post("/manual-receipts")
async def record(tenant_id:UUID,p:ReceiptInput,request:Request,conn=Depends(unreleased_transaction)):
    return await call(conn.fetchrow("SELECT public.fr_v23_record($1,$2,$3,$4,$5,$6,$7,$8,$9) AS receipt_id",
        bearer_token(request),tenant_id,p.request_id,p.contribution_id,p.cents,p.method,p.occurred,p.reference,p.evidence_ref))

@router.post("/manual-receipts/{receipt_id}/{action}")
async def review(tenant_id:UUID,receipt_id:UUID,action:Literal["CONFIRM","REVERSE","CONTEST"],p:ReviewInput,request:Request,conn=Depends(unreleased_transaction)):
    return await call(conn.fetchrow("SELECT public.fr_v23_review($1,$2,$3,$4,$5,$6,$7) AS state",
        bearer_token(request),tenant_id,receipt_id,action,p.request_id,p.occurred,p.evidence_ref))

@router.get("/manual-receipts/{receipt_id}")
async def read_receipt(tenant_id:UUID,receipt_id:UUID,request:Request,conn=Depends(unreleased_transaction)):
    return await call(conn.fetchrow("SELECT * FROM public.fr_v23_receipt($1,$2,$3)",bearer_token(request),tenant_id,receipt_id))

@router.get("/cycles/{cycle_id}/financial-summary")
async def cycle_summary(tenant_id:UUID,cycle_id:UUID,request:Request,conn=Depends(unreleased_transaction)):
    return await call(conn.fetchrow("SELECT * FROM public.fr_v23_cycle_summary($1,$2,$3)",bearer_token(request),tenant_id,cycle_id))

@router.get("/cycles/{cycle_id}/my-contributions")
async def member_summary(tenant_id:UUID,cycle_id:UUID,request:Request,conn=Depends(unreleased_transaction)):
    return await call(conn.fetchrow("SELECT * FROM public.fr_v23_member_summary($1,$2,$3)",bearer_token(request),tenant_id,cycle_id))

@router.get("/cycles/{cycle_id}/members/{membership_id}/contribution-position")
async def contribution_position(tenant_id:UUID,cycle_id:UUID,membership_id:UUID,reference_date:date,request:Request,conn=Depends(unreleased_transaction)):
    row=await call(conn.fetchrow("SELECT public.fr_v23_contribution_position($1,$2,$3,$4,$5)::text AS payload",
        bearer_token(request),tenant_id,cycle_id,membership_id,reference_date))
    return readback_payload(row)

@router.get("/cycles/{cycle_id}/members/{membership_id}/capital-days-scenario")
async def capital_days_scenario(tenant_id:UUID,cycle_id:UUID,membership_id:UUID,cutoff_exclusive:date,request:Request,conn=Depends(unreleased_transaction)):
    row=await call(conn.fetchrow("SELECT public.fr_v23_capital_days_scenario($1,$2,$3,$4,$5)::text AS payload",
        bearer_token(request),tenant_id,cycle_id,membership_id,cutoff_exclusive))
    return readback_payload(row)

@router.post("/cycles/{cycle_id}/members/{membership_id}/exit-request")
async def exit_request(tenant_id:UUID,cycle_id:UUID,membership_id:UUID,p:ExitInput,request:Request,conn=Depends(unreleased_transaction)):
    return await call(conn.fetchrow("SELECT public.fr_v23_exit_request($1,$2,$3,$4,$5,$6) AS request_id",
        bearer_token(request),tenant_id,cycle_id,membership_id,p.request_id,p.policy_hash))

@router.get("/cycles/{cycle_id}/members/{membership_id}/reconciliation-position")
async def reconciliation_position(tenant_id:UUID,cycle_id:UUID,membership_id:UUID,request:Request,conn=Depends(unreleased_transaction)):
    row=await call(conn.fetchrow("SELECT public.fr_v23_reconciliation_position($1,$2,$3,$4)::text AS payload",
        bearer_token(request),tenant_id,cycle_id,membership_id))
    return readback_payload(row)

@router.get("/cycles/{cycle_id}/members/{membership_id}/exit-request")
async def exit_position(tenant_id:UUID,cycle_id:UUID,membership_id:UUID,request:Request,conn=Depends(unreleased_transaction)):
    row=await call(conn.fetchrow("SELECT public.fr_v23_exit_position($1,$2,$3,$4)::text AS payload",
        bearer_token(request),tenant_id,cycle_id,membership_id))
    return readback_payload(row)

@router.get("/cycles/{cycle_id}/closing-basis")
async def closing_basis(tenant_id:UUID,cycle_id:UUID,cutoff_exclusive:date,request:Request,conn=Depends(unreleased_transaction)):
    row=await call(conn.fetchrow("SELECT public.fr_v23_closing_basis($1,$2,$3,$4)::text AS payload",
        bearer_token(request),tenant_id,cycle_id,cutoff_exclusive))
    return readback_payload(row)

@router.post("/cycles/{cycle_id}/expenses")
async def expense_event(tenant_id:UUID,cycle_id:UUID,p:ExpenseInput,request:Request,conn=Depends(unreleased_transaction)):
    return await call(conn.fetchrow("SELECT public.fr_v23_expense_event($1,$2,$3,$4,$5,$6,$7,$8,$9,$10) AS event_id",
        bearer_token(request),tenant_id,cycle_id,p.request_id,p.action,p.original_id,p.cents,p.occurred,p.reference,p.evidence_ref))

@router.get("/cycles/{cycle_id}/expenses")
async def expense_summary(tenant_id:UUID,cycle_id:UUID,request:Request,conn=Depends(unreleased_transaction)):
    row=await call(conn.fetchrow("SELECT public.fr_v23_expense_summary($1,$2,$3)::text AS payload",
        bearer_token(request),tenant_id,cycle_id))
    return readback_payload(row)

@router.get("/cycles/{cycle_id}/reserves")
async def read_reserves(tenant_id:UUID,cycle_id:UUID,request:Request,conn=Depends(unreleased_transaction)):
    return await call(conn.fetchrow("SELECT * FROM public.fr_v23_reserves($1,$2,$3)",bearer_token(request),tenant_id,cycle_id))

@router.post("/cycles/{cycle_id}/reserves")
async def reserve_event(tenant_id:UUID,cycle_id:UUID,p:ReservationInput,request:Request,conn=Depends(unreleased_transaction)):
    return await call(conn.fetchrow("SELECT public.fr_v23_reserve_event($1,$2,$3,$4,$5,$6,$7,$8) AS event_id",
        bearer_token(request),tenant_id,cycle_id,p.request_id,p.action,p.cents,p.related_hold,p.reason))

@router.get("/cycles")
async def cycle_directory(tenant_id:UUID,request:Request,offset:int=Query(0,ge=0,le=10000),conn=Depends(unreleased_transaction)):
    row=await call(conn.fetchrow("SELECT public.fr_v23_cycle_directory($1,$2,$3)::text AS payload",bearer_token(request),tenant_id,offset))
    return readback_payload(row)

@router.get("/cycles/{cycle_id}/workspace")
async def workspace(tenant_id:UUID,cycle_id:UUID,request:Request,offset:int=Query(0,ge=0,le=10000),conn=Depends(unreleased_transaction)):
    row=await call(conn.fetchrow("SELECT public.fr_v23_workspace($1,$2,$3,$4)::text AS payload",bearer_token(request),tenant_id,cycle_id,offset))
    return readback_payload(row)

@router.get("/form-options")
async def document_options(tenant_id:UUID,request:Request,offset:int=Query(0,ge=0,le=10000),conn=Depends(unreleased_transaction)):
    row=await call(conn.fetchrow("SELECT public.fr_v23_form_options($1,$2,NULL::uuid,'DOCUMENT',$3)::text AS payload",bearer_token(request),tenant_id,offset))
    return readback_payload(row)

@router.get("/cycles/{cycle_id}/form-options")
async def cycle_form_options(tenant_id:UUID,cycle_id:UUID,kind:Literal["ADMIT","CONFIRM","REVERSE","CONTEST","RELEASE"],request:Request,offset:int=Query(0,ge=0,le=10000),conn=Depends(unreleased_transaction)):
    row=await call(conn.fetchrow("SELECT public.fr_v23_form_options($1,$2,$3,$4,$5)::text AS payload",bearer_token(request),tenant_id,cycle_id,kind,offset))
    return readback_payload(row)
@router.post("/cycles/{cycle_id}/invitations")
async def invite_cycle(tenant_id:UUID,cycle_id:UUID,p:CycleInvitationInput,request:Request,conn=Depends(unreleased_transaction)):
    return await call(conn.fetchrow("SELECT public.fr_v23_invite($1,$2,$3,$4,$5,$6,$7) AS invitation_id",
        bearer_token(request),tenant_id,cycle_id,p.membership_id,p.joined,p.quotas,p.expires_at))

@router.post("/cycles/{cycle_id}/invitations/{invitation_id}/revoke")
async def revoke_cycle_invite(tenant_id:UUID,cycle_id:UUID,invitation_id:UUID,request:Request,conn=Depends(unreleased_transaction)):
    return await call(conn.fetchrow("SELECT public.fr_v23_revoke_invite($1,$2,$3,$4) AS state",
        bearer_token(request),tenant_id,cycle_id,invitation_id))
