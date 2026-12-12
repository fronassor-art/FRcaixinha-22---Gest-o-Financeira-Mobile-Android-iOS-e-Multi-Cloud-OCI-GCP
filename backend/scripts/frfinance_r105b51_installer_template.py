#!/usr/bin/env python3
"""FR Finance R105B50 — guarded release candidate. No authorization included. Not approved for operational use.
Historical R105B27 plan and runtime modules remain pinned. Two explicit signed
owner decisions, no claim of independent human review. Live dispatch requires separately provisioned root trust and two signed decisions.
"""
import ast,base64,contextlib,fcntl,hashlib,io,json,os,pathlib,re,shlex,socket,stat,subprocess,sys,types,zlib
P=pathlib.Path
raise RuntimeError("PRIVATE_CONFIGURATION_REQUIRED")  # R105B51_PRIVATE_CONFIG
class Stop(RuntimeError):pass
def need(ok,code):
    if not ok:raise Stop(code)
def sha(raw):return hashlib.sha256(raw).hexdigest()
def canonical(o):return json.dumps(o,sort_keys=True,separators=(',',':'),ensure_ascii=True,allow_nan=False).encode('ascii')+b'\n'
def pairs(seq):
    d={}
    for k,v in seq:need(k not in d,'DUPLICATE_KEY');d[k]=v
    return d
def parse(raw):
    need(type(raw) is bytes and 0<len(raw)<=MAX,'JSON_SIZE');return json.loads(raw,object_pairs_hook=pairs)
def decode(s):
    need(type(s) is str,'B64_TYPE');return base64.b64decode(s,validate=True)
def b64(b):return base64.b64encode(b).decode('ascii')
def asset(name):
    value,pin=BUNDLE[name];raw=zlib.decompress(decode(value));need(sha(raw)==pin,'EMBEDDED_HASH');return raw
def load_modules():
    # Load exact historical module bytes in dependency order. No old main runs.
    for name in MODULES:
        raw=asset(name+'.py');m=types.ModuleType(name);sys.modules[name]=m;exec(compile(raw,name,'exec'),m.__dict__)
    return types.SimpleNamespace(**{k:sys.modules[v] for k,v in ALIASES.items()})
def read_private(path,limit=65536):
    path=P(path);need(path.is_absolute() and path.resolve(strict=True)==path,'PRIVATE_FILE_PATH')
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,'rb') as f:
        st=os.fstat(f.fileno());need(stat.S_ISREG(st.st_mode) and st.st_uid==os.getuid() and st.st_nlink==1 and stat.S_IMODE(st.st_mode)==0o600,'PRIVATE_FILE_CUSTODY');b=f.read(limit+1)
    need(0<len(b)<=limit,'PRIVATE_FILE_SIZE');return b

def tree_hash(pins):
    # Reconstruct the exact Git tree object using the 100644 blob modes confirmed
    # independently at the approved GitHub commit. No arbitrary paths or blobs.
    need(type(pins) is dict and len(pins)==256,'SOURCE_TREE_COUNT');root={}
    for p,h in pins.items():
        need(type(p) is str and p.startswith('backend/app/') and type(h) is str and re.fullmatch('[0-9a-f]{40}',h),'SOURCE_TREE_ENTRY')
        parts=p.split('/')[2:];need(parts and all(re.fullmatch('[A-Za-z0-9_.-]+',x) and x not in ('.','..') for x in parts),'SOURCE_TREE_PATH');d=root
        for x in parts[:-1]:
            d=d.setdefault(x,{});need(type(d) is dict,'TREE_COLLISION')
        need(parts[-1] not in d,'TREE_COLLISION');d[parts[-1]]=h
    def walk(d):
        out=b''
        for k,v in sorted(d.items(),key=lambda x:(x[0]+('/' if isinstance(x[1],dict) else '')).encode('ascii')):
            out+=(b'40000' if isinstance(v,dict) else b'100644')+b' '+k.encode('ascii')+b'\0'+(walk(v) if isinstance(v,dict) else bytes.fromhex(v))
        return hashlib.sha1(b'tree '+str(len(out)).encode()+b'\0'+out).digest()
    return walk(root).hex()

