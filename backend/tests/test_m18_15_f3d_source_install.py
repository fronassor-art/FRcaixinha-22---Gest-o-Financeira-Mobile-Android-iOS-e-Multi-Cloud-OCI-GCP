import os
import ctypes
import json
import sys
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3d_source_install as f

def native_fixture_attributes(root,path):
    # Test-only adapter. Never imported by the installer or OCI supervisor.
    # Android app-private files may have a mandatory SELinux label.
    # Read actual attributes via libc, reject every other name; no writes.
    if not path.is_relative_to(root) or path.resolve(strict=True)!=path:
        raise f.r8.Blocked("F3D_FIXTURE_SCOPE")
    fn=ctypes.CDLL(None,use_errno=True).llistxattr
    fn.argtypes=[ctypes.c_char_p,ctypes.c_void_p,ctypes.c_size_t]
    fn.restype=ctypes.c_ssize_t
    raw=os.fsencode(path)
    n=fn(raw,None,0)
    if not 0<=n<=65536:raise f.r8.Blocked("F3D_FIXTURE_XATTR_READ")
    if n==0:return []
    buf=ctypes.create_string_buffer(n)
    got=fn(raw,buf,n)
    if got!=n or not buf.raw.endswith(b"\0"):
        raise f.r8.Blocked("F3D_FIXTURE_XATTR_DRIFT")
    return fixture_names(buf.raw[:-1].split(b"\0"))

def fixture_names(names):
    return [os.fsdecode(v) for v in names if v!=b"security.selinux"]

