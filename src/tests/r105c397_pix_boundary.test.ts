import assert from 'node:assert/strict';
import {parseProviderPixCheckout,parseFinancialReceipt,requireContributionPixQuote} from '../services/pixAutomationBoundary';

const checkout = {
  operation_id: 'P_'+'a'.repeat(32), order_id:'ORD'+'A'.repeat(20),
  payment_id:'PAY'+'B'.repeat(20), amount_cents:15000,
  checkout_type:'orders_pix',status:'action_required',status_detail:'waiting_transfer',
  qr_code:'SYNTHETIC-CI-NONPAYABLE',qr_code_base64:null,ticket_url:null,
  capital_recognized:false,bank_reconciled:false,ledger_written:false,
};
const parsed=parseProviderPixCheckout({...checkout,unexpected:'not forwarded'});
assert.equal(parsed.qr_code,checkout.qr_code);
assert.equal(parsed.qr_code_base64,undefined);
assert.equal(parsed.ticket_url,undefined);
assert.equal('unexpected' in parsed,false);
assert.equal(parseProviderPixCheckout({...checkout,qr_code_base64:'ZmFrZQ=='}).qr_code_base64,'ZmFrZQ==');
for (const invalid of [
  {amount_cents:0},{status:'processed'},{bank_reconciled:true},{ledger_written:true},
  {capital_recognized:true},{order_id:'other'},{qr_code:''},{qr_code_base64:''},
  {ticket_url:'https://other.invalid/'},
]) assert.throws(()=>parseProviderPixCheckout({...checkout,...invalid}));
assert.throws(()=>parseFinancialReceipt({...checkout,bank_reconciled:false},checkout.operation_id));
const receipt={receipt_id:'a'.repeat(36),operation_id:checkout.operation_id,
  payment_id:checkout.payment_id,order_id:checkout.order_id,amount_cents:15000,
  status:'CONFIRMADO_CONCILIADO',bank_reconciled:true,ledger_transaction_id:'b'.repeat(36),
  statement_reference:'SYNTHETIC-STMT-CI-1'};
assert.equal(parseFinancialReceipt(receipt,checkout.operation_id).status,'CONFIRMADO_CONCILIADO');
assert.throws(()=>parseFinancialReceipt(receipt,'P_'+'b'.repeat(32)));
console.log('R105C397_ANDROID_PIX_BOUNDARY=PASS');

const quote={obligation_kind:'CONTRIBUTION',obligation_id:'contribution-1',cycle_id:'cycle-1',
  expected_cents:15000, paid_cents:5000, open_cents:10000,pix_payable:true,bank_reconciled:false};
assert.equal(requireContributionPixQuote(quote,'contribution-1','cycle-1'),10000);
for(const change of [{cycle_id:'cycle-2'},{obligation_id:'contribution-2'},{pix_payable:false},
  {open_cents:15000},{paid_cents:-1},{bank_reconciled:true}])
  assert.throws(()=>requireContributionPixQuote({...quote,...change},'contribution-1','cycle-1'));
console.log('R105C397_CONTRIBUTION_QUOTE_SCOPE=PASS');
