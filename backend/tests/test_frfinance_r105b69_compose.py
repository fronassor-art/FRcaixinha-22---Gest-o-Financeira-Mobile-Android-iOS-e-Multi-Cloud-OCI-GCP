import base64
import copy
import pathlib
import sys
import tempfile
import unittest
import zlib

here=pathlib.Path(__file__).resolve().parent
scripts=here.parent / 'scripts'
sys.path.insert(0, str(scripts if scripts.is_dir() else here))
import frfinance_r105b69_compose as c


def pin(x): return c.sha(x.encode())
def pack(x): return (base64.b64encode(zlib.compress(x,9)).decode(),c.sha(x))


def fixture():
    source='1'*40; target='2'*40
    a={'plan':{'head':'3'*40,'runtime_journal_sha256':pin('old journal'),'other':1},'public_opening':'BLOCKED'}
    p=a['plan']; q=dict(p,runtime_journal_sha256=pin('new journal'))
    old={'plan':c.sha(c.canon(p)),'report':c.sha(c.canon(a)),'overlay':pin('old overlay'),'prior_overlay':pin('old prior')}
    status1=pin('status1');status2=pin('status2')
    lib=("STATUS='"+status1+"'\n").encode()+b'def change(p,data,mode):\n    write_new(p,data,mode)\n'
    before=lib.replace(status1.encode(),status2.encode());after=before+b'\n'+c.WRITE_NEW
    b3=('REMOTE_ADDITION='+repr(c.WRITE_NEW.decode())+'\n').encode()
    pins={'library_before':c.sha(before),'library_after':c.sha(after),'b3':c.sha(b3),'receipt':pin('receipt'),'authorization':pin('auth'),'journal':q['runtime_journal_sha256']}
    report={'schema':'R105B67_PLAN_PROPOSAL_V1','source_head':source,'previous_plan_sha256':old['plan'],'previous_report_sha256':old['report'],'plan':q,'plan_sha256':c.sha(c.canon(q)),'recovery_receipt_sha256':pins['receipt'],'corrected_library_sha256':pins['library_after'],'consumed_authorization_sha256':pins['authorization'],'public_opening':'BLOCKED','independent_acceptance':'PENDING','production':'BLOCKED'}
    new={'plan':report['plan_sha256'],'report':c.sha(c.canon(report)),'overlay':pin('new overlay'),'prior_overlay':pin('new prior')}
    mods={n:(''.join(k.upper()+'='+repr(old[k])+'\n' for k in ks)).encode() for n,ks in c.NAMES.items()}
    mods['FR_Finance_R105B11_Vinculacao_Operacional']+=('EMBED='+repr({'b3':pack(b3)})+'\n').encode()
    mods['unchanged']=b'X=1\n'
    rebound={n:raw for n,raw in mods.items()}
    for n,keys in c.NAMES.items():
        for k in keys:rebound[n]=rebound[n].replace(old[k].encode(),new[k].encode())
    pins['module_manifest']=c.sha(c.canon({n:c.sha(v) for n,v in rebound.items()}))
    bundle={n+'.py':pack(v) for n,v in mods.items()};bundle['R105B20_Biblioteca_Exata.py.txt']=pack(lib)
    for i in range(25-len(bundle)):bundle['asset'+str(i)]=pack(b'private fixture')
    header={'HEAD':p['head'],'SOURCE_HEAD':source,'PLAN':old['plan'],'REPORT':old['report'],'OVERLAY':old['overlay'],'MODULES':list(mods),'BUNDLE':bundle,'TRUST_PATH':'/root/frfinance-r105b60-owner-trust.json','NATIVE_TRUST_NAME':'.frfinance-r105b60-owner-trust.json','BOOTSTRAP':'frfinance-r105b60-owner-trust.json','PREVIOUS_REVIEW_SHA256':pin('previous')}
    parent=''.join(k+'='+repr(v)+'\n' for k,v in header.items())
    parent+="def reviewed_library(raw):\n    need(sha(raw)=="+repr(c.sha(lib))+",'ORIGINAL')\n    old="+repr(("STATUS='"+status1+"'\n").encode())+"\n    new="+repr(("STATUS='"+status2+"'\n").encode())+"\n    need(raw.count(old)==1,'DPKG')\n    result=raw.replace(old,new,1)\n    need(sha(result)=="+repr(pins['library_before'])+",'DPKG_PIN')\n    return result\n"
    parent+="def validate_rebound_report(raw):\n    return None\n"
    parent+="def manifest():\n    return {'schema':'FR_FINANCE_R105B60_EXECUTION_MANIFEST_V1','previous_review_sha256':PREVIOUS_REVIEW_SHA256,'reviewed_library_sha256':"+repr(pins['library_before'])+",'runtime_journal_sha256':"+repr(p['runtime_journal_sha256'])+",'production':'BLOCKED'}\n"
    parent+="def owner_gate():\n    return ('FR_FINANCE_R105B60_OWNER_TECHNICAL_ACCEPTANCE_V1','FR_FINANCE_R105B60_OWNER_SPECIFIC_OPENING_V1')\n"
    parent=parent.encode();return parent,c.sha(parent),target,c.canon(a),c.canon(report),old,new,pins


