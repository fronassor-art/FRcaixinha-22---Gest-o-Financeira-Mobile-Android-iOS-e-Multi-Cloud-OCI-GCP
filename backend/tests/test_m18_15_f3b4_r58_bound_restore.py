import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3b4_r58_bound_restore as r
import frfinance_m18_15_f3b4_r6 as wire

RECORD={"version":1,"source_head":"a"*40,"restore_head":r.CAPTURE,
        "cipher_sha256":"b"*64,"frame_sha256":"c"*64,"reference_sha256":"d"*64,
        "bundle_sha256":"e"*64,"verified_utc":"2026-12-07T18:00:00+00:00",
        "result":r.RESULT}
class BoundRecovery(unittest.TestCase):
    def test_historical_transport_exact(self):
        root=Path(__file__).resolve().parents[2]
        head=subprocess.check_output(["git","-C",str(root),"rev-parse","HEAD"],text=True).strip()
        files=r.collect(root,head,"git")
        self.assertEqual(len(files),32)
        self.assertEqual(set(files),wire.EXPORT_FILES)
        raw=wire.bundle(r.CAPTURE,files,reconstruct="retained")
        self.assertEqual(wire.decode_bundle(raw,r.CAPTURE,r.sha(raw),reconstruct="retained"),files)
    def test_receipt_roundtrip_and_collision(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            with patch.object(r.secrets,"token_hex",return_value="a"*32):
                name,digest=r.persist(root,RECORD)
                self.assertEqual(r.read_record(root,name,digest),RECORD)
                with self.assertRaises(FileExistsError):r.persist(root,RECORD)
            self.assertEqual(r.read_record(root,name,digest),RECORD)
    def test_receipt_tamper(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve();name,pin=r.persist(root,RECORD)
            with self.assertRaises(r.Blocked):r.read_record(root,name,"f"*64)
            p=root/name;p.write_bytes(p.read_bytes()+b" ")
            with self.assertRaises(r.Blocked):r.read_record(root,name,pin)
    def test_symlink_and_permissions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve();name,pin=r.persist(root,RECORD)
            (root/name).chmod(0o644)
            with self.assertRaises(r.Blocked):r.read_record(root,name,pin)
            (root/name).chmod(0o600)
            alias=root/("F3B4_r58_recovery_"+"f"*32+".json")
            alias.symlink_to(root/name)
            with self.assertRaises(OSError):r.read_record(root,alias.name,pin)
    def test_schema_and_cipher(self):
        raw=b"fixture"
        self.assertEqual(r.verify_cipher(raw,r.sha(raw)),raw)
        with self.assertRaises(r.Blocked):r.verify_cipher(raw+b"x",r.sha(raw))
        for change in ({"restore_head":"f"*40},{"result":"PASS"},
                       {"version":True},{"cipher_sha256":"0"*64},
                       {"production":"READY"},{"verified_utc":"2026-12-07T18:00:00"}):
            with self.assertRaises((r.Blocked,ValueError)):r.validate({**RECORD,**change})
    def test_no_direct_remote_or_apply(self):
        for mode in ("--remote","--native-install","--native-rollback"):
            with self.assertRaises(r.Blocked):r.main([mode,"a"*40])
if __name__=="__main__":unittest.main()