def public_gate():
    need(sha(PUBLIC_GATE_SOURCE)==PUBLIC_GATE_SHA256,'PUBLIC_GATE_PIN')
    need(hashlib.sha1(b'blob '+str(len(PUBLIC_GATE_SOURCE)).encode()+b'\0'+PUBLIC_GATE_SOURCE).hexdigest()==PUBLIC_GATE_BLOB,'PUBLIC_GATE_BLOB')
    g=types.ModuleType('r105b48_exact_public_gate');exec(compile(PUBLIC_GATE_SOURCE,'r105b48_exact_public_gate','exec'),g.__dict__);return g

def validate_contingency(raw):
    try:
        need(public_gate().validate(raw,EVIDENCE_PINS)==EVIDENCE_SHA256,'CONTINGENCY_EXACT_PIN')
    except ValueError as exc:raise Stop('CONTINGENCY_SCHEMA_OR_PIN') from exc
    return EVIDENCE_SHA256

def prepared_trust(raw,contingency,previous):
    validate_contingency(contingency)
    need(sha(previous)==EVIDENCE_PINS['prior_trust_sha256'],'PRIOR_TRUST_PIN')
    t=parse(previous);need(canonical(t)==previous,'PRIOR_TRUST_CANONICAL')
    need(t['schema']=='FR_FINANCE_R105B43_OWNER_TRUST_V1' and t['installer_sha256']==PARENT_INSTALLER and t['governance_head']==GOVERNANCE_HEAD and t['recovery_plan_sha256']==RECOVERY and t['owner_pin']==OWNER_PIN,'PRIOR_TRUST_TARGET')
    return public_gate().bind(contingency,EVIDENCE_PINS,sha(raw),sha(canonical(manifest(raw,contingency))),decode(t['owner_key']),OWNER_PIN)

def manifest(raw,contingency=None):
    # The receipt is an external review input, never manufactured here. Its
    # hash is not proof that an alternate channel actually works. Reviewer and
    # owner must review the actual evidence, not just the digest.
    if contingency is not None:validate_contingency(contingency)
    return {'schema':'FR_FINANCE_R105B50_EXECUTION_MANIFEST_V1','head':HEAD,'governance_head':GOVERNANCE_HEAD,'source_head':SOURCE_HEAD,'public_gate_blob':PUBLIC_GATE_BLOB,'public_gate_sha256':PUBLIC_GATE_SHA256,'plan':PLAN,'report':REPORT,'overlay':OVERLAY,'app_tree':TREE,'base_package':BASE_PACKAGE,'base_manifest_sha256':sha(asset('R105B20_Manifesto_Revisao.json')),'recovery_plan_sha256':RECOVERY,'preparation_record_sha256':sha(asset('approval.md')),'installer_sha256':sha(raw),'parent_installer_sha256':PARENT_INSTALLER,'previous_review_sha256':PREVIOUS_REVIEW_SHA256,'runtime_journal_sha256':'951bf61f1e0d9f881125c354d991911cee7a915b44e6b7a53407f911aedd6fa7','contingency_evidence_sha256':sha(contingency) if contingency is not None else None,'max_window_seconds':600,'scope':'HTTPS_HEALTH_ONLY_NO_DB','production':'BLOCKED','distribution':'NOT_AUTHORIZED','owner_technical_acceptance':'REQUIRED','independent_human_review':'NOT_CLAIMED','opening_authorization':'REQUIRED','new_services':0,'automation':'NONE'}

