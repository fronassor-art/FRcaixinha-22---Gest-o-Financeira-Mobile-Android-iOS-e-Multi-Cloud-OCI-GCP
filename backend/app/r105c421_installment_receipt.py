"""R105C421: independently validated installment receipt, CI only."""
from dataclasses import dataclass
from typing import Awaitable, Callable
from uuid import UUID

from .pix_automation_contract import FinancialOperationBlocked, LoanAllocation
from .r105c397_incoming_pix import _require_ci
from .r105c410_locked_posting import PostingCandidate
from .r105c415_commit_ack import SyntheticCommittedReceipt
from .r105c417_durable_receipt import DurableCiReceipt, confirm_durable_ci_receipt


@dataclass(frozen=True)
class DurableCiInstallment:
    receipt: DurableCiReceipt
    loan_id: UUID
    loan_payment_id: UUID
    paid_interest: int
    paid_mora: int
    paid_fine: int
    paid_principal: int
    remaining_cents: int
    installment_status: str


async def confirm_ci_installment(candidate: PostingCandidate, loan_id: UUID,
                                 reader: Callable[[], Awaitable[dict | None]],
                                 *, provisional: SyntheticCommittedReceipt | None = None
                                 ) -> DurableCiInstallment | None:
    """Accept only durable, independently read receipt AND allocation in CI."""
    _require_ci()
    if (type(candidate) is not PostingCandidate or type(loan_id) is not UUID
            or candidate.journal.kind != "LOAN_INSTALLMENT"
            or candidate.ready_for_database_commit is not False
            or candidate.financial_effect_applied is not False
            or type(candidate.loan_allocation) is not LoanAllocation):
        raise FinancialOperationBlocked("Plano CI de parcela divergente")
    a = candidate.loan_allocation
    expected = dict(loan_id=str(loan_id), paid_interest=a.paid_interest,
                    paid_mora=a.paid_mora, paid_fine=a.paid_fine,
                    paid_principal=a.paid_principal, remaining_cents=candidate.remaining_cents,
                    installment_status="QUITADA" if a.is_fully_paid else "PARCIAL")
    if (a.applied_cents != candidate.journal.gross_cents
            or candidate.remaining_cents != sum((a.remaining_interest, a.remaining_mora,
                                                a.remaining_fine, a.remaining_principal))):
        raise FinancialOperationBlocked("Imputação CI inconsistente")
    raw = await reader()
    if raw is None:
        return None
    if (type(raw) is not dict or set(raw) != set(expected) | {"ack", "loan_payment_id"}
            or any(type(raw[k]) is not type(v) or raw[k] != v for k,v in expected.items())):
        raise FinancialOperationBlocked("Componentes persistidos divergentes")
    try:
        payment_id = UUID(raw["loan_payment_id"])
        if str(payment_id) != raw["loan_payment_id"]:
            raise ValueError("noncanonical UUID")
    except (ValueError, TypeError, AttributeError) as exc:
        raise FinancialOperationBlocked("Histórico da parcela divergente") from exc

    async def read_ack():
        return raw["ack"]

    receipt = await confirm_durable_ci_receipt(candidate.journal, read_ack, provisional=provisional)
    if receipt is None or payment_id in (receipt.receipt_id, receipt.ledger_id):
        raise FinancialOperationBlocked("Identidade financeira de parcela divergente")
    return DurableCiInstallment(receipt, loan_id, payment_id, a.paid_interest,
                                a.paid_mora, a.paid_fine, a.paid_principal,
                                candidate.remaining_cents, expected["installment_status"])
