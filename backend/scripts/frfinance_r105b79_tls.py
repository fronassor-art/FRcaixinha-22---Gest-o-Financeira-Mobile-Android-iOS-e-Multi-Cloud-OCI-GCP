"""Offline candidate transform; not an installer or an authorization."""
import ast
import hashlib
import json
import re

BINDING='FR_Finance_R105B11_Vinculacao_Operacional'
WIRE='FR_Finance_R105B12_Verificacao_Externa'
PROTOCOL='FR_Finance_R105B15_Protocolo'
BASE_MANIFEST='17337d1840021c34928867507a363d8e1bd7f9d7ba636e31c4e820c1befd0f0f'
PINS={'b75':'b20e5f61fea7292444ba847e9172d5d293bb9b6c9d19e325d5d8741c61674985','b77':'293a392b62e4e21db40893c1e36fe56aed5b0caafcec23bfe0c8fbf16aac5e76','b78':'5ddba3bb72c993fc99445614a1c97ac8136a29d7da726561944e4e2c6b540896'}


def sha(raw):return hashlib.sha256(raw).hexdigest()
def canonical(x):return json.dumps(x,sort_keys=True,separators=(',',':'),ensure_ascii=True,allow_nan=False).encode('ascii')+b'\n'
def need(ok,code):
    if not ok:raise ValueError(code)
def once(raw,before,after):
    need(raw.count(before)==1,'SOURCE_ANCHOR');return raw.replace(before,after,1)
def literal(raw,name):
    n=[n for n in ast.parse(raw).body if isinstance(n,ast.Assign) and len(n.targets)==1 and isinstance(n.targets[0],ast.Name) and n.targets[0].id==name]
    need(len(n)==1,'LITERAL_ANCHOR');v=ast.literal_eval(n[0].value);need(type(v) is str,'LITERAL_TYPE');return v

def function(src,name):
    n=[n for n in ast.parse(src).body if isinstance(n,ast.FunctionDef) and n.name==name]
    need(len(n)==1,'FUNCTION_ANCHOR');return ast.get_source_segment(src,n[0])


def validate_policy(policy):
    need(type(policy) is dict and set(policy)=={'inventory_sha256','owner_uid','owner_gid','counts','account_keys','certificate','domain_key'},'STORAGE_POLICY_SCHEMA')
    need(type(policy['inventory_sha256']) is str and re.fullmatch('[0-9a-f]{64}',policy['inventory_sha256']) and policy['inventory_sha256']!='0'*64,'STORAGE_POLICY_PIN')
    need(type(policy['owner_uid']) is int and type(policy['owner_gid']) is int and 0<policy['owner_uid']<2**32 and 0<policy['owner_gid']<2**32,'STORAGE_POLICY_OWNER')
    c=policy['counts'];need(type(c) is dict and set(c)=={'dirs','files','other_owner','group_world_writable','nonprivate_file'} and all(type(v) is int for v in c.values()),'STORAGE_POLICY_COUNTS')
    need(0<c['dirs']<=2048 and 0<c['files']<=2048 and all(c[k]==0 for k in ('other_owner','group_world_writable','nonprivate_file')),'STORAGE_POLICY_SCOPE')
    need(type(policy['account_keys']) is int and policy['account_keys']==1 and policy['certificate']=='ABSENT' and policy['domain_key']=='ABSENT','STORAGE_POLICY_CERT_STATE')
    return canonical(policy)


CUSTODY='''
def attest_preserved_storage():
    root=P('/var/lib/private/frfinance-r105b4-caddy')
    before=public_storage();strict_acl(root.parent)
    expected=(CUSTODY_POLICY['inventory_sha256'],CUSTODY_POLICY['counts'],CUSTODY_POLICY['owner_uid'],CUSTODY_POLICY['owner_gid'])
    need(storage_inventory(root)==expected,'PRESERVED_STORAGE_PIN')
    evidence,cert=audit_tree(root,expected[2],expected[3])
    need(cert is None and evidence=={'files':expected[1]['files'],'key_metadata':False,'account_keys_metadata':1},'PRESERVED_ACME_SCOPE')
    need(storage_inventory(root)==expected and public_storage()==before,'PRESERVED_STORAGE_DRIFT')
'''


