"""R105C417: distinguish provisional writer ACK from durable CI readback.

No DB or network adapter is mounted. Only the disposable PG18 test implements
the read port; a production receipt requires a separately authorized boundary.
"""
from dataclasses import dataclass
from typing import Awaitable, Callable
from uuid import UUID

from .mp_orders_ledger_plan import OrdersJournalPlan
from .pix_automation_contract import FinancialOperationBlocked
from .r105c397_incoming_pix import _require_ci
from .r105c415_commit_ack import SyntheticCommittedReceipt, verify_synthetic_commit_ack


@dataclass(frozen=True)
class DurableCiReceipt:
    operation_id: str
    tenant_id: UUID
    receipt_id: UUID
    ledger_id: UUID
    gross_cents: int
    fee_cents: int
    net_cents: int
    synthetic_ci_only: bool = True
    production_authorized: bool = False


async def confirm_durable_ci_receipt(
    plan: OrdersJournalPlan,
    read_committed: Callable[[], Awaitable[dict | None]],
    *,
    provisional: SyntheticCommittedReceipt | None = None,
) -> DurableCiReceipt | None:
    """Read via a separate, read-only session; absence is not payment failure.

    The port is trusted CI infrastructure, not input from a member or PSP.
    Exceptions propagate: no retry of the writer, no synthetic success.
    """
    _require_ci()
    if (type(plan) is not OrdersJournalPlan
            or plan.ready_for_database_commit is not False
            or plan.financial_effect_applied is not False):
        raise FinancialOperationBlocked("Plano CI não comprovado")
    if provisional is not None and (
        type(provisional) is not SyntheticCommittedReceipt
        or provisional.synthetic_ci_only is not True
        or provisional.production_authorized is not False
        or (provisional.operation_id, provisional.tenant_id, provisional.gross_cents)
            != (plan.operation_id, plan.tenant_id, plan.gross_cents)
    ):
        raise FinancialOperationBlocked("ACK provisório divergente")
    raw = await read_committed()
    if raw is None:
        return None
    observed = verify_synthetic_commit_ack(plan, raw)
    if observed.result != "REPLAY":
        raise FinancialOperationBlocked("Readback não pode confirmar nova escrita")
    if provisional is not None and (
        observed.receipt_id, observed.ledger_id
    ) != (provisional.receipt_id, provisional.ledger_id):
        raise FinancialOperationBlocked("Identidade persistida diverge do ACK provisório")
    return DurableCiReceipt(observed.operation_id, observed.tenant_id,
                            observed.receipt_id, observed.ledger_id, observed.gross_cents,
                            plan.fee_cents, plan.net_cents)
