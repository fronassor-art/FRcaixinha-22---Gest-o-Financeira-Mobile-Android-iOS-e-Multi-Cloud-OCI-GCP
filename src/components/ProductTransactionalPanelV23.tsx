import {OnboardingGateV23} from './OnboardingGateV23';
import React,{useEffect,useRef,useState} from 'react';
import {authService} from '../services/authService';
import {productTransactionalApiV23 as api} from '../services/productTransactionalApiV23';
import {canOfferContributionPixV23,type Scope,type Directory,type Workspace,type ContributionPosition,type ExpenseSummary,type CapitalDaysScenario,type ClosingBasis,type ExitPosition,type ReconciliationPosition} from '../services/productTransactionalBoundaryV23';
import {formatBRL} from '../services/financialEngine';
import {ProductTransactionalFormsV23} from './ProductTransactionalFormsV23';
const money=(n:number)=>formatBRL(n/100);
const btn='min-h-11 rounded-lg border border-emerald-700 px-3 py-2 text-sm font-semibold disabled:opacity-50';
const field='w-full min-h-11 rounded-lg border border-slate-300 bg-white p-2';
export function ProductTransactionalPanelV23(scope:Scope & {pixEnabled?:boolean;pixBusyId?:string|null;onGeneratePix?:(contributionId:string,cycleId:string)=>void}){
 const {userId,tenantId,role}=scope;
 const [directory,setDirectory]=useState<Directory|null>(null),[workspace,setWorkspace]=useState<Workspace|null>(null);
 const [cycle,setCycle]=useState(''),[offset,setOffset]=useState(0),[directoryOffset,setDirectoryOffset]=useState(0);
 const [busy,setBusy]=useState(false),[message,setMessage]=useState(''),[cap,setCap]=useState(false);
 const [position,setPosition]=useState<ContributionPosition|null>(null),[positionMember,setPositionMember]=useState(''),[reference,setReference]=useState('');
 const [expenses,setExpenses]=useState<ExpenseSummary|null>(null);
 const [capital,setCapital]=useState<CapitalDaysScenario|null>(null),[cutoff,setCutoff]=useState('');
 const [closingBasis,setClosingBasis]=useState<ClosingBasis|null>(null),[closingCutoff,setClosingCutoff]=useState('');
 const [exitPosition,setExitPosition]=useState<ExitPosition|null>(null);
 const [reconciliation,setReconciliation]=useState<ReconciliationPosition|null>(null);
 const seq=useRef(0),mounted=useRef(true);
 useEffect(()=>{mounted.current=true;const clear=()=>{seq.current++;setDirectory(null);setWorkspace(null);setExpenses(null);setCapital(null);setCutoff('');setClosingBasis(null);setClosingCutoff('');setExitPosition(null);setReconciliation(null);setPosition(null);setPositionMember('');setReference('');setCycle('');setCap(false);setBusy(false);setMessage('Sessão alterada. Consulte novamente.');};
 const unsubscribe=authService.subscribe(clear);return()=>{mounted.current=false;seq.current++;unsubscribe();};},[userId,tenantId,role]);
 async function load(kind:'directory'|'workspace',page:number,id=''){
  const n=++seq.current,snapshot=authService.captureSession();
  const current=()=>mounted.current&&seq.current===n&&authService.isSessionSnapshotCurrent(snapshot);
  setBusy(true);setMessage('');setWorkspace(null);setExpenses(null);setCapital(null);setCutoff('');setClosingBasis(null);setClosingCutoff('');setExitPosition(null);setReconciliation(null);setPosition(null);setPositionMember('');setReference('');
  if(kind==='directory'){setDirectory(null);setCycle('');setCap(false);}
  try{
   if(kind==='directory'){await api.capabilities(scope);if(!current())return;setCap(true);
    const value=await api.directory(scope,page);if(current()){setDirectory(value);setDirectoryOffset(page);}
   }else{const value=await api.workspace(scope,id,page);if(current()){setWorkspace(value);setOffset(page);}}
  }catch(e){if(current())setMessage(e instanceof Error?e.message:'Consulta indisponível.');}
  finally{if(current())setBusy(false);}
 }
 async function loadPosition(){
  if(!workspace||!positionMember||!reference||!workspace.items.some(x=>x.membership_id===positionMember))return;
  const n=++seq.current,snapshot=authService.captureSession();
  const current=()=>mounted.current&&seq.current===n&&authService.isSessionSnapshotCurrent(snapshot);
  setBusy(true);setMessage('');setPosition(null);
  try{const result=await api.position(scope,cycle,positionMember,reference,workspace.policy.policy_hash);if(current()){
    if(result.late_days!==workspace.policy.late_days||result.late_competences!==workspace.policy.late_competences)throw Error('Política alterada. Atualize o ciclo.');
    setPosition(result);
  }}
  catch(e){if(current())setMessage(e instanceof Error?e.message:'Consulta indisponível.');}
  finally{if(current())setBusy(false);}
 }
 async function loadExpenses(){
  if(role!=='TENANT_ADMIN'||!workspace||workspace.cycle_id!==cycle)return;
  const n=++seq.current,snapshot=authService.captureSession();
  const current=()=>mounted.current&&seq.current===n&&authService.isSessionSnapshotCurrent(snapshot);
  setBusy(true);setMessage('');setExpenses(null);
  try{const value=await api.expenses(scope,cycle);if(current())setExpenses(value);}
  catch(e){if(current())setMessage(e instanceof Error?e.message:'Consulta de despesas indisponível.');}
  finally{if(current())setBusy(false);}
 }
 async function loadCapital(){
  if(!workspace||!positionMember||!cutoff||!workspace.items.some(x=>x.membership_id===positionMember))return;
  const n=++seq.current,snapshot=authService.captureSession();
  const current=()=>mounted.current&&seq.current===n&&authService.isSessionSnapshotCurrent(snapshot);
  setBusy(true);setMessage('');setCapital(null);
  try{const value=await api.capitalDays(scope,cycle,positionMember,cutoff,workspace.policy.policy_hash);
   if(current()){if(value.cycle_start!==workspace.policy.start_date)throw Error('Política alterada. Atualize o ciclo.');setCapital(value);}}
  catch(e){if(current())setMessage(e instanceof Error?e.message:'Consulta de Capital-Dias indisponível.');}
  finally{if(current())setBusy(false);}
 }
 async function loadClosingBasis(){
  if(role!=='TENANT_ADMIN'||!workspace||workspace.cycle_id!==cycle||!closingCutoff)return;
  const n=++seq.current,snapshot=authService.captureSession();
  const current=()=>mounted.current&&seq.current===n&&authService.isSessionSnapshotCurrent(snapshot);
  setBusy(true);setMessage('');setClosingBasis(null);
  try{const value=await api.closingBasis(scope,cycle,closingCutoff,workspace.policy.policy_hash);
   if(current()){if(value.cycle_start!==workspace.policy.start_date||value.admin_bps!==workspace.policy.admin_bps)throw Error('Política alterada. Atualize o ciclo.');setClosingBasis(value);}}
  catch(e){if(current())setMessage(e instanceof Error?e.message:'Pré-fechamento indisponível.');}
  finally{if(current())setBusy(false);}
 }
 async function loadExitPosition(){
  if(!workspace||!positionMember||!workspace.items.some(x=>x.membership_id===positionMember))return;
  const n=++seq.current,snapshot=authService.captureSession();
  const current=()=>mounted.current&&seq.current===n&&authService.isSessionSnapshotCurrent(snapshot);
  setBusy(true);setMessage('');setExitPosition(null);setReconciliation(null);
  try{const value=await api.exitPosition(scope,cycle,positionMember,workspace.policy.policy_hash);
   if(current()){if(value.document_id!==workspace.policy.document_id)throw Error('Documento alterado. Atualize o ciclo.');setExitPosition(value);}}
  catch(e){if(current())setMessage(e instanceof Error?e.message:'Consulta de saída indisponível.');}
  finally{if(current())setBusy(false);}
 }
 async function loadReconciliation(){
  if(!workspace||!positionMember||!workspace.items.some(x=>x.membership_id===positionMember))return;
  const n=++seq.current,snapshot=authService.captureSession();
  const current=()=>mounted.current&&seq.current===n&&authService.isSessionSnapshotCurrent(snapshot);
  setBusy(true);setMessage('');setReconciliation(null);
  try{const value=await api.reconciliationPosition(scope,cycle,positionMember,workspace.policy.policy_hash);
   if(current()){if(value.document_id!==workspace.policy.document_id)throw Error('Documento alterado. Atualize o ciclo.');setReconciliation(value);}}
  catch(e){if(current())setMessage(e instanceof Error?e.message:'Conciliação documental indisponível.');}
  finally{if(current())setBusy(false);}
 }
 const choose=(id:string)=>{setCycle(id);setWorkspace(null);setExpenses(null);setCapital(null);setCutoff('');setClosingBasis(null);setClosingCutoff('');setExitPosition(null);setReconciliation(null);setOffset(0);if(id)void load('workspace',0,id);};
 return <section className="rounded-xl border border-emerald-200 bg-white p-4 space-y-3" aria-label="Gestão transacional V2.3">
  <h3 className="font-bold text-emerald-950">Ciclos V2.3 — servidor</h3>
  <p className="text-sm">Consulta autenticada, separada da demonstração. Abertura, aceites, adesões, recebimentos e reservas ainda não autorizados para gravação neste ambiente.</p>
  <button type="button" className={btn} disabled={busy} onClick={()=>void load('directory',0)}>Consultar ciclos no servidor</button>
  {busy&&<p role="status">Consultando servidor…</p>}
  {cap&&<p className="text-xs text-amber-800">Contrato V2.3 reconhecido; operações financeiras bloqueadas.</p>}
  {message&&<p role="alert" className="text-sm text-rose-800">{message}</p>}
  {directory&&<>
   {directory.items.length===0?<p>Nenhum ciclo V2.3 nesta página.</p>:<label className="block text-sm">Ciclo disponível<select className={field} value={cycle} disabled={busy} onChange={e=>choose(e.target.value)}><option value="">Selecione</option>{directory.items.map(c=><option key={c.cycle_id} value={c.cycle_id}>{c.start_date} a {c.closing} · {c.mode} · {c.status} · {money(c.quota_cents)}/cota{c.membership_state==='INVITED'?' · convite para aceite':c.membership_state==='CONSENTED'?' · adesão pendente':''}</option>)}</select></label>}
   <div className="flex flex-wrap gap-2">{directoryOffset>0&&<button className={btn} disabled={busy} onClick={()=>void load('directory',directoryOffset-50)}>Ciclos anteriores</button>}{directory.has_more&&directoryOffset<10000&&<button className={btn} disabled={busy} onClick={()=>void load('directory',directoryOffset+50)}>Mais ciclos</button>}</div>
  </>}
  <OnboardingGateV23 audience={role}/>
  <ProductTransactionalFormsV23 key={JSON.stringify([userId,tenantId,role,cycle,offset])} scope={scope} cycle={cycle} workspace={workspace}/>
  {workspace&&<>
   <div className="space-y-1 text-sm"><h4 className="font-semibold">Política registrada</h4>
    <p>Cota: {money(workspace.policy.quota_cents)} · Administração: {workspace.policy.admin_bps/100}% · Atraso: {workspace.policy.late_days} dias / {workspace.policy.late_competences} competências.</p>
    <p>Primeiro vencimento {workspace.policy.first_due} · último {workspace.policy.last_due} · encerramento {workspace.policy.closing}.</p>
    <p className="break-all text-xs">Documento {workspace.policy.document_id} · SHA-256 da política {workspace.policy.policy_hash}</p>
   </div>
   {workspace.summary?<div className="space-y-1 text-sm"><h4 className="font-semibold">{role==='TENANT_ADMIN'?'Resumo do ciclo':'Minhas contribuições'}</h4><p>Devido {money(workspace.summary.obligation_cents)} · pago documentado {money(workspace.summary.paid_cents)} · pendente manual {money(workspace.summary.manual_pending_cents)}.</p><p>Recibos contestados: {workspace.summary.contested_receipts}</p></div>:<p className="text-sm">{workspace.invitation?'Convite nominal para este ciclo: '+workspace.invitation.quotas+' cota(s), ingresso '+workspace.invitation.joined+'. Aceite e painel financeiro ainda não liberados.':'Consentimento registrado; adesão ainda não confirmada.'}</p>}
   {workspace.summary&&workspace.items.length>0&&<div className="rounded-lg border border-slate-200 p-3 space-y-2 text-sm">
    <h4 className="font-semibold">Pendências de contribuições — cenário</h4>
    <p>Saldos documentados atuais comparados com a data escolhida. Não é extrato histórico, decisão de inadimplência, penalidade ou rateio.</p>
    <label className="block">Vínculo nesta página<select className={field} disabled={busy} value={positionMember} onChange={e=>{setPositionMember(e.target.value);setPosition(null);setCapital(null);setExitPosition(null);setReconciliation(null);}}><option value="">Selecione</option>{[...new Set(workspace.items.map(x=>x.membership_id))].map(id=><option key={id} value={id}>{role==='TENANT_MEMBER'?'Meu vínculo':id}</option>)}</select></label>
    <label className="block">Data do cenário<input type="date" className={field} disabled={busy} min={workspace.policy.start_date} max={workspace.policy.closing} value={reference} onChange={e=>{setReference(e.target.value);setPosition(null);}}/></label>
    <button type="button" className={btn} disabled={busy||!positionMember||!reference} onClick={()=>void loadPosition()}>Consultar pendências</button>
    {position&&<div role="status" className="space-y-1"><p>Vencido não quitado: {money(position.overdue_cents)} · pendente de conferência: {money(position.pending_overdue_cents)}.</p><p>Maior atraso: {position.overdue_days} dias · competências não quitadas: {position.unpaid_competences} · maior sequência: {position.consecutive_competences}.</p><p>Limite de dias ({position.late_days}): {position.days_threshold_reached?'atingido':'não atingido'} · limite de competências ({position.late_competences}): {position.competences_threshold_reached?'atingido':'não atingido'}.</p><p className="font-medium">Nenhuma decisão de elegibilidade ou pagamento autorizada.</p></div>}
   </div>}
   {workspace.summary&&workspace.items.length>0&&<div className="rounded-lg border border-slate-200 p-3 space-y-2 text-sm">
    <h4 className="font-semibold">Capital-Dias documentado — cenário</h4>
    <p>Selecione o vínculo no painel anterior. Data de corte exclusiva, informada para esta consulta, sem aprovação contratual. Evidências atuais, inclusive valores contestados; não é peso elegível nem extrato histórico certificado.</p>
    <label className="block">Corte exclusivo do cenário<input type="date" className={field} disabled={busy} value={cutoff} onChange={e=>{setCutoff(e.target.value);setCapital(null);}}/></label>
    <button type="button" className={btn} disabled={busy||!positionMember||!cutoff} onClick={()=>void loadCapital()}>Consultar Capital-Dias</button>
    {capital&&<div role="status" className="space-y-1"><p>Capital no corte: {money(capital.capital_at_cutoff_cents)} · capital documentado atual: {money(capital.current_capital_cents)}</p><p className="break-all">Peso documental: {capital.capital_days_cents} centavos × dias</p><p>Contestado atualmente: {money(capital.current_contested_cents)} · pendente: {money(capital.current_pending_cents)}</p><p className="font-medium">Sem rateio, elegibilidade, conciliação ou pagamento autorizado.</p></div>}
   </div>}
   {workspace.summary&&workspace.items.length>0&&<div className="rounded-lg border border-slate-200 p-3 space-y-2 text-sm">
    <h4 className="font-semibold">Saída voluntária — conferência de direitos</h4>
    <p>Selecione o vínculo no painel de pendências. Consulta documental; não encerra participação nem deduz valores automaticamente.</p>
    <button type="button" className={btn} disabled={busy||!positionMember} onClick={()=>void loadExitPosition()}>Consultar posição de saída</button>
    {exitPosition&&<div role="status" className="space-y-1"><p>{exitPosition.status==='PENDING_REVIEW'?'Solicitação em revisão':'Nenhuma solicitação registrada'} · casos anteriores: {exitPosition.legacy_cases}</p>{exitPosition.request_id&&<p className="break-all">Protocolo: {exitPosition.request_id}</p>}<p>Capital documentado: {money(exitPosition.capital_documented_cents)} · obrigações programadas não pagas: {money(exitPosition.unpaid_scheduled_cents)}</p><p>Recebimentos pendentes: {money(exitPosition.pending_receipt_cents)} · contestados: {money(exitPosition.contested_receipt_cents)}</p><p>Casos de crédito não encerrados: {exitPosition.open_loan_cases} · Pix pendentes: {exitPosition.pending_pix_cases}</p><p className="font-semibold">Direitos preservados. Dedução legítima, lucro e restituição a definir; sem pagamento ou desligamento autorizado.</p></div>}
    <p>Envio de solicitação no aplicativo ainda depende da liberação transacional.</p>
   </div>}
   {workspace.items.length>0&&<div className="rounded-lg border p-3 space-y-2 text-sm">
    <h4 className="font-semibold">Conciliação documental — manual e Pix</h4>
    <p>Selecione o vínculo no painel de pendências. Tentativas Pix não são valores recebidos. Pix expirado ou rejeitado ainda exige prova independente antes de nova tentativa ou lançamento manual.</p>
    <button type="button" className={btn} disabled={busy||!positionMember} onClick={()=>void loadReconciliation()}>Consultar conciliação documental</button>
    {reconciliation&&<div role="status" className="space-y-1"><p>{reconciliation.status==='REVIEW_REQUIRED'?'Revisão necessária':'Somente documentação'} · {reconciliation.mode}</p><p>Obrigações: {money(reconciliation.obligation_cents)} · manual documentado: {money(reconciliation.manual_documented_cents)} · não pago: {money(reconciliation.unpaid_cents)}</p><p>Recebimentos manuais pendentes: {money(reconciliation.manual_pending_cents)} · contestados: {money(reconciliation.manual_contested_cents)}</p><p>Pix pendentes/processando: {reconciliation.active_pix_count} · valor solicitado: {money(reconciliation.active_pix_cents)}</p><p>Tentativas expiradas/rejeitadas: {reconciliation.terminal_pix_attempts} · obrigações com histórico Pix e manual: {reconciliation.historical_manual_overlap_count}</p><p className="font-semibold">Consulta Mercado Pago e extrato independente não comprovados. Nenhuma baixa, soma de tentativas ao saldo ou conversão manual autorizada por esta consulta.</p></div>}
   </div>}
   {workspace.reserves&&<div className="rounded-lg bg-slate-50 p-3 text-sm space-y-1"><h4 className="font-semibold">Reservas gerenciais</h4><p>Documentado {money(workspace.reserves.documented_cents)} · contestado {money(workspace.reserves.contested_cents)} · reservado {money(workspace.reserves.reserved_cents)}.</p><p>Não reservado {money(workspace.reserves.unreserved_documented_cents)} · déficit {money(workspace.reserves.reserve_deficit_cents)}.</p><p className="font-semibold">Disponibilidade bancária autorizada: R$ 0,00. Sem conciliação.</p></div>}
   {role==='TENANT_ADMIN'&&<div className="rounded-lg border border-slate-200 p-3 space-y-2 text-sm">
    <h4 className="font-semibold">Despesas do ciclo — documentadas</h4>
    <button type="button" className={btn} disabled={busy} onClick={()=>void loadExpenses()}>Consultar despesas</button>
    {expenses&&<div role="status"><p>Pendentes de conferência: {money(expenses.pending_cents)}</p><p>Documentadas líquidas de estorno: {money(expenses.documented_cents)}</p><p>Histórico estornado: {money(expenses.reversed_cents)}</p><p className="font-medium">Sem conciliação bancária, autorização de pagamento ou reconhecimento de lucro elegível.</p></div>}
   </div>}
   {role==='TENANT_ADMIN'&&<div className="rounded-lg border border-slate-200 p-3 space-y-2 text-sm">
    <h4 className="font-semibold">Base documental de pré-fechamento</h4>
    <p>Capital e peso no corte explícito; caixa, despesas e reservas atuais. Não constitui resultado financeiro do período nem autorização de fechamento.</p>
    <label className="block">Corte exclusivo do cenário<input type="date" className={field} value={closingCutoff} disabled={busy} onChange={e=>{setClosingCutoff(e.target.value);setClosingBasis(null);}}/></label>
    <button type="button" className={btn} disabled={busy||!closingCutoff} onClick={()=>void loadClosingBasis()}>Conferir base do ciclo</button>
    {closingBasis&&<div role="status" className="space-y-1"><p>Vínculos admitidos: {closingBasis.admitted_members} · política registrada: {closingBasis.admin_bps/100}% / {closingBasis.member_bps/100}%</p><p>Capital no corte: {money(closingBasis.capital_at_cutoff_cents)} · peso documental: {closingBasis.capital_days_cents} centavos × dias</p><p>Capital atual: {money(closingBasis.current_capital_cents)} · caixa documental: {money(closingBasis.current_documented_cash_cents)} · despesas documentadas: {money(closingBasis.current_documented_expense_cents)}</p><p>Despesas pendentes: {money(closingBasis.pending_expense_cents)} · recebimentos pendentes: {money(closingBasis.pending_receipt_cents)} · contestados: {money(closingBasis.contested_receipt_cents)}</p><p>Reservas: {money(closingBasis.reserved_cents)} · déficit: {money(closingBasis.reserve_deficit_cents)}</p><p>Partidas conferidas em {closingBasis.journal_transactions} transações; {closingBasis.journal_at_or_after_cutoff} no corte ou após.</p><p className="font-semibold">Receitas conciliadas, perdas reconhecidas, lucro elegível e parcelas de rateio: não determinados. Sem liquidação autorizada.</p></div>}
   </div>}
   {workspace.items.map(x=><article className="rounded border p-2 text-sm" key={x.contribution_id}><p className="font-medium">Competência {x.competence} · vencimento {x.due_date} · {x.payment_status}</p>{role==='TENANT_ADMIN'&&<p className="break-all text-xs">Vínculo {x.membership_id}</p>}<p>Devido {money(x.due_cents)} · pago {money(x.paid_cents)} · saldo em aberto {money(x.due_cents-x.paid_cents)} · pendente de conferência {money(x.pending_manual_cents)}</p>{scope.onGeneratePix&&canOfferContributionPixV23(workspace,x,role,scope.pixEnabled===true)&&<button type="button" className={btn} disabled={busy||scope.pixBusyId!==null&&scope.pixBusyId!==undefined} onClick={()=>scope.onGeneratePix?.(x.contribution_id,workspace.cycle_id)}>{scope.pixBusyId===x.contribution_id?'Solicitando...':'Gerar Pix desta competência'}</button>}</article>)}
   <div className="flex flex-wrap gap-2"><button className={btn} disabled={busy} onClick={()=>void load('workspace',offset,cycle)}>Atualizar ciclo</button>{offset>0&&<button className={btn} disabled={busy} onClick={()=>void load('workspace',offset-50,cycle)}>Competências anteriores</button>}{workspace.has_more&&offset<10000&&<button className={btn} disabled={busy} onClick={()=>void load('workspace',offset+50,cycle)}>Mais competências</button>}</div>
  </>}
 </section>;
}
