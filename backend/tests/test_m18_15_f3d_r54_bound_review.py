import json
from pathlib import Path
import subprocess
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3d_r54_bound_review as r

HEAD="a"*40
E={"capture":"b"*40,"cipher_sha256":"c"*64,"cipher_bytes":770000,"frame_sha256":"d"*64}

class Review(unittest.TestCase):
    def test_checkout_bundle(self):
        root=Path(__file__).resolve().parents[2]
        head=subprocess.check_output(["git","-C",str(root),"rev-parse","HEAD"],text=True).strip()
        files=r.source(root,head,"git")
        raw=r.pack(head,files,E)
        self.assertEqual(r.unpack(raw,head,r.sha(raw)),(files,E))
        for invalid in (b"x",raw+b" "):
            with self.assertRaises(r.Blocked):r.unpack(invalid,head,r.sha(raw))
        with self.assertRaises(r.Blocked):r.pack(head,{**files,r.DELIVERY:b"tampered"},E)
        other={**E,"cipher_sha256":"e"*64}
        self.assertNotEqual(r.sha(raw),r.sha(r.pack(head,files,other)))
    def test_recovery_schema(self):
        self.assertEqual(r.recovery(E),E)
        for change in ({"capture":"bad"},{"cipher_sha256":"bad"},{"cipher_bytes":True},
                       {"cipher_bytes":0},{"frame_sha256":"bad"},{"historical_restore":True}):
            with self.assertRaises(r.Blocked):r.recovery({**E,**change})
    def test_cipher_digest(self):
        raw=b"cipher fixture"
        self.assertEqual(r.check_cipher(raw,r.sha(raw)),raw)
        with self.assertRaises(r.Blocked):r.check_cipher(raw+b"x",r.sha(raw))
    def test_receipt(self):
        out=r.receipt("a"*64)
        self.assertEqual(r.parse_receipt(0,out),out)
        for rc,bad in ((1,out),(0,out+b"extra"),(0,r.RECEIPT),(0,out.replace(b"NOT_HASH_BOUND",b"PASS"))):
            with self.assertRaises(r.Blocked):r.parse_receipt(rc,bad)
    def test_no_mutation_modes(self):
        for mode in ("--native-install","--remote-install","--native-rollback","--debian-rollback"):
            with self.assertRaisesRegex(r.Blocked,"R54_REVIEW_ONLY"):r.main([mode,HEAD])
    def test_redaction(self):
        self.assertEqual(r.safe_reason(ValueError("secret material")),"R27_REVIEW_FAILED")
if __name__=="__main__":unittest.main()
