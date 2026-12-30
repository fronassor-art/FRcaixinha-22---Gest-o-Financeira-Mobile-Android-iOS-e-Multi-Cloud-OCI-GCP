"""V2.3 transactional API; default runtime has no authorized provider.
CI overrides only in its isolated test application, never in production.
"""
import json
import os
from datetime import date
from typing import Annotated, Literal
from uuid import UUID
import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import AwareDatetime, BaseModel, BeforeValidator, ConfigDict, Field
from ..dependencies import bearer_token
from ..v23_transaction import (
    V23ReadTransaction, V23Transaction, OracleManualReceiptTransaction,
    require_v23_runtime_release,
)
from ..v23_manual_boundary import ManualReceiptTransaction, require_manual_receipt_runtime_release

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

def _ci_route_diagnostic(stage, exc=None):
    """Log only a sanitized stage for the disposable CI harness."""
    import os
    if os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("FRCAIXINHA_CI_ISOLATED") != "1":
        return
    code = getattr(exc, "sqlstate", None) if exc is not None else None
    kind = type(exc).__name__ if exc is not None else None
    print(f"R105C127_ROUTE_STAGE={{\"stage\":\"{stage}\",\"exception\":{kind!r},\"sqlstate\":{code!r}}}", flush=True)

async def unreleased_transaction(_release=Depends(require_v23_runtime_release)):
    # The original application owns the pool and commits each SQL operation.
    # No pool is acquired while the release gate denies execution.
    return V23Transaction()


async def manual_receipt_transaction(_release=Depends(require_manual_receipt_runtime_release)):
    # The independent gate above remains unconditionally denied. Staging gets
    # its own adapter (which rechecks the gate before the pool); the original
    # isolated CI/local executor is not widened to permit Oracle.
    if os.environ.get("ENVIRONMENT") == "staging":
        return OracleManualReceiptTransaction()
    return ManualReceiptTransaction(V23Transaction())


async def read_only_transaction():
    """Existing SQL reads attest the deployed catalog per transaction."""
    return V23ReadTransaction()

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
        _ci_route_diagnostic("sql_error", exc)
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
    except (KeyError, TypeError, ValueError) as exc:
        _ci_route_diagnostic("payload", exc)
        raise HTTPException(503,"Resultado transacional não confirmado.") from None


# M42853: financial readback is a documentary projection of the existing SQL
# ledger contract, not an independent source of balance or payment authority.
# Fail closed before serialization; do not retry, repair or write any result.
def _financial_invalid():
    raise HTTPException(503, "Resultado financeiro inconsistente; revisão necessária.")


def _financial_fields(row, names):
    if type(row) is not dict or set(row) != set(names.split()):
        _financial_invalid()


def _financial_int(row, name):
    value = row.get(name)
    if type(value) is not int or not 0 <= value <= 2**63 - 1:
        _financial_invalid()
    return value


def _financial_id(value, expected=None):
    try:
        identifier = UUID(str(value))
        if identifier.int == 0 or (expected is not None and identifier != expected):
            raise ValueError()
    except (ValueError, TypeError, AttributeError):
        _financial_invalid()
    return identifier


def _financial_false(row, *fields):
    if any(row.get(name) is not False for name in fields):
        _financial_invalid()


def _financial_null(row, *fields):
    if any(name not in row or row[name] is not None for name in fields):
        _financial_invalid()


def _financial_scope(row, tenant, cycle, *, member=None, admin=False):
    _financial_id(row.get("tenant_id"), tenant)
    _financial_id(row.get("cycle_id"), cycle)
    _financial_id(row.get("user_id"))
    if row.get("role") not in (("TENANT_ADMIN",) if admin else ("TENANT_ADMIN", "TENANT_MEMBER")):
        _financial_invalid()
    if member is not None:
        _financial_id(row.get("membership_id"), member)


def _financial_summary(row, cycle, *, member=False):
    common = "cycle_id obligation_cents paid_cents manual_pending_cents contested_receipts bank_reconciled"
    _financial_fields(row, common + (" membership_id" if member else
                      " manual_documented_cents member_capital_documented_cents"))
    _financial_id(row["cycle_id"], cycle)
    due, paid, pending = (_financial_int(row, k) for k in
                         ("obligation_cents", "paid_cents", "manual_pending_cents"))
    _financial_int(row, "contested_receipts")
    _financial_false(row, "bank_reconciled")
    if paid > due or pending > due - paid:
        _financial_invalid()
    if member:
        _financial_id(row["membership_id"])
    else:
        cash = _financial_int(row, "manual_documented_cents")
        capital = _financial_int(row, "member_capital_documented_cents")
        if capital != paid or cash > capital:
            _financial_invalid()
    return row


