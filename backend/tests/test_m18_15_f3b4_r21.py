import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3b4_r21 as r
import frfinance_m18_15_f3b4_r6 as t
import frfinance_m18_15_f3b4_r5 as s

H="a"*40
N="b"*64
REC="age1"+"q"*58
CIPHER=b"age-encryption.org/v1\n"+b"fixture-ciphertext"
class ExternalArchive(unittest.TestCase):
    def test_public_spec_and_mode(self):
        self.assertEqual(t.export_spec((H+" "+N+" "+REC+"\n").encode(),H),(H,N,REC))
        for bad in (("c"*40+" "+N+" "+REC+"\n"),(H+" "+"0"*64+" "+REC+"\n"),(H+" "+N+" bad\n")):
            with self.assertRaises(t.Blocked):t.export_spec(bad.encode(),H)
        self.assertEqual(len(t.EXPORT_FILES),32)
        self.assertNotEqual(t.receipt("export"),t.receipt("protected"))
    def test_challenge_binds_recipient_and_nonce(self):
        spec=(H,N,REC)
        other=(H,"c"*64,REC)
        self.assertNotEqual(t.export_challenge(spec,REC),t.export_challenge(other,REC))
        self.assertNotEqual(t.export_challenge(spec,REC),t.export_challenge(spec,"age1"+"p"*58))
        self.assertEqual(len({t.receipt("export"),t.receipt("retained"),t.receipt("protected")}),3)
    def test_bundle_is_separate(self):
        f={n:b"fixture" for n in t.EXPORT_FILES}
        raw=t.bundle(H,f,reconstruct="export")
        self.assertEqual(t.decode_bundle(raw,H,t.sha(raw),reconstruct="export"),f)
        with self.assertRaises(t.Blocked):t.decode_bundle(raw,H,t.sha(raw),reconstruct="protected")
    def test_external_cipher_custody(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            p=r.store_cipher(root,CIPHER)
            self.assertEqual(r.read_cipher(root),CIPHER)
            with self.assertRaises(FileExistsError):r.store_cipher(root,CIPHER)
            p.chmod(0o644)
            with self.assertRaises(r.b.Blocked):r.read_cipher(root)
    def test_external_receipt_with_packet(self):
        raw=t.EXPORT_RECEIPT+s.request(CIPHER)
        with t.process([sys.executable,"-c","import sys;sys.stdout.buffer.write("+repr(raw)+")"]) as child:
            child.stdin.close()
            self.assertEqual(t.result(child,reconstruct="export"),(t.EXPORT_RECEIPT,s.request(CIPHER)))
        for bad in (t.EXPORT_RECEIPT,raw+b"extra",t.PROTECTED_RECEIPT+s.request(CIPHER)):
            with t.process([sys.executable,"-c","import sys;sys.stdout.buffer.write("+repr(bad)+")"]) as child:
                child.stdin.close()
                with self.assertRaises(t.Blocked):t.result(child,reconstruct="export")
    def test_worker_receipt_is_not_old_restore(self):
        raw=("\n".join(s.EXPORT_MARKERS)+"\n").encode()
        s.require_result(0,raw,reconstruct="export")
        with self.assertRaises(r.b.Blocked):s.require_result(0,raw,reconstruct="protected")
    def test_retained_worker_requires_exact_initial(self):
        import frfinance_m18_15_f3b4_r3 as restore
        with patch.object(r.b,"unframe",return_value=(b"archive",b"report")),patch.object(r,"content"),patch.object(restore,"worker") as worker:
            r.restore_worker(b"plain",H,Path("/tmp"),"net","mount")
            worker.assert_called_once_with(b"plain",H,Path("/tmp"),"net","mount",exact_initial=True,marker=r.RESTORE_MARKER)
        raw=("\n".join(s.RETAINED_MARKERS)+"\n").encode()
        s.require_result(0,raw,reconstruct="retained")
        with self.assertRaises(r.b.Blocked):s.require_result(0,raw,reconstruct="export")
    def test_authoritative_drift_rejected(self):
        data={str(i):(417 if i==0 else 0,"a"*64) for i in range(74)}
        a={"data":data,"sequences":{"a":(1,True),"b":(1,True)},"context":{"rls_tables":73,"forced_rls_tables":73}}
        z={**a,"context":{"rls_tables":74,"forced_rls_tables":74}}
        with patch.object(r.b,"parse",side_effect=[a,z]):r.content(b"a",b"z")
        for bad in ({**z,"data":{**data,"0":(417,"b"*64)}},{**z,"sequences":{"a":(2,True),"b":(1,True)}},a):
            with patch.object(r.b,"parse",side_effect=[a,bad]):
                with self.assertRaises(r.b.Blocked):r.content(b"a",b"z")
    def test_no_retention_after_restore_failure(self):
        import frfinance_m18_15_f3b4_r20 as trial
        rows={"x":(("id",),[(b"1",)])}
        report={"data":{"x":(1,"a"*64)},"sequences":{}}
        retained=[]
        with patch.object(trial.b,"parse",return_value=report),patch.object(trial.r19,"preflight"),patch.object(trial,"verify_candidate",return_value="COPY_BYTES_MATCH"),patch.object(trial.b,"compare",return_value={}),patch.object(trial.r3,"execute",side_effect=r.b.Blocked("R20_RESTORE")):
            with self.assertRaisesRegex(r.b.Blocked,"R20_RESTORE"):
                trial.rehearse(b"PGDMPold",b"source",lambda:(b"target",{},{"name":"postgres"}),lambda:b"PGDMPnew",lambda raw:(rows,{}),lambda raw:None,lambda:None,oracle=False,typed_query=lambda sql:b"",retain=lambda *args:retained.append(args))
        self.assertEqual(retained,[])
    def test_durable_publication_after_readback(self):
        with patch.object(r.b,"unframe"),patch.object(r.b,"encrypt",return_value=CIPHER),patch.object(r.b,"decrypt",return_value=b"wrong"),patch.object(r.b,"persist") as persist:
            with self.assertRaises(r.b.Blocked):r.retain_local(Path("/tmp"),"age",b"proof",(H,N,REC),{})
            persist.assert_not_called()
        with patch.object(r.b,"unframe"),patch.object(r.b,"encrypt",return_value=CIPHER),patch.object(r.b,"decrypt",return_value=b"proof"),patch.object(r.b,"persist",return_value="retained") as persist:
            self.assertEqual(r.retain_local(Path("/tmp"),"age",b"proof",(H,N,REC),{}),"retained")
            persist.assert_called_once_with(Path("/tmp"),CIPHER,kind="protected_backup")

if __name__=="__main__":unittest.main()