def check_inputs(raw,env):
    need(type(env) is dict and set(env)=={'payload','approval','contingency'},'ENVELOPE_SCHEMA')
    a=env['approval'];need(type(a) is dict and set(a)=={'nonce','review','review_sig','authorization','authorization_sig'},'APPROVAL_ENVELOPE')
    need(type(a['nonce']) is str and re.fullmatch('[0-9a-f]{32}',a['nonce']),'NONCE')
    c=decode(env['contingency']);m=manifest(raw,c);p=env['payload']
    need(type(p) is dict and set(p)=={'source','receipt','assets','pins','plan','nonce'} and p['nonce']==a['nonce'],'PAYLOAD_SCHEMA')
    need(sha(canonical(p['plan']))==PLAN and p['plan']['head']==HEAD,'PLAN_PIN')
    need(tree_hash(p['pins'])==TREE,'GITHUB_TREE_PIN')
    need(p['source']==asset('R105B20_Biblioteca_Exata.py.txt').decode('utf-8'),'SOURCE_LIBRARY_PIN')
    need(canonical(p['receipt'])==asset('R105B20_Recibo_Especificacao.json'),'RECEIPT_PIN')
    need(p['assets']=={k:b64(asset('R105B20_asset_'+k+'.txt')) for k in ('env','api','caddy')},'ASSET_PINS')
    need(sha(asset('R105B22_Plano_Recuperacao.md'))==RECOVERY,'RECOVERY_PIN')
    return m,a

def owner_gate(ap, target, key, pin, review, review_sig, authorization, authorization_sig, now=None):
    # The historical replay claim implementation is reused, including its
    # namespace, to reject nonce reuse across both governance versions.
    class OwnerGate(ap.ReviewGate):
        def verify(self, scope):
            ap.need(scope==ap.SCOPE,'OWNER_SCOPE')
            ap.need(type(key) is bytes and len(key)==32 and ap.hex64(pin) and ap.sha(key)==pin,'OWNER_TRUST_PIN')
            common=dict(self.target.common(),governance_head=GOVERNANCE_HEAD,
                        parent_installer_sha256=PARENT_INSTALLER,source_head=SOURCE_HEAD,
                        acceptance_authority='OWNER',independent_human_review='NOT_CLAIMED')
            r=ap.parse(self.review);a=ap.parse(self.authorization);t=self.now()
            ap.check_signature(key,self.review,self.review_sig)
            ap.check_signature(key,self.authorization,self.authorization_sig)
            ri,rexp=ap.dates(r,t,ap.MAX_REVIEW_SECONDS);ai,aexp=ap.dates(a,t,ap.MAX_AUTH_SECONDS)
            ap.need(ri<=ai and aexp<=rexp and aexp-t>=600,'APPROVAL_ORDER_OR_WINDOW')
            ap.exact(r,dict(common,schema='FR_FINANCE_R105B50_OWNER_TECHNICAL_ACCEPTANCE_V1',
                decision='ACCEPT_EXACT_TEMPORARY_TRANSPORT_AND_RECOVERY_PLAN',signer_pin=pin,issued_at=ri,expires_at=rexp))
            ap.exact(a,dict(common,schema='FR_FINANCE_R105B50_OWNER_SPECIFIC_OPENING_V1',
                decision='AUTHORIZE_ONE_TEMPORARY_OPENING',signer_pin=pin,review_sha256=ap.sha(self.review),
                review_signature_sha256=ap.sha(self.review_sig),issued_at=ai,expires_at=aexp))
    return OwnerGate(None,target,review,review_sig,authorization,authorization_sig,now=now)

def admission(raw,env,modules,trust_raw):
    m,a=check_inputs(raw,env);t=parse(trust_raw);need(canonical(t)==trust_raw,'TRUST_NOT_CANONICAL')
    expected={'schema':'FR_FINANCE_R105B48_OWNER_TRUST_V1','installer_sha256':sha(raw),'execution_manifest_sha256':sha(canonical(m)),
              'recovery_plan_sha256':RECOVERY,'governance_head':GOVERNANCE_HEAD}
    extra={'owner_key','owner_pin'}
    need(type(t) is dict and set(t)==set(expected)|extra and all(type(t[k]) is type(v) and t[k]==v for k,v in expected.items()),'TRUST_TARGET')
    need(t['owner_pin']==OWNER_PIN,'OWNER_PIN_FIXED')
    ap=modules.approval;target=ap.Target(sha(raw),sha(canonical(m)),RECOVERY,a['nonce'])
    modules.recovery.bind_recovery_plan(asset('R105B22_Plano_Recuperacao.md'),RECOVERY,target)
    gate=owner_gate(ap,target,decode(t['owner_key']),t['owner_pin'],decode(a['review']),decode(a['review_sig']),decode(a['authorization']),decode(a['authorization_sig']))
    gate.verify(modules.control.SCOPE);return gate

