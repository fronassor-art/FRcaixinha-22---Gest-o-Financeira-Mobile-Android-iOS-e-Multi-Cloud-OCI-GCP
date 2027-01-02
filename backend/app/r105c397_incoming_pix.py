"""R105C397: integrated receivables composition, CI only, not mounted.

Reuses existing domain, Orders HTTP parser, HMAC, reservation and independent
statement/ledger plan. No runtime credential, no actual network or posting.
A notification is only a hint; a preview is never a receipt. The real
authoritative journal, server-resolved session and egress release are separate.
"""
from __future__ import annotations

from dataclasses import dataclass
import os
from typing import Protocol
from uuid import UUID

import httpx

from .m40840_financial_sql_release_no_go import require_nonproduction_financial_sql
from .mp_orders_api import (create_order_pix, read_order_pix, OrdersPixCheckout,
    build_create_order_pix_request, build_read_order_pix_request)
from .r105c480_orders_egress_review import review_order_request
from .r105c484_private_orders_hop import send_private_order, SYNTHETIC_TOKEN
from .mp_orders_api import parse_created_order_pix, parse_read_order_pix
from .mp_pix_execution import _read_json
from .mp_orders_ledger_plan import build_orders_ledger_plan, OrdersJournalPlan
from .mp_orders_settlement import TrustedSettlementReader
from .mp_orders_webhook import SignedOrderEvent, verify_order_notification
from .mp_orders_workflow import (
    OrdersCollectionAutomation, OrdersPaymentJournal, validate_reserved_checkout,
)
from .mp_pix_execution import ProviderCredentials, ProviderRequestBlocked, ProviderOutcomeUnknown
from .mp_orders_holds import HoldReason, StagingReconciliationHolds
from .mp_provider_account_contract import (
    AccountPurpose, MercadoPagoAccountBinding, review_provider_account_access,
)
from .mp_webhook_staging_runtime import SellerContext
from .pix_automation_contract import (
    FinancialOperationBlocked, ObligationKind, PaymentObligation,
    PixPaymentCommand, build_pix_command, LoanDueComponents, apply_loan_installment,
)


@dataclass(frozen=True)
class MemberReceivableScope:
    """Candidate for server-resolved session + obligation, not HTTP input."""
    tenant_id: UUID
    cycle_id: UUID
    member_id: UUID
    obligation_id: UUID
    kind: ObligationKind
    loan_id: UUID | None
    role: str
    membership_active: bool
    contract_accepted: bool
    cycle_open: bool


class VerifiedEventInbox(Protocol):
    async def persist_event(self, event: SignedOrderEvent) -> str: ...


def _require_ci():
    require_nonproduction_financial_sql(os.environ)
    if (os.environ.get("ENVIRONMENT") != "ci"
            or os.environ.get("FRCAIXINHA_CI_ISOLATED") != "1"
            or os.environ.get("PRODUCTION") != "BLOCKED"):
        raise FinancialOperationBlocked("R105C397_CI_ONLY")


def scoped_command(
    scope: MemberReceivableScope, obligation: PaymentObligation,
    binding: MercadoPagoAccountBinding,
    registry: tuple[MercadoPagoAccountBinding, ...],
) -> PixPaymentCommand:
    _require_ci()
    if (type(scope) is not MemberReceivableScope
            or type(obligation) is not PaymentObligation
            or type(binding) is not MercadoPagoAccountBinding
            or type(registry) is not tuple or not registry
            or scope.role != "TENANT_MEMBER"
            or scope.membership_active is not True
            or scope.contract_accepted is not True
            or scope.cycle_open is not True
            or (scope.tenant_id, scope.cycle_id, scope.member_id,
                scope.obligation_id, scope.kind, scope.loan_id)
               != (obligation.tenant_id, obligation.cycle_id, obligation.member_id,
                   obligation.obligation_id, obligation.kind, obligation.loan_id)
            or obligation.environment != "HOMOLOGACAO"
            or obligation.provider_account_id != binding.provider_account_id
            or binding.tenant_id != obligation.tenant_id):
        raise FinancialOperationBlocked("Escopo de recebimento não comprovado")
    # Review the server-side ADMIN-owned technical binding, not the member's
    # role; this does not authenticate an administrator or grant operations.
    review_provider_account_access(
        binding=binding, current_role="TENANT_ADMIN",
        active_tenant_id=scope.tenant_id,
        requested_purpose=AccountPurpose.TENANT_FINANCIAL,
        requested_environment="HOMOLOGACAO", registry=registry,
    )
    # Not accepting amount/attempt from the client. A later durable worker
    # must re-read balance and assign retries only after conclusive expiry.
    return build_pix_command(obligation)


