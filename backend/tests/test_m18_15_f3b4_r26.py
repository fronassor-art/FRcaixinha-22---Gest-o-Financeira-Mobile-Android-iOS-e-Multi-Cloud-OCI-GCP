import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3b4_r26 as r

REC="age1"+"q"*58
WAL="000000010000000000000001"
WAL2="000000010000000000000002"
SIZE=16*1024*1024
H="a"*64
def fixture():
    f={"bytes":25,"sha256":H}
    return {"schema":"FRFINANCE_R26_V1","system":123,"target":WAL2,"segment_bytes":SIZE,"recipient":REC,
            "base":dict(f),"pg_manifest":dict(f),"wal":[{"name":WAL,"file":dict(f)},{"name":WAL2,"file":dict(f)}]}
def parse(x):
    return r.parse(r.canonical(x),123,WAL2,SIZE,REC)
def private(path,data):
    path.write_bytes(data);path.chmod(0o600)

class Inventory(unittest.TestCase):
    def test_canonical_scope(self):
        x=fixture();self.assertEqual(parse(x),x)
        with self.assertRaises(r.b.Blocked):r.parse(r.canonical(x)+b" ",123,WAL2,SIZE,REC)
    def test_bad_scope(self):
        for update in (dict(system=124),dict(recipient="age1"+"p"*58),dict(target=WAL),dict(segment_bytes=3)):
            with self.assertRaises(r.b.Blocked):parse({**fixture(),**update})
    def test_gap_duplicate_missing(self):
        for wal in ([WAL,WAL],[WAL2,WAL],[WAL],["000000010000000000000000",WAL2]):
            x=fixture();x["wal"]=[{"name":n,"file":x["base"]} for n in wal]
            with self.assertRaises(r.b.Blocked):parse(x)
    def test_bad_digest_and_size(self):
        for value in ({"bytes":True,"sha256":H},{"bytes":1,"sha256":"x"},{"bytes":r.MAX_BASE+1,"sha256":H}):
            x=fixture();x["base"]=value
            with self.assertRaises(r.b.Blocked):parse(x)
    def test_exact_files_tamper_extra_and_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);vault=root/"vault";vault.mkdir(mode=0o700)
            private(root/r.BASE,b"base")
            x=fixture();x["base"]=r.digest_file(root/r.BASE,r.MAX_BASE)
            for z in x["wal"]:
                path=vault/r.prior.name(r.r.Segment(123,z["name"],SIZE,"0"*64))
                private(path,b"wal");z["file"]=r.digest_file(path,r.prior.LIMIT)
            r.verify_files(root,parse(x))
            extra=vault/"extra";private(extra,b"x")
            with self.assertRaises(r.b.Blocked):r.verify_files(root,x)
            extra.unlink()
            private(root/r.BASE,b"fake")
            with self.assertRaises(r.b.Blocked):r.verify_files(root,x)
            private(root/r.BASE,b"base");path.unlink()
            with self.assertRaises(r.b.Blocked):r.verify_files(root,x)
    def test_no_links_or_public_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);p=root/"x";private(p,b"x");link=root/"link";link.symlink_to(p)
            with self.assertRaises(OSError):r.digest_file(link,100)
            p.chmod(0o644)
            with self.assertRaises(r.b.Blocked):r.digest_file(p,100)
    def test_openssl_context_native_and_linux(self):
        native=r.b.cap.PREFIX
        home=r.b.cap.HOME
        exe,env=r.openssl_context(str(native),home)
        self.assertEqual(exe,native/"bin/openssl")
        self.assertEqual(env,{"PATH":str(native/"bin"),"HOME":str(home),"LC_ALL":"C"})
        exe,env=r.openssl_context(None,Path("/home/ci"))
        self.assertEqual(exe,Path("/usr/bin/openssl"))
        self.assertEqual(env,{"PATH":"/usr/bin:/bin","LC_ALL":"C"})
    def test_openssl_partial_native_context_rejected(self):
        native=r.b.cap.PREFIX
        home=r.b.cap.HOME
        for prefix,user_home in ((None,home),(str(native),Path("/root"))):
            with self.assertRaises(r.b.Blocked):r.openssl_context(prefix,user_home)
        with self.assertRaises(r.b.Blocked):r.checked(["/tmp/openssl","version"])
    def test_real_ed25519(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);key=root/"key";pub=root/"pub";msg=root/"msg";sig=root/"sig"
            def run(*args):r.checked(["openssl",*map(str,args)])
            run("genpkey","-algorithm","ED25519","-out",key)
            run("pkey","-in",key,"-pubout","-out",pub)
            raw=r.canonical(fixture());msg.write_bytes(raw)
            run("pkeyutl","-sign","-inkey",key,"-rawin","-in",msg,"-out",sig)
            public=pub.read_bytes();signature=sig.read_bytes();pin=r.b.sha(public)
            r.verify_signature(raw,signature,public,pin)
            for args in ((raw+b"x",signature,public,pin),(raw,signature,public,"0"*64),
                         (raw,signature[:-1]+bytes([signature[-1]^1]),public,pin)):
                with self.assertRaises(r.b.Blocked):r.verify_signature(*args)
            print("R26_CI_ED25519_PINNED=PASS")
    def test_no_operational_cli(self):
        with self.assertRaises(r.b.Blocked):r.prior.ci_root("/tmp/other")
if __name__=="__main__":unittest.main()
