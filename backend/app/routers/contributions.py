"""
FR Finance — Rotas de Contribuições Mensais e Cotas
Contrato Técnico Mestre (Cláusulas 2.3, 2.8, 4.5, 6.3, 6.4, 7.1, 14.1 e 16.4)
Precisão Monetária: Uso de Decimal com ROUND_HALF_UP e prevenção estrita de saldo fictício.
"""

from fastapi import APIRouter, HTTPException, status, Depends, Query, Request, Response
from typing import List, Optional
import uuid
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation
from datetime import datetime, date, timedelta
from ..models import ContributionResponse, ContributionPayRequest, ContributionPayResponse, QuotaResponse, MemberAnnualPreviewResponse
from ..dependencies import get_current_session, require_tenant_access, AuthenticatedSession
from ..database import get_rls_db_connection
from ..config import settings
from ..v23_contribution_read import annual_contribution_totals, v23_contribution_list
from .product_v23 import read_only_transaction

router = APIRouter(prefix="/tenants/{tenant_id}", tags=["Contribuições e Cotas"])

CENTS = Decimal("0.01")

def to_cents(val) -> Decimal:
    if isinstance(val, Decimal):
        return val.quantize(CENTS, rounding=ROUND_HALF_UP)
    return Decimal(str(val)).quantize(CENTS, rounding=ROUND_HALF_UP)

@router.get("/quotas", response_model=List[QuotaResponse])
async def list_tenant_quotas(
    tenant_id: str,
    session: AuthenticatedSession = Depends(get_current_session),
    conn = Depends(get_rls_db_connection)
):
    """
    Lista cotas ativas da caixinha:
    - Master: RECUSADO com 403 (Cláusula 2.8)
    - Admin: Vê todas as cotas do seu tenant
    - Membro: Vê apenas suas próprias cotas
    """
    require_tenant_access(tenant_id, session)

    if session.role == "MASTER":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Acesso Proibido: Master não possui autorização para consultar cotas patrimoniais de caixinhas."
        )

    # M40590: fixed query; member restriction is a bound, server-derived flag.
    rows = await conn.fetch(
        """
        SELECT q.id, q.tenant_id, q.membership_id, q.quota_number, q.value_brl, q.status, q.created_at
        FROM quotas q
        JOIN memberships m ON q.membership_id = m.id
        WHERE q.tenant_id = $1
          AND ($2::boolean = FALSE OR (
               m.user_id = $3::uuid AND m.role = 'TENANT_MEMBER'
               AND m.status = 'ATIVA'))
        ORDER BY q.quota_number ASC;
        """,
        uuid.UUID(tenant_id),
        session.role == "TENANT_MEMBER",
        uuid.UUID(session.user_id),
    )
    if any(to_cents(r['value_brl'])<Decimal('150.00') for r in rows):
        raise HTTPException(409,'Cotas de desenvolvimento fora do mínimo contratual. Saneamento necessário.')
    return [
        QuotaResponse(
            id=str(r["id"]),
            tenant_id=str(r["tenant_id"]),
            membership_id=str(r["membership_id"]),
            quota_number=r["quota_number"],
            value_brl=to_cents(r["value_brl"]),
            status=r["status"],
            created_at=r["created_at"]
        )
        for r in rows
    ]


@router.get("/contributions", response_model=List[ContributionResponse])
async def list_tenant_contributions(
    tenant_id: str,
    session: AuthenticatedSession = Depends(get_current_session),
    conn = Depends(get_rls_db_connection)
):
    """
    Lista contribuições mensais de cotas:
    Usa u.full_name em conformidade com o schema 001.
    """
    require_tenant_access(tenant_id, session)

    if session.role == "MASTER":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Acesso Proibido: Master não possui autorização para consultar contribuições de caixinhas."
        )

    # M40590: identical tenant/member predicate, without building SQL text.
    rows = await conn.fetch(
        """
        SELECT c.id, c.tenant_id, c.cycle_id, c.membership_id, u.full_name as member_name,
               c.competence, c.due_date, c.amount_due, c.amount_paid,
               c.payment_status, c.due_status, c.paid_at
        FROM contributions c
        JOIN memberships m ON c.membership_id = m.id
        JOIN users u ON m.user_id = u.id
        WHERE c.tenant_id = $1
          AND ($2::boolean = FALSE OR (
               m.user_id = $3::uuid AND m.role = 'TENANT_MEMBER'
               AND m.status = 'ATIVA'))
        ORDER BY c.competence DESC, c.due_date ASC;
        """,
        uuid.UUID(tenant_id),
        session.role == "TENANT_MEMBER",
        uuid.UUID(session.user_id),
    )
    if any(to_cents(r['amount_due'])<Decimal('150.00') for r in rows):
        raise HTTPException(409,'Contribuições de desenvolvimento fora do mínimo contratual. Saneamento necessário.')
    return [
        ContributionResponse(
            id=str(r["id"]),
            tenant_id=str(r["tenant_id"]),
            cycle_id=str(r["cycle_id"]),
            membership_id=str(r["membership_id"]),
            member_name=r["member_name"],
            competence=r["competence"],
            due_date=r["due_date"],
            amount_due=to_cents(r["amount_due"]),
            amount_paid=to_cents(r["amount_paid"]),
            payment_status=r["payment_status"],
            due_status=r["due_status"],
            paid_at=r["paid_at"]
        )
        for r in rows
    ]




