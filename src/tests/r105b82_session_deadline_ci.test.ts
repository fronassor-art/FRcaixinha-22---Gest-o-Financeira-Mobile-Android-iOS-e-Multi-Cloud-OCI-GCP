/** R105B82: real client modules, synthetic HTTP only. No server or DB. */
import assert from 'node:assert/strict';
import {test} from 'node:test';
import {verifySessionWithinDeadline,SESSION_VERIFICATION_TIMEOUT_MS} from '../services/sessionVerificationDeadline';
import {createForegroundSessionGuard} from '../services/sessionResumeGuard';
import {authService,getApiBaseUrl} from '../services/authService';
import type {AuthenticatedUser} from '../services/authService';

const TENANT='00000000-0000-4000-8000-000000000001';
const OTHER='00000000-0000-4000-8000-000000000003';
const USER='00000000-0000-4000-8000-000000000002';
const profile:AuthenticatedUser={id:USER,name:'CI',email:'ci@example.invalid',role:'TENANT_ADMIN',tenantId:TENANT};
const deferred=<T>()=>{
  let resolve!:(value:T)=>void;
  let reject!:(reason:unknown)=>void;
  const promise=new Promise<T>((yes,no)=>{resolve=yes;reject=no;});
  return {promise,resolve,reject};
};

test('verificação bem-sucedida',async()=>{
  assert.equal(await verifySessionWithinDeadline(async()=>42),42);
});
test('rede sem resposta é cancelada sem retry',async()=>{
  let signal:AbortSignal|undefined,calls=0;
  await assert.rejects(verifySessionWithinDeadline(s=>{
    signal=s;calls++;return new Promise<never>(()=>{});
  },30),/prazo/);
  assert.equal(calls,1);assert(signal?.aborted);
});
test('corpo pendente também está no prazo',async()=>{
  let signal:AbortSignal|undefined;
  await assert.rejects(verifySessionWithinDeadline(async s=>{
    signal=s;await Promise.resolve();return new Promise<never>(()=>{});
  },30),/prazo/);
  assert(signal?.aborted);
});
test('erro de rede cancela operação',async()=>{
  let signal:AbortSignal|undefined;
  await assert.rejects(verifySessionWithinDeadline(async s=>{
    signal=s;throw Error('offline');
  }),/offline/);
  assert(signal?.aborted);
});
test('prazo inválido não executa o trabalho',async()=>{
  for(const timeout of [0,-1,NaN,10001,1.5]){
    await assert.rejects(verifySessionWithinDeadline(async()=>{throw Error('executou');},timeout),/inválido/);
  }
});
test('resposta tardia não substitui falha de prazo',async()=>{
  const late=deferred<number>();
  await assert.rejects(verifySessionWithinDeadline(()=>late.promise,30),/prazo/);
  late.resolve(42);
});

function foreground(){
  let token:string|null='first-ci',generation=0,invalidations=0;
  const pending:boolean[]=[];
  const requests:Array<ReturnType<typeof deferred<AuthenticatedUser|null>>>=[];
  const guard=createForegroundSessionGuard({
    captureSession:()=>({token,generation}),
    checkCurrentUser:()=>{
      const request=deferred<AuthenticatedUser|null>();
      requests.push(request);return request.promise;
    },
    invalidateSessionIfCurrent:snapshot=>{
      if(!token||snapshot.token!==token||snapshot.generation!==generation)return false;
      token=null;generation++;invalidations++;return true;
    },
  },value=>pending.push(value));
  return {guard,pending,requests,get token(){return token;},get invalidations(){return invalidations;},
    replace:()=>{token='second-ci';generation++;}};
}
test('retorno nulo da sessão atual encerra acesso',async()=>{
  const f=foreground();const p=f.guard.revalidate();f.requests[0].resolve(null);await p;
  assert.equal(f.token,null);assert.equal(f.invalidations,1);assert.deepEqual(f.pending,[true,false]);
});
test('uma única consulta por geração',async()=>{
  const f=foreground();const p=f.guard.revalidate();assert.equal(f.guard.revalidate(),p);
  assert.equal(f.requests.length,1);f.requests[0].resolve(profile);await p;
});
test('resposta antiga não libera tela da geração nova',async()=>{
  const f=foreground();const p=f.guard.revalidate();f.replace();const p2=f.guard.revalidate();
  assert.notEqual(p,p2);f.requests[0].resolve(null);await p;
  assert.equal(f.token,'second-ci');assert.deepEqual(f.pending,[true,true]);
  f.requests[1].resolve(profile);await p2;assert.deepEqual(f.pending,[true,true,false]);
});
test('erro antigo após sucesso novo não revoga sessão',async()=>{
  const f=foreground();const p=f.guard.revalidate();f.replace();const p2=f.guard.revalidate();
  f.requests[1].resolve(profile);await p2;f.requests[0].reject(Error('old'));await p;
  assert.equal(f.token,'second-ci');assert.deepEqual(f.pending,[true,true,false]);
});
test('desmontagem impede callbacks tardios',async()=>{
  const f=foreground();const p=f.guard.revalidate();f.guard.dispose();f.requests[0].resolve(profile);await p;
  assert.deepEqual(f.pending,[true]);await f.guard.revalidate();assert.equal(f.requests.length,1);
});

