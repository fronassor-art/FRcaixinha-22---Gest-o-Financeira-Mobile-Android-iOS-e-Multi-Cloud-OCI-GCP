import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3b4_r23_wal as r

RAW=b"x"*(2**20)
SEG=r.Segment(123,"000000010000000000000001",len(RAW),r.b.sha(RAW))
CIPHER=b"age-encryption.org/v1\n"+b"x"*64

def metadata():
    return dict(scope=True,wal_level="replica",archive_mode="on",archive_timeout_seconds=900,
        wal_segment_bytes=16*1024*1024,archive_visible=True,archive_configured=True,
        recent_archive=True,later_failure=False)

class Wal(unittest.TestCase):
    def test_exact_frame(self):
        self.assertEqual(r.unframe(SEG,r.frame(SEG,RAW)),RAW)
    def test_tamper_and_wrong_scope(self):
        plain=r.frame(SEG,RAW)
        for seg in (replace(SEG,system_id=124),replace(SEG,name="000000010000000000000002"),
                    replace(SEG,size=2**21),replace(SEG,digest="0"*64)):
            with self.assertRaises(r.b.Blocked):r.unframe(seg,plain)
        with self.assertRaises(r.b.Blocked):r.unframe(SEG,plain[:-1]+b"z")
    def test_invalid_names_and_size(self):
        for seg in (replace(SEG,name="../escape"),replace(SEG,name="000000000000000000000001"),
                    replace(SEG,name="000000010000000000001000"),replace(SEG,size=3),
                    replace(SEG,system_id=True)):
            with self.assertRaises(r.b.Blocked):seg.filename()
    def test_chain_across_log(self):
        a=replace(SEG,name="000000010000000000000FFF")
        z=replace(SEG,name="000000010000000100000000")
        self.assertEqual(r.chain([a,z]),2)
    def test_chain_gap_duplicate_order_timeline(self):
        for other in (SEG,replace(SEG,name="000000010000000000000003"),
                      replace(SEG,name="000000020000000000000002"),replace(SEG,system_id=3),
                      replace(SEG,name="000000010000000000000000")):
            with self.assertRaises(r.b.Blocked):r.chain([SEG,other])
    def test_publish_read_collision(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            digest=r.publish(root,SEG,CIPHER)
            self.assertEqual(r.publish(root,SEG,CIPHER),digest)
            self.assertEqual(r.read_cipher(root,SEG,digest),CIPHER)
            with self.assertRaises(r.b.Blocked):r.publish(root,SEG,CIPHER+b"other")
            with self.assertRaises(r.b.Blocked):r.read_cipher(root,SEG,"0"*64)
            self.assertEqual(list(root.iterdir()),[root/SEG.filename()])
    def test_concurrent_distinct_no_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            def attempt(n):
                try:return r.publish(root,SEG,CIPHER+bytes([n]))
                except r.b.Blocked:return None
            with ThreadPoolExecutor(max_workers=4) as pool:
                result=list(pool.map(attempt,range(4)))
            self.assertEqual(sum(v is not None for v in result),1)
            self.assertEqual(len(list(root.iterdir())),1)
    def test_symlink_mode_and_foreign_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);foreign=root/"foreign";foreign.write_bytes(CIPHER)
            target=root/SEG.filename();target.symlink_to(foreign)
            with self.assertRaises(OSError):r.publish(root,SEG,CIPHER)
            self.assertEqual(foreign.read_bytes(),CIPHER)
            target.unlink();r.publish(root,SEG,CIPHER);target.chmod(0o644)
            with self.assertRaises(r.b.Blocked):r.read_cipher(root,SEG,r.b.sha(CIPHER))
    def test_metadata_never_approves(self):
        x=r.assess(json.dumps(metadata()).encode())
        self.assertEqual(x["R23_PRODUCTION"],"BLOCKED")
        self.assertEqual(x["R23_OPERATIONAL_RPO_RTO"],"NOT_ATTESTED")
        self.assertEqual(x["R23_ARCHIVE_TIMEOUT_LE_15_MIN"],"TRUE")
    def test_metadata_incomplete_or_wrong_scope(self):
        for update in (dict(scope=False),dict(archive_visible=1),dict(wal_segment_bytes=3),dict(secret="x")):
            with self.assertRaises(r.b.Blocked):r.assess(json.dumps({**metadata(),**update}).encode())
        x=r.assess(json.dumps({**metadata(),"archive_timeout_seconds":901,"archive_visible":False}).encode())
        self.assertEqual(x["R23_ARCHIVE_TIMEOUT_LE_15_MIN"],"FALSE")
        self.assertEqual(x["R23_ARCHIVE_HANDLER"],"NOT_VISIBLE")
    @unittest.skipUnless(shutil.which("age") and shutil.which("age-keygen"),"age required for real CI test")
    def test_real_age_custody(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);key=root/"key";other=root/"other"
            for p in (key,other):
                subprocess.run(["age-keygen","-o",str(p)],check=True,capture_output=True)
                p.chmod(0o600)
            rec=subprocess.check_output(["age-keygen","-y",str(key)],text=True).strip()
            age=shutil.which("age");env={"PATH":"/usr/bin:/bin","LC_ALL":"C"}
            cipher=r.seal(age,SEG,RAW,rec,env)
            digest=r.publish(root,SEG,cipher)
            self.assertEqual(r.open_sealed(age,SEG,r.read_cipher(root,SEG,digest),key,env),RAW)
            with self.assertRaises(r.b.Blocked):r.open_sealed(age,SEG,cipher,other,env)
            with self.assertRaises(r.b.Blocked):r.open_sealed(age,SEG,cipher[:-1]+bytes([cipher[-1]^1]),key,env)
            with self.assertRaises(r.b.Blocked):r.open_sealed(age,replace(SEG,system_id=321),cipher,key,env)
            print("R23_CI_REAL_AGE_CUSTODY=PASS")
if __name__=="__main__":unittest.main()
