"""R105C410: CI-only locked posting specification. No SQL, I/O or commit."""
from dataclasses import dataclass
from re import fullmatch
from uuid import UUID

from .mp_orders_api import OrdersPixCheckout, OrdersReadReport
from .mp_orders_ledger_plan import OrdersJournalPlan, Role, build_orders_ledger_plan
from .mp_orders_settlement import AuthenticatedSettlementRow
from .mp_orders_workflow import validate_reserved_checkout
from .pix_automation_contract import (
    FinancialOperationBlocked, LoanAllocation, LoanDueComponents,
    ObligationKind, PixPaymentCommand, apply_loan_installment,
)
from .r105c397_incoming_pix import _require_ci


@dataclass(frozen=True)
class LockedAccount:
    id: UUID
    tenant_id: UUID
    code: str
    kind: str


@dataclass(frozen=True)
class SyntheticPspFeeBinding:
    """CI fixture of an explicitly selected expense account, not an approval."""
    tenant_id: UUID
    provider_account_id: str
    terms_version: str
    expense_account_id: UUID
    policy_sha256: str
    source: str = "SYNTHETIC_CI_ONLY"


@dataclass(frozen=True)
class LockedReceivable:
    command: PixPaymentCommand
    checkout: OrdersPixCheckout
    operation_status: str
    holds: tuple[str, ...]
    receipt_exists: bool
    evidence_exists: bool
    accounts: tuple[LockedAccount, ...]
    loan_due: LoanDueComponents | None = None
    fee_binding: SyntheticPspFeeBinding | None = None


@dataclass(frozen=True)
class PostingCandidate:
    journal: OrdersJournalPlan
    lines: tuple[tuple[UUID, str, int], ...]
    previous_paid_cents: int
    new_paid_cents: int
    remaining_cents: int
    loan_allocation: LoanAllocation | None
    ready_for_database_commit: bool = False
    financial_effect_applied: bool = False
    fee_policy_sha256: str | None = None


# SQL003 canonical chart; interest, mora and fine retain separate receipt
# components while sharing the established realized revenue account.
_CANONICAL = {
    Role.CASH: ("1.1.1", "ASSET"), Role.CAPITAL: ("2.1.1", "EQUITY"),
    Role.LOAN_PRINCIPAL: ("1.2.1", "ASSET"),
    Role.INTEREST: ("4.1.1", "REVENUE"), Role.MORA: ("4.1.1", "REVENUE"),
    Role.FINE: ("4.1.1", "REVENUE"),
}


def prepare_locked_posting(*, command: PixPaymentCommand, locked: LockedReceivable,
                           report: OrdersReadReport,
                           statement: AuthenticatedSettlementRow) -> PostingCandidate:
    """Snapshot must be re-read under lock by trusted worker, never HTTP input."""
    _require_ci()
    if (type(command) is not PixPaymentCommand or type(locked) is not LockedReceivable
            or type(locked.command) is not PixPaymentCommand or locked.command != command
            or command.obligation.environment != "HOMOLOGACAO"
            or locked.operation_status != "AGUARDANDO_PROVEDOR"
            or type(locked.holds) is not tuple or locked.holds
            or locked.receipt_exists is not False or locked.evidence_exists is not False):
        raise FinancialOperationBlocked("Reserva alterada, retida ou já escriturada")
    validate_reserved_checkout(command, locked.checkout)
    if (type(report) is not OrdersReadReport
            or report.order_id != locked.checkout.order_id
            or report.payment_id != locked.checkout.payment_id):
        raise FinancialOperationBlocked("Identidade Orders divergente")
    ob = command.obligation
    alloc = None
    if ob.kind is ObligationKind.LOAN_INSTALLMENT:
        due = locked.loan_due
        if (type(due) is not LoanDueComponents
                or (due.tenant_id, due.loan_id, due.installment_id) !=
                   (ob.tenant_id, ob.loan_id, ob.obligation_id)
                or due.total != ob.open_cents):
            raise FinancialOperationBlocked("Componentes da parcela divergentes")
        alloc = apply_loan_installment(due, confirmed_cents=command.amount_cents)
    elif locked.loan_due is not None:
        raise FinancialOperationBlocked("Contribuição não admite juros")
    plan = build_orders_ledger_plan(command=command, verified_order=report,
                                   statement=statement, loan_allocation=alloc)
    if type(locked.accounts) is not tuple or any(
        type(a) is not LockedAccount or type(a.id) is not UUID
        or a.tenant_id != ob.tenant_id for a in locked.accounts
    ):
        raise FinancialOperationBlocked("Contas fora da caixinha")
    if (len({a.code for a in locked.accounts}) != len(locked.accounts)
            or len({a.id for a in locked.accounts}) != len(locked.accounts)):
        raise FinancialOperationBlocked("Plano de contas ambíguo")
    accounts = {a.code: a for a in locked.accounts}
    fee_account = None
    binding = locked.fee_binding
    if plan.fee_cents:
        # SQL003 has no designated fee account. Require an explicit, scoped
        # synthetic binding to a locked EXPENSE row; never infer from code.
        if (type(binding) is not SyntheticPspFeeBinding
                or binding.source != "SYNTHETIC_CI_ONLY"
                or type(binding.tenant_id) is not UUID or binding.tenant_id != ob.tenant_id
                or binding.provider_account_id != ob.provider_account_id
                or binding.terms_version != ob.terms_version
                or type(binding.expense_account_id) is not UUID
                or type(binding.policy_sha256) is not str
                or fullmatch(r"[0-9a-f]{64}", binding.policy_sha256) is None):
            raise FinancialOperationBlocked("Conta de tarifa PSP sem vínculo explícito")
        fee_account = next((a for a in locked.accounts if a.id == binding.expense_account_id), None)
        if (fee_account is None or fee_account.kind != "EXPENSE"
                or fee_account.code in {code for code, _ in _CANONICAL.values()}):
            raise FinancialOperationBlocked("Tarifa PSP não pode afetar capital ou receita")
    lines = []
    for line in plan.lines:
        if line.purpose is Role.PSP_FEE:
            lines.append((fee_account.id, line.side, line.cents))
            continue
        code, kind = _CANONICAL[line.purpose]
        a = accounts.get(code)
        if a is None or a.kind != kind:
            raise FinancialOperationBlocked("Conta canônica ausente ou divergente")
        lines.append((a.id, line.side, line.cents))
    return PostingCandidate(plan, tuple(lines), ob.already_paid_cents,
                            ob.already_paid_cents + command.amount_cents,
                            ob.open_cents - command.amount_cents, alloc,
                            fee_policy_sha256=binding.policy_sha256 if fee_account else None)