def _financial_reserves(row):
    _financial_fields(row, "documented_cents contested_cents reserved_cents "
                      "unreserved_documented_cents reserve_deficit_cents bank_available_cents "
                      "bank_reconciled payout_authorized")
    d, c, r, free, deficit, bank = (_financial_int(row, k) for k in
        ("documented_cents", "contested_cents", "reserved_cents",
         "unreserved_documented_cents", "reserve_deficit_cents", "bank_available_cents"))
    _financial_false(row, "bank_reconciled", "payout_authorized")
    if bank != 0 or free != max(d-c-r, 0) or deficit != max(r+c-d, 0):
        _financial_invalid()
    return row


def _financial_expenses(row, tenant, cycle):
    _financial_fields(row, "tenant_id user_id role cycle_id pending_cents documented_cents "
                      "reversed_cents bank_reconciled profit_eligible production_authorized")
    _financial_scope(row, tenant, cycle, admin=True)
    for name in ("pending_cents", "documented_cents", "reversed_cents"):
        _financial_int(row, name)
    _financial_false(row, "bank_reconciled", "profit_eligible", "production_authorized")
    return row


def _financial_closing(row, tenant, cycle, cutoff):
    _financial_fields(row, "tenant_id user_id role cycle_id policy_hash cycle_start cutoff_exclusive basis "
                      "admin_bps member_bps admitted_members capital_days_cents capital_at_cutoff_cents "
                      "current_capital_cents current_documented_cash_cents current_documented_expense_cents "
                      "pending_expense_cents reversed_expense_cents pending_receipt_cents contested_receipt_cents "
                      "reserved_cents reserve_deficit_cents journal_transactions journal_at_or_after_cutoff "
                      "realized_revenue_cents recognized_loss_cents eligible_net_profit_cents admin_distribution_cents "
                      "member_distribution_cents cutoff_approved eligibility_decided bank_reconciled payout_authorized production_authorized")
    _financial_scope(row, tenant, cycle, admin=True)
    digest, weight, start = row["policy_hash"], row["capital_days_cents"], row["cycle_start"]
    if (type(digest) is not str or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest)
            or type(weight) is not str or not 1 <= len(weight) <= 30
            or any(c not in "0123456789" for c in weight) or (len(weight) > 1 and weight[0] == "0")):
        _financial_invalid()
    try:
        if type(start) is not str or date.fromisoformat(start).isoformat() != start or date.fromisoformat(start) >= cutoff:
            _financial_invalid()
    except ValueError:
        _financial_invalid()
    _financial_false(row, "cutoff_approved", "eligibility_decided", "bank_reconciled",
                     "payout_authorized", "production_authorized")
    _financial_null(row, "realized_revenue_cents", "recognized_loss_cents", "eligible_net_profit_cents",
                    "admin_distribution_cents", "member_distribution_cents")
    if (row.get("basis") != "DOCUMENTARY_CLOSING_REVIEW_CURRENT_EVIDENCE"
            or row.get("cutoff_exclusive") != cutoff.isoformat()):
        _financial_invalid()
    admin, member, capital, cash, expense, contested, reserved, deficit, count, outside = (
        _financial_int(row, k) for k in ("admin_bps", "member_bps", "current_capital_cents",
        "current_documented_cash_cents", "current_documented_expense_cents", "contested_receipt_cents",
        "reserved_cents", "reserve_deficit_cents", "journal_transactions", "journal_at_or_after_cutoff"))
    for key in ("admitted_members", "capital_at_cutoff_cents", "pending_expense_cents",
                "reversed_expense_cents", "pending_receipt_cents"):
        _financial_int(row, key)
    if (admin + member != 10000 or cash + expense != capital or contested > capital
            or deficit != max(reserved + contested - cash, 0) or outside > count
            or int(weight) < row["capital_at_cutoff_cents"]
            or (row["admitted_members"] == 0 and (capital or row["capital_at_cutoff_cents"]
                or row["pending_receipt_cents"] or weight != "0"))):
        _financial_invalid()
    return row


