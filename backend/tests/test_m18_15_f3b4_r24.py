import os
from pathlib import Path
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3b4_r24 as r
RAW=b"a"*(2**20)
SEG=r.r.Segment(123,"000000010000000000000001",len(RAW),r.b.sha(RAW))
KEY=b"k"*32
CIPHER=b"age-encryption.org/v1\n"+b"x"*64
REC="age1"+"q"*58

class Archive(unittest.TestCase):
    def test_bound_envelope(self):
        raw=r.encode(SEG,CIPHER,KEY,REC)
        self.assertEqual(r.decode(raw,KEY,123,SEG.name,SEG.size),(SEG,CIPHER,REC))
    def test_tamper_wrong_key_and_scope(self):
        raw=r.encode(SEG,CIPHER,KEY,REC)
        for args in ((raw[:-1]+bytes([raw[-1]^1]),KEY,123,SEG.name,SEG.size),
                     (raw,b"z"*32,123,SEG.name,SEG.size),(raw,KEY,124,SEG.name,SEG.size),
                     (raw,KEY,123,"000000010000000000000002",SEG.size),
                     (raw,KEY,123,SEG.name,2**21)):
            with self.assertRaises(r.b.Blocked):r.decode(*args)
    def test_replay_does_not_reencrypt(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(r.r,"seal",return_value=CIPHER) as seal:
            p=Path(tmp)
            self.assertEqual(r.store(p,SEG,RAW,REC,KEY,"age",{}),"PUBLISHED")
            self.assertEqual(r.store(p,SEG,RAW,REC,KEY,"age",{}),"REPLAY_VERIFIED")
            seal.assert_called_once()
            with self.assertRaises(r.b.Blocked):r.store(p,SEG,RAW,"age1"+"p"*58,KEY,"age",{})
            changed=b"b"*len(RAW)
            with self.assertRaises(r.b.Blocked):r.store(p,replace(SEG,digest=r.b.sha(changed)),changed,REC,KEY,"age",{})
            self.assertEqual(r.load(p,123,SEG.name,SEG.size,KEY),(SEG,CIPHER,REC))
    def test_concurrent_replay(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(r.r,"seal",return_value=CIPHER) as seal:
            with ThreadPoolExecutor(max_workers=4) as pool:
                result=list(pool.map(lambda _:r.store(Path(tmp),SEG,RAW,REC,KEY,"age",{}),range(4)))
            self.assertEqual(result.count("PUBLISHED"),1)
            self.assertEqual(result.count("REPLAY_VERIFIED"),3)
            seal.assert_called_once()
    def test_missing_corrupt_and_symlink(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(r.r,"seal",return_value=CIPHER):
            p=Path(tmp)
            with self.assertRaises(FileNotFoundError):r.load(p,123,SEG.name,SEG.size,KEY)
            r.store(p,SEG,RAW,REC,KEY,"age",{})
            dest=p/r.name(SEG);raw=dest.read_bytes();dest.write_bytes(raw[:-1]+bytes([raw[-1]^1]))
            with self.assertRaises(r.b.Blocked):r.store(p,SEG,RAW,REC,KEY,"age",{})
            self.assertNotEqual(dest.read_bytes(),raw)
            dest.unlink();foreign=p/"foreign";foreign.write_bytes(raw);dest.symlink_to(foreign)
            with self.assertRaises(OSError):r.store(p,SEG,RAW,REC,KEY,"age",{})
            self.assertEqual(foreign.read_bytes(),raw)
    def test_failed_cipher_no_publication(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(r.r,"seal",side_effect=r.b.Blocked("CI")):
            with self.assertRaises(r.b.Blocked):r.store(Path(tmp),SEG,RAW,REC,KEY,"age",{})
            self.assertEqual(list(Path(tmp).iterdir()),[])
    def test_no_operational_cli(self):
        with self.assertRaises(r.b.Blocked):r.ci_root("/tmp/other")
if __name__=="__main__":unittest.main()
