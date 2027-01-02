import os
from pathlib import Path
import struct
import sys
import threading
import unittest
from unittest.mock import Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3b4_r5 as r
import frfinance_m18_15_f3b4_backup as b

HEAD="a"*40
DELIVERY="b"*40
NONCE="c"*64
RECIPIENT="age1"+"q"*58
CIPHER=b"age-encryption.org/v1\nfixture ciphertext"
class Wire(unittest.TestCase):
    def test_offer(self):
        self.assertEqual(r.parse_offer(r.offer(HEAD,DELIVERY,NONCE,RECIPIENT),HEAD,DELIVERY),(NONCE,RECIPIENT))
    def test_offer_head(self):
        with self.assertRaises(b.Blocked):r.parse_offer(r.offer(HEAD,DELIVERY,NONCE,RECIPIENT),DELIVERY,HEAD)
    def test_offer_extra(self):
        with self.assertRaises(b.Blocked):r.parse_offer(r.offer(HEAD,DELIVERY,NONCE,RECIPIENT)+b"x\n",HEAD,DELIVERY)
    def test_request(self):
        self.assertEqual(r.decode_request(r.request(CIPHER)),(CIPHER,b.sha(CIPHER)))
    def test_digest(self):
        raw=r.request(CIPHER)
        with self.assertRaises(b.Blocked):r.decode_request(raw[:-1]+b"x")
    def test_length(self):
        with self.assertRaises(b.Blocked):r.decode_request(r.request(CIPHER)[:-1])
    def test_plaintext(self):
        with self.assertRaises(b.Blocked):r.request(b"PGDMPfixture")
    def pipe(self,raw):
        fd,writer=os.pipe()
        try:
            os.write(writer,raw);os.close(writer);writer=None
            return r.read_request(fd,1)
        finally:
            os.close(fd)
            if writer is not None:os.close(writer)
    def test_pipe(self):self.assertEqual(self.pipe(r.request(CIPHER)),(CIPHER,b.sha(CIPHER)))
    def test_pipe_extra(self):
        with self.assertRaisesRegex(b.Blocked,"R5_EXTRA_INPUT"):self.pipe(r.request(CIPHER)+b"x")
    def test_pipe_oversize(self):
        with self.assertRaisesRegex(b.Blocked,"R5_REQUEST_LENGTH"):
            self.pipe(r.REQUEST+struct.pack(">I",b.MAX_CIPHER+1)+b"x"*32)
    def test_pipe_truncated(self):
        with self.assertRaisesRegex(b.Blocked,"R5_WIRE_EOF"):self.pipe(r.request(CIPHER)[:-1])
    def test_pipe_timeout(self):
        fd,w=os.pipe()
        try:
            with self.assertRaisesRegex(b.Blocked,"R5_WIRE_TIMEOUT"):r.read_request(fd,.01)
        finally:os.close(fd);os.close(w)
    def test_success_result(self):
        r.require_result(0,("\n".join(r.MARKERS)+"\n").encode())
    def test_result_nonzero(self):
        with self.assertRaises(b.Blocked):r.require_result(1,("\n".join(r.MARKERS)+"\n").encode())
    def test_worker_failure_reason(self):
        with self.assertRaisesRegex(b.Blocked,"R20_RESTORE"):
            r.require_result(1,b"F3B4_R5_WORKER_FAILURE=R20_RESTORE\n",reconstruct="protected")
    def test_worker_failure_does_not_attest_success(self):
        with self.assertRaises(b.Blocked):
            r.require_result(0,b"F3B4_R5_WORKER_FAILURE=R20_RESTORE\n",reconstruct="protected")
    def test_worker_failure_no_raw_text(self):
        with self.assertRaisesRegex(b.Blocked,"R5_WORKER_EXIT"):
            r.require_result(1,b"F3B4_R5_WORKER_FAILURE=private SQL\n",reconstruct="protected")
    def test_result_duplicate(self):
        with self.assertRaises(b.Blocked):r.require_result(0,("\n".join((r.MARKERS[0],)+r.MARKERS)+"\n").encode())
    def test_result_trailing(self):
        with self.assertRaises(b.Blocked):r.require_result(0,("\n".join(r.MARKERS)+"\nextra\n").encode())
    def test_preservation(self):
        helper=Mock()
        helper.r4.verify_r3_manifests.return_value="id"
        helper.f1.host_snapshot.return_value="host"
        helper.r3.protected_bytes.return_value=b"runtime"
        r.preservation(helper,("host","id",b"runtime"))
        helper.source_check.assert_called_once()
        helper.venv_check.assert_called_once()
        with self.assertRaisesRegex(b.Blocked,"R5_HOST_OR_PGDATA_DRIFT"):
            r.preservation(helper,("host","id",b"other"))
    def test_direct_worker_blocked(self):
        with patch.object(r.os,"getpid",return_value=2),self.assertRaises(b.Blocked):
            r.internal_worker(["--namespace-worker",HEAD,"/tmp","net","mount"])
    def test_no_public_mode(self):
        with self.assertRaises(b.Blocked):r.internal_worker(["--oracle-restore"])

if __name__=="__main__":unittest.main()
