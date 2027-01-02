/* R105C427: strict synthetic panel contract; not mounted in operational UI.
 * Never decode this projection as an official receipt or checkout.
 */
type Kind = 'CONTRIBUTION' | 'LOAN_INSTALLMENT';
export type CiReceiptScope = {
  tenant_id: string; cycle_id: string; member_id: string; obligation_id: string;
  kind: Kind; loan_id: string | null;
};
const rowKeys = ['receipt_id','operation_id','ledger_id','gross_cents','fee_cents','net_cents',
  'capital_cents','principal_cents','interest_cents','mora_cents','fine_cents',
  'paid_after_cents','remaining_after_cents'] as const;
const scopeKeys = ['tenant_id','cycle_id','member_id','obligation_id','kind','loan_id'] as const;
const envelopeKeys = [...scopeKeys,'source','production_authorized','expected_cents','paid_cents',
  'remaining_cents','status','receipts'];
type Receipt = {receipt_id:string; operation_id:string; ledger_id:string}
  & Record<Exclude<typeof rowKeys[number],'receipt_id'|'operation_id'|'ledger_id'>,number>;
export type CiMemberReceipts = CiReceiptScope & {
  source:'SYNTHETIC_CI_ONLY'; production_authorized:false;
  expected_cents:number; paid_cents:number; remaining_cents:number;
  status:'PENDENTE'|'PARCIAL'|'QUITADA'; receipts:Receipt[];
};
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const op = /^P_[0-9a-f]{32}$/;
const bad = ():never => {throw new Error('Histórico sintético CI divergente.');};
function exact(raw:unknown, keys:readonly string[]):Record<string,unknown> {
  if (!raw || typeof raw!=='object' || Array.isArray(raw)) return bad();
  const r=raw as Record<string,unknown>;
  if (Object.keys(r).length!==keys.length || keys.some(k=>!Object.prototype.hasOwnProperty.call(r,k))) return bad();
  return r;
}
function cents(n:unknown):number {
  if (typeof n!=='number' || !Number.isSafeInteger(n) || n<0 || n>999999999999) return bad();
  return n;
}
function uid(v:unknown):string {
  if (typeof v!=='string' || !uuid.test(v) || v==='00000000-0000-0000-0000-000000000000') return bad();
  return v;
}

export function parseCiMemberReceipts(raw:unknown, expected:CiReceiptScope):CiMemberReceipts {
  const d=exact(raw,envelopeKeys);
  if (d.source!=='SYNTHETIC_CI_ONLY' || d.production_authorized!==false ||
      scopeKeys.some(k=>d[k]!==expected[k]) ||
      (d.kind!=='CONTRIBUTION' && d.kind!=='LOAN_INSTALLMENT') ||
      (d.kind==='CONTRIBUTION' ? d.loan_id!==null : !uid(d.loan_id))) return bad();
  for (const k of ['tenant_id','cycle_id','member_id','obligation_id']) uid(d[k]);
  const due=cents(d.expected_cents), paid=cents(d.paid_cents), remaining=cents(d.remaining_cents);
  if (!due || paid+remaining!==due || !Array.isArray(d.receipts) ||
      d.receipts.length>(d.kind==='CONTRIBUTION'?1:2)) return bad();
  const seen=new Set<string>();
  let total=0;
  const receipts:Receipt[]=d.receipts.map((item,index)=>{
    const r=exact(item,rowKeys);
    const receipt_id=uid(r.receipt_id), ledger_id=uid(r.ledger_id);
    if (typeof r.operation_id!=='string' || !op.test(r.operation_id)) return bad();
    for (const key of [receipt_id,ledger_id,r.operation_id]) {
      if (seen.has(key)) return bad();
      seen.add(key);
    }
    const gross=cents(r.gross_cents), fee=cents(r.fee_cents), net=cents(r.net_cents);
    const capital=cents(r.capital_cents), principal=cents(r.principal_cents), interest=cents(r.interest_cents);
    const mora=cents(r.mora_cents), fine=cents(r.fine_cents);
    total+=gross;
    if (!gross || net+fee!==gross || capital+principal+interest+mora+fine!==gross ||
        (d.kind==='CONTRIBUTION' ? capital!==gross : capital!==0) ||
        (index===1 && (fee!==0 || interest!==0 || mora!==0 || fine!==0 || total!==due)) ||
        total>due || cents(r.paid_after_cents)!==total || cents(r.remaining_after_cents)!==due-total) return bad();
    return {receipt_id,ledger_id,operation_id:r.operation_id,gross_cents:gross,fee_cents:fee,net_cents:net,
      capital_cents:capital,principal_cents:principal,interest_cents:interest,mora_cents:mora,fine_cents:fine,
      paid_after_cents:total,remaining_after_cents:due-total};
  });
  const status=paid===due?'QUITADA':paid?'PARCIAL':'PENDENTE';
  if (total!==paid || d.status!==status) return bad();
  return {tenant_id:uid(d.tenant_id),cycle_id:uid(d.cycle_id),member_id:uid(d.member_id),obligation_id:uid(d.obligation_id),
    kind:d.kind,loan_id:d.loan_id===null?null:uid(d.loan_id),source:'SYNTHETIC_CI_ONLY',production_authorized:false,
    expected_cents:due,paid_cents:paid,remaining_cents:remaining,status,receipts};
}
