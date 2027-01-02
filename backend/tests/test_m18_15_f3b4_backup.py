import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3b4_backup as m

HEAD="a"*40
def fixture():
    rows=[{"section":"context","name":"f3b3a_catalog_v1","tables":1,"rls_tables":1,
        "forced_rls_tables":1,"technical_roles":3,"unsupported_relations":0,"other_user_schemas":0,
        "wal_level":"replica","archive_mode":"off","archive_configured":False}]
    rows += [{"section":"catalog","name":n,"count":int(n=="sequences"),"sha256":"0"*64}
        for n in m.cap.CATALOG]
    rows += [{"section":"data","name":"fixture","count":2,"sha256":"1"*64},
        {"section":"sequence","name":"fixture_id_seq","last_value":2,"is_called":True}]
    return b"\n".join(m.cap.canonical(x) for x in rows)+b"\n"

class Backup(unittest.TestCase):
    def test_preserves_dump_acl_owner(self):
        a=m.dump_args(["pg_dump"],m.SOURCE,"00000003-0000001B-1")
        self.assertIn("--snapshot=00000003-0000001B-1",a)
        self.assertFalse(set(a)&{"--no-owner","--no-acl","--enable-row-security","--create"})
    def test_restore_scope(self):
        a=m.restore_args(["pg_restore"])
        self.assertIn("--dbname="+m.CI_DB,a)
        self.assertIn("--single-transaction",a)
        self.assertFalse(set(a)&{"--create","--disable-triggers","--no-owner","--no-acl"})
    def test_snapshot_injection_rejected(self):
        with self.assertRaises(m.Blocked):m.capture_sql("termux","bad';DROP TABLE x")
    def test_snapshot_order(self):
        sql=m.capture_sql("termux","00000003-0000001B-1")
        self.assertIn("READ ONLY;\nSET TRANSACTION SNAPSHOT",sql)
        self.assertTrue(sql.endswith("ROLLBACK;\n"))
        self.assertIn("SET LOCAL row_security=off",sql)
    def test_complete(self):
        self.assertEqual(len(m.parse(fixture())["data"]),1)
    def test_missing_data(self):
        raw=b"\n".join(l for l in fixture().splitlines() if b'"section":"data"' not in l)+b"\n"
        with self.assertRaises(m.Blocked):m.parse(raw)
    def test_missing_sequence(self):
        raw=b"\n".join(l for l in fixture().splitlines() if b'"section":"sequence"' not in l)+b"\n"
        with self.assertRaises(m.Blocked):m.parse(raw)
    def test_row_limit(self):
        raw=fixture().replace(b'"count":2,"name":"fixture"',b'"count":100001,"name":"fixture"')
        with self.assertRaises(m.Blocked):m.parse(raw)
    def test_duplicate(self):
        with self.assertRaises(m.Blocked):m.parse(fixture()+fixture().splitlines()[-1]+b"\n")
    def test_same_count_changed_content(self):
        self.assertEqual(m.compare(fixture(),fixture().replace(b"1"*64,b"2"*64))["data"],1)
    def test_sequence_called_state(self):
        self.assertEqual(m.compare(fixture(),fixture().replace(b'"is_called":true',b'"is_called":false'))["sequences"],1)
    def test_frame_roundtrip(self):
        self.assertEqual(m.unframe(m.frame(HEAD,b"PGDMPtest",fixture()),HEAD),(b"PGDMPtest",fixture()))
    def test_frame_tamper(self):
        f=m.frame(HEAD,b"PGDMPtest",fixture())
        with self.assertRaises(m.Blocked):m.unframe(f[:-1]+b"x",HEAD)
    def test_frame_wrong_head(self):
        with self.assertRaises(m.Blocked):m.unframe(m.frame(HEAD,b"PGDMPtest",fixture()),"b"*40)
    def test_frame_truncation(self):
        with self.assertRaises(m.Blocked):m.unframe(m.frame(HEAD,b"PGDMPtest",fixture())[:30],HEAD)
    def test_bounded_duplex(self):
        rc,out=m.run([sys.executable,"-c","import sys;sys.stdout.buffer.write(sys.stdin.buffer.read())"],payload=b"x"*200000,limit=200000,timeout=5)
        self.assertEqual((rc,out),(0,b"x"*200000))
    def test_early_input_close_success_rejected(self):
        with self.assertRaisesRegex(m.Blocked,"PROCESS_INPUT_CLOSED"):
            m.run([sys.executable,"-c","pass"],payload=b"x"*1000000,limit=16,timeout=5)
    def test_early_input_close_nonzero_reported(self):
        rc,_=m.run([sys.executable,"-c","raise SystemExit(2)"],payload=b"x"*1000000,limit=16,timeout=5)
        self.assertEqual(rc,2)
    def test_toc_only_scope(self):
        with self.assertRaisesRegex(m.Blocked,"TOC_MODE"):
            m.run(["unused"],payload=b"x",toc_only=True)
    def test_plaintext_publication_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaisesRegex(m.Blocked,"AGE_HEADER"):m.persist(Path(d),b"plaintext")
            self.assertEqual(list(Path(d).iterdir()),[])
    def test_bounded_overflow(self):
        with self.assertRaises(m.Blocked):m.run([sys.executable,"-c","print('x'*200000)"],limit=16,timeout=5)
    def test_timeout(self):
        with self.assertRaises(m.Blocked):m.run([sys.executable,"-c","import time;time.sleep(10)"],limit=16,timeout=.1)
    def test_private_publication(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)
            cipher=b"age-encryption.org/v1\nencrypted fixture"
            n=m.persist(path,cipher)
            self.assertEqual((path/n).read_bytes(),cipher)
            self.assertEqual((path/n).stat().st_mode&0o777,0o600)
            self.assertEqual(len(list(path.iterdir())),1)
    def test_collision_no_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);name="F3B4_backup_"+"a"*32+".age";(p/name).write_bytes(b"old")
            with patch.object(m.secrets,"token_hex",return_value="a"*32):
                with self.assertRaises(FileExistsError):m.persist(p,b"age-encryption.org/v1\nnew ciphertext")
            self.assertEqual((p/name).read_bytes(),b"old")
            self.assertEqual(len(list(p.iterdir())),1)
    def test_android_missing_link_publication(self):
        with tempfile.TemporaryDirectory() as d, patch.object(m.os,"link",None):
            p=Path(d);cipher=b"age-encryption.org/v1\nAndroid synthetic ciphertext"
            name=m.persist(p,cipher)
            self.assertEqual((p/name).read_bytes(),cipher)
            self.assertEqual((p/name).stat().st_mode&0o777,0o600)
            self.assertEqual((p/name).stat().st_nlink,1)
            self.assertEqual(list(p.iterdir()),[p/name])
    def test_android_missing_link_collision(self):
        with tempfile.TemporaryDirectory() as d, patch.object(m.os,"link",None):
            p=Path(d);name="F3B4_backup_"+"a"*32+".age";(p/name).write_bytes(b"old")
            with patch.object(m.secrets,"token_hex",return_value="a"*32):
                with self.assertRaises(FileExistsError):
                    m.persist(p,b"age-encryption.org/v1\nnew ciphertext")
            self.assertEqual((p/name).read_bytes(),b"old")
            self.assertEqual(list(p.iterdir()),[p/name])
    def test_android_missing_link_unsupported_libc(self):
        with tempfile.TemporaryDirectory() as d, patch.object(m.os,"link",None), patch("ctypes.CDLL",return_value=object()):
            p=Path(d)
            with self.assertRaisesRegex(m.Blocked,"ATOMIC_NOREPLACE_UNAVAILABLE"):
                m.persist(p,b"age-encryption.org/v1\nnew ciphertext")
            self.assertEqual(list(p.iterdir()),[])
    def test_android_missing_link_symlink_collision(self):
        with tempfile.TemporaryDirectory() as d, patch.object(m.os,"link",None):
            p=Path(d);target=p/"protected";target.write_bytes(b"old")
            name=p/("F3B4_backup_"+"a"*32+".age");name.symlink_to(target)
            with patch.object(m.secrets,"token_hex",return_value="a"*32):
                with self.assertRaises(FileExistsError):
                    m.persist(p,b"age-encryption.org/v1\nnew ciphertext")
            self.assertTrue(name.is_symlink());self.assertEqual(target.read_bytes(),b"old")
            self.assertEqual(set(p.iterdir()),{target,name})
    def test_publication_preflight_native_fallback(self):
        with tempfile.TemporaryDirectory() as d, patch.object(m.os,"link",None):
            p=Path(d);m.publication_preflight(p)
            self.assertEqual(list(p.iterdir()),[])
    def test_publication_preflight_blocks_before_capture(self):
        with tempfile.TemporaryDirectory() as d, patch.object(m.os,"link",None), patch("ctypes.CDLL",return_value=object()):
            p=Path(d)
            with self.assertRaisesRegex(m.Blocked,"ATOMIC_NOREPLACE_UNAVAILABLE"):
                m.publication_preflight(p)
            self.assertEqual(list(p.iterdir()),[])
    def test_ci_guard(self):
        with patch.dict(os.environ,{"GITHUB_ACTIONS":"false"}):
            with self.assertRaises(m.Blocked):m.ci("a"*64,Path("/tmp"),HEAD,"age","age-keygen")
    def test_no_operational_restore_mode(self):
        with self.assertRaises(m.Blocked):m.main(["--oracle-restore"])

if __name__=="__main__":unittest.main()
