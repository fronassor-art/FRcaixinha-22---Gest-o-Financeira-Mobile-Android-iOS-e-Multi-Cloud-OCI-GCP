"""R105C425: verify both committed installment receipts in one CI read snapshot."""
from typing import Awaitable, Callable
from uuid import UUID

from .pix_automation_contract import FinancialOperationBlocked
from .r105c397_incoming_pix import _require_ci
from .r105c410_locked_posting import PostingCandidate
from .r105c421_installment_receipt import DurableCiInstallment, confirm_ci_installment


async def confirm_ci_installment_chain(
    first: PostingCandidate, second: PostingCandidate, loan_id: UUID,
    reader: Callable[[], Awaitable[tuple[dict | None, dict | None]]],
) -> tuple[DurableCiInstallment, DurableCiInstallment] | None:
    """Read via a trusted repeatable-read, read-only CI port.

    The first receipt keeps its historical balance; only the second proves
    the final payoff. No database writer, PSP or production path is mounted.
    """
    _require_ci()
    if type(first) is not PostingCandidate or type(second) is not PostingCandidate:
        raise FinancialOperationBlocked("Planos CI ausentes")
    a, b = first.journal, second.journal
    if (a.kind != "LOAN_INSTALLMENT" or b.kind != a.kind
            or (a.tenant_id, a.obligation_id) != (b.tenant_id, b.obligation_id)
            or any(getattr(a, k) == getattr(b, k) for k in (
                "operation_id", "order_id", "payment_id", "bank_statement_reference", "journal_reference"))
            or first.previous_paid_cents != 0
            or first.new_paid_cents != a.gross_cents
            or first.remaining_cents <= 0
            or second.previous_paid_cents != first.new_paid_cents
            or b.gross_cents != first.remaining_cents
            or second.new_paid_cents != a.gross_cents + b.gross_cents
            or second.remaining_cents != 0
            or a.fee_cents != 0 or b.fee_cents != 0):
        raise FinancialOperationBlocked("Cadeia de pagamentos divergente")
    pair = await reader()
    if type(pair) is not tuple or len(pair) != 2:
        raise FinancialOperationBlocked("Leitura conjunta divergente")

    async def read_first():
        return pair[0]

    async def read_second():
        return pair[1]

    initial = await confirm_ci_installment(first, loan_id, read_first)
    final = await confirm_ci_installment(second, loan_id, read_second)
    if final is None:
        return None
    if (initial is None or initial.installment_status != "PARCIAL"
            or final.installment_status != "QUITADA"
            or final.paid_interest != 0 or final.paid_mora != 0 or final.paid_fine != 0
            or len({initial.receipt.receipt_id, initial.receipt.ledger_id, initial.loan_payment_id,
                    final.receipt.receipt_id, final.receipt.ledger_id, final.loan_payment_id}) != 6):
        raise FinancialOperationBlocked("Quitação histórica divergente")
    return initial, final
