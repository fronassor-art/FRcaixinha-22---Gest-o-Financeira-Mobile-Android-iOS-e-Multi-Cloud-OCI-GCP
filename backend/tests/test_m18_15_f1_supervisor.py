import hashlib
from datetime import datetime, timezone
import importlib.util
import json
from pathlib import Path
import struct
import stat
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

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


class IndexTransportTests(unittest.TestCase):
    def fixture(self, root):
        apt=Path(root);(apt/"lists").mkdir()
        conf=apt/"apt.conf";conf.write_text(f'Dir::State::lists "{apt/"lists"}";\nAcquire::https::Verify-Peer "true";\n')
        return apt,conf,apt/"sources.list",apt/"keyring.gpg"
    def test_fixed_mirrors(self):
        self.assertEqual(m.archive_mirrors("arm64",False),("https://ports.ubuntu.com/ubuntu-ports",))
        self.assertEqual(m.archive_mirrors("amd64",True),("https://security.ubuntu.com/ubuntu","https://archive.ubuntu.com/ubuntu"))
        for arch,ci in (("arm64",True),("amd64",False),("wrong",True)):
            with self.assertRaises(RuntimeError):m.archive_mirrors(arch,ci)
    def test_first_success(self):
        with tempfile.TemporaryDirectory() as t:
            apt,conf,sources,key=self.fixture(t)
            with patch.object(m,"command",return_value="") as call:
                self.assertEqual(m.signed_index_update(apt,conf,sources,key,"amd64",True,{}),apt/"lists")
            self.assertEqual(call.call_count,1)
            self.assertEqual(sources.read_text().count("https://security.ubuntu.com/ubuntu"),3)
            self.assertEqual(sources.read_text().count(m.ARCHIVE_FINGERPRINT),3)
            self.assertIn('Acquire::ForceIPv4 "true";',conf.read_text())
            self.assertIn('Acquire::https::Verify-Peer "true";',conf.read_text())
    def test_timeout_fresh_state(self):
        with tempfile.TemporaryDirectory() as t:
            apt,conf,sources,key=self.fixture(t)
            (apt/"lists"/"partial-index").touch()
            with patch.object(m,"command",side_effect=[m.subprocess.TimeoutExpired("apt-get",120),""]) as call:
                self.assertEqual(m.signed_index_update(apt,conf,sources,key,"amd64",True,{}),apt/"lists-ci-retry")
            self.assertEqual(call.call_count,2)
            self.assertEqual(sources.read_text().count("https://archive.ubuntu.com/ubuntu"),3)
            self.assertIn(str(apt/"lists-ci-retry"),conf.read_text())
            self.assertEqual(list((apt/"lists-ci-retry").iterdir()),[])
            self.assertTrue((apt/"lists"/"partial-index").exists())
    def test_no_retry_on_apt_rejection(self):
        with tempfile.TemporaryDirectory() as t:
            apt,conf,sources,key=self.fixture(t)
            with patch.object(m,"command",side_effect=RuntimeError("COMMAND_FAILED_APT_GET")) as call:
                with self.assertRaises(RuntimeError):m.signed_index_update(apt,conf,sources,key,"amd64",True,{})
            self.assertEqual(call.call_count,1)
            self.assertFalse((apt/"lists-ci-retry").exists())
    def test_two_timeouts_fail(self):
        with tempfile.TemporaryDirectory() as t:
            apt,conf,sources,key=self.fixture(t)
            with patch.object(m,"command",side_effect=m.subprocess.TimeoutExpired("apt-get",120)) as call:
                with self.assertRaises(m.subprocess.TimeoutExpired):m.signed_index_update(apt,conf,sources,key,"amd64",True,{})
            self.assertEqual(call.call_count,2)
    def test_oracle_unchanged(self):
        with tempfile.TemporaryDirectory() as t:
            apt,conf,sources,key=self.fixture(t)
            before=conf.read_bytes()
            with patch.object(m,"command",side_effect=m.subprocess.TimeoutExpired("apt-get",240)) as call:
                with self.assertRaises(m.subprocess.TimeoutExpired):m.signed_index_update(apt,conf,sources,key,"arm64",False,{})
            self.assertEqual(call.call_count,1)
            self.assertEqual(call.call_args.kwargs["limit"],240)
            self.assertEqual(conf.read_bytes(),before)
            self.assertEqual(sources.read_text().count("https://ports.ubuntu.com/ubuntu-ports"),3)


