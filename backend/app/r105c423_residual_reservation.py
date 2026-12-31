"""R105C423: next residual collection command after an independently read CI receipt."""
from dataclasses import replace

from .pix_automation_contract import (
    FinancialOperationBlocked, ObligationKind, PaymentObligation, PixPaymentCommand, build_pix_command,
)
from .r105c397_incoming_pix import _require_ci
from .r105c421_installment_receipt import DurableCiInstallment


def build_ci_residual_command(prior: PixPaymentCommand, receipt: DurableCiInstallment,
                              fresh: PaymentObligation) -> PixPaymentCommand:
    """First partial payment only; full residual, same due date and terms.

    Fresh obligation is resolved by trusted CI infrastructure, not HTTP input.
    The database must independently lock and recheck the predecessor.
    """
    _require_ci()
    if (type(prior) is not PixPaymentCommand or type(receipt) is not DurableCiInstallment
            or type(fresh) is not PaymentObligation):
        raise FinancialOperationBlocked("Escopo residual CI ausente")
    old=prior.obligation
    r=receipt.receipt
    if (old.kind is not ObligationKind.LOAN_INSTALLMENT or old.environment!="HOMOLOGACAO"
            or old.already_paid_cents!=0 or prior.attempt!=1
            or prior!=build_pix_command(old,requested_cents=prior.amount_cents)
            or r.synthetic_ci_only is not True or r.production_authorized is not False
            or (r.operation_id,r.tenant_id,r.gross_cents)!=(prior.operation_id,old.tenant_id,prior.amount_cents)
            or r.fee_cents!=0 or r.net_cents!=r.gross_cents or receipt.loan_id!=old.loan_id
            or receipt.installment_status!="PARCIAL" or receipt.paid_mora or receipt.paid_fine
            or receipt.paid_interest+receipt.paid_principal!=r.gross_cents
            or receipt.remaining_cents!=old.expected_cents-r.gross_cents
            or receipt.remaining_cents<=0
            or fresh!=replace(old,already_paid_cents=r.gross_cents)):
        raise FinancialOperationBlocked("Antecessor ou saldo residual divergente")
    return build_pix_command(fresh,attempt=2)


def verify_ci_residual_reservation(command: PixPaymentCommand, raw: dict) -> str:
    _require_ci()
    if type(command) is not PixPaymentCommand or type(raw) is not dict or command.attempt!=2:
        raise FinancialOperationBlocked("Reserva residual ausente")
    expected=dict(operation_id=command.operation_id,external_reference=command.external_reference,
                  idempotency_key=command.idempotency_key,amount_cents=command.amount_cents,attempt=2)
    if (set(raw)!=set(expected)|{"result"}
            or any(type(raw[k]) is not type(v) or raw[k]!=v for k,v in expected.items())
            or raw["result"] not in ("NEW","EXISTS")):
        raise FinancialOperationBlocked("Reserva residual divergente")
    return raw["result"]
