import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3b4_r69_persistent_review as r

class Review(unittest.TestCase):
    def test_capacity_same_disk_and_separate_disks(self):
        size=(10,1024,4096)
        c=r.capacity(size,10*r.GIB,10*r.GIB,True)
        self.assertTrue(c["capacity_scenario_fits"])
        need=c["archive_budget_bytes"]+c["work_budget_bytes"]
        self.assertFalse(r.capacity(size,need-1,need-1,True)["capacity_scenario_fits"])
        self.assertTrue(r.capacity(size,need,need,True)["capacity_scenario_fits"])
        self.assertTrue(r.capacity(size,c["work_budget_bytes"],c["archive_budget_bytes"],False)["capacity_scenario_fits"])
        self.assertFalse(r.capacity(size,c["work_budget_bytes"],c["archive_budget_bytes"]-1,False)["capacity_scenario_fits"])
        for bad in ((True,1,1),(1,-1,1),(1,1,0)):
            with self.assertRaises(r.Blocked):r.capacity(bad,1,1,True)

    def test_actual_footprint_and_reject_links(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            (root/"sub").mkdir();(root/"sub"/"a").write_bytes(b"fixture")
            (root/"b").write_bytes(b"test")
            count,apparent,allocated=r.footprint(root)
            self.assertEqual((count,apparent),(4,11));self.assertGreater(allocated,0)
            (root/"link").symlink_to(root/"b")
            with self.assertRaisesRegex(r.Blocked,"R69_SPECIAL"):r.footprint(root)
            (root/"link").unlink();os.link(root/"b",root/"hard")
            with self.assertRaisesRegex(r.Blocked,"R69_HARDLINK"):r.footprint(root)

    def test_plan_exact_and_drift(self):
        first={"source":"installed","candidate":"pinned","journal":"preserved"}
        digest=r.bind_plan("a"*40,"b"*64,"c"*64,first,dict(first))
        self.assertEqual(len(digest),64)
        self.assertNotEqual(digest,r.bind_plan("d"*40,"b"*64,"c"*64,first,first))
        with self.assertRaisesRegex(r.Blocked,"R69_HOST_DRIFT"):
            r.bind_plan("a"*40,"b"*64,"c"*64,first,{**first,"candidate":"modified"})

    def test_receipt_strict_and_capacity_independent(self):
        c=r.capacity((10,1024,4096),10*r.GIB,10*r.GIB,True)
        raw=r.receipt("a"*64,c)
        self.assertEqual(r.parse_receipt(0,raw),raw)
        for bad in (raw+b"extra\n",raw.replace(b"REVIEW_ONLY",b"EXECUTED"),
                    raw.replace(b"NOT_ATTESTED",b"PASS"),raw.replace(b"TERMUX_UNCHANGED",b"OCI")):
            with self.assertRaises(r.Blocked):r.parse_receipt(0,bad)
        with self.assertRaises(r.Blocked):r.parse_receipt(1,raw)
        with self.assertRaisesRegex(r.Blocked,"R69_CAPACITY_RESULT"):
            r.parse_receipt(0,r.receipt("a"*64,{**c,"capacity_scenario_fits":False}))
        with self.assertRaisesRegex(r.Blocked,"R69_SSH_TRANSPORT_FAILED"):r.parse_receipt(255,b"")
        with self.assertRaisesRegex(r.Blocked,"R69_HOST_DRIFT"):r.parse_receipt(1,b"R69_FAILURE=R69_HOST_DRIFT\n")

    def test_historical_r59_pin(self):
        path=Path(r.__file__).with_name(r.R59)
        module=r.load_r59(path.read_bytes())
        self.assertEqual(module.SELF,r.R59)
        with self.assertRaisesRegex(r.Blocked,"R69_R59_PIN"):r.load_r59(path.read_bytes()+b"\n")

    def test_real_pinned_bundle_and_receipt_schema(self):
        import frfinance_m18_15_f3d_r59_source_executor as r59
        import frfinance_m18_15_f3b4_r68_delivery as r68
        root=Path(__file__).resolve().parents[2]
        head=subprocess.check_output(["git","-C",str(root),"rev-parse","HEAD"],text=True).strip()
        files=r59.source(root,head,"git")
        spec=r68.spec(head,dict(zip(r68.ROLES,(r68.REF,r68.PROTECTED,"b"*40))),
            dict(zip(r68.ROLES,("c"*64,"d"*64,"e"*64))))
        record=r68.local_record(r68.receipt(spec,"f"*64,"1"*64),
            dict(zip(r68.ROLES,("2"*64,"3"*64,"4"*64))))
        evidence={"record":record,"receipt_sha256":r59.sha(r59.canonical(record))}
        raw=r59.pack(head,files,evidence)
        _,actual,proof=r.bundle_parts(raw,head,r.sha(raw))
        self.assertEqual((actual,proof),(files,evidence))
        with self.assertRaisesRegex(r.Blocked,"R69_BUNDLE_PIN"):
            r.bundle_parts(raw,head,"0"*64)
        bad=r.parse(raw,r.MAX);bad["files"][r.R59]=r.b64(files[r.R59]+b"\n")
        raw2=r.canonical(bad)
        with self.assertRaisesRegex(r.Blocked,"R69_R59_PIN"):
            r.bundle_parts(raw2,head,r.sha(raw2))
        legacy={"version":1,"source_head":head,"restore_head":r68.PROTECTED,
                "cipher_sha256":"a"*64,"frame_sha256":"b"*64,"reference_sha256":"c"*64,
                "bundle_sha256":"d"*64,"verified_utc":"2026-12-07T18:00:00+00:00",
                "result":"E6_EXTERNAL_ARCHIVE_RESTORE_VERIFIED_NOT_PROMOTED"}
        old=r59.pack(head,files,{"record":legacy,"receipt_sha256":r59.sha(r59.canonical(legacy))})
        with self.assertRaisesRegex(r.Blocked,"R69_R68_REQUIRED"):r.bundle_parts(old,head,r.sha(old))

    def test_no_apply_entrypoint(self):
        with patch.object(r,"native") as native,patch.object(r,"remote") as remote:
            for mode in ("--native-apply","--remote-apply","--promote","--start","--rollback"):
                with self.assertRaisesRegex(r.Blocked,"R69_REVIEW_ONLY"):r.main([mode])
            native.assert_not_called();remote.assert_not_called()
        p=subprocess.run([sys.executable,"-B",r.__file__,"--native-apply"],capture_output=True)
        self.assertNotEqual(p.returncode,0);self.assertIn(b"R69_REVIEW_ONLY",p.stderr)

if __name__=="__main__":unittest.main()