# Fixed bootstrap used by the existing Debian relay and existing VM. Verify
# independently provisioned local trust + exact launcher bytes BEFORE exec.
# No trust file is supplied by the wire. No new service or user is needed.
BOOTSTRAP='''import sys,os,stat,json,hashlib,base64,re
def unique(pairs):
 out={}
 for k,v in pairs:
  if k in out:raise ValueError()
  out[k]=v
 return out
def canon(o):return json.dumps(o,sort_keys=True,separators=(',',':'),ensure_ascii=True,allow_nan=False).encode('ascii')+bytes([10])
try:
 n=int(sys.argv[1]);role=sys.argv[2]
 if os.geteuid()!=0 or role not in ('relay','vm') or not 0<n<=2097152:raise ValueError()
 fd=os.open('/root/frfinance-r105b50-owner-trust.json',os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
 with os.fdopen(fd,'rb') as f:
  s=os.fstat(f.fileno());t=f.read(65537)
  if not stat.S_ISREG(s.st_mode) or s.st_uid!=0 or stat.S_IMODE(s.st_mode)!=384 or s.st_nlink!=1 or len(t)>65536:raise ValueError()
 trust=json.loads(t,object_pairs_hook=unique)
 if type(trust) is not dict or set(trust)!={'schema','installer_sha256','execution_manifest_sha256','recovery_plan_sha256','governance_head','owner_key','owner_pin'} or canon(trust)!=t or trust['schema']!='FR_FINANCE_R105B48_OWNER_TRUST_V1':raise ValueError()
 for k in ('installer_sha256','execution_manifest_sha256','recovery_plan_sha256','owner_pin'):
  if type(trust[k]) is not str or not re.fullmatch('[0-9a-f]{64}',trust[k]):raise ValueError()
 key=base64.b64decode(trust['owner_key'],validate=True)
 if len(key)!=32 or hashlib.sha256(key).hexdigest()!=trust['owner_pin']:raise ValueError()
 parts=[]
 while n:
  b=os.read(0,min(n,65536))
  if not b:raise EOFError()
  parts.append(b);n-=len(b)
 wire=b''.join(parts);obj=json.loads(wire,object_pairs_hook=unique)
 if type(obj) is not dict or set(obj)!={'launcher','envelope'} or canon(obj)!=wire:raise ValueError()
 raw=base64.b64decode(obj['launcher'],validate=True)
 if hashlib.sha256(raw).hexdigest()!=trust['installer_sha256']:raise ValueError()
 g={'__name__':'r105b23_bootstrapped'};exec(compile(raw,'r105b23_pinned','exec'),g);rc=g['dispatch'](role,raw,obj['envelope'],t)
except BaseException as e:
 print('R105B23_BOOTSTRAP_BLOCKED='+type(e).__name__,file=sys.stderr,flush=True);rc=2
sys.exit(rc)'''

def wire_payload(raw,env):
    b=canonical({'launcher':b64(raw),'envelope':env});need(len(b)<=MAX,'WIRE_PAYLOAD_LIMIT');return b

def send_raw(fd,data):
    # B11 bounded channel with raw initial payload; no newline framing here.
    import select,time
    end=time.monotonic()+150;v=memoryview(data)
    while v:
        left=end-time.monotonic();need(left>0 and select.select([],[fd],[],left)[1],'BOOTSTRAP_WRITE_TIMEOUT');n=os.write(fd,v[:4096]);need(n>0,'BOOTSTRAP_EOF');v=v[n:]

