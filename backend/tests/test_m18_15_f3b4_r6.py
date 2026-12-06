import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3b4_r6 as r
import frfinance_m18_15_f3b4_r5 as w
HEAD="a"*40
TARGET="b"*40
NONCE="c"*64
RECIPIENT="age1"+"q"*58
CIPHER=b"age-encryption.org/v1\nfixture"

class Transport(unittest.TestCase):
    def pipe(self,raw,func):
        rd,wr=os.pipe()
        try:
            os.write(wr,raw);os.close(wr);wr=None
            return func(rd)
        finally:
            os.close(rd)
            if wr is not None:os.close(wr)
    def test_bundle(self):
        files={n:b"fixture" for n in r.FILES};raw=r.bundle(HEAD,files)
        self.assertEqual(r.decode_bundle(raw,HEAD,r.sha(raw)),files)
        self.assertEqual(len(files),22)
    def test_bundle_digest(self):
        raw=r.bundle(HEAD,{n:b"fixture" for n in r.FILES})
        with self.assertRaises(r.Blocked):r.decode_bundle(raw,HEAD,"0"*64)
    def test_bundle_head(self):
        raw=r.bundle(HEAD,{n:b"fixture" for n in r.FILES})
        with self.assertRaises(r.Blocked):r.decode_bundle(raw,TARGET,r.sha(raw))
    def test_extra_path(self):
        files={n:b"fixture" for n in r.FILES};files["../x"]=b"x"
        with self.assertRaises(r.Blocked):r.bundle(HEAD,files)
    def test_initial(self):self.assertEqual(self.pipe(r.initial(b"data"),r.read_initial),b"data")
    def test_initial_oversize(self):
        with self.assertRaises(r.Blocked):self.pipe((r.MAX_BUNDLE+1).to_bytes(4,"big"),r.read_initial)
    def test_offer(self):
        o=w.offer(HEAD,TARGET,NONCE,RECIPIENT)
        self.assertEqual(self.pipe(o,lambda fd:r.read_offer(fd,HEAD,TARGET)),(o,NONCE,RECIPIENT))
    def test_offer_wrong_head(self):
        with self.assertRaises(r.Blocked):
            self.pipe(w.offer(HEAD,TARGET,NONCE,RECIPIENT),lambda fd:r.read_offer(fd,TARGET,HEAD))
    def test_packet(self):
        data=w.request(CIPHER);self.assertEqual(self.pipe(data,r.read_packet),data)
    def test_packet_tampered(self):
        with self.assertRaises(r.Blocked):self.pipe(w.request(CIPHER)[:-1]+b"x",r.read_packet)
    def test_packet_trailing(self):
        with self.assertRaises(r.Blocked):self.pipe(w.request(CIPHER)+b"x",r.read_packet)
    def test_packet_truncated(self):
        with self.assertRaises(r.Blocked):self.pipe(w.request(CIPHER)[:-1],r.read_packet)
    def test_packet_oversize(self):
        with self.assertRaises(r.Blocked):
            self.pipe(r.REQUEST+(r.MAX_CIPHER+1).to_bytes(4,"big")+b"x"*32,r.read_packet)
    def test_strict_ssh(self):
        old={"custody":Mock(),"KEY":Path("/key"),"KNOWN":Path("/known"),"bounded":Mock(return_value=(0,b""))}
        argv=r.ssh_argv(old,"192.0.2.10",{r.SELF:b"pass"},HEAD,TARGET,"d"*64)
        for flag in ("StrictHostKeyChecking=yes","PasswordAuthentication=no","ClearAllForwardings=yes","-T"):self.assertIn(flag,argv)
        self.assertEqual(old["custody"].call_count,2)
    def test_unknown_host(self):
        old={"custody":Mock(),"KEY":Path("/key"),"KNOWN":Path("/known"),"bounded":Mock(return_value=(1,b""))}
        with self.assertRaises(r.Blocked):r.ssh_argv(old,"192.0.2.10",{r.SELF:b"pass"},HEAD,TARGET,"d"*64)
    def test_receipt(self):
        with r.process([sys.executable,"-c","import sys;sys.stdout.buffer.write("+repr(r.RECEIPT)+")"]) as p:
            p.stdin.close();self.assertEqual(r.result(p),r.RECEIPT)
    def test_receipt_nonzero(self):
        with r.process([sys.executable,"-c","import sys;sys.stdout.buffer.write("+repr(r.RECEIPT)+");sys.exit(1)"]) as p:
            p.stdin.close()
            with self.assertRaises(r.Blocked):r.result(p)
    def test_receipt_extra(self):
        with r.process([sys.executable,"-c","import sys;sys.stdout.buffer.write("+repr(r.RECEIPT+b"x")+")"]) as p:
            p.stdin.close()
            with self.assertRaises(r.Blocked):r.result(p)
    def test_no_legacy_mode(self):
        with self.assertRaises(r.Blocked):r.main(["--oracle-restore"])
if __name__=="__main__":unittest.main()