def storage_source(scripts,policy):
    validate_policy(policy);need(set(scripts)==set(PINS),'AUDIT_SOURCE_SET')
    for name,pin in PINS.items():need(type(scripts[name]) is bytes and sha(scripts[name])==pin,'AUDIT_SOURCE_PIN')
    a=literal(scripts['b78'],'AUDIT');t=ast.parse(a)
    names={n.targets[0].id:ast.get_source_segment(a,n) for n in t.body if isinstance(n,ast.Assign) and len(n.targets)==1 and isinstance(n.targets[0],ast.Name) and n.targets[0].id in ('CERT','KEY')}
    need(set(names)=={'CERT','KEY'},'CERT_PATH_ANCHOR')
    audit=function(a,'audit_tree');branches=[n for n in ast.walk(ast.parse(audit)) if isinstance(n,ast.If) and ast.unparse(n.test)=='p == CERT']
    need(len(branches)==1,'CERT_READ_ANCHOR');audit=once(audit,ast.get_source_segment(audit,branches[0]),"need(p!=CERT,'PRESERVED_CERT_UNEXPECTED')")
    parts=['import errno',names['CERT'],names['KEY'],'CUSTODY_POLICY='+repr(json.loads(validate_policy(policy))),function(literal(scripts['b75'],'VM'),'public_storage'),function(literal(scripts['b77'],'INVENTORY'),'storage_inventory'),function(a,'strict_acl'),audit,CUSTODY]
    raw=('\n\n'.join(parts)+'\n').encode('ascii');compile(raw,'custody_proposal','exec');return raw


TLS_WAIT=b'''    def wait_certificate(self,ip):
        # Observation only, no HTTP request or additional opening. Only the
        # known TLS alert for a certificate not yet served is pending.
        import time
        ip=ipv4(ip);need(self.dns()=={ip},'DNS_MISMATCH')
        clock=lambda:time.clock_gettime(time.CLOCK_BOOTTIME)
        end=clock()+35
        while clock()<end:
            try:
                with socket.create_connection((ip,443),timeout=min(3,end-clock())) as raw:
                    raw.settimeout(min(3,max(.001,end-clock())))
                    with self.ctx.wrap_socket(raw,server_hostname=HOST) as conn:
                        need(conn.version() in ('TLSv1.2','TLSv1.3') and conn.selected_alpn_protocol()=='http/1.1','TLS_READINESS_SCOPE')
                        der=conn.getpeercert(binary_form=True);need(type(der) is bytes and bool(der),'TLS_READINESS_CERT')
                        need(clock()<end,'TLS_READINESS_TIMEOUT');return hashlib.sha256(der).hexdigest()
            except ssl.SSLError as error:
                if isinstance(error,ssl.SSLCertVerificationError) or error.reason!='TLSV1_ALERT_INTERNAL_ERROR':raise
            time.sleep(min(1,max(0,end-clock())))
        need(False,'TLS_READINESS_TIMEOUT')
'''


def patch_modules(modules,scripts,policy):
    need(sha(canonical({k:sha(v) for k,v in modules.items()}))==BASE_MANIFEST,'R105B76_MODULE_MANIFEST')
    out=dict(modules);raw=out[BINDING]
    raw=once(raw,b'def attest(lib,rt,obj):',storage_source(scripts,policy)+b'\ndef attest(lib,rt,obj):')
    raw=once(raw,b"need(not any(lib.exists(x) for x in (rt.CFG,P('/var/lib/frfinance-r105b4-caddy'),P('/var/lib/private/frfinance-r105b4-caddy'))),'TARGET_COLLISION')",b"need(not os.path.lexists(rt.CFG),'TARGET_COLLISION');attest_preserved_storage()")
    out[BINDING]=raw
    out[WIRE]=once(out[WIRE],b'    def request(self,ip,method,path,host=HOST,sni=HOST):',TLS_WAIT+b'    def request(self,ip,method,path,host=HOST,sni=HOST):')
    raw=out[PROTOCOL];anchor=b'        self.proof=final.combined_verification('
    raw=once(raw,anchor,b'        need(self.state==\'STARTED\' and not self.broken,\'TLS_READINESS_PHASE\');cert=self.wire.wait_certificate(self.ip)\n'+anchor)
    raw=once(raw,b'lambda cert:self.call(\'CUSTODY\',cert));return self.proof',b"lambda cert:self.call('CUSTODY',cert));need(self.proof['outside']['certificate_sha256']==cert,'TLS_READINESS_CERT_DRIFT');return self.proof")
    out[PROTOCOL]=raw
    for name in (BINDING,WIRE,PROTOCOL):compile(out[name],name,'exec')
    return out