class Tests(unittest.TestCase):
    def setUp(self): self.args=list(fixture())
    def assemble(self): return c.assemble(*self.args)
    def test_candidate(self):
        raw,fixed=self.assemble();g={'need':c.need,'sha':c.sha,'canonical':c.canon,'parse':__import__('json').loads};exec(raw,g)
        self.assertEqual(g['SOURCE_HEAD'],self.args[2]);self.assertEqual(g['manifest']()['production'],'BLOCKED')
        self.assertEqual(g['manifest']()['reviewed_library_sha256'],c.sha(fixed));self.assertEqual(c.sha(c.canon(g['validate_rebound_report'](self.args[3]))),self.args[6]['plan'])
        old=c.assignment(self.args[0],'BUNDLE')[1];new=g['BUNDLE'];self.assertEqual({k for k in old if old[k]!=new[k]},{n+'.py' for n in c.NAMES});self.assertEqual(g['reviewed_library'](c.asset(old,'R105B20_Biblioteca_Exata.py.txt')),fixed)
    def test_determinism(self): self.assertEqual(self.assemble(),self.assemble())
    def test_parent_pin(self):
        self.args[0]+=b'\n';self.assertRaises(ValueError,self.assemble)
    def test_old_report_pin(self):
        self.args[3]+=b' ';self.assertRaises(ValueError,self.assemble)
    def test_report_pin(self):
        self.args[4]+=b' ';self.assertRaises(ValueError,self.assemble)
    def test_target(self):
        self.args[2]='1'*40;self.assertRaises(ValueError,self.assemble)
    def test_library_pin(self):
        self.args[7]['library_after']=pin('invalid');self.assertRaises(ValueError,self.assemble)
    def test_manifest_pin(self):
        self.args[7]['module_manifest']=pin('invalid');self.assertRaises(ValueError,self.assemble)
    def test_unexpected_module(self):
        old,new=self.args[5:7];mods={n:(''.join(k.upper()+'='+repr(old[k])+'\n' for k in keys)).encode() for n,keys in c.NAMES.items()};mods['unknown']=old['plan'].encode();self.assertRaisesRegex(ValueError,'UNEXPECTED_MODULE_BINDINGS',c.rebind_modules,mods,old,new,pin('x'))
    def test_duplicate_anchor(self): self.assertRaises(ValueError,c.once,b'xx',b'x',b'y')
    def test_asset_corruption(self): self.assertRaises(ValueError,c.asset,{'x':(pack(b'a')[0],pin('b'))},'x')
    def test_asset_trailing(self):
        item=pack(b'a');self.assertRaises(ValueError,c.asset,{'x':(base64.b64encode(base64.b64decode(item[0])+b'x').decode(),item[1])},'x')
    def test_original_function_shape(self):
        old=b'X=1\n';b3=b"REMOTE_ADDITION='def write_new(p,data,mode): pass'\n";self.assertRaisesRegex(ValueError,'ORIGINAL_FUNCTION',c.fix_library,old,b3,c.sha(old),c.sha(b3),pin('x'))
    def test_file_collision(self):
        fixed=self.assemble()[1]
        with tempfile.TemporaryDirectory() as d:
            p=pathlib.Path(d)/'candidate'
            def req(ok,why):
                if not ok:raise ValueError(why)
            def create(p,data,mode):
                with p.open('xb') as f:f.write(data)
            g={'trusted':lambda p:None,'req':req,'exists':lambda p:p.exists() or p.is_symlink(),'create':create,'sync':lambda p:None};exec(fixed,g);g['change'](p,b'first',0o600);self.assertRaisesRegex(ValueError,'FILE_COLLISION',g['change'],p,b'second',0o600);self.assertEqual(p.read_bytes(),b'first')

if __name__=='__main__': unittest.main(verbosity=2)