def _financial_reconciliation(row, tenant, cycle, member):
    _financial_fields(row, "tenant_id user_id role cycle_id membership_id policy_hash document_id mode basis "
                      "obligation_count obligation_cents manual_documented_cents unpaid_cents manual_pending_cents "
                      "manual_contested_cents active_pix_count active_pix_cents terminal_pix_attempts pix_obligation_count "
                      "historical_manual_overlap_count status provider_verified_cents independent_statement_cents "
                      "bank_reconciled provider_get_verified manual_fallback_authorized ledger_written "
                      "financial_effect_applied payment_marked_paid production_authorized")
    _financial_scope(row, tenant, cycle, member=member)
    _financial_id(row["document_id"])
    digest = row["policy_hash"]
    if type(digest) is not str or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
        _financial_invalid()
    _financial_false(row, "bank_reconciled", "provider_get_verified", "manual_fallback_authorized",
                     "ledger_written", "financial_effect_applied", "payment_marked_paid", "production_authorized")
    _financial_null(row, "provider_verified_cents", "independent_statement_cents")
    due, paid, unpaid, pending, contested, active, active_cents, terminal = (
        _financial_int(row, k) for k in ("obligation_cents", "manual_documented_cents", "unpaid_cents",
        "manual_pending_cents", "manual_contested_cents", "active_pix_count", "active_pix_cents",
        "terminal_pix_attempts"))
    obligations, pix_obligations, overlap = (_financial_int(row, k) for k in
        ("obligation_count", "pix_obligation_count", "historical_manual_overlap_count"))
    if (row.get("basis") != "DOCUMENTARY_CHANNEL_REVIEW"
            or row.get("mode") not in ("MANUAL", "MERCADO_PAGO", "HYBRID")
            or due != paid + unpaid or pending > unpaid or contested > paid or active_cents > unpaid
            or (active == 0) != (active_cents == 0) or active_cents < active
            or not overlap <= pix_obligations <= obligations
            or active > pix_obligations or pix_obligations > active + terminal
            or overlap > terminal or overlap + active > pix_obligations
            or row.get("status") != ("REVIEW_REQUIRED" if active or terminal or pending or contested
                                     else "DOCUMENTARY_ONLY")):
        _financial_invalid()
    if ((row["mode"] == "MANUAL" and (active or terminal or pix_obligations))
            or (row["mode"] == "MERCADO_PAGO" and (paid or pending or contested))):
        _financial_invalid()
    return row


def _financial_workspace(row, tenant, cycle, offset):
    _financial_scope(row, tenant, cycle)
    if type(row.get("offset")) is not int or row["offset"] != offset or type(row.get("has_more")) is not bool:
        _financial_invalid()
    items, summary, reserves = row.get("items"), row.get("summary"), row.get("reserves")
    if type(items) is not list or len(items) > 50 or (row["has_more"] and len(items) != 50):
        _financial_invalid()
    if row["role"] == "TENANT_ADMIN":
        if row.get("membership_id") is not None:
            _financial_invalid()
        _financial_summary(summary, cycle)
        _financial_reserves(reserves)
        if summary["manual_documented_cents"] != reserves["documented_cents"]:
            _financial_invalid()
        own = None
    else:
        own = _financial_id(row.get("membership_id"))
        if reserves is not None:
            _financial_invalid()
        if summary is None:
            if items or row["has_more"]:
                _financial_invalid()
        else:
            _financial_summary(summary, cycle, member=True)
            _financial_id(summary["membership_id"], own)
    seen = set()
    for item in items:
        _financial_fields(item, "contribution_id membership_id competence due_date due_cents "
                          "paid_cents payment_status pending_manual_cents")
        key = _financial_id(item["contribution_id"])
        _financial_id(item["membership_id"], own)
        due, paid, pending = (_financial_int(item, k) for k in
                             ("due_cents", "paid_cents", "pending_manual_cents"))
        expected = "QUITADA" if paid == due else "PARCIAL" if paid else "PENDENTE"
        if key in seen or due == 0 or paid > due or pending > due-paid or item["payment_status"] != expected:
            _financial_invalid()
        seen.add(key)
    return row


@router.get("/capabilities")
async def capabilities(tenant_id:UUID):
    return {"contract":"FR_FINANCE_V23_TRANSACTION_V1","available":False,"manual_receipts_enabled":False,
            "cycle_writes_enabled":False,"real_payments_enabled":False,"production_authorized":False}

@router.post("/policies/preview")
async def preview_policy(tenant_id:UUID,p:PolicyInput,request:Request,conn=Depends(unreleased_transaction)):
    return await call(conn.fetchrow("SELECT public.fr_v23_preview($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13) AS policy_hash",
        bearer_token(request),tenant_id,p.request_id,p.start,p.first_due,p.last_due,p.closing,p.quota_cents,p.admin_bps,p.late_days,p.late_competences,p.mode,p.document_id))

