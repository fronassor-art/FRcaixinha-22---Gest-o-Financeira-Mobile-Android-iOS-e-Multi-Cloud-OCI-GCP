/** M39083 — no-current-cycle campaign UX, static/offline boundary regression. */
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {creditMemberSelectionCanSubmit,creditCampaignSelectionCanSubmit} from '../services/specialCreditPresentation';

const read=(path:string)=>readFileSync(path,'utf8');
const ui=read('src/components/SpecialCreditView.tsx');
const api=read('src/services/specialCreditApi.ts');
const boundary=read('src/services/specialCreditRequestBoundary.ts');
const backend=read('backend/app/routers/special_credit.py');
const routes=read('src/services/roleScope.ts');

assert(ui.includes('specialCreditApi.cycleReadiness(tenant)'));
assert(ui.includes('setCycleReady(readiness.current_open_cycle)'));
assert(ui.includes('setEnabled(false);setLoadedContext(null);setCycleReady(false)'));
assert(ui.includes('Nenhum ciclo vigente e aberto nesta caixinha.'));
assert(ui.includes('Revogações e cancelamentos continuam disponíveis.'));
assert(ui.includes("disabled={busy||!cycleReady||!cycleOptions.some(c=>c.cycle_id===selectedCycle)||selectedMembers.length===0||!memberSelectionValid||justification.trim().length<20}"));
assert(ui.includes("disabled={busy||!cycleReady||!selectedCycle||!grants.some(g=>selectedGrants.includes(g.id)&&g.status==='ACTIVE'&&g.cycle_id===selectedCycle)||!campaignSelectionValid}"));
assert(ui.includes("c.status==='DRAFT'&&<button disabled={busy||!cycleReady||!cycleOptions.some(x=>x.cycle_id===c.cycle_id)}"));
assert(ui.includes("creditMemberSelectionCanSubmit(selectedMembers,members)"));
assert(ui.includes("creditCampaignSelectionCanSubmit(cycleReady,selectedCycle,cycleOptions,selectedGrants,grants)"));
assert.match(ui,/specialCreditApi\.createCampaign\(tenant,\s*selectedGrants,/);
assert.match(ui,/disabled=\{busy\}\s*onClick=\{\(\)=>void run\(\(\)=>specialCreditApi\.revoke/);
assert.match(ui,/disabled=\{busy\} type="button"\s*onClick=\{\(\)=>void run\(\(\)=>specialCreditApi\.cancel/);

const id=(i:number)=>'00000000-0000-4000-8000-'+String(i).padStart(12,'0');
const cycle=id(100),other=id(101);
const cycles=[{cycle_id:cycle,start_date:'2026-01-01',end_date:'2026-12-31'}];
const members=Array.from({length:51},(_,i)=>({id:id(i+1)}));
const grants=members.map((m,i)=>({id:id(200+i),member_id:m.id,status:'ACTIVE',cycle_id:cycle}));
const a=grants[0].id,b=grants[1].id;
const can=(ids:string[],rows=grants,ready=true,chosen=cycle)=>creditCampaignSelectionCanSubmit(ready,chosen,cycles,ids,rows);
assert(creditMemberSelectionCanSubmit([members[0].id],members));
assert(creditMemberSelectionCanSubmit(members.slice(0,50).map(m=>m.id),members));
for(const ids of [[],[id(999)],[members[0].id,members[0].id],members.map(m=>m.id)]){
  assert(!creditMemberSelectionCanSubmit(ids,members));
}
assert(!creditMemberSelectionCanSubmit([members[0].id],[members[0],members[0]]));
assert(can([a]));
assert(can([a,b]));
assert(can(grants.slice(0,50).map(g=>g.id)));
assert(!can([a],grants,false));
assert(!can([a],grants,true,''));
assert(!can([a],grants,true,other));
assert(!can([]));
assert(!can([a,a]));
assert(!can([a,id(999)]));
assert(!can(grants.map(g=>g.id)));
assert(!can([a,b],[grants[0],{...grants[1],cycle_id:other}]));
assert(!can([a,b],[grants[0],{...grants[1],status:'REVOKED'}]));
assert(!can([a,b],[grants[0],{...grants[1],member_id:grants[0].member_id}]));
assert(!can([a],[grants[0],grants[0]]));
console.log('M42550_COMPLETE_BATCH_SELECTION=PASS_OFFLINE');
assert(ui.includes("onClick={()=>void run(()=>specialCreditApi.revoke("));
assert(ui.includes("onClick={()=>void run(()=>specialCreditApi.cancel("));
assert(api.includes("'/cycle-readiness'"));
assert(api.includes('real_credit_enabled:false'));
assert(api.includes('external_dispatch:false'));
assert(!boundary.includes('import { authService }')); // transport stays session-injected.
assert(boundary.includes('transport.isCurrent(snapshot)'));
assert(backend.includes('@router.get("/cycle-readiness")'));
assert(backend.includes('_authorize(tenant_id, session, "TENANT_ADMIN")'));
assert(backend.includes("start_date<=CURRENT_DATE AND end_date>=CURRENT_DATE"));
assert(!routes.includes("'CAMPANHAS_MEMBROS','MINHAS_OPORTUNIDADES'"));
console.log('M39083_CYCLE_READINESS_ADMIN_UI=PASS_STATIC');
console.log('M39083_DATABASE_WRITES=NONE');
console.log('M39083_REAL_CREDIT=OFF');