def relay_source(modules,plan):
    source=modules.composition.review_relay_source(asset('FR_Finance_R104A_HTTPS_Privado.py'),plan)
    # Substitute only the exact terminal review stop with a call into the
    # admitted same-process OCI/SSH launcher; preserve authenticated prefix.
    old="raise Stop('INDEPENDENT_ACCEPTANCE_AND_SPECIFIC_OPENING_AUTHORIZATION_REQUIRED')"
    need(source.count(old)==1,'RELAY_BOUNDARY');new=source.replace(old,"return _admitted_launch(oci,n,sid,subnet.vcn_id,nic.public_ip,_b20_ssh_argv,snapshot_network,network_before,inspect,before)",1)
    compile(new,'r105b23_relay','exec');return new

def ssh_fresh(argv):
    # Real additional authenticated connection, no key agent or password reuse
    # in software. Operator may be prompted locally; timeout is a hard failure.
    q=list(argv);q[-1]='true'
    return subprocess.run(q,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=None,timeout=20).returncode==0

FORWARD_OPS={'STAGE','INSERT_HOST','START'}
class AdmissionChannel:
    """Reverify at each forward boundary, never prevent cleanup on expiry."""
    def __init__(self,channel,gate,scope,side):self.channel=channel;self.gate=gate;self.scope=scope;self.side=side
    def send(self,message,timeout=120):
        if self.side=='client' and message.get('op') in FORWARD_OPS:self.gate.verify(self.scope)
        return self.channel.send(message,timeout=timeout)
    def recv(self,timeout=120):
        m=self.channel.recv(timeout=timeout)
        if self.side=='vm' and isinstance(m,dict) and m.get('op') in FORWARD_OPS:self.gate.verify(self.scope)
        return m

class AdmissionTransport:
    """B8 owns exact delta and ETag checks. Admission is repeated on addition,
    never on deletion/compensation. A failed read or malformed delta blocks.
    """
    def __init__(self,transport,gate,scope,net):self.transport=transport;self.gate=gate;self.scope=scope;self.net=net
    def get(self):return self.transport.get()
    def replace_ingress(self,ingress,*,if_match):
        current=self.get();need(current.etag==if_match,'ADMISSION_ETAG_DRIFT')
        old=current.rules['ingress'];rule=self.net.candidate_rule()
        if self.net.label_count(old)==0 and ingress==old+[rule]:self.gate.verify(self.scope)
        elif self.net.label_count(old)==1 and old.count(rule)==1:
            i=old.index(rule);need(ingress==old[:i]+old[i+1:],'ADMISSION_DELTA_SCOPE')
        else:raise Stop('ADMISSION_DELTA_SCOPE')
        return self.transport.replace_ingress(ingress,if_match=if_match)

def admitted_client(modules,sdk,client,sid,vcn,process,nonce,wire,ip,ssh_check,gate,journal):
    # B20 lifecycle + B19 assembly, with the additional admission boundary
    # immediately before forward RPC and API writes. Preserve B8 ownership.
    b19=modules.boundary;net=b19.net;scope=modules.control.SCOPE
    result=None
    try:
        gate.verify(scope)
        channel=AdmissionChannel(modules.ssh.Channel(process.stdout.fileno(),process.stdin.fileno()),gate,scope,'client')
        transport=AdmissionTransport(net.SDKTransport(sdk,client,sid,vcn),gate,scope,net)
        tx=net.Transaction(transport,journal);b19.bounded.ActualOCIReadback(tx).before()
        host=b19.rpc.RPCClient(b19.EvidenceChannel(channel,tx),nonce,OVERLAY,wire,ip,ssh_check)
        result=b19.window.Window(host,gate,tx,journal).run()
    finally:rc=modules.composition.close_process(process)
    if rc!=0:result=dict(result,result='BLOCKED',reconciliation_required=True,blockers=sorted(set(result['blockers'])|{'SSH_EXIT_NOT_ATTESTED'}))
    return result

