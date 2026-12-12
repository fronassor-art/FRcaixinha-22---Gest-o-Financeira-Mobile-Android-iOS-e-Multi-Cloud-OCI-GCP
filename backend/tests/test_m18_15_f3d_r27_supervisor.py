import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3d_r27_supervisor as r
import frfinance_m18_15_f3d_source_install as f
from test_m18_15_f3d_source_install import native_fixture_attributes

class Supervisor(unittest.TestCase):
    def setUp(self):
        from unittest.mock import patch
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve()
        if not callable(getattr(os,"listxattr",None)):
            adapter=patch.object(f,"extended_attributes",side_effect=lambda path:native_fixture_attributes(self.root,path))
            adapter.start();self.addCleanup(adapter.stop)
        self.base=self.root/"current";(self.base/"backend/app/routers").mkdir(parents=True)
        self.old={n:f.r8.blob(("old:"+n).encode()) for n in f.SCOPE-{f.NEW}}
        self.payload={n:("new:"+n).encode() for n in f.SCOPE}
        self.new=dict(self.old,**{n:f.r8.blob(v) for n,v in self.payload.items()})
        for n in self.old:
            p=self.base/n;p.write_bytes(("old:"+n).encode());p.chmod(0o440)
        self.journal=self.root/"journal"
        self.tx=f.SourceTransaction(self.base,self.journal,self.old,self.new,self.payload,os.getuid(),os.getgid(),os.getgid())
        self.lock=self.root/"lock"
    def test_review_does_not_write(self):
        with r.Exclusive(self.lock) as g:
            self.assertEqual(r.review(self.tx,g,lambda:"unchanged"),"SOURCE_PREFLIGHT_REVIEW_ONLY")
        self.assertFalse(self.journal.exists());f.trial.verify_files(self.base,self.old)
    def test_actual_fixture_install_and_rollback(self):
        with r.Exclusive(self.lock) as g:
            self.assertEqual(r.install_offline(self.tx,g,lambda:"same"),"NEW_SOURCE_VERIFIED_JOURNAL_PRESERVED")
            f.trial.verify_files(self.base,self.new)
            self.assertEqual(r.rollback_offline(self.tx,g,lambda:"same"),"OLD_SOURCE_RESTORED_JOURNAL_PRESERVED")
        f.trial.verify_files(self.base,self.old);self.assertTrue(self.journal.is_file())
    def test_lock_collision(self):
        with r.Exclusive(self.lock):
            with self.assertRaises(FileExistsError):
                with r.Exclusive(self.lock):self.fail()
            self.assertTrue(self.lock.is_dir())
    def test_no_lock_no_write(self):
        g=r.Exclusive(self.lock)
        with self.assertRaisesRegex(r.Blocked,"R27_LOCK_REQUIRED"):r.install_offline(self.tx,g,lambda:0)
        self.assertFalse(self.journal.exists())
    def test_pre_host_drift_blocks(self):
        with r.Exclusive(self.lock) as g:
            with self.assertRaisesRegex(r.Blocked,"R27_HOST_DRIFT"):
                r.install_offline(self.tx,g,Mock(side_effect=[0,1]))
        self.assertFalse(self.journal.exists());f.trial.verify_files(self.base,self.old)
    def test_post_host_drift_preserves_journal_no_blind_rollback(self):
        with r.Exclusive(self.lock) as g:
            with self.assertRaisesRegex(r.Blocked,"R27_POST_HOST_DRIFT"):
                r.install_offline(self.tx,g,Mock(side_effect=[0,0,1]))
            self.assertTrue(self.journal.exists());f.trial.verify_files(self.base,self.new)
            r.rollback_offline(self.tx,g,lambda:1)
        f.trial.verify_files(self.base,self.old)
    def test_existing_journal_blocks_review(self):
        with r.Exclusive(self.lock) as g:
            r.install_offline(self.tx,g,lambda:0);r.rollback_offline(self.tx,g,lambda:0)
            with self.assertRaisesRegex(r.Blocked,"R27_EXISTING_JOURNAL"):
                r.review(self.tx,g,lambda:0)
    def test_unknown_source_blocks_review(self):
        n=sorted(self.old)[0];p=self.base/n;p.chmod(0o600);p.write_bytes(b"unknown")
        with r.Exclusive(self.lock) as g:
            with self.assertRaises(f.r8.Blocked):r.review(self.tx,g,lambda:0)
        self.assertFalse(self.journal.exists())

class Transport(unittest.TestCase):
    def test_exact_checkout_bundle(self):
        root=Path(__file__).resolve().parents[2]
        head=subprocess.check_output(["git","-C",str(root),"rev-parse","HEAD"]).decode().strip()
        files=r.source(root,head,"git");raw=r.pack(head,files)
        self.assertEqual(r.unpack(raw,head,r.sha(raw)),files)
        with self.assertRaises(r.Blocked):r.unpack(raw,head,"0"*64)
        with self.assertRaises(r.Blocked):r.pack(head,{**files,r.DELIVERY:b"changed"})
        with self.assertRaises(r.Blocked):r.pack(head,{**files,"extra":b"x"})
    def test_exact_receipt_only(self):
        self.assertEqual(r.parse_receipt(0,r.RECEIPT),r.RECEIPT)
        for rc,out in ((1,r.RECEIPT),(0,r.RECEIPT+b"extra"),(0,b"")):
            with self.assertRaises(r.Blocked):r.parse_receipt(rc,out)
    def test_sanitized_failure_never_success(self):
        with self.assertRaisesRegex(r.Blocked,"R27_HOST_BASELINE"):
            r.parse_receipt(1,b"R27_FAILURE=R27_HOST_BASELINE\n")
        with self.assertRaisesRegex(r.Blocked,"R27_REMOTE_RESULT"):
            r.parse_receipt(0,b"R27_FAILURE=R27_HOST_BASELINE\n")
        self.assertEqual(r.safe_reason(ValueError("password=secret")),"R27_REVIEW_FAILED")
    def test_existing_ssh_does_not_touch_network_helper(self):
        delivery=Mock()
        r.prepare_network(delivery,True,lambda _:r.EXISTING_APPROVAL)
        delivery.network_helper.assert_not_called()
        delivery.recover.assert_not_called()
    def test_recovery_requires_distinct_approval(self):
        delivery=Mock()
        for mode,approval in ((True,r.APPROVAL),(False,r.EXISTING_APPROVAL)):
            with self.assertRaisesRegex(r.Blocked,"R27_CONFIRMATION"):
                r.prepare_network(delivery,mode,lambda _:approval)
        delivery.network_helper.assert_not_called()
        delivery.recover.assert_not_called()
        r.prepare_network(delivery,False,lambda _:r.APPROVAL)
        delivery.network_helper.assert_called_once_with()
        delivery.recover.assert_called_once_with(delivery.network_helper.return_value)
    def test_existing_ssh_failure_no_success(self):
        with self.assertRaisesRegex(r.Blocked,"R27_SSH_TRANSPORT_FAILED"):
            r.parse_receipt(255,b"")
    def test_no_apply_or_rollback_cli(self):
        for mode in ("--native-install","--remote-install","--native-rollback"):
            with self.assertRaisesRegex(r.Blocked,"R27_REVIEW_ONLY"):r.main([mode,"a"*40])
if __name__=="__main__":unittest.main()
