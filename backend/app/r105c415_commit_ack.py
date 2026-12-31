"""R105C415: CI-only verification of acknowledgement from a narrow writer.

No database access, release flag, credential or network. Actual privileges and
commit are tested independently in the disposable PostgreSQL harness.
"""
from dataclasses import dataclass
from uuid import UUID

from .mp_orders_ledger_plan import OrdersJournalPlan
from .pix_automation_contract import FinancialOperationBlocked
from .r105c397_incoming_pix import _require_ci


@dataclass(frozen=True)
class SyntheticCommittedReceipt:
    operation_id: str
    tenant_id: UUID
    receipt_id: UUID
    ledger_id: UUID
    result: str
    gross_cents: int
    synthetic_ci_only: bool = True
    production_authorized: bool = False


def verify_synthetic_commit_ack(plan: OrdersJournalPlan, ack: dict) -> SyntheticCommittedReceipt:
    _require_ci()
    if (type(plan) is not OrdersJournalPlan or plan.ready_for_database_commit is not False
            or plan.financial_effect_applied is not False or type(ack) is not dict):
        raise FinancialOperationBlocked("ACK sem plano CI")
    expected = {
        "tenant_id": str(plan.tenant_id), "operation_id": plan.operation_id,
        "obligation_id": str(plan.obligation_id), "order_id": plan.order_id,
        "payment_id": plan.payment_id, "statement_reference": plan.bank_statement_reference,
        "statement_hash": plan.source_hash, "journal_reference": plan.journal_reference,
        "gross_cents": plan.gross_cents, "fee_cents": plan.fee_cents, "net_cents": plan.net_cents,
    }
    if (set(ack) != set(expected) | {"receipt_id","ledger_id","result"}
            or any(type(ack[k]) is not type(v) or ack[k] != v for k,v in expected.items())
            or ack["result"] not in ("POSTED","REPLAY")):
        raise FinancialOperationBlocked("ACK financeiro divergente")
    try:
        receipt,ledger = UUID(ack["receipt_id"]),UUID(ack["ledger_id"])
        if str(receipt)!=ack["receipt_id"] or str(ledger)!=ack["ledger_id"] or receipt==ledger:
            raise ValueError("noncanonical UUID")
    except (ValueError,TypeError,AttributeError) as exc:
        raise FinancialOperationBlocked("Identidade de recibo divergente") from exc
    return SyntheticCommittedReceipt(plan.operation_id,plan.tenant_id,receipt,ledger,
                                     ack["result"],plan.gross_cents)
