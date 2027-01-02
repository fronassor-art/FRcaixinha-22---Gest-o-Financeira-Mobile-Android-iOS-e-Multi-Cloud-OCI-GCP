"""R105C427: member-scoped projection of durable CI Pix receipts.

No route, database connection, real financial authorization or provider I/O.
The trusted reader must return both snapshots within one read-only transaction.
"""
from typing import Awaitable, Callable
from uuid import UUID

from .pix_automation_contract import (
    FinancialOperationBlocked, ObligationKind, PixPaymentCommand, build_pix_command,
)
from .r105c397_incoming_pix import MemberReceivableScope, _require_ci
from .r105c410_locked_posting import PostingCandidate
from .r105c417_durable_receipt import confirm_durable_ci_receipt
from .r105c421_installment_receipt import confirm_ci_installment
from .r105c423_residual_reservation import build_ci_residual_command
from .r105c425_installment_chain import confirm_ci_installment_chain


async def project_ci_member_receipts(
    scope: MemberReceivableScope,
    operations: tuple[tuple[PixPaymentCommand, PostingCandidate], ...],
    read_snapshot: Callable[[], Awaitable[tuple[dict | None, ...]]],
) -> dict:
    """Serve a synthetic panel model, not a payable QR or official receipt.

    Scope and plans are trusted server-side CI inputs, never member HTTP data.
    This narrow fixture starts with zero paid balance and at most two attempts.
    """
    _require_ci()
    if (type(scope) is not MemberReceivableScope or scope.role != "TENANT_MEMBER"
            or scope.membership_active is not True or scope.contract_accepted is not True
            or scope.cycle_open is not True
            or type(operations) is not tuple or len(operations) not in (1, 2)):
        raise FinancialOperationBlocked("Escopo de comprovantes CI negado")
    if any(type(x) is not UUID or not x.int for x in
           (scope.tenant_id, scope.cycle_id, scope.member_id, scope.obligation_id)):
        raise FinancialOperationBlocked("Identidade de comprovantes CI inválida")
    for item in operations:
        if (type(item) is not tuple or len(item) != 2
                or type(item[0]) is not PixPaymentCommand or type(item[1]) is not PostingCandidate):
            raise FinancialOperationBlocked("Operação de comprovante CI ausente")
    first, first_plan = operations[0]
    original = first.obligation
    if (scope.kind not in (ObligationKind.CONTRIBUTION, ObligationKind.LOAN_INSTALLMENT)
            or original.already_paid_cents != 0 or first.attempt != 1
            or first != build_pix_command(original, requested_cents=first.amount_cents)
            or (len(operations) == 2 and scope.kind is not ObligationKind.LOAN_INSTALLMENT)):
        raise FinancialOperationBlocked("Linha inicial de comprovantes divergente")

    prior = 0
    for idx, (command, plan) in enumerate(operations, 1):
        ob, j = command.obligation, plan.journal
        if ((scope.tenant_id, scope.cycle_id, scope.member_id, scope.obligation_id, scope.kind, scope.loan_id)
                != (ob.tenant_id, ob.cycle_id, ob.member_id, ob.obligation_id, ob.kind, ob.loan_id)
                or ob.environment != "HOMOLOGACAO" or ob.expected_cents != original.expected_cents
                or ob.provider_account_id != original.provider_account_id or ob.terms_version != original.terms_version
                or command.attempt != idx or ob.already_paid_cents != prior
                or (j.tenant_id, j.obligation_id, j.operation_id, j.kind, j.gross_cents)
                != (ob.tenant_id, ob.obligation_id, command.operation_id, ob.kind.value, command.amount_cents)
                or plan.previous_paid_cents != prior or plan.new_paid_cents != prior + command.amount_cents
                or plan.remaining_cents != original.expected_cents - plan.new_paid_cents
                or plan.ready_for_database_commit is not False or plan.financial_effect_applied is not False):
            raise FinancialOperationBlocked("Obrigações ou planos fora do escopo CI")
        prior = plan.new_paid_cents

    raw = await read_snapshot()
    if type(raw) is not tuple or len(raw) != len(operations):
        raise FinancialOperationBlocked("Snapshot de comprovantes CI divergente")
    if raw[0] is None and len(raw) == 2:
        raise FinancialOperationBlocked("Antecessor residual não confirmado")

    async def read_first():
        return raw[0]

    if scope.kind is ObligationKind.CONTRIBUTION:
        first_receipt = await confirm_durable_ci_receipt(first_plan.journal, read_first)
        proofs = [(first_receipt, None)] if first_receipt else []
    else:
        first_receipt = await confirm_ci_installment(first_plan, scope.loan_id, read_first)
        proofs = [(first_receipt.receipt, first_receipt)] if first_receipt else []
        if len(operations) == 2:
            second, second_plan = operations[1]
            if second != build_ci_residual_command(first, first_receipt, second.obligation):
                raise FinancialOperationBlocked("Operação residual não corresponde ao antecessor")

            async def read_pair():
                return raw

            chain = await confirm_ci_installment_chain(first_plan, second_plan, scope.loan_id, read_pair)
            if chain:
                proofs = [(x.receipt, x) for x in chain]

    entries = []
    paid = 0
    for receipt, allocation in proofs:
        paid += receipt.gross_cents
        entries.append(dict(
            receipt_id=str(receipt.receipt_id), operation_id=receipt.operation_id,
            ledger_id=str(receipt.ledger_id), gross_cents=receipt.gross_cents,
            fee_cents=receipt.fee_cents, net_cents=receipt.net_cents,
            capital_cents=receipt.gross_cents if allocation is None else 0,
            principal_cents=allocation.paid_principal if allocation else 0,
            interest_cents=allocation.paid_interest if allocation else 0,
            mora_cents=allocation.paid_mora if allocation else 0,
            fine_cents=allocation.paid_fine if allocation else 0,
            paid_after_cents=paid, remaining_after_cents=original.expected_cents-paid,
        ))
    return dict(source="SYNTHETIC_CI_ONLY", production_authorized=False,
        tenant_id=str(scope.tenant_id), cycle_id=str(scope.cycle_id), member_id=str(scope.member_id),
        obligation_id=str(scope.obligation_id), kind=scope.kind.value,
        loan_id=str(scope.loan_id) if scope.loan_id else None, expected_cents=original.expected_cents,
        paid_cents=paid, remaining_cents=original.expected_cents-paid,
        status="QUITADA" if paid==original.expected_cents else "PARCIAL" if paid else "PENDENTE",
        receipts=entries)
