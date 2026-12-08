from pathlib import Path
import sys
import unittest
from unittest.mock import Mock,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3b4_r73_oracle_persistent as r

class Mounts(unittest.TestCase):
    def setUp(self):
        self.base=Path("/fixture/pg")
        self.o=self.base/"original";self.c=self.base/"candidate"
    def line(self,path,opts,fs="ext4",tag=""):
        return "10 1 8:1 / "+str(path)+" "+opts+" "+tag+" - "+fs+" /dev/fixture rw\n"
    def good(self):
        return self.line(self.base,"ro,nosuid,nodev,noexec")+self.line(self.o,"ro,nosuid,nodev,noexec")+self.line(self.c,"rw,nosuid,nodev,noexec")
    def test_exact_mounts(self):
        r.check_mounts(self.good(),self.o,self.c)
    def test_reject_original_writable(self):
        with self.assertRaises(RuntimeError):r.check_mounts(self.good().replace("original ro,","original rw,"),self.o,self.c)
    def test_reject_candidate_overlay_or_readonly(self):
        for bad in (self.good().replace("candidate rw,","candidate ro,"),
            self.good().replace("candidate rw,nosuid,nodev,noexec  - ext4","candidate rw,nosuid,nodev,noexec  - overlay")):
            with self.assertRaises(RuntimeError):r.check_mounts(bad,self.o,self.c)
    def test_reject_nested_sibling_duplicate_and_shared(self):
        for bad in (self.good()+self.line(self.c/"pg_wal","rw,nosuid,nodev,noexec"),
            self.good()+self.line(self.base/"other","rw,nosuid,nodev,noexec"),
            self.good()+self.line(self.c,"rw,nosuid,nodev,noexec"),
            self.good().replace("  - ext4"," shared:1 - ext4")):
            with self.assertRaises(RuntimeError):r.check_mounts(bad,self.o,self.c)
    def test_config_readonly(self):
        p=Path("/fixture/config")
        r.check_mounts(self.good()+self.line(p,"ro,nosuid,nodev"),self.o,self.c,(p,))
        with self.assertRaises(RuntimeError):
            r.check_mounts(self.good()+self.line(p,"rw,nosuid,nodev"),self.o,self.c,(p,))
    def test_protected_submount_rejected(self):
        p=Path("/fixture/config")
        with self.assertRaises(RuntimeError):
            r.check_mounts(self.good()+self.line(p,"ro,nosuid,nodev")+self.line(p/"nested","rw,nosuid,nodev"),self.o,self.c,(p,))
    def test_dependency_pins_consistent(self):
        pins={}
        for scope in (r.transport.PINS,r.r59.PINS,r.EXTRA_PINS):
            for name,pin in scope.items():
                self.assertIn(pins.get(name,pin),(pin,))
                pins[name]=pin
        self.assertIn(r.core.review.SELF,pins)
        self.assertIn(r.core.__file__.split("/")[-1],pins)
    def test_exact_worker_response(self):
        with patch.object(r,"read",return_value=b"READY\n"):
            r.expect(0,b"READY",1)
        with patch.object(r,"read",return_value=b"WRONG\n"):
            with self.assertRaisesRegex(r.Blocked,"R73_WORKER_RESPONSE"):r.expect(0,b"READY",1)
    def test_no_public_apply(self):
        import subprocess
        p=subprocess.run([sys.executable,"-B",r.__file__,"--apply"],capture_output=True)
        self.assertNotEqual(p.returncode,0);self.assertIn(b"R73_NO_PUBLIC_APPLY",p.stderr)
    def test_no_allocation_without_approval(self):
        state=Mock()
        reviewed={"r68_frames":{}}
        with patch.object(r.delivery,"prior_absent"),patch.object(r.tempfile,"mkdtemp") as tmp:
            with self.assertRaisesRegex(r.Blocked,"R73_APPROVAL"):
                r.execute_locked({},"a"*64,"wrong",reviewed,state,{},{"frame_sha256":{}})
            tmp.assert_not_called()
if __name__=="__main__":unittest.main()
