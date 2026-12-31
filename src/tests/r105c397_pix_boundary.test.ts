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

import {parseCiMemberReceipts, type CiReceiptScope} from '../services/ciMemberReceiptHistory';
const u=(n:number)=>'ffffffff-0000-4000-8000-'+String(n).padStart(12,'0');
const memberScope:CiReceiptScope={tenant_id:u(11),cycle_id:u(12),member_id:u(13),obligation_id:u(14),kind:'LOAN_INSTALLMENT',loan_id:u(15)};
const first={receipt_id:u(16),ledger_id:u(17),operation_id:'P_'+'c'.repeat(32),
  gross_cents:10000,fee_cents:0,net_cents:10000,capital_cents:0,principal_cents:8000,interest_cents:2000,
  mora_cents:0,fine_cents:0,paid_after_cents:10000,remaining_after_cents:5000};
const last={...first,receipt_id:u(18),ledger_id:u(19),operation_id:'P_'+'d'.repeat(32),
  gross_cents:5000,net_cents:5000,principal_cents:5000,interest_cents:0,paid_after_cents:15000,remaining_after_cents:0};
const full={...memberScope,source:'SYNTHETIC_CI_ONLY',production_authorized:false,expected_cents:15000,
  paid_cents:15000,remaining_cents:0,status:'QUITADA',receipts:[first,last]};
assert.deepEqual(parseCiMemberReceipts(full,memberScope).receipts,[first,last]);
assert.equal(parseCiMemberReceipts({...full,paid_cents:10000,remaining_cents:5000,status:'PARCIAL',receipts:[first]},memberScope).status,'PARCIAL');
assert.equal(parseCiMemberReceipts({...full,paid_cents:0,remaining_cents:15000,status:'PENDENTE',receipts:[]},memberScope).paid_cents,0);
for(const item of [
  {...full,member_id:u(99)},{...full,production_authorized:true},{...full,source:'POSTGRESQL_RLS'},
  {...full,receipts:[first,{...last,receipt_id:first.receipt_id}]},
  {...full,receipts:[last,first]},{...full,receipts:[first,{...last,interest_cents:1}]},
  {...full,receipts:[first,{...last,net_cents:4999}]},{...full,paid_cents:15001},
  {...full,receipts:[first,{...last,secret:'not allowed'}]},
]) assert.throws(()=>parseCiMemberReceipts(item,memberScope));
assert.throws(()=>parseFinancialReceipt(first,first.operation_id));
assert.throws(()=>parseProviderPixCheckout(full));
const contributionScope:CiReceiptScope={...memberScope,kind:'CONTRIBUTION',loan_id:null};
const capital={...first,gross_cents:15000,fee_cents:300,net_cents:14700,capital_cents:15000,
  principal_cents:0,interest_cents:0,paid_after_cents:15000,remaining_after_cents:0};
const contribution={...full,...contributionScope,receipts:[capital]};
assert.equal(parseCiMemberReceipts(contribution,contributionScope).receipts[0].capital_cents,15000);
assert.throws(()=>parseCiMemberReceipts({...contribution,receipts:[{...capital,capital_cents:14700}]},contributionScope));
console.log('R105C427_ANDROID_MEMBER_RECEIPT_HISTORY=PASS');

const httpCiCheckout={source:'SYNTHETIC_CI_ONLY',production_authorized:false,
  operation_id:'P_'+'f'.repeat(32),amount_cents:15000,synthetic_qr_text:'SYNTHETIC-CI-NONPAYABLE',
  payable:false,bank_reconciled:false,ledger_written:false};
assert.throws(()=>parseProviderPixCheckout(httpCiCheckout));
assert.throws(()=>parseFinancialReceipt(httpCiCheckout,httpCiCheckout.operation_id));
console.log('R105C429_ANDROID_CI_HTTP_NONPAYABLE=PASS');