test('AuthService real: 3 perfis, isolamento, timeout e retorno tardio',async()=>{
  const oldFetch=globalThis.fetch,oldWindow=(globalThis as any).window;
  const oldEvent=(globalThis as any).CustomEvent,realTimer=globalThis.setTimeout;
  const fixtureWindow={setTimeout:realTimer,dispatchEvent:()=>true,Capacitor:{isNativePlatform:()=>false}};
  (globalThis as any).window=fixtureWindow;
  (globalThis as any).CustomEvent=class{constructor(public type:string){}};
  // Somente nesta fixture acelerar o timer exato da verificação; a regra
  // de produção continua fixa em 10 s. Nenhum timer de expiração alterado.
  globalThis.setTimeout=((...args:Parameters<typeof setTimeout>)=>{
    if(args[1]===SESSION_VERIFICATION_TIMEOUT_MS)args[1]=30;
    return realTimer(...args);
  }) as typeof setTimeout;
  let selected:AuthenticatedUser['role']='TENANT_ADMIN',number=0,meCalls=0;
  const serverProfile=()=>({id:USER,name:'CI',email:'ci@example.invalid',role:selected,tenant_id:selected==='MASTER'?null:TENANT});
  const json=(body:unknown,status=200)=>new Response(JSON.stringify(body),{status,headers:{'Content-Type':'application/json'}});
  let respondMe:(opts?:RequestInit)=>Promise<Response>=async()=>json(serverProfile());
  globalThis.fetch=(async(url:any,opts?:RequestInit)=>{
    const path=String(url);
    if(path.endsWith('/login'))return json({token:'ci-deadline-'+(++number),user:serverProfile(),expiresAt:Date.now()+900000});
    if(path.endsWith('/owner-access'))return json({verified:true,role:'MASTER',scope:'PLATFORM_GOVERNANCE_ONLY'});
    if(path.endsWith('/logout'))return json({success:true});
    if(path.endsWith('/me')){meCalls++;return respondMe(opts);}
    throw Error('Unexpected CI route');
  }) as typeof fetch;
  const login=()=>authService.login('ci@example.invalid','synthetic-only',selected,selected==='MASTER'?undefined:TENANT);
  try{
    for(const role of ['MASTER','TENANT_ADMIN','TENANT_MEMBER'] as const){
      selected=role;respondMe=async()=>json(serverProfile());
      await login();
      assert.equal((await authService.checkCurrentUser())?.role,role);
      respondMe=async()=>json({...serverProfile(),tenant_id:OTHER});
      assert.equal(await authService.checkCurrentUser(),null);
      assert.equal(authService.getToken(),null);
    }
    selected='TENANT_ADMIN';
    await login();
    const late=deferred<Response>();
    let signal:AbortSignal|undefined|null;
    respondMe=opts=>{signal=opts?.signal;return late.promise;};
    const count=meCalls;
    assert.equal(await authService.checkCurrentUser(),null);
    assert.equal(meCalls,count+1);assert(signal?.aborted);assert.equal(authService.getToken(),null);
    await login();const newer=authService.captureSession();
    late.resolve(json({...serverProfile(),tenant_id:OTHER}));
    await new Promise<void>(resolve=>realTimer(resolve,0));
    assert(authService.isSessionSnapshotCurrent(newer));
    // Body stalled after receipt of HTTP 200.
    respondMe=async opts=>{
      signal=opts?.signal;
      const response=json(serverProfile());
      response.json=()=>new Promise<never>(()=>{});
      return response;
    };
    assert.equal(await authService.checkCurrentUser(),null);assert(signal?.aborted);assert.equal(authService.getToken(),null);
    await login();
    // Native runtime without configured origin must not retain a token.
    assert.equal(getApiBaseUrl(),'','isolated CI requires no mobile API URL');
    fixtureWindow.Capacitor.isNativePlatform=()=>true;
    const before=meCalls;
    assert.equal(await authService.checkCurrentUser(),null);
    assert.equal(meCalls,before);assert.equal(authService.getToken(),null);
  }finally{
    fixtureWindow.Capacitor.isNativePlatform=()=>false;
    await authService.logout();
    globalThis.fetch=oldFetch;globalThis.setTimeout=realTimer;
    (globalThis as any).window=oldWindow;(globalThis as any).CustomEvent=oldEvent;
  }
});
