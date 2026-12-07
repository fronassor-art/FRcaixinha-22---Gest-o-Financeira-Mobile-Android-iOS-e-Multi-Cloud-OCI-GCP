import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3b4_r68_delivery as r

class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.files={n:(Path(__file__).resolve().parents[1]/"scripts"/n).read_bytes() for n in r.PINS}
        self.head="d"*40
        self.captures=dict(zip(r.ROLES,(r.REF,r.PROTECTED,"c"*40)))
        self.hashes=dict(zip(r.ROLES,("a"*64,"b"*64,"c"*64)))
        self.raw=r.bundle(self.head,self.files,self.captures,self.hashes)
        self.p=r.spec(self.head,self.captures,self.hashes)
        self.w,self.old=r.wire(self.files)

    def test_real_pinned_bundle(self):
        self.assertEqual(len(self.files),36)
        self.assertEqual(r.decode(self.raw,self.head,r.sha(self.raw)),(self.files,self.p))

    def test_pin_and_capture_drift(self):
        files=dict(self.files);files[r.WIRE]+=b"\n"
        with self.assertRaises(r.Blocked):r.bundle(self.head,files,self.captures,self.hashes)
        with self.assertRaises(r.Blocked):r.bundle(self.head,self.files,{**self.captures,"reference":"d"*40},self.hashes)
        with self.assertRaises(r.Blocked):r.decode(self.raw,"a"*40,r.sha(self.raw))
        with self.assertRaises(r.Blocked):r.decode(self.raw,self.head,"a"*64)
        with self.assertRaises(r.Blocked):r.decode(self.raw+b" ",self.head,r.sha(self.raw+b" "))

    def test_receipt_is_new_schema_and_bound(self):
        raw=r.receipt(self.p,r.sha(self.raw),"e"*64)
        self.assertEqual(r.parse(raw[:-1])["version"],2)
        self.assertNotEqual(raw,r.receipt(self.p,r.sha(self.raw),"f"*64))
        self.assertIn(b"TERMUX_UNCHANGED",raw)
        self.assertNotIn(b"E6_EXTERNAL_ARCHIVE_RESTORE_VERIFIED_NOT_PROMOTED",raw)

    def packets(self,raw):
        with tempfile.TemporaryFile() as source, tempfile.TemporaryFile() as target:
            source.write(raw);source.seek(0)
            r.relay_packets(self.w,source.fileno(),target.fileno())
            target.seek(0);return target.read()

    def test_ciphertext_relay_exact_three(self):
        import hashlib,struct
        def packet(v):
            cipher=b"age-encryption.org/v1\n"+v
            return self.w["REQUEST"]+struct.pack(">I",len(cipher))+hashlib.sha256(cipher).digest()+cipher
        frames=[packet(k.encode()) for k in r.ROLES]
        raw=b"".join(frames)
        self.assertEqual(self.packets(raw),raw)
        for bad in (raw[:-1],raw+b"x",b"".join(frames[:2]),raw[:-1]+b"x"):
            with self.assertRaises((r.Blocked,self.w["Blocked"])):self.packets(bad)

    def test_stage_success_cleanup_and_failure(self):
        for fail in (False,True):
            with tempfile.TemporaryDirectory() as tmp:
                lock=Path(tmp)/"lock"
                fake={"vm_identity":lambda:None,"prior_absent":lambda **kw:None,
                      "custody":lambda *a:None}
                def run(code):
                    self.assertEqual({p.name for p in code.iterdir()},set(self.files))
                    if fail:raise r.Blocked("FAIL")
                    return r.RESULT
                with patch.object(r,"LOCK",lock):
                    if fail:
                        with self.assertRaises(r.Blocked):r.stage(self.files,fake,run)
                    else:self.assertEqual(r.stage(self.files,fake,run),r.RESULT)
                    self.assertFalse(lock.exists())

    def test_existing_lock_is_never_deleted(self):
        with tempfile.TemporaryDirectory() as tmp:
            lock=Path(tmp)/"lock";lock.mkdir()
            with patch.object(r,"LOCK",lock):
                with self.assertRaises(FileExistsError):
                    r.stage(self.files,{"vm_identity":lambda:None,"prior_absent":lambda:None},lambda _:None)
                self.assertTrue(lock.exists())

    def test_ssh_policy_reused(self):
        old=dict(self.old)
        old["custody"]=lambda *a:None
        old["bounded"]=lambda *a,**kw:(0,b"")
        argv=r.ssh_argv(self.w,old,"192.0.2.1",self.files,b"print('fixture')",self.head,r.sha(self.raw))
        for flag in ("StrictHostKeyChecking=yes","IdentitiesOnly=yes","ClearAllForwardings=yes","PasswordAuthentication=no"):
            self.assertIn(flag,argv)
        self.assertIn("ubuntu@192.0.2.1",argv)
        self.assertIn("--remote "+self.head,argv[-1])

    def test_local_record_not_historical_receipt(self):
        raw=r.receipt(self.p,r.sha(self.raw),"e"*64)
        value=r.local_record(raw,self.hashes)
        self.assertEqual(value["remote"]["spec"],self.p)
        self.assertEqual(value["freshness"],"PRE_POST_MATCH_NOT_WRITE_FREEZE")
        self.assertEqual(value["production"],"BLOCKED")
        with self.assertRaises(r.Blocked):r.local_record(raw,{"fresh":"a"*64})
        with self.assertRaises(r.Blocked):r.local_record(raw.replace(b"BLOCKED",b"ACTIVE"),self.hashes)

    def test_fresh_drift_prevents_receipt(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        backup=SimpleNamespace(report=Mock(return_value=b"report"),compare=Mock(side_effect=[{},{"data":["sessions"]}]))
        with self.assertRaisesRegex(r.Blocked,"R68_FRESH_DRIFT"):
            r.check_fresh(backup,["psql"],{},b"expected")
        self.assertEqual(backup.report.call_count,2)

    def test_record_publication_readback(self):
        from types import SimpleNamespace
        def publish(fd,src,dst):
            os.link(src,dst,src_dir_fd=fd,dst_dir_fd=fd);os.unlink(src,dir_fd=fd)
        backup=SimpleNamespace(cap=SimpleNamespace(private_dir=lambda p,u:p.lstat()),publish_noreplace=publish)
        with tempfile.TemporaryDirectory() as root:
            directory=Path(root)
            record=r.local_record(r.receipt(self.p,r.sha(self.raw),"e"*64),self.hashes)
            name,pin=r.persist_record(directory,record,backup)
            raw=(directory/name).read_bytes()
            self.assertEqual(r.sha(raw),pin)
            self.assertEqual(r.parse(raw),record)
            self.assertEqual((directory/name).stat().st_mode & 0o777,0o600)
            self.assertEqual(len(list(directory.iterdir())),1)

if __name__=="__main__":unittest.main()
