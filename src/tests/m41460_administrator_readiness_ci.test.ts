import assert from 'node:assert/strict';
import {createHash,webcrypto} from 'node:crypto';
import {parseAdminReauthentication,parseAdministratorReadiness,parseMemberReauthentication} from '../services/administratorReadinessV23';
if(!globalThis.crypto)Object.defineProperty(globalThis,'crypto',{value:webcrypto});
const id=(n:number)=>'aaaaaaaa-aaaa-4aaa-8aaa-'+String(n).padStart(12,'0');
const scope={user_id:id(1),tenant_id:id(2)};
const identity={...scope,role:'TENANT_ADMIN',ci_only:true,production_authorized:false};
const text='Contrato B sintético, somente CI.';
const doc={document_id:id(3),kind:'TENANT_MEMBERSHIP',version:'CI',text,document_hash:createHash('sha256').update(text).digest('hex'),ci_only:true};
let now=Date.parse('2026-11-27T16:00:00Z');
const login={...identity,session_token:'a'.repeat(43),expires_at:'2026-11-27T16:15:00Z'};
const localOffset={...login,expires_at:'2026-11-27T13:15:00-03:00'};
assert.equal(parseAdminReauthentication(localOffset,scope,()=>now).identity.role,'TENANT_ADMIN');
for(const invalid of ['2026-11-27T13:15:00-15:00','2026-11-27T13:15:00-14:01','2026-11-27T13:15:00+14:30'])
 assert.throws(()=>parseAdminReauthentication({...login,expires_at:invalid},scope,()=>now));
const c=parseAdminReauthentication(login,scope,()=>now);
assert.equal(c.authorization(),'Bearer '+login.session_token);
assert.ok(!JSON.stringify(c).includes(login.session_token));
for(const patch of [{role:'MASTER'},{tenant_id:id(9)},{ci_only:false},{production_authorized:true},{session_token:'frp_'+'a'.repeat(39)},{expires_at:'2026-11-27T16:30:00Z'}])assert.throws(()=>parseAdminReauthentication({...login,...patch},scope,()=>now));
now+=900000;assert.throws(()=>c.authorization());
now-=900000;const d=parseAdminReauthentication(login,scope,()=>now);d.discard();assert.throws(()=>d.authorization());
const required={...identity,state:'CONTRACT_B_REQUIRED',document:doc,acceptance_id:null};
assert.equal((await parseAdministratorReadiness(required,scope,id(3))).state,'CONTRACT_B_REQUIRED');
const accepted={...required,state:'CYCLE_CONFIGURATION',acceptance_id:id(4)};
assert.equal((await parseAdministratorReadiness(accepted,scope,id(3))).acceptance_id,id(4));
const continuity={...accepted,state:'CONTINUITY_ONLY'};
assert.equal((await parseAdministratorReadiness(continuity,scope,id(3))).state,'CONTINUITY_ONLY');
await assert.rejects(parseAdministratorReadiness({...continuity,acceptance_id:null},scope,id(3)));
await assert.rejects(parseAdministratorReadiness({...continuity,production_authorized:true},scope,id(3)));
console.log('M41470_MOBILE_CONTINUITY_ACCEPTED_DOCUMENT_ONLY=PASS');
for(const patch of [{acceptance_id:null},{state:'ACTIVE'},{role:'TENANT_MEMBER'},{production_authorized:true},{document:{...doc,text:'adulterado'}},{document:{...doc,kind:'PLATFORM_LICENSE'}}])await assert.rejects(parseAdministratorReadiness({...accepted,...patch},scope,id(3)));
await assert.rejects(parseAdministratorReadiness(required,scope,id(9)));
await assert.rejects(parseAdministratorReadiness({...required,acceptance_id:id(4)},scope,id(3)));
console.log('M41460_MOBILE_ADMIN_REAUTH_CONTRACT_B_READINESS=PASS');

const memberLogin={...login,role:'TENANT_MEMBER'};
const member=parseMemberReauthentication(memberLogin,scope,()=>now);
assert.equal(member.authorization(),'Bearer '+login.session_token);
assert.equal(member.identity.role,'TENANT_MEMBER');
assert.ok(!JSON.stringify(member).includes(login.session_token));
assert.throws(()=>parseAdminReauthentication(memberLogin,scope,()=>now));
for(const patch of [{role:'MASTER'},{role:'TENANT_ADMIN'},{user_id:id(9)},{tenant_id:id(9)},
 {production_authorized:true},{ci_only:false},{session_token:'frp_'+'a'.repeat(39)},{expires_at:'2026-11-27T16:00:00Z'}])
 assert.throws(()=>parseMemberReauthentication({...memberLogin,...patch},scope,()=>now));
member.discard();assert.throws(()=>member.authorization());
const expiring=parseMemberReauthentication(memberLogin,scope,()=>now);
now+=900000;assert.throws(()=>expiring.authorization());
console.log('M41700_MEMBER_SESSION_SCOPE_EXPIRY_NO_STORAGE=PASS');
