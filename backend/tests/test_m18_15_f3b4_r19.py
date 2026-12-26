import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3b4_r19 as r
import frfinance_m18_15_f3b4_r6 as t
import frfinance_m18_15_f3b4_r5 as s

class Recovery(unittest.TestCase):
    def setUp(self):
        self.tables={"sample":(("id","label"),[(b"1",b"x'); DROP TABLE public.sample; --")])}
        self.meta={"sample":{"columns":[["id","","",True],["label","","",True]],"rls":True,"force":True}}
        self.source={"data":{"sample":(1,"a"*64)},"sequences":{},"context":{},"catalog":{}}
    def test_only_temp_write(self):
        sql=r.build_sql(self.tables,self.meta,oracle=True)
        self.assertIn(b'INSERT INTO pg_temp."frfinance_r19_0"',sql)
        self.assertIn(b'LIKE public."sample" INCLUDING GENERATED',sql)
        self.assertNotIn(b'DROP TABLE public.sample',sql)
        self.assertNotIn(b'INSERT INTO public.',sql)
        self.assertTrue(sql.endswith(b"ROLLBACK;\n"))
        self.assertIn(b"row_security=on",sql)
        self.assertNotIn(b"setval",sql)
    def test_columns(self):
        self.meta["sample"]["columns"].reverse()
        with self.assertRaisesRegex(r.b.Blocked,"R19_COLUMN_SCOPE"):r.build_sql(self.tables,self.meta,oracle=True)
    def test_fingerprint(self):
        row=b'{"section":"data","name":"sample","count":1,"sha256":"'+b"a"*64+b'"}\n'
        r.verify_rows(row,self.source)
        with self.assertRaises(r.b.Blocked):r.verify_rows(row.replace(b"a"*64,b"b"*64),self.source)
        with self.assertRaises(r.b.Blocked):r.verify_rows(row+row,self.source)
    def test_target_drift(self):
        target=dict(self.source,data={"sample":(1,"b"*64)})
        with self.assertRaisesRegex(r.b.Blocked,"R19_TARGET_DATA_DRIFT"):
            r.preflight(self.source,target,self.meta,self.tables,{},oracle=False)
    def test_mode_bundle_separation(self):
        head="a"*40
        files={n:b"fixture" for n in t.RECONSTRUCTION_FILES}
        raw=t.bundle(head,files,reconstruct=True)
        self.assertEqual(t.decode_bundle(raw,head,t.sha(raw),reconstruct=True),files)
        with self.assertRaises(t.Blocked):t.decode_bundle(raw,head,t.sha(raw))
    def test_mode_receipt_separation(self):
        self.assertNotEqual(t.receipt(True),t.receipt(False))
        old=("\n".join(s.MARKERS)+"\n").encode()
        new=("\n".join(s.RECONSTRUCTION_MARKERS)+"\n").encode()
        s.require_result(0,new,reconstruct=True)
        with self.assertRaises(r.b.Blocked):s.require_result(0,old,reconstruct=True)
        with self.assertRaises(r.b.Blocked):s.require_result(0,new)
        with self.assertRaisesRegex(r.b.Blocked,"R5_WORKER_CROSS_MODE"):
            s.require_result(0,(s.MARKERS[1]+"\n").encode()+new,reconstruct=True)
if __name__=="__main__":unittest.main()