class SignedRunnerInputs(unittest.TestCase):
    def release(self, **changes):
        values={"Origin":"Ubuntu","Suite":"noble-updates","Codename":"noble",
            "Architectures":"amd64 arm64","Components":"main universe",
            "Date":"Fri, 04 Dec 2026 00:00:00 UTC",
            "Valid-Until":"Fri, 11 Dec 2026 00:00:00 UTC",
            "SHA256":"\n "+SHA+" 123 universe/binary-amd64/Packages"}
        values.update(changes)
        return "\n".join(k+": "+v for k,v in values.items())
    def now(self):
        return datetime(2026,12,5,tzinfo=timezone.utc)
    def test_release_auth_scope(self):
        self.assertEqual(m.release_index(self.release(),"noble-updates",self.now()),(SHA,123))
    def test_release_wrong_scope(self):
        for key,value in (("Origin","Other"),("Suite","noble"),("Codename","jammy"),
                          ("Architectures","arm64"),("Components","main")):
            with self.subTest(key=key),self.assertRaises(RuntimeError):
                m.release_index(self.release(**{key:value}),"noble-updates",self.now())
    def test_release_invalid_time(self):
        for key,value in (("Date","Sun, 06 Dec 2026 00:00:00 UTC"),
                          ("Valid-Until","Thu, 03 Dec 2026 00:00:00 UTC")):
            with self.assertRaises(RuntimeError):
                m.release_index(self.release(**{key:value}),"noble-updates",self.now())
    def test_release_hash_must_be_unique(self):
        for val in ("", "\n bad 123 universe/binary-amd64/Packages",
                    "\n "+SHA+" 123 universe/binary-amd64/Packages\n "+SHA+" 123 universe/binary-amd64/Packages"):
            with self.assertRaises(RuntimeError):
                m.release_index(self.release(SHA256=val),"noble-updates",self.now())
    def test_exact_pair(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            release=p/"mirror_dists_noble_InRelease";release.touch()
            index=p/"mirror_dists_noble_universe_binary-amd64_Packages.lz4";index.touch()
            self.assertEqual(m.ci_index_pair(p,"noble"),(release,index))
            (p/"mirror_dists_noble_universe_binary-amd64_Packages.xz").touch()
            with self.assertRaises(RuntimeError):m.ci_index_pair(p,"noble")
    def test_missing_pair(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(RuntimeError):m.ci_index_pair(Path(d),"noble")
    def test_package_selection_and_conflict(self):
        records=[{"2.6.2-9":(SHA,123)},{"2.6.2-10":("b"*64,124)},{}]
        self.assertEqual(m.select_ci_package(records),("2.6.2-10","b"*64,124))
        with self.assertRaises(RuntimeError):
            m.select_ci_package([records[0],{"2.6.2-9":("b"*64,123)}])
    def test_index_parser(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"Packages"
            p.write_text(RECORD.replace("arm64","amd64")+"\nPackage: unrelated\nArchitecture: amd64\n")
            self.assertEqual(m.index_packages(p),{"2.6.2-1":(SHA,123)})
            p.write_text(RECORD.replace("arm64","amd64")+"\n"+RECORD.replace("arm64","amd64").replace(SHA,"b"*64))
            with self.assertRaises(RuntimeError):m.index_packages(p)
    def test_input_symlink(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);(p/"source").write_bytes(b"abc");(p/"alias").symlink_to(p/"source")
            with self.assertRaises(RuntimeError):m.copy_ci_input(p/"alias",p/"out",100)
    def test_ci_gate(self):
        with patch.dict(m.os.environ,{"GITHUB_ACTIONS":"false"}):
            with self.assertRaises(RuntimeError):m.verified_ci_package(Path("/unused"),Path("/unused"))
    def test_oracle_scope(self):
        with self.assertRaises(RuntimeError):m.acquire_oracle_package(Path("/unused"),Path("/unused"),"amd64",True)


if __name__=="__main__":
    unittest.main()
