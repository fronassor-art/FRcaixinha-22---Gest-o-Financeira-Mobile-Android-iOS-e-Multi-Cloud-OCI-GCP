"""M601: auditoria financeira integrada de caixinha/ciclo — SOMENTE leitura.

Não confundir saldos internos, lançamento registrado ou balanceamento de
partidas dobradas com confirmação de Pix, dinheiro disponível ou fechamento.
"""
from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException

from ..dependencies import AuthenticatedSession, bearer_token, get_current_session, require_tenant_access
from ..financial_integrity import (
    MemberFact, ContributionFact, LedgerFact, CyclePolicyFact,
    analyze_financial_integrity, money_cents, MAX_RECORDS,
)
from ..models import FinancialIntegrityPreviewResponse
from ..v23_previews_read import INTEGRITY_STATEMENT, decode_integrity_preview
from ..v23_transaction import V23ReadTransaction
from .product_v23 import call

router=APIRouter(prefix="/tenants/{tenant_id}/cycles/{year}/financial-integrity",
                 tags=["Auditoria financeira integrada — prévia não conciliada"])

def _uid(x) -> UUID:
    try:
        return UUID(str(x))
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError("Identificador financeiro inválido") from exc

def _bounded(rows):
    if len(rows)>MAX_RECORDS:
        raise HTTPException(
            status_code=503,detail="Auditoria excede limite de registros; não apresentar dados truncados.")
    return rows

@router.get("/preview", response_model=FinancialIntegrityPreviewResponse)
async def get_tenant_financial_integrity_preview(
    tenant_id: UUID, year: int,
    session: AuthenticatedSession = Depends(get_current_session),
    token: str = Depends(bearer_token),
):
    require_tenant_access(str(tenant_id),session)
    if session.role!="TENANT_ADMIN":
        raise HTTPException(status_code=403,detail="Auditoria consolidada exclusiva do administrador.")
    if type(year) is not int or not 2020<=year<=2100:
        raise HTTPException(status_code=422,detail="Ano fora do intervalo.")
    raw=await call(V23ReadTransaction().fetchrow(
        INTEGRITY_STATEMENT,token,tenant_id,year))
    if set(raw)!={"payload"}:
        raise HTTPException(status_code=503,detail="Projeção autenticada da auditoria inválida.")
    cycle_id,cycle_status,cycle_start,cycle_end,payload=decode_integrity_preview(
        raw["payload"],tenant=tenant_id,user=UUID(session.user_id),year=year)
    try:
        members=tuple(MemberFact(
            _uid(row["id"]),_uid(row["tenant_id"]),
            _uid(row["user_id"]),row["role"],row["status"])
            for row in payload["members"])
        contributions=tuple(ContributionFact(
            _uid(row["id"]),_uid(row["tenant_id"]),_uid(row["cycle_id"]),
            _uid(row["membership_id"]),row["competence"],
            money_cents(Decimal(row["amount_due"])),
            money_cents(Decimal(row["amount_paid"])),row["payment_status"])
            for row in payload["contributions"])
        ledger=tuple(LedgerFact(
            _uid(row["id"]),_uid(row["tenant_id"]),row["reference_id"],
            row["entries"],row["dr_entries"],row["cr_entries"],
            row["dr_cents"],row["cr_cents"],row["cash_dr_cents"],
            row["capital_cr_cents"],row["invalid_entries"])
            for row in payload["ledger"])
        policies=tuple(CyclePolicyFact(
            _uid(row["id"]),_uid(row["tenant_id"]),_uid(row["cycle_id"]),
            row["version"],Decimal(row["admin_pct"]),Decimal(row["member_pct"]),
            money_cents(Decimal(row["contribution_per_quota"])),row["status"])
            for row in payload["policies"])
        for rows in (members,contributions,ledger,policies,payload["account_codes"]):
            _bounded(rows)
        data=analyze_financial_integrity(
            tenant_id=tenant_id,cycle_id=cycle_id,year=year,
            cycle_start=cycle_start,cycle_end=cycle_end,cycle_status=cycle_status,
            members=members,contributions=contributions,ledger=ledger,
            policies=policies,account_codes=tuple(payload["account_codes"]),
        )
    except (ValueError,OverflowError,TypeError) as exc:
        raise HTTPException(status_code=503,detail="Inconsistência financeira detectada; auditoria bloqueada.") from exc
    return FinancialIntegrityPreviewResponse(
        source="POSTGRESQL_RLS_REGISTERED_NOT_BANK_RECONCILED",
        scope="TENANT_ADMIN_READ_ONLY",
        **data.__dict__,
    )
