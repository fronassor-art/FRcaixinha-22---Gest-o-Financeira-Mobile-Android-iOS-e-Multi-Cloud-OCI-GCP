import contextlib
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3b_backup_review as m

class Review(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)/m.BUNDLE
        self.root.mkdir(mode=0o700)
        self.files={"database.dump.age":m.AGE_HEADER+b"db fixture",
                    "globals.sql.age":m.AGE_HEADER+b"globals fixture",
                    "inventory.txt":b"synthetic metadata"}
        self.pins={k:(len(v),m.digest(v)) for k,v in self.files.items() if k.endswith(".age")}
        self.pin_patch=patch.object(m,"PINS",self.pins)
        self.pin_patch.start();self.addCleanup(self.pin_patch.stop)
        self.write()
    def write(self):
        for k,v in self.files.items():
            p=self.root/k;p.write_bytes(v);p.chmod(0o600)
        p=self.root/"SHA256SUMS";p.write_text("".join(m.digest(v)+"  "+k+"\n" for k,v in self.files.items()))
        p.chmod(0o600)
    def test_manifest_positive(self):
        self.assertEqual(set(m.parse_manifest((self.root/"SHA256SUMS").read_bytes())),set(m.NAMES))
    def test_manifest_duplicate(self):
        raw=(self.root/"SHA256SUMS").read_bytes()
        with self.assertRaises(m.Blocked):m.parse_manifest(raw+raw)
    def test_manifest_path(self):
        for bad in (b"../database.dump.age",b"/database.dump.age",b"other.dump.age"):
            with self.assertRaises(m.Blocked):
                m.parse_manifest(b"0"*64+b"  "+bad+b"\n")
    def test_manifest_missing(self):
        with self.assertRaises(m.Blocked):m.parse_manifest(b"0"*64+b"  inventory.txt\n")
    def test_manifest_nonascii(self):
        with self.assertRaises(m.Blocked):m.parse_manifest(b"\xff")
    def test_real_file_custody(self):
        fd=os.open(self.root,os.O_RDONLY|os.O_DIRECTORY)
        try:
            self.assertEqual(m.read_pinned_dir(fd,"database.dump.age",os.geteuid())[0],self.files["database.dump.age"])
            (self.root/"database.dump.age").chmod(0o644)
            with self.assertRaises(m.Blocked):m.read_pinned_dir(fd,"database.dump.age",os.geteuid())
        finally:os.close(fd)
    def test_symlink(self):
        p=self.root/"database.dump.age";p.unlink();p.symlink_to(self.root/"globals.sql.age")
        fd=os.open(self.root,os.O_RDONLY|os.O_DIRECTORY)
        try:
            with self.assertRaises(OSError):m.read_pinned_dir(fd,p.name,os.geteuid())
        finally:os.close(fd)
    def test_hardlink(self):
        p=self.root/"database.dump.age";os.link(p,self.root/"alias")
        fd=os.open(self.root,os.O_RDONLY|os.O_DIRECTORY)
        try:
            with self.assertRaises(m.Blocked):m.read_pinned_dir(fd,p.name,os.geteuid())
        finally:os.close(fd)
    def test_receipt(self):
        r=self.receipt()
        m.validate_receipt(r)
        self.assertEqual(m.compare(r,r),"HISTORICAL_ENCRYPTED_BUNDLE_MATCH_REVIEW_REQUIRED")
    def receipt(self):
        return {"schema":"FR_FINANCE_F3B1_V1","bundle":m.BUNDLE,
                "manifest_sha256":"1"*64,"inventory_sha256":"2"*64,
                "database_sha256":self.pins["database.dump.age"][1],
                "globals_sha256":self.pins["globals.sql.age"][1],
                "result":"HISTORICAL_CIPHERTEXT_PASS_REVIEW_REQUIRED",
                "authority":"TERMUX_UNCHANGED","freshness":"NOT_ATTESTED",
                "semantic_equivalence":"NOT_ATTESTED","deployment":"NOT_AUTHORIZED"}
    def test_receipt_drift(self):
        r=self.receipt()
        with self.assertRaises(m.Blocked):m.compare(r,dict(r,inventory_sha256="3"*64))
    def test_receipt_false_acceptance(self):
        for key,value in (("authority","ORACLE"),("freshness","PASS"),
                          ("semantic_equivalence","PASS"),("deployment","AUTHORIZED"),
                          ("database_sha256","0"*64),("globals_sha256","0"*64)):
            with self.assertRaises(m.Blocked):m.validate_receipt(dict(self.receipt(),**{key:value}))
    def test_receipt_unknown_field(self):
        with self.assertRaises(m.Blocked):m.validate_receipt(dict(self.receipt(),go=True))
    def test_review_no_io(self):
        with patch.object(m,"inspect_bundle") as live,contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(m.main(["--review"]),0)
        live.assert_not_called()
        self.assertIn("F3B1_CUTOVER_AUTHORIZED=NO",out.getvalue())
    def test_no_apply(self):
        for args in ([],["--apply"],["--restore"],["--promote"],["--review","--apply"]):
            with self.assertRaises(m.Blocked):m.main(args)
    def test_cli_exit(self):
        p=subprocess.run([sys.executable,"-I","-B",m.__file__,"--review"],capture_output=True)
        self.assertEqual(p.returncode,0)
        self.assertIn(b"F3B1_PRODUCTION=BLOCKED",p.stdout)
        p=subprocess.run([sys.executable,"-I","-B",m.__file__,"--apply"],capture_output=True)
        self.assertEqual(p.returncode,1)
    def test_anchor_scope(self):
        with self.assertRaises(m.Blocked):
            m.inspect_bundle(self.root,os.geteuid(),self.root/"unrelated")
    def test_anchor_writable_parent(self):
        anchor=Path(self.tmp.name)
        anchor.chmod(0o777)
        try:
            with self.assertRaises(m.Blocked):
                m.inspect_bundle(self.root,os.geteuid(),anchor)
        finally:anchor.chmod(0o700)
    def test_whole_bundle(self):
        # Linux CI workspace under runner home, not /tmp. If this fixture
        # cannot be placed in a protected tree, fail rather than skip.
        with tempfile.TemporaryDirectory(dir=Path.home()) as tmp:
            p=Path(tmp)/m.BUNDLE;p.mkdir(mode=0o700)
            for name in (*m.NAMES,"SHA256SUMS"):
                (p/name).write_bytes((self.root/name).read_bytes());(p/name).chmod(0o600)
            r=m.inspect_bundle(p,os.geteuid(),Path(tmp));m.validate_receipt(r)
            (p/"inventory.txt").write_bytes(b"drift")
            with self.assertRaises(m.Blocked):m.inspect_bundle(p,os.geteuid(),Path(tmp))
            (p/"inventory.txt").write_bytes(self.files["inventory.txt"])
            (p/"extra").write_bytes(b"extra")
            with self.assertRaises(m.Blocked):m.inspect_bundle(p,os.geteuid(),Path(tmp))

if __name__=="__main__":unittest.main()
