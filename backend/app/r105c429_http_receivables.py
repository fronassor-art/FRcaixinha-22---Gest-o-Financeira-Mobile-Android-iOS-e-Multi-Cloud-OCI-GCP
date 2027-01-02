"""R105C429: isolated ASGI contract for member receivables; NEVER mount in main.

Uses the existing token-hash session dependency. Only the resolver and PSP
ports in the CI harness are synthetic. No production runtime or SQL writer.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Awaitable, Callable
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute

from .dependencies import AuthenticatedSession, get_current_session, require_tenant_access
from .m40840_financial_sql_release_no_go import FinancialSQLReleaseBlocked
from .m40810_bearer_input_guard import BearerInputBlocked, strict_bearer_candidate
from .mp_pix_execution import ProviderRequestBlocked
from .pix_automation_contract import FinancialOperationBlocked, ObligationKind, PaymentObligation, PixPaymentCommand
from .r105c397_incoming_pix import IncomingPixCandidate, MemberReceivableScope, _require_ci
from .r105c410_locked_posting import PostingCandidate
from .r105c427_member_receipts import project_ci_member_receipts


@dataclass(frozen=True)
class BoundCiReceivable:
    """Server-resolved actor, obligation and optional committed-read port."""
    user_id: UUID
    session_id: UUID
    scope: MemberReceivableScope
    obligation: PaymentObligation
    provider: IncomingPixCandidate
    operations: tuple[tuple[PixPaymentCommand, PostingCandidate], ...] = ()
    read_snapshot: Callable[[], Awaitable[tuple[dict | None, ...]]] | None = None
    read_registered_position: Callable[[], Awaitable[dict]] | None = None


async def require_current_registered_position(bound: BoundCiReceivable):
    """CI-only bridge. Never interpret an RLS position as settlement evidence."""
    _require_ci()
    if bound.read_registered_position is None:
        raise FinancialOperationBlocked("Posicao registrada ausente")
    position = await bound.read_registered_position()
    ob = bound.obligation
    expected = {
        "source": "POSTGRESQL_RLS_REGISTERED_NOT_BANK_RECONCILED",
        "tenant_id": str(ob.tenant_id), "cycle_id": str(ob.cycle_id),
        "membership_id": str(ob.member_id), "obligation_id": str(ob.obligation_id),
        "obligation_kind": ob.kind.value,
        "loan_id": str(ob.loan_id) if ob.loan_id is not None else None,
        "due_date": ob.due_date.isoformat(),
        "as_of": datetime.now(ZoneInfo("America/Belem")).date().isoformat(),
        "base_due_cents": ob.expected_cents,
        "base_paid_recorded_cents": ob.already_paid_cents,
        "base_open_cents": ob.open_cents,
        "bank_reconciled": False, "pix_payable": False,
        "production_authorized": False, "payment_evidence_verified": False,
    }
    if type(position) is not dict or any(
        key not in position or type(position[key]) is not type(value)
        or position[key] != value for key, value in expected.items()
    ):
        raise FinancialOperationBlocked("Posicao registrada divergente")
    if position.get("unverified") != [
        "CURRENT_CYCLE_STATE", "CURRENT_CONTRACT_POLICY",
        "PSP_SETTLEMENT_AND_FINANCIAL_RELEASE",
    ]:
        raise FinancialOperationBlocked("Limites da posicao nao comprovados")
    if ob.kind is ObligationKind.LOAN_INSTALLMENT:
        principal, interest = position.get("principal_open_cents"), position.get("interest_open_cents")
        if (position.get("older_installment_open") is not False
                or type(principal) is not int or type(interest) is not int
                or min(principal, interest) < 0 or principal + interest != ob.open_cents):
            raise FinancialOperationBlocked("Parcela registrada divergente")
    # Membership/cycle/contract scope comes from the separate CI resolver.
    # No evidence here grants an operational release or creates a real QR.
    return position


def _guard():
    try:
        _require_ci()
    except (FinancialSQLReleaseBlocked, FinancialOperationBlocked):
        raise HTTPException(503, "Recebimentos CI indisponíveis.") from None


def _explicit_bearer(request: Request):
    try:
        strict_bearer_candidate(request.headers.getlist("authorization"), None)
    except BearerInputBlocked:
        raise HTTPException(401, "Autenticação Bearer necessária.") from None


def _id(value) -> UUID:
    try:
        result = UUID(value)
        if not result.int or str(result) != value:
            raise ValueError()
        return result
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(422, "Identificador inválido.") from None


class _PrivateCiRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def guarded(request):
            try:
                response = await handler(request)
            except RequestValidationError:
                raise HTTPException(422, "Dados CI inválidos.", headers={"Cache-Control": "no-store"}) from None
            except HTTPException as exc:
                raise HTTPException(exc.status_code, exc.detail,
                    headers={**(exc.headers or {}), "Cache-Control": "no-store"}) from None
            except (FinancialOperationBlocked, ProviderRequestBlocked, FinancialSQLReleaseBlocked):
                raise HTTPException(503, "Recebimentos CI não comprovados.",
                    headers={"Cache-Control": "no-store"}) from None
            response.headers["Cache-Control"] = "no-store"
            return response
        return guarded


def create_ci_receivables_router(
    resolver: Callable[..., Awaitable[BoundCiReceivable | None]],
) -> APIRouter:
    """Instantiate only in a disposable ASGI test; no app.state injection."""
    _guard()
    router = APIRouter(prefix="/__ci/tenants/{tenant_id}/receivables",
                       dependencies=[Depends(_guard), Depends(_explicit_bearer)], route_class=_PrivateCiRoute)

    async def resolve(tenant_id, kind, obligation_id, request, session):
        tenant, obligation = _id(tenant_id), _id(obligation_id)
        require_tenant_access(tenant_id, session)
        if type(session) is not AuthenticatedSession or session.role != "TENANT_MEMBER":
            raise HTTPException(403, "Perfil não autorizado.")
        if (session.verification_source != "POSTGRES_TOKEN_HASH_REFRESH"
                or not isinstance(session.verified_session_at, datetime)
                or not isinstance(session.verified_session_expires_at, datetime)
                or session.verified_session_at.utcoffset() is None
                or session.verified_session_expires_at.utcoffset() is None
                or not session.verified_session_at <= datetime.now(timezone.utc) < session.verified_session_expires_at):
            raise HTTPException(401, "Sessão não comprovada.")
        user, sid = _id(session.user_id), _id(session.verified_session_id)
        try:
            obligation_kind = ObligationKind(kind)
        except ValueError:
            raise HTTPException(422, "Obrigação inválida.") from None
        expected = {"cycle_id"} | ({"loan_id"} if obligation_kind is ObligationKind.LOAN_INSTALLMENT else set())
        params = request.query_params.multi_items()
        if len(params) != len(expected) or {k for k, _ in params} != expected or await request.body():
            raise HTTPException(422, "Parâmetros CI inválidos.")
        cycle = _id(request.query_params["cycle_id"])
        loan = _id(request.query_params["loan_id"]) if "loan_id" in expected else None
        bound = await resolver(user_id=user, session_id=sid, tenant_id=tenant, cycle_id=cycle,
                               obligation_id=obligation, kind=obligation_kind, loan_id=loan)
        if bound is None:
            raise HTTPException(404, "Obrigação não encontrada.")
        if type(bound) is not BoundCiReceivable or type(bound.scope) is not MemberReceivableScope:
            raise HTTPException(503, "Vínculo CI não comprovado.")
        sc, ob = bound.scope, bound.obligation
        if ((bound.user_id,bound.session_id) != (user,sid)
                or (sc.tenant_id,sc.cycle_id,sc.obligation_id,sc.kind,sc.loan_id)
                   != (tenant,cycle,obligation,obligation_kind,loan)
                or sc.role != session.role or sc.membership_active is not True
                or sc.contract_accepted is not True or sc.cycle_open is not True
                or type(ob) is not PaymentObligation
                or (ob.tenant_id,ob.cycle_id,ob.member_id,ob.obligation_id,ob.kind,ob.loan_id)
                   != (tenant,cycle,sc.member_id,obligation,obligation_kind,loan)
                or ob.environment != "HOMOLOGACAO" or type(bound.provider) is not IncomingPixCandidate):
            raise HTTPException(404, "Obrigação não encontrada.")
        return bound

    async def history(bound):
        if not bound.operations or bound.read_snapshot is None:
            raise HTTPException(404, "Histórico CI não disponível.")
        result = await project_ci_member_receipts(bound.scope, bound.operations, bound.read_snapshot)
        if (result["expected_cents"],result["paid_cents"]) != (
                bound.obligation.expected_cents,bound.obligation.already_paid_cents):
            raise HTTPException(503, "Posição CI divergente.")
        return result

    @router.get("/{kind}/{obligation_id}/quote")
    async def quote(tenant_id: str, kind: str, obligation_id: str, request: Request,
                    session=Depends(get_current_session)):
        bound = await resolve(tenant_id,kind,obligation_id,request,session)
        ob = bound.obligation
        return dict(source="SYNTHETIC_CI_ONLY",production_authorized=False,
                    obligation_kind=ob.kind.value,obligation_id=str(ob.obligation_id),
                    cycle_id=str(ob.cycle_id),expected_cents=ob.expected_cents,
                    paid_cents=ob.already_paid_cents,open_cents=ob.open_cents,pix_payable=False)

    @router.post("/{kind}/{obligation_id}/checkout")
    async def checkout(tenant_id: str, kind: str, obligation_id: str, request: Request,
                       session=Depends(get_current_session)):
        bound = await resolve(tenant_id,kind,obligation_id,request,session)
        if bound.obligation.already_paid_cents != 0 or bound.obligation.open_cents <= 0:
            raise HTTPException(409, "Nova cobrança inicial não autorizada.")
        if bound.operations:
            await history(bound)  # Reject stale zero balance vs committed receipts.
        await require_current_registered_position(bound)
        item = await bound.provider.prepare_checkout(scope=bound.scope,obligation=bound.obligation,
                                                      payer_email="member@example.invalid")
        return dict(source="SYNTHETIC_CI_ONLY",production_authorized=False,
                    operation_id=item.operation_id,amount_cents=item.amount_cents,
                    synthetic_qr_text="SYNTHETIC-CI-NONPAYABLE",
                    payable=False,bank_reconciled=False,ledger_written=False)

    @router.get("/{kind}/{obligation_id}/history")
    async def receipts(tenant_id: str, kind: str, obligation_id: str, request: Request,
                       session=Depends(get_current_session)):
        return await history(await resolve(tenant_id,kind,obligation_id,request,session))

    return router
