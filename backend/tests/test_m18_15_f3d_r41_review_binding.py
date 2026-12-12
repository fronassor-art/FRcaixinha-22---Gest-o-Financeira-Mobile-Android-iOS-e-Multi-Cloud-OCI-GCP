import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3d_source_install as f
import frfinance_m18_15_f3d_r27_supervisor as r27
import frfinance_m18_15_f3d_r41_review_binding as r
from test_m18_15_f3d_source_install import native_fixture_attributes

class Binding(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.root=Path(temp.name).resolve()
        if not callable(getattr(os,"listxattr",None)):
            adapter=patch.object(f,"extended_attributes",
                side_effect=lambda p:native_fixture_attributes(self.root,p))
            adapter.start();self.addCleanup(adapter.stop)
        self.base=self.root/"current"
        (self.base/"backend/app/routers").mkdir(parents=True)
        self.old={n:f.r8.blob(("old:"+n).encode()) for n in f.SCOPE-{f.NEW}}
        self.payload={n:("new:"+n).encode() for n in f.SCOPE}
        self.new=dict(self.old,**{n:f.r8.blob(v) for n,v in self.payload.items()})
        for n in self.old:
            p=self.base/n;p.write_bytes(("old:"+n).encode());p.chmod(0o440)
        self.journal=self.root/"journal"
        self.tx=f.SourceTransaction(self.base,self.journal,self.old,self.new,
            self.payload,os.getuid(),os.getgid(),os.getgid())
        self.lock=self.root/"lock"
        self.head="a"*40;self.bundle="b"*64
        self.obs={"host_sha256":"c"*64,"recovery_sha256":"d"*64,
            "services_offline":True,"database_authority":"TERMUX"}
    def snapshot(self):
        return dict(self.obs)
    def review(self,g,op="install"):
        return r.plan(self.tx,g,self.snapshot,self.head,self.bundle,op)[1]
    def apply(self,g,digest,op="install",approval=None):
        return r.apply_reviewed(self.tx,g,self.snapshot,self.head,self.bundle,
            op,digest,r.authorization(op,digest) if approval is None else approval)
    def unchanged(self):
        f.trial.verify_files(self.base,self.old)
        self.assertFalse(self.journal.exists())
    def test_real_install_and_separately_reviewed_rollback(self):
        with r27.Exclusive(self.lock) as g:
            install=self.review(g)
            result=self.apply(g,install)
            self.assertEqual(result["result"],"NEW_SOURCE_VERIFIED_JOURNAL_PRESERVED")
            f.trial.verify_files(self.base,self.new)
            rollback=self.review(g,"rollback")
            self.assertNotEqual(install,rollback)
            result=self.apply(g,rollback,"rollback")
            self.assertEqual(result["result"],"OLD_SOURCE_RESTORED_JOURNAL_PRESERVED")
            self.assertEqual(result["production"],"BLOCKED")
        f.trial.verify_files(self.base,self.old);self.assertTrue(self.journal.is_file())
    def test_review_no_writes(self):
        with r27.Exclusive(self.lock) as g:
            self.assertEqual(self.review(g),self.review(g))
        self.unchanged()
    def test_wrong_approval(self):
        with r27.Exclusive(self.lock) as g:
            with self.assertRaisesRegex(r.Blocked,"R41_AUTHORIZATION"):
                self.apply(g,self.review(g),approval="wrong")
        self.unchanged()
    def test_host_drift(self):
        with r27.Exclusive(self.lock) as g:
            d=self.review(g);self.obs["host_sha256"]="e"*64
            with self.assertRaisesRegex(r.Blocked,"R41_STALE_REVIEW"):self.apply(g,d)
        self.unchanged()
    def test_recovery_drift(self):
        with r27.Exclusive(self.lock) as g:
            d=self.review(g);self.obs["recovery_sha256"]="e"*64
            with self.assertRaisesRegex(r.Blocked,"R41_STALE_REVIEW"):self.apply(g,d)
        self.unchanged()
    def test_services_not_offline(self):
        with r27.Exclusive(self.lock) as g:
            d=self.review(g);self.obs["services_offline"]=False
            with self.assertRaisesRegex(r.Blocked,"R41_WITNESS_NO_GO"):self.apply(g,d)
        self.unchanged()
    def test_authority_mismatch(self):
        self.obs["database_authority"]="OCI"
        with r27.Exclusive(self.lock) as g:
            with self.assertRaisesRegex(r.Blocked,"R41_WITNESS_NO_GO"):self.review(g)
        self.unchanged()
    def test_head_or_bundle_changed(self):
        with r27.Exclusive(self.lock) as g:
            d=self.review(g)
            self.head="e"*40
            with self.assertRaisesRegex(r.Blocked,"R41_STALE_REVIEW"):self.apply(g,d)
            self.head="a"*40;self.bundle="e"*64
            with self.assertRaisesRegex(r.Blocked,"R41_STALE_REVIEW"):self.apply(g,d)
        self.unchanged()
    def test_rollback_requires_journal(self):
        with r27.Exclusive(self.lock) as g:
            with self.assertRaisesRegex(r.Blocked,"R41_ROLLBACK_JOURNAL_REQUIRED"):
                self.review(g,"rollback")
        self.unchanged()
    def test_install_replay_rejected(self):
        with r27.Exclusive(self.lock) as g:
            d=self.review(g);self.apply(g,d)
            with self.assertRaisesRegex(r.Blocked,"R41_INSTALL_NOT_OLD"):self.apply(g,d)
        f.trial.verify_files(self.base,self.new);self.assertTrue(self.journal.exists())
    def test_rollback_approval_distinct(self):
        with r27.Exclusive(self.lock) as g:
            self.apply(g,self.review(g))
            d=self.review(g,"rollback")
            with self.assertRaisesRegex(r.Blocked,"R41_AUTHORIZATION"):
                self.apply(g,d,"rollback",r.authorization("install",d))
        f.trial.verify_files(self.base,self.new)
    def test_post_write_drift_preserves_journal(self):
        with r27.Exclusive(self.lock) as g:
            d=self.review(g)
            def changed():
                value=dict(self.obs)
                if self.journal.exists():value["host_sha256"]="e"*64
                return value
            with patch.object(self,"snapshot",side_effect=changed):
                with self.assertRaisesRegex(r.Blocked,"R41_HOST_OR_RECOVERY_DRIFT"):
                    self.apply(g,d)
        f.trial.verify_files(self.base,self.new);self.assertTrue(self.journal.exists())
    def test_unknown_source_blocks(self):
        with r27.Exclusive(self.lock) as g:
            d=self.review(g)
            p=self.base/sorted(self.old)[0];p.chmod(0o600);p.write_bytes(b"unknown")
            with self.assertRaises(f.r8.Blocked):self.apply(g,d)
        self.assertFalse(self.journal.exists())
    def test_lock_required(self):
        with self.assertRaisesRegex(r27.Blocked,"R27_LOCK_REQUIRED"):
            self.review(r27.Exclusive(self.lock))
        self.unchanged()
    def test_no_implicit_witness(self):
        self.obs.pop("recovery_sha256")
        with r27.Exclusive(self.lock) as g:
            with self.assertRaisesRegex(r.Blocked,"R41_WITNESS_SCHEMA"):self.review(g)
        self.unchanged()
if __name__=="__main__":unittest.main()
