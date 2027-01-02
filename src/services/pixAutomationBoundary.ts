/* FR Finance: official Pix checkout, not demonstrative.
 * Untrusted API JSON only becomes a payable QR after strict validation.
 * No local "confirm" button can mark a monthly fee or loan settled.
 */
export type ProviderPixCheckout = {
  operation_id: string;
  payment_id: string;
  order_id?: string;
  checkout_type?: 'orders_pix';
  status_detail?: 'waiting_transfer';
  amount_cents: number;
  status: 'pending' | 'in_process' | 'action_required';
  qr_code: string;
  qr_code_base64?: string;
  ticket_url?: string;
  capital_recognized: false;
  bank_reconciled: false;
  ledger_written: false;
};

export type FinancialReceipt = {
  receipt_id: string;
  operation_id: string;
  payment_id: string;
  order_id?: string;
  amount_cents: number;
  status: 'CONFIRMADO_CONCILIADO';
  bank_reconciled: true;
  ledger_transaction_id: string;
  statement_reference: string;
};

const hexOrBase64 = /^[A-Za-z0-9+/]+={0,2}$/;
const id = /^[0-9]{1,40}$/;
const orderId = /^ORD[A-Z0-9]{12,77}$/;
const orderPaymentId = /^PAY[A-Z0-9]{12,77}$/;
const operation = /^P_[0-9a-f]{32}$/;

export function parseProviderPixCheckout(raw: unknown): ProviderPixCheckout {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) {
    throw new Error('Cobrança Pix indisponível.');
  }
  const d = raw as Record<string, unknown>;
  const isOrders = d.checkout_type === 'orders_pix';
  const idsValid = isOrders
    ? typeof d.order_id === 'string' && orderId.test(d.order_id)
      && typeof d.payment_id === 'string' && orderPaymentId.test(d.payment_id)
      && d.status === 'action_required' && d.status_detail === 'waiting_transfer'
    : d.checkout_type === undefined && d.order_id === undefined
      && d.status_detail === undefined
      && typeof d.payment_id === 'string' && id.test(d.payment_id)
      && ['pending','in_process'].includes(String(d.status));
  if (typeof d.operation_id !== 'string' || !operation.test(d.operation_id)
      || !idsValid
      || typeof d.amount_cents !== 'number'
      || !Number.isSafeInteger(d.amount_cents) || d.amount_cents <= 0
      || typeof d.qr_code !== 'string' || !d.qr_code
      || d.qr_code.length > 4096
      || d.capital_recognized !== false
      || d.bank_reconciled !== false || d.ledger_written !== false) {
    throw new Error('QR Pix sem referência oficial validada.');
  }
  if (d.qr_code_base64 !== undefined && d.qr_code_base64 !== null &&
      (typeof d.qr_code_base64 !== 'string' ||
       d.qr_code_base64.length > 700000 ||
       !hexOrBase64.test(d.qr_code_base64))) {
    throw new Error('Imagem Pix inválida.');
  }
  if (d.ticket_url !== undefined && d.ticket_url !== null &&
      (typeof d.ticket_url !== 'string' ||
       !/^https:\/\/(?:www\.)?mercadopago\.com\.br\//.test(d.ticket_url))) {
    throw new Error('Link Pix inválido.');
  }
  // Orders serializes absent optional provider fields as JSON null.
  // Never propagate null or unrecognized provider response fields.
  return {
    operation_id: d.operation_id, payment_id: d.payment_id as string,
    amount_cents: d.amount_cents, status: d.status as ProviderPixCheckout['status'],
    qr_code: d.qr_code, capital_recognized: false,
    bank_reconciled: false, ledger_written: false,
    ...(isOrders ? {checkout_type: 'orders_pix' as const,
      order_id: d.order_id as string, status_detail: 'waiting_transfer' as const} : {}),
    ...(typeof d.qr_code_base64 === 'string' ? {qr_code_base64: d.qr_code_base64} : {}),
    ...(typeof d.ticket_url === 'string' ? {ticket_url: d.ticket_url} : {}),
  };
}

export function parseFinancialReceipt(raw: unknown, operationId: string): FinancialReceipt {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) {
    throw new Error('Comprovante ainda não confirmado pelo servidor.');
  }
  const d = raw as Record<string, unknown>;
  const receiptIdValid = d.order_id === undefined
    ? typeof d.payment_id === 'string' && id.test(d.payment_id)
    : typeof d.order_id === 'string' && orderId.test(d.order_id)
      && typeof d.payment_id === 'string' && orderPaymentId.test(d.payment_id);
  if (!operation.test(operationId) || d.operation_id !== operationId
      || typeof d.receipt_id !== 'string' || d.receipt_id.length < 20
      || !receiptIdValid
      || typeof d.amount_cents !== 'number' ||
      !Number.isSafeInteger(d.amount_cents) || d.amount_cents <= 0
      || d.status !== 'CONFIRMADO_CONCILIADO'
      || d.bank_reconciled !== true
      || typeof d.ledger_transaction_id !== 'string'
      || d.ledger_transaction_id.length < 20
      || typeof d.statement_reference !== 'string'
      || d.statement_reference.length < 8) {
    throw new Error('Comprovante não conciliado; aguarde confirmação externa.');
  }
  return d as FinancialReceipt;
}

/** Authoritative, cycle-scoped quote is required before requesting a contribution QR.
 * This is a client consistency check, never an authorization or payment proof.
 */
export function requireContributionPixQuote(raw:unknown, obligationId:string, cycleId:string):number {
  if (!raw || typeof raw!=='object' || Array.isArray(raw)) throw new Error('Cotação Pix indisponível.');
  const q=raw as Record<string,unknown>;
  const due=q.expected_cents, paid=q.paid_cents, open=q.open_cents;
  if (!obligationId || !cycleId || q.obligation_kind!=='CONTRIBUTION' ||
      q.obligation_id!==obligationId || q.cycle_id!==cycleId ||
      q.pix_payable!==true || q.bank_reconciled!==false ||
      typeof due!=='number' || !Number.isSafeInteger(due) ||
      typeof paid!=='number' || !Number.isSafeInteger(paid) || paid<0 ||
      typeof open!=='number' || !Number.isSafeInteger(open) ||
      open<=0 || due-paid!==open) throw new Error('Contribuição sem cotação Pix autorizada.');
  return open;
}
