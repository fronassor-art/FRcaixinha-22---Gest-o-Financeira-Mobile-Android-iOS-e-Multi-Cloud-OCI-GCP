import os
from pathlib import Path
import tempfile
import unittest
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import frfinance_m18_15_f3b4_backup as b
import frfinance_m18_15_f3b4_r1 as r
from test_m18_15_f3b4_backup import fixture, HEAD

DELIVERY = "b" * 40
NONCE = "c" * 64
RECIPIENT = "age1" + "q" * 58
CIPHER = b"age-encryption.org/v1\nfixture ciphertext"

class Transfer(unittest.TestCase):
    def setUp(self):
        self.plain = b.frame(HEAD, b"PGDMPfixture", fixture())
    def pack(self):
        return r.pack(self.plain, HEAD, DELIVERY, NONCE, RECIPIENT)
    def test_roundtrip(self):
        self.assertEqual(r.unpack(self.pack(), HEAD, DELIVERY, NONCE, RECIPIENT), self.plain)
    def test_wrong_capture(self):
        with self.assertRaises(b.Blocked): r.pack(self.plain, DELIVERY, DELIVERY, NONCE, RECIPIENT)
    def test_wrong_delivery(self):
        with self.assertRaises(b.Blocked): r.unpack(self.pack(), HEAD, HEAD, NONCE, RECIPIENT)
    def test_wrong_challenge(self):
        with self.assertRaises(b.Blocked): r.unpack(self.pack(), HEAD, DELIVERY, "d"*64, RECIPIENT)
    def test_zero_challenge(self):
        with self.assertRaises(b.Blocked): r.pack(self.plain, HEAD, DELIVERY, "0"*64, RECIPIENT)
    def test_wrong_recipient(self):
        with self.assertRaises(b.Blocked): r.unpack(self.pack(), HEAD, DELIVERY, NONCE, "age1"+"p"*58)
    def test_invalid_recipient(self):
        with self.assertRaises(b.Blocked): r.pack(self.plain, HEAD, DELIVERY, NONCE, "--identity")
    def test_truncated(self):
        with self.assertRaises(b.Blocked): r.unpack(self.pack()[:-1], HEAD, DELIVERY, NONCE, RECIPIENT)
    def test_extra(self):
        with self.assertRaises(b.Blocked): r.unpack(self.pack()+b"x", HEAD, DELIVERY, NONCE, RECIPIENT)
    def test_changed_inner_archive(self):
        packet = self.pack()
        with self.assertRaises(b.Blocked): r.unpack(packet[:-1]+b"x", HEAD, DELIVERY, NONCE, RECIPIENT)
    def test_reuse_exact(self):
        self.assertEqual(r.reuse_differences(self.plain, HEAD, fixture()),
                         {"context":0,"catalog":0,"data":0,"sequences":0})
    def test_reuse_data_changed(self):
        self.assertEqual(r.reuse_differences(self.plain, HEAD, fixture().replace(b"1"*64,b"2"*64))["data"],1)
    def test_reuse_sequence_changed(self):
        self.assertEqual(r.reuse_differences(self.plain, HEAD, fixture().replace(b'"is_called":true',b'"is_called":false'))["sequences"],1)
    def test_private_read_and_preserve(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d); name=b.persist(p,CIPHER)
            self.assertEqual(r.private_cipher(p,name),CIPHER)
            self.assertEqual([x.name for x in p.iterdir()],[name])
    def test_reject_historical_name_and_traversal(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ("M17A_20261204T000551Z_cXeE0RwL","../database.dump.age"):
                with self.assertRaises(b.Blocked): r.private_cipher(Path(d),name)
    def test_reject_symlink(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d); name=b.persist(p,CIPHER); link="F3B4_backup_"+"a"*32+".age"
            (p/link).symlink_to(p/name)
            with self.assertRaises(OSError): r.private_cipher(p,link)
    def test_reject_hardlink(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d); name=b.persist(p,CIPHER)
            os.link(p/name,p/"alias")
            with self.assertRaises(b.Blocked): r.private_cipher(p,name)
    def test_reject_public_file(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d); name=b.persist(p,CIPHER); (p/name).chmod(0o644)
            with self.assertRaises(b.Blocked): r.private_cipher(p,name)
    def test_reject_plaintext(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d); name=b.persist(p,CIPHER); (p/name).write_bytes(b"x"*40)
            with self.assertRaises(b.Blocked): r.private_cipher(p,name)

if __name__=="__main__": unittest.main()
