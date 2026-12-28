import {authService,getApiBaseUrl} from './authService';
import {readV23,type Scope,type Transport,type Directory,type Workspace,type FormOptions,type OptionKind,type ContributionPosition,type ExpenseSummary,type CapitalDaysScenario,type ClosingBasis,type ExitPosition,type ReconciliationPosition,type ManualReceipt} from './productTransactionalBoundaryV23';
const transport:Transport={origin:getApiBaseUrl,captureSession:()=>authService.captureSession(),isCurrent:s=>authService.isSessionSnapshotCurrent(s),getUser:()=>authService.getUser(),invalidateIfCurrent:s=>authService.invalidateSessionIfCurrent(s),send:(url,options)=>fetch(url,options)};
export const productTransactionalApiV23={
 manualReceipt:async(s:Scope,cycleId:string,receiptId:string,contributionId:string)=>await readV23(transport,s,{kind:'manual-receipt',cycleId,receiptId,contributionId}) as ManualReceipt,
 capabilities:(s:Scope)=>readV23(transport,s,{kind:'capabilities'}),
 directory:async(s:Scope,offset:number)=>await readV23(transport,s,{kind:'directory',offset}) as Directory,
 options:async(s:Scope,optionKind:OptionKind,cycleId:string|null,offset:number)=>await readV23(transport,s,{kind:'options',optionKind,cycleId,offset}) as FormOptions,
 reconciliationPosition:async(s:Scope,cycleId:string,membershipId:string,policyHash:string)=>await readV23(transport,s,{kind:'reconciliation-position',cycleId,membershipId,policyHash}) as ReconciliationPosition,
 exitPosition:async(s:Scope,cycleId:string,membershipId:string,policyHash:string)=>await readV23(transport,s,{kind:'exit-position',cycleId,membershipId,policyHash}) as ExitPosition,
 closingBasis:async(s:Scope,cycleId:string,cutoff:string,policyHash:string)=>await readV23(transport,s,{kind:'closing-basis',cycleId,cutoff,policyHash}) as ClosingBasis,
 capitalDays:async(s:Scope,cycleId:string,membershipId:string,cutoff:string,policyHash:string)=>await readV23(transport,s,{kind:'capital-days',cycleId,membershipId,cutoff,policyHash}) as CapitalDaysScenario,
 expenses:async(s:Scope,cycleId:string)=>await readV23(transport,s,{kind:'expenses',cycleId}) as ExpenseSummary,
 position:async(s:Scope,cycleId:string,membershipId:string,reference:string,policyHash:string)=>await readV23(transport,s,{kind:'position',cycleId,membershipId,reference,policyHash}) as ContributionPosition,
 workspace:async(s:Scope,cycleId:string,offset:number)=>await readV23(transport,s,{kind:'workspace',cycleId,offset}) as Workspace,
};
