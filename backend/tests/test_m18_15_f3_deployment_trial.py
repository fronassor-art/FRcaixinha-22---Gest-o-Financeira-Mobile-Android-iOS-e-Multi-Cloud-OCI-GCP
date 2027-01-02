import json
import sys
import subprocess
import tempfile
import shutil
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3_deployment_trial as f
D=f.d

# CI-only reviewed source delta. Never pass this map to an Oracle supervisor,
# transport, install or recovery receipt. Historical f.expected() stays exact.
R93_PATH = "backend/app/v23_onboarding_execution.py"
R92_BLOB = "d383feb2cd84d86c20c73eaec46a7195f6d8de85"
R93_BLOB = "52922c2ecb6e2a955817bbd5a9c38c802607eb20"
R94_RECEIPT_BLOB = "a61cc03fbb6c5f6288ff104777536bc22f4b631c"
R95_RECEIPT_BLOB = "efbe8a3a05133ebee088119a844a2b6d3214d54a"
R94_MEMBER_PATH = "backend/app/cycle_identity_registration_ci.py"
R92_MEMBER_BLOB = "e280a746a40c1ce04408c52b9809e2d3623ecc37"
R94_MEMBER_BLOB = "d3a67ec82b5c17410bb8735a10e96a7cb69e9216"
R105C230_FINANCIAL_BLOB = "910b2868e5995b1b8ccf03583335b1fbf39cc202"
R105C230_FINANCIAL_ROUTER_BLOB = "a3a40a287e9e2d97f0e28dcfc8004dce0d3dd87d"
FINANCIAL_PATH = "backend/app/financial_integrity.py"
FINANCIAL_ROUTER_PATH = "backend/app/routers/financial_integrity_previews.py"

def current_expected():
    pins = f.expected()
    if pins.get(R93_PATH) != R92_BLOB:
        raise AssertionError("historical source contract changed")
    if pins.get(R94_MEMBER_PATH) != R92_MEMBER_BLOB:
        raise AssertionError("historical member source contract changed")
    return dict(pins, **{R93_PATH: R95_RECEIPT_BLOB, R94_MEMBER_PATH: R94_MEMBER_BLOB,
        FINANCIAL_PATH: R105C230_FINANCIAL_BLOB,
        FINANCIAL_ROUTER_PATH: R105C230_FINANCIAL_ROUTER_BLOB})

class Trial(unittest.TestCase):
    def test_exact_delta(self):
        self.assertEqual(set(f.delta()),{"backend/app/database.py","backend/app/dependencies.py","backend/app/routers/auth.py","backend/app/runtime_role_boundary.py"})
        self.assertEqual(len(f.expected()),259)
        self.assertEqual(len(current_expected()),259)
        f.verify_files(Path(__file__).resolve().parents[2],current_expected())
    def test_r93_historical_scope_stays_blocked_on_current_source(self):
        root=Path(__file__).resolve().parents[2]
        head=subprocess.check_output(["git","-C",str(root),"rev-parse","HEAD"],text=True).strip()
        old,new=f.expected(),current_expected()
        self.assertEqual(set(old),set(new))
        self.assertEqual({n for n in old if old[n]!=new[n]},
            {R93_PATH,R94_MEMBER_PATH,FINANCIAL_PATH,FINANCIAL_ROUTER_PATH})
        previous=dict(old, **{R93_PATH:R93_BLOB})
        with self.assertRaisesRegex(f.r8.Blocked,"F3C_LOCAL_TRACKED_SCOPE"):
            f.verify_checkout(root,head,shutil.which("git"),previous)
        previous94=dict(old, **{R93_PATH:R94_RECEIPT_BLOB,R94_MEMBER_PATH:R94_MEMBER_BLOB})
        with self.assertRaisesRegex(f.r8.Blocked,"F3C_LOCAL_TRACKED_SCOPE"):
            f.verify_checkout(root,head,shutil.which("git"),previous94)
        self.assertEqual(old[R93_PATH],R92_BLOB)
        with self.assertRaisesRegex(f.r8.Blocked,"F3C_SOURCE_BLOB"):
            f.verify_files(root,old)
        with self.assertRaisesRegex(f.r8.Blocked,"F3C_LOCAL_TRACKED_SCOPE"):
            f.verify_checkout(root,head,shutil.which("git"),old)
        f.verify_files(root,new)
        print("R93_CURRENT_SCOPE_VERIFIED_HISTORICAL_DEPLOY_BLOCKED=PASS")
    def test_wire(self):
        raw=D.canonical(f.RESULT)
        self.assertEqual(D.report(D.wire(raw,definitions="deploy"),0,definitions="deploy"),raw)
        self.assertIn(b"22_OF_22_PASS",D.wire(raw,definitions="deploy"))
    def test_cross_mode(self):
        for mode in (True,False,"recovery"):
            with self.assertRaises(D.Blocked):D.report(D.wire(b"x",definitions="deploy"),0,definitions=mode)
    def test_tampered_blob(self):
        files={n:b"x" for n in D.DEPLOY_FILES}
        with self.assertRaises(D.Blocked):D.bundle("a"*40,files,definitions="deploy")
    def test_no_install(self):
        with self.assertRaises(f.r8.Blocked):f.main(["--install"])
    def test_manifest_drift(self):
        pins=current_expected();pins["backend/app/database.py"]="0"*40
        with self.assertRaises(f.r8.Blocked):f.verify_files(Path(__file__).resolve().parents[2],pins)
    def test_native_actual_checkout(self):
        root=Path(__file__).resolve().parents[2]
        head=subprocess.check_output(["git","-C",str(root),"rev-parse","HEAD"],text=True).strip()
        f.verify_checkout(root,head,shutil.which("git"),current_expected())