def run_relay(raw,env,modules,gate):
    # Called only inside the already configured Debian PRoot OCI environment.
    need(os.geteuid()==0 and P(sys.executable).resolve()==P('/root/.venvs/oci-cli/bin/python').resolve(),'DEBIAN_ENV')
    gate.verify(modules.control.SCOPE);gate.claim(P('/root'))
    def admitted(sdk,client,sid,vcn,ip,argv,snapshot,before,inspect,inventory):
        gate.verify(modules.control.SCOPE)
        need(snapshot()==before and {x[4][0] for x in socket.getaddrinfo('api.frfinance.com.br',443,type=socket.SOCK_STREAM)}=={ip},'OCI_PRELAUNCH_DRIFT');payload=wire_payload(raw,env)
        cmd='sudo -n /usr/bin/python3 -I -B -u -c '+shlex.quote(BOOTSTRAP)+' '+str(len(payload))+' vm'
        argv=list(argv);need(argv[-1]=='REVIEW_ONLY_NOT_A_COMMAND','SSH_COMMAND_BOUNDARY');argv[-1]=cmd
        wire=modules.external.PublicWire()
        with modules.control.Journal(P('/root')/('r105b23-client-'+gate.target.nonce+'.jsonl')) as journal:
            process=subprocess.Popen(argv,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=None,bufsize=0)
            try:send_raw(process.stdin.fileno(),payload)
            except BaseException:
                modules.composition.close_process(process);raise
            result=admitted_client(modules,sdk,client,sid,vcn,process,gate.target.nonce,wire,ip,lambda:ssh_fresh(argv),gate,journal)
        # Existing inventory + network readback; exceptions do not become PASS.
        if result['result']=='CANDIDATE_WINDOW_VERIFIED_AND_CLOSED':
            try:
                current=snapshot();after=inspect();need({k:v for k,v in current.items() if k!='etag_sha256'}=={k:v for k,v in before.items() if k!='etag_sha256'} and after==inventory and {x[4][0] for x in socket.getaddrinfo('api.frfinance.com.br',443,type=socket.SOCK_STREAM)}=={ip},'OCI_FINAL_DRIFT')
            except Exception:result=dict(result,result='BLOCKED',reconciliation_required=True,blockers=sorted(set(result['blockers'])|{'FINAL_OCI_READBACK_FAILED'}))
        print(json.dumps({'r105b23':result},sort_keys=True),flush=True)
        return 0 if result['result']=='CANDIDATE_WINDOW_VERIFIED_AND_CLOSED' else 2
    src=relay_source(modules,env['payload']['plan'])
    try:exec(compile(src,'r105b23_relay','exec'),{'__name__':'__main__','_admitted_launch':admitted})
    except SystemExit as e:
        need(type(e.code) is int and e.code in (0,2),'RELAY_EXIT_SCOPE');return e.code
    raise Stop('RELAY_NO_EXIT')

def run_vm(env,modules,gate):
    # Independent VM-side admission; same code and signed nonce, separate
    # durable claim. Hold original exclusive directory lock across mutation.
    need(os.geteuid()==0,'VM_ROOT');gate.verify(modules.control.SCOPE)
    obj=env['payload'];lib=types.ModuleType('r105b23_exact_vm');exec(compile(obj['source'],'r105b23_exact_vm','exec'),lib.__dict__)
    lib.identity();parent=lib.JOURNAL.parent;lib.safe_dir(parent)
    fd=os.open(parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB);w=os.fstat(fd)
        def held():
            s=parent.lstat();return (s.st_dev,s.st_ino)==(w.st_dev,w.st_ino) and modules.ssh.lock_held(parent)
        need(held() is True,'LOCK_NOT_EXCLUSIVE');gate.claim(P('/root'))
        with modules.control.Journal(parent/('r105b23-vm-'+gate.target.nonce+'.jsonl')) as journal:
            session=modules.boundary.assemble_vm(lib,obj,asset('R105B4_original.py'),held,gate.vm_check,journal)
            result=session.serve(AdmissionChannel(modules.ssh.Channel(0,1),gate,modules.control.SCOPE,'vm'));need(result=='CLOSED' and held() is True,'VM_CLOSE_NOT_ATTESTED')
        return 0
    finally:os.close(fd)