@router.get("/cycles/{cycle_id}/policy")
async def read_policy(tenant_id:UUID,cycle_id:UUID,request:Request,conn=Depends(read_only_transaction)):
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
async def record(tenant_id:UUID,p:ReceiptInput,request:Request,conn=Depends(manual_receipt_transaction)):
    return await call(conn.fetchrow("SELECT public.fr_v23_record($1,$2,$3,$4,$5,$6,$7,$8,$9) AS receipt_id",
        bearer_token(request),tenant_id,p.request_id,p.contribution_id,p.cents,p.method,p.occurred,p.reference,p.evidence_ref))

@router.post("/manual-receipts/{receipt_id}/{action}")
async def review(tenant_id:UUID,receipt_id:UUID,action:Literal["CONFIRM","REVERSE","CONTEST"],p:ReviewInput,request:Request,conn=Depends(manual_receipt_transaction)):
    return await call(conn.fetchrow("SELECT public.fr_v23_review($1,$2,$3,$4,$5,$6,$7) AS state",
        bearer_token(request),tenant_id,receipt_id,action,p.request_id,p.occurred,p.evidence_ref))

@router.get("/manual-receipts/{receipt_id}")
async def read_receipt(tenant_id:UUID,receipt_id:UUID,request:Request,conn=Depends(read_only_transaction)):
    return await call(conn.fetchrow("SELECT * FROM public.fr_v23_receipt($1,$2,$3)",bearer_token(request),tenant_id,receipt_id))

@router.get("/cycles/{cycle_id}/financial-summary")
async def cycle_summary(tenant_id:UUID,cycle_id:UUID,request:Request,conn=Depends(read_only_transaction)):
    row = await call(conn.fetchrow("SELECT * FROM public.fr_v23_cycle_summary($1,$2,$3)",bearer_token(request),tenant_id,cycle_id))
    return _financial_summary(row, cycle_id)

@router.get("/cycles/{cycle_id}/my-contributions")
async def member_summary(tenant_id:UUID,cycle_id:UUID,request:Request,conn=Depends(read_only_transaction)):
    row = await call(conn.fetchrow("SELECT * FROM public.fr_v23_member_summary($1,$2,$3)",bearer_token(request),tenant_id,cycle_id))
    return _financial_summary(row, cycle_id, member=True)

@router.get("/cycles/{cycle_id}/members/{membership_id}/contribution-position")
async def contribution_position(tenant_id:UUID,cycle_id:UUID,membership_id:UUID,reference_date:date,request:Request,conn=Depends(read_only_transaction)):
    row=await call(conn.fetchrow("SELECT public.fr_v23_contribution_position($1,$2,$3,$4,$5)::text AS payload",
        bearer_token(request),tenant_id,cycle_id,membership_id,reference_date))
    return readback_payload(row)

@router.get("/cycles/{cycle_id}/members/{membership_id}/capital-days-scenario")
async def capital_days_scenario(tenant_id:UUID,cycle_id:UUID,membership_id:UUID,cutoff_exclusive:date,request:Request,conn=Depends(read_only_transaction)):
    row=await call(conn.fetchrow("SELECT public.fr_v23_capital_days_scenario($1,$2,$3,$4,$5)::text AS payload",
        bearer_token(request),tenant_id,cycle_id,membership_id,cutoff_exclusive))
    return readback_payload(row)

@router.post("/cycles/{cycle_id}/members/{membership_id}/exit-request")
async def exit_request(tenant_id:UUID,cycle_id:UUID,membership_id:UUID,p:ExitInput,request:Request,conn=Depends(unreleased_transaction)):
    return await call(conn.fetchrow("SELECT public.fr_v23_exit_request($1,$2,$3,$4,$5,$6) AS request_id",
        bearer_token(request),tenant_id,cycle_id,membership_id,p.request_id,p.policy_hash))

@router.get("/cycles/{cycle_id}/members/{membership_id}/reconciliation-position")
async def reconciliation_position(tenant_id:UUID,cycle_id:UUID,membership_id:UUID,request:Request,conn=Depends(read_only_transaction)):
    row=await call(conn.fetchrow("SELECT public.fr_v23_reconciliation_position($1,$2,$3,$4)::text AS payload",
        bearer_token(request),tenant_id,cycle_id,membership_id))
    return _financial_reconciliation(readback_payload(row), tenant_id, cycle_id, membership_id)

