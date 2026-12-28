/** M41360: typed V2.3 read boundary. No real money, no storage, no demo fallback. */
import type {AuthenticatedUser,AuthSessionSnapshot} from './authService';
import {classifyApiOrigin} from './apiOriginPolicy';
import {civilDateDayNumberV22} from './cycleWindowV22';
export type TenantRole='TENANT_ADMIN'|'TENANT_MEMBER';
export type Scope={userId:string;tenantId:string;role:TenantRole};
export type Transport={
 origin:()=>string;captureSession:()=>AuthSessionSnapshot;isCurrent:(s:AuthSessionSnapshot)=>boolean;
 getUser:()=>AuthenticatedUser|null;invalidateIfCurrent:(s:AuthSessionSnapshot)=>boolean;
 send:(url:string,options:RequestInit)=>Promise<Response>;
};
const fail=():never=>{throw Error('Resposta V2.3 inconsistente. Nenhum dado confirmado.');};
const rec=(v:unknown):Record<string,unknown>=>{if(!v||typeof v!=='object'||Array.isArray(v))return fail();return v as Record<string,unknown>;};
function exact(v:unknown,keys:string){const x=rec(v);const k=keys.split(' ');if(Object.keys(x).length!==k.length||k.some(s=>!Object.hasOwn(x,s)))return fail();return x;}
export function uuid(v:unknown):string {if(typeof v!=='string'||!/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(v))return fail();if(v==='00000000-0000-0000-0000-000000000000')return fail();return v.toLowerCase();}
function date(v:unknown):string{civilDateDayNumberV22(v);return v as string;}
function num(v:unknown,min=0,max=Number.MAX_SAFE_INTEGER):number{if(typeof v!=='number'||!Number.isSafeInteger(v)||v<min||v>max)return fail();return v;}
function one<T extends string>(v:unknown,allowed:readonly T[]):T{if(typeof v!=='string'||!allowed.includes(v as T))return fail();return v as T;}
function hash(v:unknown):string{if(typeof v!=='string'||!/^[0-9a-f]{64}$/.test(v))return fail();return v;}
function off(v:unknown):false{if(v!==false)return fail();return false;}
function boolean(v:unknown):boolean{if(typeof v!=='boolean')return fail();return v;}
const modes=['MANUAL','MERCADO_PAGO','HYBRID'] as const;
function sameScope(x:Record<string,unknown>,s:Scope){if(uuid(x.user_id)!==uuid(s.userId)||uuid(x.tenant_id)!==uuid(s.tenantId)||x.role!==s.role)fail();}
function dates(x:Record<string,unknown>){const start=date(x.start_date),first=date(x.first_due),last=date(x.last_due),closing=date(x.closing);if(!(start<=first&&first<=last&&last<=closing))fail();return {start_date:start,first_due:first,last_due:last,closing};}
function page(x:Record<string,unknown>,offset:number){if(num(x.offset,0,10000)!==offset||!Array.isArray(x.items)||x.items.length>50)return fail();const has_more=boolean(x.has_more);if(has_more&&x.items.length!==50)return fail();return {items:x.items as unknown[],has_more};}
export function parseCapabilities(v:unknown){const x=exact(v,'contract available manual_receipts_enabled cycle_writes_enabled real_payments_enabled production_authorized');if(x.contract!=='FR_FINANCE_V23_TRANSACTION_V1')fail();return {available:off(x.available),manual_receipts_enabled:off(x.manual_receipts_enabled),cycle_writes_enabled:off(x.cycle_writes_enabled),real_payments_enabled:off(x.real_payments_enabled),production_authorized:off(x.production_authorized)};}
export function parseDirectory(v:unknown,s:Scope,offset:number){
 const x=exact(v,'tenant_id user_id role offset has_more items');sameScope(x,s);const p=page(x,offset);const seen=new Set<string>();
 const items=p.items.map(v=>{const y=exact(v,'cycle_id start_date first_due last_due closing quota_cents mode status membership_state');const id=uuid(y.cycle_id);if(seen.has(id))fail();seen.add(id);
 const membership_state=s.role==='TENANT_ADMIN'?(y.membership_state===null?null:fail()):one(y.membership_state,['ADMITTED','CONSENTED','INVITED'] as const);
 return {cycle_id:id,...dates(y),quota_cents:num(y.quota_cents,1,100000000),mode:one(y.mode,modes),status:one(y.status,['ABERTO','CONGELADO','EM_APURACAO','LIQUIDADO'] as const),membership_state};});
 return {items,has_more:p.has_more};
}
export function parseWorkspace(v:unknown,s:Scope,cycle:string,offset:number){
 const raw=rec(v);const hasInvitation=Object.hasOwn(raw,'invitation');
 const x=exact(v,'tenant_id user_id role cycle_id membership_id policy summary reserves offset has_more items'+(hasInvitation?' invitation':''));sameScope(x,s);if(uuid(x.cycle_id)!==uuid(cycle))fail();const p=page(x,offset);
 const m=s.role==='TENANT_ADMIN'?(x.membership_id===null?null:fail()):uuid(x.membership_id);
 const y=exact(x.policy,'policy_hash document_id document_hash start_date first_due last_due closing quota_cents admin_bps late_days late_competences mode');
 const policy={...dates(y),policy_hash:hash(y.policy_hash),document_id:uuid(y.document_id),document_hash:hash(y.document_hash),quota_cents:num(y.quota_cents,1,100000000),admin_bps:num(y.admin_bps,0,10000),late_days:num(y.late_days,1,3650),late_competences:num(y.late_competences,1,120),mode:one(y.mode,modes)};
 const admin=s.role==='TENANT_ADMIN';let summary:null|{obligation_cents:number;paid_cents:number;manual_pending_cents:number;contested_receipts:number;manual_documented_cents?:number;member_capital_documented_cents?:number}=null;
 if(x.summary!==null){const z=exact(x.summary,'cycle_id obligation_cents paid_cents manual_pending_cents contested_receipts bank_reconciled '+(admin?'manual_documented_cents member_capital_documented_cents':'membership_id'));
 if(uuid(z.cycle_id)!==uuid(cycle)||(!admin&&uuid(z.membership_id)!==m))fail();off(z.bank_reconciled);
 summary={obligation_cents:num(z.obligation_cents),paid_cents:num(z.paid_cents),manual_pending_cents:num(z.manual_pending_cents),contested_receipts:num(z.contested_receipts)};
 if(summary.paid_cents>summary.obligation_cents||summary.manual_pending_cents>summary.obligation_cents-summary.paid_cents)fail();
 if(admin){summary.manual_documented_cents=num(z.manual_documented_cents);summary.member_capital_documented_cents=num(z.member_capital_documented_cents);
  if(summary.member_capital_documented_cents!==summary.paid_cents||summary.manual_documented_cents>summary.member_capital_documented_cents)fail();
 }
 }else if(admin||p.items.length||p.has_more)fail();
 let reserves:null|{documented_cents:number;contested_cents:number;reserved_cents:number;unreserved_documented_cents:number;reserve_deficit_cents:number}=null;
 if(admin){const z=exact(x.reserves,'documented_cents contested_cents reserved_cents unreserved_documented_cents reserve_deficit_cents bank_available_cents bank_reconciled payout_authorized');
 if(z.bank_available_cents!==0)fail();off(z.bank_reconciled);off(z.payout_authorized);
 reserves={documented_cents:num(z.documented_cents),contested_cents:num(z.contested_cents),reserved_cents:num(z.reserved_cents),unreserved_documented_cents:num(z.unreserved_documented_cents),reserve_deficit_cents:num(z.reserve_deficit_cents)};
 const {documented_cents:d,contested_cents:c,reserved_cents:r,unreserved_documented_cents:u,reserve_deficit_cents:f}=reserves;
 const net=BigInt(d)-BigInt(c)-BigInt(r);
 if(BigInt(u)!==(net>0n?net:0n)||BigInt(f)!==(net<0n?-net:0n)||d!==summary?.manual_documented_cents)fail();
 }else if(x.reserves!==null)fail();
 const seen=new Set<string>();const items=p.items.map(v=>{const z=exact(v,'contribution_id membership_id competence due_date due_cents paid_cents payment_status pending_manual_cents');const id=uuid(z.contribution_id),member=uuid(z.membership_id),due=date(z.due_date),a=num(z.due_cents,1),b=num(z.paid_cents),pending=num(z.pending_manual_cents),status=one(z.payment_status,['PENDENTE','PARCIAL','QUITADA'] as const);
 if(seen.has(id)||(!admin&&member!==m)||due<policy.first_due||due>policy.last_due||z.competence!==due.slice(0,7)||b>a||pending>a-b||(status==='QUITADA'?b!==a:status==='PENDENTE'?b!==0:b<=0||b>=a))fail();seen.add(id);
 return {contribution_id:id,membership_id:member,competence:z.competence as string,due_date:due,due_cents:a,paid_cents:b,pending_manual_cents:pending,payment_status:status};});
 let invitation:null|{id:string;joined:string;quotas:number;policy_hash:string}=null;
 if(hasInvitation){const z=exact(x.invitation,'id joined quotas policy_hash');
  if(admin||summary!==null||reserves!==null||items.length||p.has_more)fail();
  invitation={id:uuid(z.id),joined:date(z.joined),quotas:num(z.quotas,1,400),policy_hash:hash(z.policy_hash)};
  if(invitation.policy_hash!==policy.policy_hash||invitation.joined<policy.start_date||invitation.joined>policy.last_due||invitation.quotas*policy.quota_cents>100000000)fail();
 }
 return {cycle_id:uuid(cycle),scope:{userId:uuid(s.userId),tenantId:uuid(s.tenantId),role:s.role},policy,summary,reserves,items,has_more:p.has_more,invitation};
}
/** M41800: current-balance scenario, not an as-of historical statement. */
export function parseContributionPosition(v:unknown,s:Scope,cycle:string,member:string,reference:string,expectedHash:string){
 const x=exact(v,'tenant_id user_id role cycle_id membership_id policy_hash reference_date basis oldest_overdue overdue_cents pending_overdue_cents overdue_days unpaid_competences consecutive_competences late_days late_competences days_threshold_reached competences_threshold_reached eligibility_decided bank_reconciled production_authorized');
 sameScope(x,s);
 if(uuid(x.cycle_id)!==uuid(cycle)||uuid(x.membership_id)!==uuid(member)||hash(x.policy_hash)!==hash(expectedHash)||date(x.reference_date)!==date(reference)||x.basis!=='CURRENT_DOCUMENTED_BALANCES_SCENARIO')fail();
 off(x.eligibility_decided);off(x.bank_reconciled);off(x.production_authorized);
 const oldest=x.oldest_overdue===null?null:date(x.oldest_overdue);
 const overdue=num(x.overdue_cents),pending=num(x.pending_overdue_cents),days=num(x.overdue_days,0,36500),count=num(x.unpaid_competences,0,120),streak=num(x.consecutive_competences,0,120),lateDays=num(x.late_days,1,3650),lateCompetences=num(x.late_competences,1,120);
 if(pending>overdue||streak>count||(count===0)!==(overdue===0)||(count===0)!==(oldest===null)||(count===0)!==(streak===0)||(oldest===null?days!==0:oldest>=reference||days!==civilDateDayNumberV22(reference)-civilDateDayNumberV22(oldest)))fail();
 if(boolean(x.days_threshold_reached)!==(days>=lateDays)||boolean(x.competences_threshold_reached)!==(streak>=lateCompetences))fail();
 return Object.freeze({reference_date:reference,oldest_overdue:oldest,overdue_cents:overdue,pending_overdue_cents:pending,overdue_days:days,unpaid_competences:count,consecutive_competences:streak,late_days:lateDays,late_competences:lateCompetences,days_threshold_reached:days>=lateDays,competences_threshold_reached:streak>=lateCompetences,eligibility_decided:false as const,bank_reconciled:false as const,production_authorized:false as const});
}
export type ContributionPosition=ReturnType<typeof parseContributionPosition>;
/** M41810: document accounting is not bank reconciliation or profit eligibility. */
export function parseExpenseSummary(v:unknown,s:Scope,cycle:string){
 const x=exact(v,'tenant_id user_id role cycle_id pending_cents documented_cents reversed_cents bank_reconciled profit_eligible production_authorized');
 sameScope(x,s);
 if(s.role!=='TENANT_ADMIN'||uuid(x.cycle_id)!==uuid(cycle))fail();
 off(x.bank_reconciled);off(x.profit_eligible);off(x.production_authorized);
 return Object.freeze({pending_cents:num(x.pending_cents),documented_cents:num(x.documented_cents),reversed_cents:num(x.reversed_cents),bank_reconciled:false as const,profit_eligible:false as const,production_authorized:false as const});
}
export type ExpenseSummary=ReturnType<typeof parseExpenseSummary>;
/** M41820: current documentary evidence, explicit scenario only. No eligible weight. */
export function parseCapitalDaysScenario(v:unknown,s:Scope,cycle:string,member:string,cutoff:string,policyHash:string){
 const x=exact(v,'tenant_id user_id role cycle_id membership_id policy_hash cycle_start joined cutoff_exclusive basis capital_at_cutoff_cents current_capital_cents capital_days_cents current_contested_cents current_pending_cents cutoff_approved eligibility_decided bank_reconciled payout_authorized production_authorized');
 sameScope(x,s);
 if(uuid(x.cycle_id)!==uuid(cycle)||uuid(x.membership_id)!==uuid(member)||hash(x.policy_hash)!==hash(policyHash)||date(x.cutoff_exclusive)!==date(cutoff)||x.basis!=='DOCUMENTED_CAPITAL_SCENARIO_CURRENT_EVIDENCE')fail();
 const start=date(x.cycle_start),joined=date(x.joined);
 if(start>=cutoff||joined<start)fail();
 for(const k of ['cutoff_approved','eligibility_decided','bank_reconciled','payout_authorized','production_authorized'])off(x[k]);
 const capital=num(x.capital_at_cutoff_cents),current=num(x.current_capital_cents),contested=num(x.current_contested_cents),pending=num(x.current_pending_cents);
 const raw=x.capital_days_cents;
 if(typeof raw!=='string'||!/^(0|[1-9][0-9]{0,29})$/.test(raw))return fail();
 if(contested>current||(cutoff<=joined&&(capital!==0||raw!=='0'))||(capital>0&&BigInt(raw)<BigInt(capital)))fail();
 return Object.freeze({cycle_start:start,joined,cutoff_exclusive:cutoff,capital_at_cutoff_cents:capital,current_capital_cents:current,capital_days_cents:raw,current_contested_cents:contested,current_pending_cents:pending,cutoff_approved:false as const,eligibility_decided:false as const,bank_reconciled:false as const,payout_authorized:false as const,production_authorized:false as const});
}
export type CapitalDaysScenario=ReturnType<typeof parseCapitalDaysScenario>;
/** M41830: only documentary evidence; no inferred zero or recognized net profit. */
export function parseClosingBasis(v:unknown,s:Scope,cycle:string,cutoff:string,policyHash:string){
 const x=exact(v,'tenant_id user_id role cycle_id policy_hash cycle_start cutoff_exclusive basis admin_bps member_bps admitted_members capital_days_cents capital_at_cutoff_cents current_capital_cents current_documented_cash_cents current_documented_expense_cents pending_expense_cents reversed_expense_cents pending_receipt_cents contested_receipt_cents reserved_cents reserve_deficit_cents journal_transactions journal_at_or_after_cutoff realized_revenue_cents recognized_loss_cents eligible_net_profit_cents admin_distribution_cents member_distribution_cents cutoff_approved eligibility_decided bank_reconciled payout_authorized production_authorized');
 sameScope(x,s);
 if(s.role!=='TENANT_ADMIN'||uuid(x.cycle_id)!==uuid(cycle)||hash(x.policy_hash)!==hash(policyHash)||date(x.cutoff_exclusive)!==date(cutoff)||date(x.cycle_start)>=cutoff||x.basis!=='DOCUMENTARY_CLOSING_REVIEW_CURRENT_EVIDENCE')fail();
 for(const k of ['cutoff_approved','eligibility_decided','bank_reconciled','payout_authorized','production_authorized'])off(x[k]);
 for(const k of ['realized_revenue_cents','recognized_loss_cents','eligible_net_profit_cents','admin_distribution_cents','member_distribution_cents'])if(x[k]!==null)fail();
 const admin=num(x.admin_bps,0,10000),member=num(x.member_bps,0,10000),n=num(x.admitted_members),capital=num(x.current_capital_cents),cutCapital=num(x.capital_at_cutoff_cents),cash=num(x.current_documented_cash_cents),expense=num(x.current_documented_expense_cents),pendingExpense=num(x.pending_expense_cents),reversed=num(x.reversed_expense_cents),pending=num(x.pending_receipt_cents),contested=num(x.contested_receipt_cents),reserved=num(x.reserved_cents),deficit=num(x.reserve_deficit_cents),tx=num(x.journal_transactions),outside=num(x.journal_at_or_after_cutoff),weight=x.capital_days_cents;
 if(typeof weight!=='string'||!/^(0|[1-9][0-9]{0,29})$/.test(weight))return fail();
 if(admin+member!==10000||cash!==capital-expense||contested>capital||BigInt(deficit)!==(BigInt(reserved)+BigInt(contested)>BigInt(cash)?BigInt(reserved)+BigInt(contested)-BigInt(cash):0n)||outside>tx||BigInt(weight)<BigInt(cutCapital)||(n===0&&(capital!==0||cutCapital!==0||pending!==0||weight!=='0')))fail();
 return Object.freeze({cycle_start:date(x.cycle_start),cutoff_exclusive:cutoff,admin_bps:admin,member_bps:member,admitted_members:n,capital_days_cents:weight,capital_at_cutoff_cents:cutCapital,current_capital_cents:capital,current_documented_cash_cents:cash,current_documented_expense_cents:expense,pending_expense_cents:pendingExpense,reversed_expense_cents:reversed,pending_receipt_cents:pending,contested_receipt_cents:contested,reserved_cents:reserved,reserve_deficit_cents:deficit,journal_transactions:tx,journal_at_or_after_cutoff:outside,realized_revenue_cents:null,recognized_loss_cents:null,eligible_net_profit_cents:null,admin_distribution_cents:null,member_distribution_cents:null,cutoff_approved:false as const,eligibility_decided:false as const,bank_reconciled:false as const,payout_authorized:false as const,production_authorized:false as const});
}
export type ClosingBasis=ReturnType<typeof parseClosingBasis>;
export function parseExitPosition(v:unknown,s:Scope,cycle:string,member:string,policyHash:string){
 const x=exact(v,'tenant_id user_id role cycle_id membership_id policy_hash document_id request_id legacy_cases basis status capital_documented_cents scheduled_obligation_cents unpaid_scheduled_cents pending_receipt_cents contested_receipt_cents open_loan_cases pending_pix_cases legitimate_deduction_cents restitution_due_cents member_profit_cents rights_preserved membership_changed financial_effect_applied bank_reconciled payout_authorized production_authorized');
 sameScope(x,s);
 if(uuid(x.cycle_id)!==uuid(cycle)||uuid(x.membership_id)!==uuid(member)||hash(x.policy_hash)!==hash(policyHash)||x.basis!=='VOLUNTARY_EXIT_DOCUMENTARY_REVIEW'||x.rights_preserved!==true)fail();
 for(const k of ['membership_changed','financial_effect_applied','bank_reconciled','payout_authorized','production_authorized'])off(x[k]);
 for(const k of ['legitimate_deduction_cents','restitution_due_cents','member_profit_cents'])if(x[k]!==null)fail();
 const request=x.request_id===null?null:uuid(x.request_id),legacy=num(x.legacy_cases),status=one(x.status,['NOT_REQUESTED','PENDING_REVIEW']);
 const capital=num(x.capital_documented_cents),due=num(x.scheduled_obligation_cents),unpaid=num(x.unpaid_scheduled_cents),pending=num(x.pending_receipt_cents),contested=num(x.contested_receipt_cents);
 if((status==='PENDING_REVIEW')!==(request!==null||legacy>0)||capital>due||unpaid!==due-capital||contested>capital)fail();
 return Object.freeze({request_id:request,document_id:uuid(x.document_id),legacy_cases:legacy,status,capital_documented_cents:capital,scheduled_obligation_cents:due,unpaid_scheduled_cents:unpaid,pending_receipt_cents:pending,contested_receipt_cents:contested,open_loan_cases:num(x.open_loan_cases),pending_pix_cases:num(x.pending_pix_cases),legitimate_deduction_cents:null,restitution_due_cents:null,member_profit_cents:null,rights_preserved:true as const,membership_changed:false as const,financial_effect_applied:false as const,bank_reconciled:false as const,payout_authorized:false as const,production_authorized:false as const});
}
export type ExitPosition=ReturnType<typeof parseExitPosition>;
export function parseReconciliationPosition(v:unknown,s:Scope,cycle:string,member:string,policyHash:string){
 const x=exact(v,'tenant_id user_id role cycle_id membership_id policy_hash document_id mode basis obligation_count obligation_cents manual_documented_cents unpaid_cents manual_pending_cents manual_contested_cents active_pix_count active_pix_cents terminal_pix_attempts pix_obligation_count historical_manual_overlap_count status provider_verified_cents independent_statement_cents bank_reconciled provider_get_verified manual_fallback_authorized ledger_written financial_effect_applied payment_marked_paid production_authorized');
 sameScope(x,s);
 if(uuid(x.cycle_id)!==uuid(cycle)||uuid(x.membership_id)!==uuid(member)||hash(x.policy_hash)!==hash(policyHash)||x.basis!=='DOCUMENTARY_CHANNEL_REVIEW')fail();
 for(const k of ['bank_reconciled','provider_get_verified','manual_fallback_authorized','ledger_written','financial_effect_applied','payment_marked_paid','production_authorized'])off(x[k]);
 if(x.provider_verified_cents!==null||x.independent_statement_cents!==null)fail();
 const mode=one(x.mode,['MANUAL','MERCADO_PAGO','HYBRID']);
 const n=num(x.obligation_count),due=num(x.obligation_cents),paid=num(x.manual_documented_cents),unpaid=num(x.unpaid_cents),pending=num(x.manual_pending_cents),contested=num(x.manual_contested_cents);
 const active=num(x.active_pix_count),activeCents=num(x.active_pix_cents),terminal=num(x.terminal_pix_attempts),pixOb=num(x.pix_obligation_count),overlap=num(x.historical_manual_overlap_count);
 const status=one(x.status,['DOCUMENTARY_ONLY','REVIEW_REQUIRED']);
 if(paid>due||unpaid!==due-paid||pending>unpaid||contested>paid||activeCents>unpaid||((active===0)!==(activeCents===0))||activeCents<active||active>pixOb||pixOb>n||pixOb>active+terminal||overlap>terminal||overlap>pixOb||overlap+active>pixOb||(mode==='MANUAL'&&(pixOb!==0||terminal!==0||active!==0))||(mode==='MERCADO_PAGO'&&(paid!==0||pending!==0||contested!==0))||((status==='REVIEW_REQUIRED')!==(active>0||terminal>0||pending>0||contested>0)))fail();
 return Object.freeze({document_id:uuid(x.document_id),mode,status,obligation_count:n,obligation_cents:due,manual_documented_cents:paid,unpaid_cents:unpaid,manual_pending_cents:pending,manual_contested_cents:contested,active_pix_count:active,active_pix_cents:activeCents,terminal_pix_attempts:terminal,pix_obligation_count:pixOb,historical_manual_overlap_count:overlap,provider_verified_cents:null,independent_statement_cents:null,bank_reconciled:false as const,provider_get_verified:false as const,manual_fallback_authorized:false as const,ledger_written:false as const,financial_effect_applied:false as const,payment_marked_paid:false as const,production_authorized:false as const});
}
export type ReconciliationPosition=ReturnType<typeof parseReconciliationPosition>;
export type Directory=ReturnType<typeof parseDirectory>;
export type Workspace=ReturnType<typeof parseWorkspace>;
export function canOfferContributionPixV23(
 workspace:Workspace, item:Workspace['items'][number], role:Scope['role'], enabled:boolean,
):boolean {
 return role==='TENANT_MEMBER'&&workspace.scope.role===role&&enabled===true
  &&workspace.summary!==null&&workspace.items.includes(item)
  &&item.payment_status!=='QUITADA'&&item.due_cents>item.paid_cents
  &&item.pending_manual_cents===0;
}
export type OptionKind='DOCUMENT'|'ADMIT'|'CONFIRM'|'REVERSE'|'CONTEST'|'RELEASE';
export function parseFormOptions(v:unknown,s:Scope,kind:OptionKind,cycle:string|null,offset:number){
 const x=exact(v,'tenant_id user_id role cycle_id kind offset has_more items');sameScope(x,s);
 if(x.kind!==kind||(kind==='DOCUMENT')!==(cycle===null)||(cycle===null?x.cycle_id!==null:uuid(x.cycle_id)!==uuid(cycle)))fail();
 if(kind==='CONTEST'?s.role!=='TENANT_MEMBER':s.role!=='TENANT_ADMIN')fail();
 const p=page(x,offset),seen=new Set<string>();
 const items=p.items.map(v=>{
  const z=exact(v,'id date cents quotas state document_hash related_id'),id=uuid(z.id);
  if(seen.has(id))fail();seen.add(id);
  if(kind==='DOCUMENT'){if([z.date,z.cents,z.quotas,z.state,z.related_id].some(y=>y!==null))fail();return {id,document_hash:hash(z.document_hash)};}
  if(z.document_hash!==null)fail();
  if(kind==='ADMIT'){if([z.cents,z.state,z.related_id].some(y=>y!==null))fail();return {id,date:date(z.date),quotas:num(z.quotas,1,400)};}
  if(z.quotas!==null)fail();
  if(kind==='RELEASE'){if([z.date,z.state,z.related_id].some(y=>y!==null))fail();return {id,cents:num(z.cents,1,100000000000)};}
  return {id,date:date(z.date),cents:num(z.cents,1,100000000),state:one(z.state,kind==='CONFIRM'?['PENDING']:kind==='CONTEST'?['CONFIRMED']:['CONFIRMED','CONTESTED']),related_id:uuid(z.related_id)};
 });
 return {kind,cycle_id:cycle===null?null:uuid(cycle),scope:{userId:uuid(s.userId),tenantId:uuid(s.tenantId),role:s.role},items,has_more:p.has_more,offset};
}
export type FormOptions=ReturnType<typeof parseFormOptions>;
/** Individual receipt readback: never equate documentary confirmation with bank reconciliation. */
export function parseManualReceipt(v:unknown,cycle:string,receiptId:string,contributionId:string){
 const x=exact(v,'receipt_id contribution_id cycle_id amount_cents method occurred state origin bank_reconciled');
 if(uuid(x.receipt_id)!==uuid(receiptId)||uuid(x.cycle_id)!==uuid(cycle)||uuid(x.contribution_id)!==uuid(contributionId)||x.origin!=='MANUAL')fail();
 return Object.freeze({receipt_id:uuid(x.receipt_id),contribution_id:uuid(x.contribution_id),cycle_id:uuid(x.cycle_id),amount_cents:num(x.amount_cents,1,100000000),method:one(x.method,['DINHEIRO','PIX_EXTERNO','TRANSFERENCIA','DEPOSITO']),occurred:date(x.occurred),state:one(x.state,['PENDING','CONFIRMED','CONTESTED','REVERSED']),origin:'MANUAL' as const,bank_reconciled:off(x.bank_reconciled)});
}
export type ManualReceipt=ReturnType<typeof parseManualReceipt>;
export function matchesReceiptOption(receipt:ManualReceipt,option:{id:string;date?:string;cents?:number;state?:string;related_id?:string}){
 return receipt.receipt_id===option.id&&receipt.contribution_id===option.related_id&&receipt.occurred===option.date&&receipt.amount_cents===option.cents&&receipt.state===option.state;
}
type Read={kind:'manual-receipt';cycleId:string;receiptId:string;contributionId:string}|{kind:'reconciliation-position';cycleId:string;membershipId:string;policyHash:string}|{kind:'exit-position';cycleId:string;membershipId:string;policyHash:string}|{kind:'closing-basis';cycleId:string;cutoff:string;policyHash:string}|{kind:'capital-days';cycleId:string;membershipId:string;cutoff:string;policyHash:string}|{kind:'expenses';cycleId:string}|{kind:'position';cycleId:string;membershipId:string;reference:string;policyHash:string}|{kind:'options';optionKind:OptionKind;cycleId:string|null;offset:number}|{kind:'capabilities'}|{kind:'directory';offset:number}|{kind:'workspace';cycleId:string;offset:number};
export async function readV23(t:Transport,s:Scope,q:Read){
 const tenant=uuid(s.tenantId),userId=uuid(s.userId);if(s.role!=='TENANT_ADMIN'&&s.role!=='TENANT_MEMBER')fail();
 const snapshot=t.captureSession(),u=t.getUser();if(!snapshot.token||!u||!t.isCurrent(snapshot)||uuid(u.id)!==userId||!u.tenantId||uuid(u.tenantId)!==tenant||u.role!==s.role)throw Error('Sessão ou caixinha alterada.');
 const origin=classifyApiOrigin(t.origin());if(origin.kind==='BLOCKED')throw Error('Servidor FR Finance não configurado.');
 let path='/capabilities';if(q.kind==='directory')path='/cycles?offset='+num(q.offset,0,10000);if(q.kind==='workspace')path='/cycles/'+uuid(q.cycleId)+'/workspace?offset='+num(q.offset,0,10000);
 if(q.kind==='manual-receipt'){uuid(q.cycleId);uuid(q.contributionId);path='/manual-receipts/'+uuid(q.receiptId);}
 if(q.kind==='expenses'){if(s.role!=='TENANT_ADMIN')fail();path='/cycles/'+uuid(q.cycleId)+'/expenses';}
 if(q.kind==='closing-basis'){if(s.role!=='TENANT_ADMIN')fail();path='/cycles/'+uuid(q.cycleId)+'/closing-basis?cutoff_exclusive='+date(q.cutoff);}
 if(q.kind==='reconciliation-position')path='/cycles/'+uuid(q.cycleId)+'/members/'+uuid(q.membershipId)+'/reconciliation-position';
 if(q.kind==='exit-position')path='/cycles/'+uuid(q.cycleId)+'/members/'+uuid(q.membershipId)+'/exit-request';
 if(q.kind==='capital-days')path='/cycles/'+uuid(q.cycleId)+'/members/'+uuid(q.membershipId)+'/capital-days-scenario?cutoff_exclusive='+date(q.cutoff);
 if(q.kind==='position')path='/cycles/'+uuid(q.cycleId)+'/members/'+uuid(q.membershipId)+'/contribution-position?reference_date='+date(q.reference);
 if(q.kind==='options'){
  if((q.optionKind==='DOCUMENT')!==(q.cycleId===null)||(q.optionKind==='CONTEST'?s.role!=='TENANT_MEMBER':s.role!=='TENANT_ADMIN'))fail();
  const pageOffset=num(q.offset,0,10000);
  path=q.cycleId===null?'/form-options?offset='+pageOffset:'/cycles/'+uuid(q.cycleId)+'/form-options?kind='+q.optionKind+'&offset='+pageOffset;
 }
 let res:Response;try{res=await t.send(origin.origin+'/api/v1/tenants/'+tenant+'/v23'+path,{method:'GET',headers:{Authorization:'Bearer '+snapshot.token,Accept:'application/json'},cache:'no-store',credentials:'omit',redirect:'error'});}
 catch{throw Error('Conexão V2.3 indisponível. Nenhum dado confirmado.');}
 if(!t.isCurrent(snapshot))throw Error('Sessão alterada durante consulta.');
 if(res.status===401){t.invalidateIfCurrent(snapshot);throw Error('Sessão expirada.');}
 if(res.status===503)throw Error('V2.3 bloqueada no servidor (HTTP 503). Nenhum dado confirmado.');
 if(res.status===404)throw Error('Rota V2.3 ausente (HTTP 404). Verifique a versão do servidor.');
 if(!res.ok)throw Error('Consulta V2.3 recusada (HTTP '+res.status+').');
 const v:unknown=await res.json();if(!t.isCurrent(snapshot))throw Error('Sessão alterada durante consulta.');
 return q.kind==='manual-receipt'?parseManualReceipt(v,q.cycleId,q.receiptId,q.contributionId):q.kind==='reconciliation-position'?parseReconciliationPosition(v,s,q.cycleId,q.membershipId,q.policyHash):q.kind==='exit-position'?parseExitPosition(v,s,q.cycleId,q.membershipId,q.policyHash):q.kind==='closing-basis'?parseClosingBasis(v,s,q.cycleId,q.cutoff,q.policyHash):q.kind==='capital-days'?parseCapitalDaysScenario(v,s,q.cycleId,q.membershipId,q.cutoff,q.policyHash):q.kind==='expenses'?parseExpenseSummary(v,s,q.cycleId):q.kind==='position'?parseContributionPosition(v,s,q.cycleId,q.membershipId,q.reference,q.policyHash):q.kind==='options'?parseFormOptions(v,s,q.optionKind,q.cycleId,q.offset):q.kind==='capabilities'?parseCapabilities(v):q.kind==='directory'?parseDirectory(v,s,q.offset):parseWorkspace(v,s,q.cycleId,q.offset);
}
