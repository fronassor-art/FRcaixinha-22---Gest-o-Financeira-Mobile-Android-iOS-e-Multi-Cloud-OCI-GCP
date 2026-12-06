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
class Trial(unittest.TestCase):
    def test_exact_delta(self):
        self.assertEqual(set(f.delta()),{"backend/app/database.py","backend/app/dependencies.py","backend/app/routers/auth.py","backend/app/runtime_role_boundary.py"})
        self.assertEqual(len(f.expected()),259)
        f.verify_files(Path(__file__).resolve().parents[2],f.expected())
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
        pins=f.expected();pins["backend/app/database.py"]="0"*40
        with self.assertRaises(f.r8.Blocked):f.verify_files(Path(__file__).resolve().parents[2],pins)
    def test_native_actual_checkout(self):
        root=Path(__file__).resolve().parents[2]
        head=subprocess.check_output(["git","-C",str(root),"rev-parse","HEAD"],text=True).strip()
        f.verify_checkout(root,head,shutil.which("git"),f.expected())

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