def dispatch(role,raw,env,trust_raw):
    need(role in ('relay','vm'),'ROLE')
    # Never use a trust object supplied in the wire. Re-read local root-owned
    # file and compare to the bootstrap snapshot before admission.
    need(os.geteuid()==0,'ROOT_ADMISSION')
    need(trust_raw==read_private(TRUST_PATH),'TRUST_CHANGED');m=load_modules();g=admission(raw,env,m,trust_raw)
    if role=='relay':return run_relay(raw,env,m,g)
    need(role=='vm','ROLE')
    with contextlib.redirect_stdout(io.StringIO()):return run_vm(env,m,g)


def validate_rebound_report(raw):
    need(sha(raw)==REPORT,'REPORT_PIN');r=parse(raw)
    need(canonical(r)==raw and set(r)=={'schema','previous_report_sha256','previous_plan_sha256','plan','plan_sha256','public_opening','independent_acceptance'},'REBOUND_REPORT_SCHEMA')
    need(r['schema']=='R105B26_REBIND_V1' and r['previous_report_sha256']=='76749ac8b1e3e2b26305a1518c52d624ccfa6170eaa3a2945e8f3d77132717d0' and r['previous_plan_sha256']=='b7f8ea56902cbd439f87521250f99b589c45f1ff8014696f5319daa241b64ba9' and r['plan_sha256']==PLAN and r['public_opening']=='BLOCKED' and r['independent_acceptance']=='PENDING','REBOUND_REPORT_SCOPE')
    p=r['plan'];need(sha(canonical(p))==PLAN and p['head']==HEAD and p['runtime_journal_sha256']=='951bf61f1e0d9f881125c354d991911cee7a915b44e6b7a53407f911aedd6fa7','REBOUND_PLAN_PIN');return p

def native_material():
    need(os.environ.get('PREFIX')=='/data/data/com.termux/files/usr' and P.cwd()==P.home()/'fr-finance','NATIVE_PROJECT')
    subprocess.run([sys.executable,'-I','-B','backend/scripts/frfinance_m40941_termux_post_sync_checkpoint_readonly.py','--expected-head',SOURCE_HEAD],check=True,timeout=90)
    git=lambda *a:subprocess.check_output(['git',*a],timeout=20)
    need(git('rev-parse',SOURCE_HEAD+':backend/app').decode().strip()==TREE,'GITHUB_TREE_PIN')
    pins={}
    for line in git('ls-tree','-r',SOURCE_HEAD,'backend/app').decode().splitlines():
        meta,p=line.split('\t',1);mode,kind,h=meta.split();need(mode=='100644' and kind=='blob' and p not in pins,'GIT_ENTRY');pins[p]=h
    need(tree_hash(pins)==TREE,'GITHUB_TREE_PIN')
    r=read_private(P.home()/'FR_Finance_R105B26_Plano_Revalidado.json',MAX);plan=validate_rebound_report(r)
    return {'source':asset('R105B20_Biblioteca_Exata.py.txt').decode(),'receipt':parse(asset('R105B20_Recibo_Especificacao.json')),'assets':{k:b64(asset('R105B20_asset_'+k+'.txt')) for k in ('env','api','caddy')},'pins':pins,'plan':plan}

def native_payload(approval,contingency):
    need(type(approval) is dict and set(approval)=={'nonce','review','review_sig','authorization','authorization_sig'},'APPROVAL_ENVELOPE')
    return {'payload':dict(native_material(),nonce=approval['nonce']),'approval':approval,'contingency':b64(contingency)}