def checked_annual_preview(row):
    """Validate totals before rendering a read-only annual preview."""
    if row is None:
        raise HTTPException(status_code=503,detail="Prévia indisponível.")
    try:
        count,pending=row["contribution_count"],row["pending_count"]
        if (type(count) is not int or type(pending) is not int or
                not 0 <= pending <= count <= 100000):
            raise ValueError("Invalid counts")
        due,paid=to_cents(row["total_due"]),to_cents(row["amount_paid_recorded"])
        if (not due.is_finite() or not paid.is_finite() or
                not Decimal("0") <= paid <= due <= Decimal("1000000000")):
            raise ValueError("Invalid registered values")
    except (KeyError,ValueError,TypeError,InvalidOperation,OverflowError):
        raise HTTPException(status_code=503,detail="Prévia indisponível: dados inconsistentes.")
    if count>0 and due<Decimal('150.00')*count:
        raise HTTPException(409,'Demonstrativo com dados antigos de desenvolvimento. Saneamento necessário.')
    return count,pending,due,paid


@router.get("/contributions/v23")
async def list_v23_contributions(
    tenant_id: uuid.UUID,
    request: Request,
    response: Response,
    session: AuthenticatedSession = Depends(get_current_session),
    conn = Depends(read_only_transaction),
):
    """Complete bounded list through the attested V2.3 workspace."""
    response.headers["Cache-Control"] = "no-store"
    tenant_text = str(tenant_id)
    try:
        require_tenant_access(tenant_text, session)
    except HTTPException as exc:
        raise HTTPException(exc.status_code, exc.detail,
                            headers={**(exc.headers or {}), "Cache-Control": "no-store"}) from None
    if session.role not in ("TENANT_ADMIN", "TENANT_MEMBER"):
        raise HTTPException(status_code=403, detail="Consulta fora do escopo autorizado.",
                            headers={"Cache-Control": "no-store"})
    try:
        return await v23_contribution_list(conn, request, tenant_id, session)
    except HTTPException as exc:
        # The projection logs SQL/readback stages itself. This outer marker
        # identifies failures at the authenticated route boundary without
        # logging request data, response content, or credentials.
        from ..v23_contribution_read import _ci_stage
        _ci_stage("route_boundary", exc)
        raise


@router.get("/contributions/annual-preview/me", response_model=MemberAnnualPreviewResponse)
async def get_member_annual_preview(
    tenant_id: str,
    request: Request,
    response: Response,
    year: int = Query(default=2027, ge=2020, le=2100),
    session: AuthenticatedSession = Depends(get_current_session),
    conn = Depends(read_only_transaction),
):
    """Resumo de registros próprios pela projeção atestada V2.3."""
    response.headers["Cache-Control"] = "no-store"
    require_tenant_access(tenant_id, session)
    if session.role != "TENANT_MEMBER":
        raise HTTPException(
            status_code=403,
            detail="Demonstrativo individual exclusivo do perfil Membro."
        )

    response.headers["Cache-Control"] = "no-store"
    row = await annual_contribution_totals(conn, request, uuid.UUID(tenant_id), year, session)

    total_count,pending_count,due,paid=checked_annual_preview(row)
    return MemberAnnualPreviewResponse(
        tenant_id=tenant_id,
        year=year,
        contribution_count=total_count,
        pending_count=pending_count,
        total_due=due,
        amount_paid_recorded=paid,
        remaining_due=due-paid,
        profit_amount=None,
    )


@router.get("/contributions/annual-preview/admin", response_model=MemberAnnualPreviewResponse)
async def get_admin_annual_preview(
    tenant_id: str,
    request: Request,
    response: Response,
    year: int = Query(default=2027, ge=2020, le=2100),
    session: AuthenticatedSession = Depends(get_current_session),
    conn = Depends(read_only_transaction),
):
    """Consolidado cadastral da própria caixinha via V2.3."""
    response.headers["Cache-Control"] = "no-store"
    require_tenant_access(tenant_id, session)
    if session.role != "TENANT_ADMIN":
        raise HTTPException(status_code=403, detail="Prévia exclusiva do Administrador.")
    response.headers["Cache-Control"] = "no-store"
    row = await annual_contribution_totals(conn, request, uuid.UUID(tenant_id), year, session)
    total_count,pending_count,due,paid=checked_annual_preview(row)
    return MemberAnnualPreviewResponse(
        tenant_id=tenant_id,year=year,
        contribution_count=total_count,pending_count=pending_count,
        total_due=due,amount_paid_recorded=paid,remaining_due=due-paid,profit_amount=None,
    )


@router.post("/contributions/{contribution_id}/pay", response_model=ContributionPayResponse)
async def pay_contribution(
    tenant_id: str,
    contribution_id: str,
    payload: ContributionPayRequest,
    session: AuthenticatedSession = Depends(get_current_session),
    conn = Depends(get_rls_db_connection)
):
    """
    Registra intenção de pagamento de contribuição mensal (Cláusulas 4.5 e 16.4):
    REGRA DE SEGURANÇA PATRIMONIAL INVIOLÁVEL:
    - Sem provedor Pix/bancário ativo ou webhook autenticado, uma requisição do cliente
      NÃO pode marcar a contribuição como 'QUITADA' nem lançar caixa/capital no razão contábil.
    - Cria uma intenção em 'pix_payment_intents' com status 'PENDENTE'.
    - Lançamento contábil e reconhecimento de capital confirmado são estritamente condicionados
      à liquidação externa comprovada, impedindo a geração de saldo fictício.
    """
    require_tenant_access(tenant_id, session)

    # M22800: legado de PIX fictício removido de rota pública.
    # O teste M21500 NÃO autoriza cobrança de clientes nem baixa cadastral.
    raise HTTPException(
        status_code=503,
        detail="Cobrança Pix indisponível até integração com provedor e conciliação autenticada.",
    )
