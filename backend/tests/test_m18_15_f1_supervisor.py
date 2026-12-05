import hashlib
import importlib.util
import json
from pathlib import Path
import struct
import stat
from types import SimpleNamespace
import tempfile
import unittest

spec=importlib.util.spec_from_file_location("f1",Path(__file__).resolve().parents[1]/"scripts/frfinance_m18_15_f1_supervisor.py")
m=importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
SHA="a"*64
RECORD=f"Package: caddy\nVersion: 2.6.2-1\nArchitecture: arm64\nSHA256: {SHA}\nSize: 123\n"


class SupervisorTests(unittest.TestCase):
    def test_oracle_parent_custody(self):
        good=SimpleNamespace(st_mode=stat.S_IFDIR|0o755,st_uid=0)
        bad=SimpleNamespace(st_mode=stat.S_IFDIR|0o775,st_uid=0)
        m.enforce_parent_custody(Path("/test"),good,False)
        with self.assertRaises(RuntimeError):
            m.enforce_parent_custody(Path("/test"),bad,False)

    def test_ci_parent_snapshot_boundary(self):
        bad=SimpleNamespace(st_mode=stat.S_IFDIR|0o775,st_uid=1001)
        m.enforce_parent_custody(Path("/test"),bad,True)
        with self.assertRaises(RuntimeError):
            m.enforce_parent_custody(Path("/test"),SimpleNamespace(st_mode=stat.S_IFLNK|0o777,st_uid=0),True)

    def test_oracle_keyring_writable_rejected(self):
        writable=SimpleNamespace(st_mode=stat.S_IFREG|0o666,st_uid=0)
        with self.assertRaises(RuntimeError):
            m.enforce_keyring_source(writable,False,"CUSTODY")
        m.enforce_keyring_source(SimpleNamespace(st_mode=stat.S_IFREG|0o644,st_uid=0),False,"CUSTODY")

    def test_ci_untrusted_source_limits(self):
        m.enforce_keyring_source(SimpleNamespace(st_mode=stat.S_IFREG|0o666,st_uid=0),True,"CUSTODY")
        for mode,uid in ((stat.S_IFREG|0o644,1001),(stat.S_IFLNK|0o777,0),(stat.S_IFIFO|0o644,0)):
            with self.assertRaises(RuntimeError):
                m.enforce_keyring_source(SimpleNamespace(st_mode=mode,st_uid=uid),True,"CUSTODY")

    def test_primary_key_pin(self):
        f=m.ARCHIVE_FINGERPRINT
        m.verify_public_key_identity("pub:::::::::\nfpr:::::::::"+f+":\n")
        with self.assertRaises(RuntimeError):
            m.verify_public_key_identity("pub:::::::::\nfpr:::::::::"+"B"*40+":\nsub:::::::::\nfpr:::::::::"+f+":\n")

    def test_key_listing_secret_or_missing_rejected(self):
        for listing in ("", "pub:::::::::\n", "sec:::::::::\nfpr:::::::::"+m.ARCHIVE_FINGERPRINT+":\n"):
            with self.assertRaises(RuntimeError):
                m.verify_public_key_identity(listing)

    def test_signature_primary(self):
        f=m.ARCHIVE_FINGERPRINT
        m.verify_signature_status(f"[GNUPG:] VALIDSIG {f} 2026-12-05 123 0 4 0 1 8 01 {f}\n")

    def test_signature_missing_or_unexpected(self):
        for raw in ("", "[GNUPG:] GOODSIG 123 anything", "[GNUPG:] VALIDSIG "+"a"*40+" 2026-12-05 123 0 4 0 1 8 01 "+"a"*40):
            with self.assertRaises(RuntimeError):
                m.verify_signature_status(raw)

    def test_metadata(self):
        self.assertEqual(m.package_record(RECORD,"2.6.2-1","arm64"),(SHA,123))

    def test_wrong_arch(self):
        with self.assertRaises(RuntimeError):
            m.package_record(RECORD,"2.6.2-1","amd64")

    def test_wrong_version(self):
        with self.assertRaises(RuntimeError):
            m.package_record(RECORD,"2.6.3","arm64")

    def test_conflict(self):
        with self.assertRaises(RuntimeError):
            m.package_record(RECORD+"\n"+RECORD.replace(SHA,"b"*64),"2.6.2-1","arm64")

    def test_invalid_digest(self):
        with self.assertRaises(RuntimeError):
            m.package_record(RECORD.replace(SHA,"invalid"),"2.6.2-1","arm64")

    def test_duplicate_field(self):
        with self.assertRaises(RuntimeError):
            m.package_record(RECORD+"Size: 1\n","2.6.2-1","arm64")

    def test_integrity(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"p"
            p.write_bytes(b"abc")
            m.verify_package(p,hashlib.sha256(b"abc").hexdigest(),3)
            with self.assertRaises(RuntimeError):
                m.verify_package(p,"0"*64,3)
            with self.assertRaises(RuntimeError):
                m.verify_package(p,hashlib.sha256(b"abc").hexdigest(),4)

    def test_symlink(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"p"
            p.write_bytes(b"abc")
            q=Path(d)/"q"
            q.symlink_to(p)
            with self.assertRaises(RuntimeError):
                m.verify_package(q,hashlib.sha256(b"abc").hexdigest(),3)

    def test_copy_download(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"p"
            p.write_bytes(b"abc")
            q=Path(d)/"q"
            m.copy_download(p,q,3)
            self.assertEqual(q.read_bytes(),b"abc")
            self.assertEqual(q.stat().st_mode & 0o777,0o600)
            with self.assertRaises(FileExistsError):
                m.copy_download(p,q,3)
            with self.assertRaises(RuntimeError):
                m.copy_download(p,Path(d)/"wrong",2)

    def test_copy_symlink(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"p"
            p.write_bytes(b"abc")
            q=Path(d)/"q"
            q.symlink_to(p)
            with self.assertRaises(OSError):
                m.copy_download(q,Path(d)/"dest",3)

    def test_elf(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"bin"
            h=bytearray(64)
            h[:6]=b"\x7fELF\x02\x01"
            struct.pack_into("<H",h,18,183)
            p.write_bytes(h)
            p.chmod(0o755)
            m.verify_elf(p,"arm64")
            with self.assertRaises(RuntimeError):
                m.verify_elf(p,"amd64")
            p.chmod(0o777)
            with self.assertRaises(RuntimeError):
                m.verify_elf(p,"arm64")

    def test_loopback(self):
        m.links_only_loopback(json.dumps([{"ifname":"lo","flags":["UP"]}]))

    def test_extra_interface(self):
        with self.assertRaises(RuntimeError):
            m.links_only_loopback(json.dumps([{"ifname":"lo","flags":["UP"]},{"ifname":"eth0"}]))

    def test_loopback_down(self):
        with self.assertRaises(RuntimeError):
            m.links_only_loopback(json.dumps([{"ifname":"lo","flags":[]}]))

    def test_command_failure(self):
        with self.assertRaises(RuntimeError):
            m.command(["/bin/false"])

    def test_timeout(self):
        with self.assertRaises(m.subprocess.TimeoutExpired):
            m.command(["/bin/sleep","5"],limit=.1)


if __name__=="__main__":
    unittest.main()