@router.get("/cycles/{cycle_id}/members/{membership_id}/exit-request")
async def exit_position(tenant_id:UUID,cycle_id:UUID,membership_id:UUID,request:Request,conn=Depends(read_only_transaction)):
    row=await call(conn.fetchrow("SELECT public.fr_v23_exit_position($1,$2,$3,$4)::text AS payload",
        bearer_token(request),tenant_id,cycle_id,membership_id))
    return readback_payload(row)

@router.get("/cycles/{cycle_id}/closing-basis")
async def closing_basis(tenant_id:UUID,cycle_id:UUID,cutoff_exclusive:date,request:Request,conn=Depends(read_only_transaction)):
    row=await call(conn.fetchrow("SELECT public.fr_v23_closing_basis($1,$2,$3,$4)::text AS payload",
        bearer_token(request),tenant_id,cycle_id,cutoff_exclusive))
    return _financial_closing(readback_payload(row), tenant_id, cycle_id, cutoff_exclusive)

@router.post("/cycles/{cycle_id}/expenses")
async def expense_event(tenant_id:UUID,cycle_id:UUID,p:ExpenseInput,request:Request,conn=Depends(unreleased_transaction)):
    return await call(conn.fetchrow("SELECT public.fr_v23_expense_event($1,$2,$3,$4,$5,$6,$7,$8,$9,$10) AS event_id",
        bearer_token(request),tenant_id,cycle_id,p.request_id,p.action,p.original_id,p.cents,p.occurred,p.reference,p.evidence_ref))

@router.get("/cycles/{cycle_id}/expenses")
async def expense_summary(tenant_id:UUID,cycle_id:UUID,request:Request,conn=Depends(read_only_transaction)):
    row=await call(conn.fetchrow("SELECT public.fr_v23_expense_summary($1,$2,$3)::text AS payload",
        bearer_token(request),tenant_id,cycle_id))
    return _financial_expenses(readback_payload(row), tenant_id, cycle_id)

@router.get("/cycles/{cycle_id}/reserves")
async def read_reserves(tenant_id:UUID,cycle_id:UUID,request:Request,conn=Depends(read_only_transaction)):
    row = await call(conn.fetchrow("SELECT * FROM public.fr_v23_reserves($1,$2,$3)",bearer_token(request),tenant_id,cycle_id))
    return _financial_reserves(row)

@router.post("/cycles/{cycle_id}/reserves")
async def reserve_event(tenant_id:UUID,cycle_id:UUID,p:ReservationInput,request:Request,conn=Depends(unreleased_transaction)):
    return await call(conn.fetchrow("SELECT public.fr_v23_reserve_event($1,$2,$3,$4,$5,$6,$7,$8) AS event_id",
        bearer_token(request),tenant_id,cycle_id,p.request_id,p.action,p.cents,p.related_hold,p.reason))

@router.get("/cycles")
async def cycle_directory(tenant_id:UUID,request:Request,offset:int=Query(0,ge=0,le=10000),conn=Depends(read_only_transaction)):
    row=await call(conn.fetchrow("SELECT public.fr_v23_cycle_directory($1,$2,$3)::text AS payload",bearer_token(request),tenant_id,offset))
    return readback_payload(row)

@router.get("/cycles/{cycle_id}/workspace")
async def workspace(tenant_id:UUID,cycle_id:UUID,request:Request,offset:int=Query(0,ge=0,le=10000),conn=Depends(read_only_transaction)):
    row=await call(conn.fetchrow("SELECT public.fr_v23_workspace($1,$2,$3,$4)::text AS payload",bearer_token(request),tenant_id,cycle_id,offset))
    return _financial_workspace(readback_payload(row), tenant_id, cycle_id, offset)

@router.get("/form-options")
async def document_options(tenant_id:UUID,request:Request,offset:int=Query(0,ge=0,le=10000),conn=Depends(read_only_transaction)):
    row=await call(conn.fetchrow("SELECT public.fr_v23_form_options($1,$2,NULL::uuid,'DOCUMENT',$3)::text AS payload",bearer_token(request),tenant_id,offset))
    return readback_payload(row)

@router.get("/cycles/{cycle_id}/form-options")
async def cycle_form_options(tenant_id:UUID,cycle_id:UUID,kind:Literal["ADMIT","CONFIRM","REVERSE","CONTEST","RELEASE"],request:Request,offset:int=Query(0,ge=0,le=10000),conn=Depends(read_only_transaction)):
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