class IncomingPixCandidate:
    """No public route; all PSP I/O restricted to exact MockTransport.

    Only synthetic journal/inbox/statement ports belong here. A production
    credential is never loaded, accepted or used. No atomic_post_once call.
    """
    def __init__(self, *, transport: httpx.MockTransport,
                 journal: OrdersPaymentJournal, inbox: VerifiedEventInbox,
                 statements: TrustedSettlementReader,
                 binding: MercadoPagoAccountBinding,
                 registry: tuple[MercadoPagoAccountBinding, ...],
                 holds: StagingReconciliationHolds | None = None,
                 private_hop: bool = False):
        _require_ci()
        if type(transport) is not httpx.MockTransport or type(private_hop) is not bool:
            raise FinancialOperationBlocked("Transporte real bloqueado")
        self._transport = transport
        self._private_hop = private_hop
        self._journal = journal
        self._inbox = inbox
        self._statements = statements
        self._binding = binding
        self._registry = registry
        if holds is not None and (type(holds) is not StagingReconciliationHolds
                                  or holds.journal is not journal):
            raise FinancialOperationBlocked("Retenção sem vínculo com o journal")
        self._holds = holds

    async def _hold(self, command, event, reason):
        # The existing append-only hold stores the notification fingerprint;
        # it is not settlement proof and cannot authorize clearing a hold.
        if self._holds is not None:
            await self._holds.hold(command=command, reason=reason,
                                   evidence_sha256=event.payload_sha256)

    def _credentials(self, command):
        if (type(command) is not PixPaymentCommand
                or type(self._binding) is not MercadoPagoAccountBinding
                or command.obligation.tenant_id != self._binding.tenant_id
                or command.obligation.provider_account_id != self._binding.provider_account_id
                or command.obligation.environment != "HOMOLOGACAO"):
            raise FinancialOperationBlocked("Comando sem vínculo sintético")
        return ProviderCredentials(
            account_id=command.obligation.provider_account_id,
            access_token=SYNTHETIC_TOKEN,
            environment="HOMOLOGACAO", account_binding_verified=True,
            capability_in=True, capability_out=False,
            server_approved_for_real_network=False,
        )

    # OrdersCollectionProvider port; never call without scoped_command.
    async def create(self, *, command, payer_email):
        _require_ci()
        credentials=self._credentials(command)
        request=build_create_order_pix_request(command=command,credentials=credentials,payer_email=payer_email)
        review_order_request(request=request,command=command,credentials=credentials,payer_email=payer_email)
        if self._private_hop:
            response=await send_private_order(request=request,command=command,
                credentials=credentials,payer_email=payer_email,transport=self._transport)
            return parse_created_order_pix(data=_read_json(response),command=command,
                                           credentials=credentials)
        return await create_order_pix(
            command=command, credentials=credentials,
            payer_email=payer_email, transport=self._transport,
        )

    async def get(self, *, command, order_id):
        _require_ci()
        credentials=self._credentials(command)
        request=build_read_order_pix_request(command=command,credentials=credentials,order_id=order_id)
        review_order_request(request=request,command=command,credentials=credentials,order_id=order_id)
        if self._private_hop:
            response=await send_private_order(request=request,command=command,
                credentials=credentials,order_id=order_id,transport=self._transport)
            return parse_read_order_pix(data=_read_json(response),order_id=order_id,
                                        command=command,credentials=credentials)
        return await read_order_pix(
            command=command, credentials=credentials,
            order_id=order_id, transport=self._transport,
        )

    async def fetch_and_attest(self, **kwargs):
        raise FinancialOperationBlocked("Escrituração financeira bloqueada")

    async def prepare_checkout(self, *, scope: MemberReceivableScope,
                               obligation: PaymentObligation,
                               payer_email: str) -> OrdersPixCheckout:
        command = scoped_command(scope, obligation, self._binding, self._registry)
        # Fail before reservation for deterministic request errors, e.g.
        # an invalid payer address. The provider repeats this review before
        # dispatch; only a NEW durable reservation can trigger the POST.
        credentials = self._credentials(command)
        request = build_create_order_pix_request(command=command,credentials=credentials,
                                                 payer_email=payer_email)
        review_order_request(request=request,command=command,credentials=credentials,
                             payer_email=payer_email)
        # Existing reservation-before-POST and uncertain-outcome logic.
        return await OrdersCollectionAutomation(
            provider=self, journal=self._journal, statements=self,
        ).create(command=command, payer_email=payer_email)

    async def notification_preview(
        self, *, scope: MemberReceivableScope, obligation: PaymentObligation,
        raw: bytes, data_id: str, query_type: str, request_id: str,
        signature: str, webhook_secret: bytes, now_ms: int,
        loan_due: LoanDueComponents | None = None,
    ) -> OrdersJournalPlan | None:
        command = scoped_command(scope, obligation, self._binding, self._registry)
        event = verify_order_notification(
            raw=raw, data_id=data_id, query_type=query_type,
            request_id=request_id, signature=signature,
            webhook_secret=webhook_secret, now_ms=now_ms,
            account=SellerContext(scope.tenant_id, self._binding.provider_account_id,
                                  "SYNTHETIC_CI_ONLY"),
            allow_live_ingest=False,
        )
        checkout = await self._journal.lookup_checkout(command.operation_id)
        validate_reserved_checkout(command, checkout)
        if (event.tenant_id != scope.tenant_id
                or event.provider_account_id != obligation.provider_account_id
                or event.order_id != checkout.order_id):
            raise FinancialOperationBlocked("Evento não corresponde à reserva")
        if await self._inbox.persist_event(event) not in ("INSERTED", "REPLAY"):
            raise FinancialOperationBlocked("Inbox indisponível")
        # HMAC is not an assertion of payment status. An out-of-order or
        # replayed event still uses the current authoritative PSP GET.
        try:
            report = await self.get(command=command, order_id=checkout.order_id)
        except ProviderOutcomeUnknown:
            await self._hold(command, event, HoldReason.TIMEOUT_UNKNOWN)
            raise
        except ProviderRequestBlocked:
            await self._hold(command, event, HoldReason.PROVIDER_MISMATCH)
            raise
        if report.payment_id != checkout.payment_id:
            await self._hold(command, event, HoldReason.PROVIDER_MISMATCH)
            raise FinancialOperationBlocked("Pagamento diverge da reserva")
        if not report.ready_for_independent_settlement_lookup:
            return None
        statement = await self._statements.fetch(
            tenant_id=scope.tenant_id,
            provider_account_id=obligation.provider_account_id,
            order_id=checkout.order_id, payment_id=checkout.payment_id,
        )
        if statement is None:
            await self._hold(command, event, HoldReason.BANK_MISSING)
            return None
        allocation = None
        if obligation.kind is ObligationKind.LOAN_INSTALLMENT:
            if (type(loan_due) is not LoanDueComponents
                    or (loan_due.tenant_id, loan_due.loan_id, loan_due.installment_id)
                       != (scope.tenant_id, scope.loan_id, scope.obligation_id)
                    or loan_due.total != obligation.open_cents):
                raise FinancialOperationBlocked("Componentes da parcela divergentes")
            allocation = apply_loan_installment(loan_due, confirmed_cents=command.amount_cents)
        elif loan_due is not None:
            raise FinancialOperationBlocked("Contribuição não admite juros de empréstimo")
        # Existing balanced plan: no atomic commit, no receipt, no capital.
        try:
            return build_orders_ledger_plan(
                command=command, verified_order=report, statement=statement,
                loan_allocation=allocation,
            )
        except FinancialOperationBlocked:
            await self._hold(command, event, HoldReason.STATUS_CONFLICT)
            raise
