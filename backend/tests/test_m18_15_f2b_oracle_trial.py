import importlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
m=importlib.import_module("frfinance_m18_15_f2b_oracle_trial")
f=importlib.import_module("frfinance_m18_15_f2_fastapi_transport_ci")


class R8Guards(unittest.TestCase):
    def test_paths(self):
        self.assertTrue(m.safe_rel("backend/app/main.py"))
        for p in ("","/etc/passwd","../x","x/../y","x//y","x/./y","x\nz"):
            with self.subTest(p=p): self.assertFalse(m.safe_rel(p))

    def test_journal_rejects_unpinned(self):
        with self.assertRaises(m.Blocked):m.journal_doc(b"{}")

    def test_config_candidate_never_original(self):
        args=list(map(str,m.pg_args()))
        self.assertEqual(args[2],str(m.CANDIDATE))
        self.assertNotIn(str(m.ORIGINAL),args)
        self.assertIn("default_transaction_read_only=on",args)
        self.assertIn("listen_addresses=127.0.0.1",args)
        self.assertIn("unix_socket_directories=",args)
        self.assertIn("archive_mode=off",args)
        self.assertIn("shared_preload_libraries=",args)
        self.assertIn("ssl=on",args)

    def test_oracle_transport_not_ci_bypass(self):
        with patch.object(f.os,"geteuid",return_value=0):
            with self.assertRaisesRegex(RuntimeError,"F2_ORACLE_WORKER_ID"):
                f.oracle_trial(Path("/x"),Path("/tmp"),database_url="x",
                    readonly_probe=lambda stage:None,template=Path("/x"),parent_net="x")

    def test_hba_scope(self):
        raw=("local all postgres peer\n"+
             "".join("hostssl frcaixinha_aistudio_dev "+r+" 127.0.0.1/32 scram-sha-256\n"
                     for r in m.r3.DSNS)+"host all all all reject\n").encode()
        self.assertEqual(m.hba_rules(raw),5)
        for bad in (raw.replace(b"scram-sha-256",b"trust",1),
                    raw.replace(b"127.0.0.1/32",b"0.0.0.0/0",1),
                    raw.replace(b"hostssl",b"host",1)):
            with self.assertRaises(m.Blocked):m.hba_rules(bad)

    def test_namespace_package_no_backend_sibling(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"app";path.mkdir()
            (path/"probe.py").write_text("value=17\n")
            saved={k:v for k,v in sys.modules.items() if k=="app" or k.startswith("app.")}
            for k in saved:sys.modules.pop(k)
            try:
                f.protected_app_namespace(path)
                self.assertEqual(importlib.import_module("app.probe").value,17)
                self.assertEqual(sys.modules["app"].__path__,[str(path)])
                with self.assertRaises(RuntimeError):f.protected_app_namespace(path)
            finally:
                for k in list(sys.modules):
                    if k=="app" or k.startswith("app."):sys.modules.pop(k)
                sys.modules.update(saved)

    def test_source_git_blob(self):
        self.assertEqual(m.blob(b"hello\n"),"ce013625030ba8dba906f756967f9e9ca394464a")

    def test_map_digest_order_independent(self):
        self.assertEqual(m.digest_map({"b":"2","a":"1"}),m.digest_map({"a":"1","b":"2"}))

    def test_mode_root_guard(self):
        with patch.object(m.os,"geteuid",return_value=997):
            with self.assertRaisesRegex(m.Blocked,"R8_ORACLE_MODE"):
                m.run(Path("/not-present"))

    def test_unprivileged_scope(self):
        with patch.object(m.pwd,"getpwnam",return_value=type("U",(),{"pw_uid":997,"pw_gid":987})()):
            args=m.unprivileged("frfinance","/bin/true")
        self.assertIn("--clear-groups",args)
        self.assertIn("--bounding-set=-all",args)
        self.assertIn("--no-new-privs",args)

if __name__=="__main__":unittest.main()
