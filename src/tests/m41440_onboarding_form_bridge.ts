/** Only CI subprocess stdin/stdout, no network or logging of fixture credentials. */
import {readFileSync} from 'node:fs';
import {parseAdminReauthentication,parseAdministratorReadiness,parseMemberReauthentication} from '../services/administratorReadinessV23';
import {preliminaryContext,parsePreliminaryJourney} from '../services/preliminaryJourneyV23';
import {webcrypto} from 'node:crypto';
import {parseWorkspace,parseFormOptions,parseContributionPosition,parseExpenseSummary,parseCapitalDaysScenario,parseClosingBasis,parseExitPosition,parseReconciliationPosition} from '../services/productTransactionalBoundaryV23';
import {prepareSelectedV23} from '../services/productTransactionalSelectionV23';
import {exerciseCandidate} from '../services/productTransactionalFormsV23';
import {masterInviteForm,adminBForm,memberInviteForm,invitationProofForm,registrationForm,checkoutForm} from '../services/onboardingFormsV23';
if(!globalThis.crypto)Object.defineProperty(globalThis,'crypto',{value:webcrypto});
let stage='environment';
try{
 if(process.env.GITHUB_ACTIONS!=='true'||process.env.FRCAIXINHA_CI_ISOLATED!=='1'||['PIX_REAL','PAGAMENTOS_REAIS','ATIVACAO_REAL'].some(k=>process.env[k]!=='OFF'))throw Error();
 stage='json-input';
 const x=JSON.parse(readFileSync(0,'utf8'));
 let request:unknown;
 stage='operation';
 switch(x.op){
  case 'MASTER':request=await masterInviteForm(x.scope,x.raw,x.id,x.form);break;
  case 'B':request=await adminBForm(x.scope,x.raw,x.id,x.accepted);break;
  case 'MEMBER_INVITE':request=memberInviteForm(x.scope,x.cycle,x.form);break;
  case 'PROOFS':request={path:'/invitation-terms',body:invitationProofForm(x.proofs)};break;
  case 'REGISTER':request=(await registrationForm(x.raw,x.proofs)).prepare(x.form);break;
  case 'CHECKOUT':request=checkoutForm(x.scope,x.raw,x.id,x.period,x.accepted);break;
  case 'PRELIMINARY_LOGIN_VIEW':{stage='preliminary-login-validation';const c=preliminaryContext(x.raw);request=c.initial;c.discard();break;}
  case 'PRELIMINARY_JOURNEY_VIEW':stage='preliminary-journey-validation';request=parsePreliminaryJourney(x.raw,x.scope);break;
  case 'MEMBER_REAUTH_VIEW':{const c=parseMemberReauthentication(x.raw,x.scope);request=c.identity;c.discard();break;}
  case 'ADMIN_REAUTH_VIEW':{const c=parseAdminReauthentication(x.raw,x.scope);request=c.identity;c.discard();break;}
  case 'ADMIN_READINESS_VIEW':request=await parseAdministratorReadiness(x.raw,x.scope,x.id);break;
  case 'RECON_VIEW':request=parseReconciliationPosition(x.raw,x.scope,x.cycle,x.member,x.policyHash);break;
  case 'EXIT_VIEW':request=parseExitPosition(x.raw,x.scope,x.cycle,x.member,x.policyHash);break;
  case 'CLOSING_BASIS_VIEW':request=parseClosingBasis(x.raw,x.scope,x.cycle,x.cutoff,x.policyHash);break;
  case 'CAPITAL_DAYS_VIEW':request=parseCapitalDaysScenario(x.raw,x.scope,x.cycle,x.member,x.cutoff,x.policyHash);break;
  case 'EXPENSE_VIEW':request=parseExpenseSummary(x.raw,x.scope,x.cycle);break;
  case 'POSITION_VIEW':request=parseContributionPosition(x.raw,x.scope,x.cycle,x.member,x.reference,x.policyHash);break;
  case 'PRODUCT_REVIEW_ACK':{
   request=await exerciseCandidate(x.prepared,x.scope,async()=>x.raw);break;
  }
  case 'PRODUCT_FORM':{
   const workspace=parseWorkspace(x.workspace,x.scope,x.cycle,0);
   const options=x.options===null?null:parseFormOptions(x.options,x.scope,x.kind,x.cycle,0);
   request=prepareSelectedV23(x.scope,x.kind,x.fields,x.id,x.accepted,x.cycle,workspace,options);break;
  }
  default:throw Error();
 }
 stage='json-output';
 process.stdout.write(JSON.stringify(request));
}catch{process.stderr.write('M41440_STAGE='+stage+'\n');process.exitCode=2;}