class LocalScope(unittest.TestCase):
    # Synthetic files only: no production checkout changes, no deletion
    # of operator files, and no second project.
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve()
        self.app=self.root/"backend/app"
        self.app.mkdir(parents=True)
        self.p=self.app/"database.py"
        self.p.write_bytes(b"approved")
        self.name="backend/app/database.py"
        self.pins={self.name:f.r8.blob(b"approved")}
        self.head="a"*40
        self.tree=("100644 blob "+self.pins[self.name]+"\t"+self.name+"\0").encode()
        self.status=b""
        self.current=self.head
    def git(self,argv,**kwargs):
        if argv[3]=="rev-parse":return (self.current+"\n").encode()
        if argv[3]=="status":return self.status
        if argv[3]=="ls-tree":return self.tree
        raise AssertionError("unexpected command")
    def check(self):
        with patch.object(f.subprocess,"check_output",side_effect=self.git):
            f.verify_checkout(self.root,self.head,"git",self.pins)
    def test_untracked_cache_preserved_but_remote_rejects(self):
        cache=self.app/"__pycache__";cache.mkdir()
        extra=cache/"database.cpython-312.pyc";extra.write_bytes(b"untouched")
        self.check()
        self.assertEqual(extra.read_bytes(),b"untouched")
        with self.assertRaisesRegex(f.r8.Blocked,"F3C_SOURCE_SCOPE"):
            f.verify_files(self.root,self.pins)
    def test_extra_tracked_rejected(self):
        self.tree+=("100644 blob "+"b"*40+"\tbackend/app/other.py\0").encode()
        with self.assertRaisesRegex(f.r8.Blocked,"F3C_LOCAL_TRACKED_SCOPE"):self.check()
    def test_missing_tracked_rejected(self):
        self.tree=b""
        with self.assertRaisesRegex(f.r8.Blocked,"F3C_LOCAL_TREE"):self.check()
    def test_tracked_hash_rejected(self):
        self.tree=self.tree.replace(self.pins[self.name].encode(),b"b"*40)
        with self.assertRaisesRegex(f.r8.Blocked,"F3C_LOCAL_TRACKED_SCOPE"):self.check()
    def test_worktree_hash_rejected(self):
        self.p.write_bytes(b"tampered")
        with self.assertRaisesRegex(f.r8.Blocked,"F3C_LOCAL_BLOB"):self.check()
    def test_symlink_rejected(self):
        self.p.unlink()
        target=self.root/"outside";target.write_bytes(b"approved")
        self.p.symlink_to(target)
        with self.assertRaisesRegex(f.r8.Blocked,"F3C_LOCAL_BLOB"):self.check()
    def test_tree_symlink_mode_rejected(self):
        self.tree=self.tree.replace(b"100644",b"120000")
        with self.assertRaisesRegex(f.r8.Blocked,"F3C_LOCAL_TREE_ENTRY"):self.check()
    def test_dirty_tracked_rejected(self):
        self.status=b" M backend/app/database.py\n"
        with self.assertRaisesRegex(f.r8.Blocked,"F3C_LOCAL_HEAD"):self.check()
    def test_head_mismatch_rejected(self):
        self.current="b"*40
        with self.assertRaisesRegex(f.r8.Blocked,"F3C_LOCAL_HEAD"):self.check()
if __name__=="__main__":unittest.main()
