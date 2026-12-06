import json
import sys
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
if __name__=="__main__":unittest.main()