class SourceInstall(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve()
        if not callable(getattr(os,"listxattr",None)):
            # Restrict the alternative to the disposable fixture. Production
            # extended_attributes still blocks if its API is unavailable.
            adapter=patch.object(f,"extended_attributes",side_effect=lambda path:native_fixture_attributes(self.root,path))
            adapter.start();self.addCleanup(adapter.stop)
            print("F3D_TEST_FIXTURE_XATTR=LIBC_SELINUX_LABEL_ONLY",flush=True)
        self.base=self.root/"current"
        (self.base/"backend/app/routers").mkdir(parents=True)
        self.j=self.root/"journal.json"
        self.old={n:f.r8.blob(("old:"+n).encode()) for n in f.SCOPE-{f.NEW}}
        self.old["backend/app/main.py"]=f.r8.blob(b"untouched")
        self.payload={n:("new:"+n).encode() for n in f.SCOPE}
        self.new=dict(self.old,**{n:f.r8.blob(v) for n,v in self.payload.items()})
        for n in self.old:
            p=self.base/n;p.write_bytes(b"untouched" if n.endswith("/main.py") else ("old:"+n).encode())
            p.chmod(0o440);os.utime(p,ns=(1234567890000000000,1234567890000000000))
        self.tx=f.SourceTransaction(self.base,self.j,self.old,self.new,self.payload,os.getuid(),os.getgid(),os.getgid())
    def old_ok(self):
        f.trial.verify_files(self.base,self.old)
        for n in f.SCOPE-{f.NEW}:
            self.assertEqual((self.base/n).stat().st_mtime_ns,1234567890000000000)
    def test_install_and_rollback(self):
        self.assertEqual(self.tx.install(),"NEW_SOURCE_VERIFIED_JOURNAL_PRESERVED")
        f.trial.verify_files(self.base,self.new)
        self.assertEqual(stat.S_IMODE(self.j.stat().st_mode),0o600)
        self.assertEqual(self.tx.rollback(),"OLD_SOURCE_RESTORED_JOURNAL_PRESERVED")
        self.old_ok();self.assertTrue(self.j.is_file())
    def test_failure_rolls_back(self):
        original=f.atomic
        def fail(path,*args,**kw):
            if path==self.base/f.NEW:raise OSError("synthetic failure")
            return original(path,*args,**kw)
        with patch.object(f,"atomic",side_effect=fail):
            with self.assertRaises(OSError):self.tx.install()
        self.old_ok();self.assertTrue(self.j.is_file())
    def test_partial_interruption_recovery(self):
        rows=self.tx.make_journal()
        n=sorted(f.SCOPE-{f.NEW})[0]
        f.atomic(self.base/n,self.payload[n],os.getuid(),os.getgid(),rows[n]["mode"])
        self.tx.rollback();self.old_ok()
    def test_unexpected_source_blocks(self):
        self.tx.install()
        n=sorted(f.SCOPE-{f.NEW})[0]
        p=self.base/n;p.chmod(0o600);p.write_bytes(b"unknown")
        with self.assertRaises(f.r8.Blocked):self.tx.rollback()
        self.assertEqual(p.read_bytes(),b"unknown")
        self.assertTrue((self.base/f.NEW).exists())
    def test_no_duplicate_install(self):
        self.tx.install()
        raw=self.j.read_bytes()
        with self.assertRaisesRegex(f.r8.Blocked,"F3D_JOURNAL_EXISTS"):self.tx.install()
        self.assertEqual(self.j.read_bytes(),raw)
    def test_bad_payload(self):
        with self.assertRaises(f.r8.Blocked):
            f.SourceTransaction(self.base,self.j,self.old,self.new,{},os.getuid(),os.getgid(),os.getgid())
    def test_journal_tampering(self):
        self.tx.install()
        obj=json.loads(self.j.read_bytes());obj["binding"]="0"*64
        self.j.write_bytes(f.canonical(obj))
        with self.assertRaisesRegex(f.r8.Blocked,"F3D_JOURNAL_BINDING"):self.tx.rollback()
        f.trial.verify_files(self.base,self.new)
    def test_symlink(self):
        p=self.base/f.NEW;p.symlink_to(self.base/"backend/app/main.py")
        with self.assertRaises(f.r8.Blocked):self.tx.install()
        self.assertFalse(self.j.exists())
    def test_untracked_extra_blocks(self):
        (self.base/"backend/app/extra.py").write_bytes(b"unknown")
        with self.assertRaisesRegex(f.r8.Blocked,"F3C_SOURCE_SCOPE"):self.tx.install()
        self.assertFalse(self.j.exists())
    def historical_payload(self):
        # F3D reviews the immutable F3C candidate, not the evolving app.
        root=Path(__file__).resolve().parents[2]
        revision="bdbf9a0f0b9fb768cd96dc32d98e6dcc3ba83e98"
        _,new=f.pins()
        payload={n:subprocess.check_output(
            ["git","-C",str(root),"show",revision+":"+n],timeout=30)
            for n in sorted(f.SCOPE)}
        for n,value in payload.items():
            self.assertEqual(f.r8.blob(value),new[n],n)
        return payload
    def test_exact_candidate(self):
        old,new=f.pins()
        payload=self.historical_payload()
        self.assertEqual(f.oracle_plan(payload)["new_manifest"],259)
        self.assertEqual(len(old),258)
        self.assertEqual(f.oracle_plan(payload)["apply"],"NOT_AUTHORIZED")
    def test_historical_candidate_tampering_blocks(self):
        payload=self.historical_payload()
        for n in sorted(payload):
            with self.subTest(path=n):
                altered=dict(payload)
                altered[n]+=b"\n# altered fixture\n"
                with self.assertRaisesRegex(f.r8.Blocked,"F3D_PAYLOAD"):
                    f.oracle_plan(altered)
    def test_noreplace_fallback_and_collision(self):
        p=self.root/"candidate";p.write_bytes(b"new")
        dest=self.root/"existing";dest.write_bytes(b"original")
        with patch.object(f.os,"link",None,create=True):
            with self.assertRaises(FileExistsError):f.publish_noreplace(str(p),dest)
            self.assertEqual(dest.read_bytes(),b"original")
            self.assertEqual(p.read_bytes(),b"new")
            dest=self.root/"fresh"
            f.publish_noreplace(str(p),dest)
        self.assertEqual(dest.read_bytes(),b"new")
        self.assertFalse(p.exists())
    def test_nonempty_xattr_blocks(self):
        with patch.object(f,"extended_attributes",return_value=["user.unexpected"]):
            with self.assertRaisesRegex(f.r8.Blocked,"F3D_FILE_CUSTODY"):self.tx.install()
        self.assertFalse(self.j.exists())
    def test_fixture_libc_reader(self):
        self.assertEqual(native_fixture_attributes(self.root,self.base),[])
        self.assertEqual(fixture_names([b"security.selinux",b"user.unexpected"]),["user.unexpected"])
    def test_fixture_reader_rejects_outside(self):
        with self.assertRaisesRegex(f.r8.Blocked,"F3D_FIXTURE_SCOPE"):
            native_fixture_attributes(self.root,self.root.parent)

class OperationalCustody(unittest.TestCase):
    def test_missing_api_blocks(self):
        with patch.object(f.os,"listxattr",None,create=True):
            with self.assertRaisesRegex(f.r8.Blocked,"F3D_XATTR_API_UNAVAILABLE"):
                f.extended_attributes(Path("/not-read"))
    def test_real_operational_labels_not_ignored(self):
        with patch.object(f.os,"listxattr",return_value=["security.selinux"],create=True):
            self.assertEqual(f.extended_attributes(Path("/not-read")),["security.selinux"])
if __name__=="__main__":unittest.main()
