import os
import json
import sys
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3d_source_install as f

class SourceInstall(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve()
        self.base=self.root/"current"
        (self.base/"backend/app/routers").mkdir(parents=True)
        self.j=self.root/"journal.json"
        self.old={n:f.r8.blob(("old:"+n).encode()) for n in f.SCOPE-{f.NEW}}
        self.old["backend/app/main.py"]=f.r8.blob(b"untouched")
        self.payload={n:("new:"+n).encode() for n in f.SCOPE}
        self.new=dict(self.old,**{n:f.r8.blob(v) for n,v in self.payload.items()})
        for n in self.old:
            p=self.base/n;p.write_bytes(b"untouched" if n.endswith("/main.py") else ("old:"+n).encode())
            p.chmod(0o440);os.utime(p,ns=(1234567890000000000,1234567890000000000))
        self.tx=f.SourceTransaction(self.base,self.j,self.old,self.new,self.payload,os.getuid(),os.getgid(),os.getgid())
    def old_ok(self):
        f.trial.verify_files(self.base,self.old)
        for n in f.SCOPE-{f.NEW}:
            self.assertEqual((self.base/n).stat().st_mtime_ns,1234567890000000000)
    def test_install_and_rollback(self):
        self.assertEqual(self.tx.install(),"NEW_SOURCE_VERIFIED_JOURNAL_PRESERVED")
        f.trial.verify_files(self.base,self.new)
        self.assertEqual(stat.S_IMODE(self.j.stat().st_mode),0o600)
        self.assertEqual(self.tx.rollback(),"OLD_SOURCE_RESTORED_JOURNAL_PRESERVED")
        self.old_ok();self.assertTrue(self.j.is_file())
    def test_failure_rolls_back(self):
        original=f.atomic
        def fail(path,*args,**kw):
            if path==self.base/f.NEW:raise OSError("synthetic failure")
            return original(path,*args,**kw)
        with patch.object(f,"atomic",side_effect=fail):
            with self.assertRaises(OSError):self.tx.install()
        self.old_ok();self.assertTrue(self.j.is_file())
    def test_partial_interruption_recovery(self):
        rows=self.tx.make_journal()
        n=sorted(f.SCOPE-{f.NEW})[0]
        f.atomic(self.base/n,self.payload[n],os.getuid(),os.getgid(),rows[n]["mode"])
        self.tx.rollback();self.old_ok()
    def test_unexpected_source_blocks(self):
        self.tx.install()
        n=sorted(f.SCOPE-{f.NEW})[0]
        p=self.base/n;p.chmod(0o600);p.write_bytes(b"unknown")
        with self.assertRaises(f.r8.Blocked):self.tx.rollback()
        self.assertEqual(p.read_bytes(),b"unknown")
        self.assertTrue((self.base/f.NEW).exists())
    def test_no_duplicate_install(self):
        self.tx.install()
        raw=self.j.read_bytes()
        with self.assertRaisesRegex(f.r8.Blocked,"F3D_JOURNAL_EXISTS"):self.tx.install()
        self.assertEqual(self.j.read_bytes(),raw)
    def test_bad_payload(self):
        with self.assertRaises(f.r8.Blocked):
            f.SourceTransaction(self.base,self.j,self.old,self.new,{},os.getuid(),os.getgid(),os.getgid())
    def test_journal_tampering(self):
        self.tx.install()
        obj=json.loads(self.j.read_bytes());obj["binding"]="0"*64
        self.j.write_bytes(f.canonical(obj))
        with self.assertRaisesRegex(f.r8.Blocked,"F3D_JOURNAL_BINDING"):self.tx.rollback()
        f.trial.verify_files(self.base,self.new)
    def test_symlink(self):
        p=self.base/f.NEW;p.symlink_to(self.base/"backend/app/main.py")
        with self.assertRaises(f.r8.Blocked):self.tx.install()
        self.assertFalse(self.j.exists())
    def test_untracked_extra_blocks(self):
        (self.base/"backend/app/extra.py").write_bytes(b"unknown")
        with self.assertRaisesRegex(f.r8.Blocked,"F3C_SOURCE_SCOPE"):self.tx.install()
        self.assertFalse(self.j.exists())
    def test_exact_candidate(self):
        old,new=f.pins()
        root=Path(__file__).resolve().parents[2]
        payload={n:(root/n).read_bytes() for n in f.SCOPE}
        self.assertEqual(f.oracle_plan(payload)["new_manifest"],259)
        self.assertEqual(len(old),258)
        self.assertEqual(f.oracle_plan(payload)["apply"],"NOT_AUTHORIZED")
if __name__=="__main__":unittest.main()