def preflight(raw):
    p=native_material()
    # No approval is generated and no network/remote command is invoked.
    for name in BUNDLE:asset(name)
    return {'schema':'R105B50_NATIVE_PREFLIGHT_V1','governance_head':GOVERNANCE_HEAD,'source_head':SOURCE_HEAD,'live_execution':'REQUIRES_SEPARATE_SIGNED_AUTHORIZATION_AND_NEW_TRUST',
            'installer_sha256':sha(raw),'report_sha256':REPORT,'plan_sha256':sha(canonical(p['plan'])),
            'app_tree':tree_hash(p['pins']),'embedded_components':len(BUNDLE),
            'contingency':'NOT_SIGNED','owner_trust':'NOT_PROVISIONED_BY_PREFLIGHT',
            'opening_authorization':'NOT_ISSUED','oci_changes':'NONE','db_connections':'NONE',
            'db_writes':'NONE','service_restarts':'NONE','production':'BLOCKED'}

def apply(raw,approval_path,contingency_path,trust_path):
    need(P(trust_path)==P.home()/NATIVE_TRUST_NAME,'NATIVE_TRUST_PATH')
    # Native readback and explicit trust pin are required before the relay.
    # The relay and VM independently re-read their local root-owned trust files.
    a_raw=read_private(P(approval_path));a=parse(a_raw)
    need(canonical(a)==a_raw,'APPROVAL_NOT_CANONICAL')
    c=read_private(P(contingency_path));t=read_private(P(trust_path));env=native_payload(a,c)
    modules=load_modules();gate=admission(raw,env,modules,t);gate.verify(modules.control.SCOPE)
    payload=wire_payload(raw,env)
    q=['proot-distro','login','debian','--','/root/.venvs/oci-cli/bin/python','-I','-B','-u','-c',BOOTSTRAP,str(len(payload)),'relay']
    rc=subprocess.run(q,input=payload).returncode
    need(type(rc) is int and rc in (0,2),'RELAY_EXIT_SCOPE');return rc


def trust_proposal(raw,contingency,previous,prior_evidence):
    need(sha(prior_evidence)==EVIDENCE_PINS['prior_contingency_sha256'],'PRIOR_CONTINGENCY_PIN')
    return prepared_trust(raw,contingency,previous)


def main():
    raw=P(__file__).read_bytes();args=sys.argv[1:]
    if args==['--manifest']:
        print(canonical(manifest(raw)).decode(),end='');return 0
    if len(args)==2 and args[0]=='--manifest':
        c=read_private(P(args[1]));print(canonical(manifest(raw,c)).decode(),end='');return 0
    if len(args)==2 and args[0]=='--trust-proposal':
        c=read_private(P(args[1]));preflight(raw)
        previous=read_private(P.home()/'.frfinance-r105b43-owner-trust.json')
        prior=read_private(P.home()/'.frfinance-r105b43-contingency.json')
        t=trust_proposal(raw,c,previous,prior)
        print(canonical({'schema':'R105B50_TRUST_PROPOSAL_V1','installer_sha256':sha(raw),'execution_manifest_sha256':parse(t)['execution_manifest_sha256'],'proposed_trust_sha256':sha(t),'owner_pin':parse(t)['owner_pin'],'active_trust':'UNCHANGED','opening_authorization':'NOT_ISSUED','production':'BLOCKED'}).decode(),end='');return 0
    if args==['--preflight']:
        print(canonical(preflight(raw)).decode(),end='');return 0
    need(len(args)==4 and args[0]=='--apply','EXPLICIT_SIGNED_APPLY_REQUIRED')
    return apply(raw,*args[1:])

if __name__=='__main__':
    try:sys.exit(main())
    except Exception as e:print('R105B50_BLOCKED='+ (str(e) if isinstance(e,Stop) and re.fullmatch('[A-Z0-9_]{1,100}',str(e)) else type(e).__name__),file=sys.stderr);sys.exit(2)
