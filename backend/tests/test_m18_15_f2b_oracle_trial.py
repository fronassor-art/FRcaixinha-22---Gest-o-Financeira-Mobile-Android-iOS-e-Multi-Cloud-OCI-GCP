import importlib
import contextlib
import io
import os
import subprocess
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

    @staticmethod
    def e4_hba():
        return (
            b"local all frc_ai_owner peer map=frfinance_restore\n"
            b"local all all reject\n"
            b"hostssl frcaixinha_aistudio_dev frc_ai_app,frc_ai_auth,frc_ai_verifier 127.0.0.1/32 scram-sha-256\n"
            b"host all all 0.0.0.0/0 reject\n"
            b"host all all ::/0 reject\n"
        )

    def test_hba_scope(self):
        self.assertEqual(m.hba_rules(self.e4_hba()), 5)

    def test_hba_whitespace_comments_crlf(self):
        raw = b"# E4 policy\r\n" + self.e4_hba().replace(b" ", b"\t").replace(b"\n", b" # reviewed\r\n")
        self.assertEqual(m.hba_rules(raw), 5)

    def test_hba_role_order_semantic(self):
        raw = self.e4_hba().replace(b"frc_ai_app,frc_ai_auth,frc_ai_verifier",
                                   b"frc_ai_verifier,frc_ai_app,frc_ai_auth")
        self.assertEqual(m.hba_rules(raw), 5)

    def test_hba_owner_peer_exact(self):
        for bad in (b"local all postgres peer",
                    b"local all frc_ai_owner trust",
                    b"local all frc_ai_owner peer",
                    b"local all frc_ai_owner peer map=other",
                    b"local all all peer map=frfinance_restore"):
            with self.subTest(bad=bad):
                raw = self.e4_hba().replace(b"local all frc_ai_owner peer map=frfinance_restore", bad)
                with self.assertRaisesRegex(m.Blocked, "R8_HBA_OWNER_PEER_MAP"):
                    m.hba_rules(raw)

    def test_hba_local_deny_exact(self):
        for bad in (b"local all postgres reject", b"local all all trust"):
            with self.subTest(bad=bad):
                raw = self.e4_hba().replace(b"local all all reject", bad)
                with self.assertRaisesRegex(m.Blocked, "R8_HBA_LOCAL_DENY"):
                    m.hba_rules(raw)

    def test_hba_tls_scope_exact(self):
        for old, new in ((b"hostssl", b"host"), (b"hostssl", b"hostnossl"),
                         (b"127.0.0.1/32", b"0.0.0.0/0"),
                         (b"127.0.0.1/32", b"127.0.0.0/8"),
                         (b"frcaixinha_aistudio_dev", b"all"),
                         (b"scram-sha-256", b"trust"),
                         (b"scram-sha-256", b"md5"),
                         (b"scram-sha-256", b"scram-sha-256 clientcert=verify-full")):
            with self.subTest(old=old, new=new):
                with self.assertRaisesRegex(m.Blocked, "R8_HBA_TLS_SCOPE"):
                    m.hba_rules(self.e4_hba().replace(old, new, 1))

    def test_hba_tls_roles_exact(self):
        for bad in (b"all", b"+frc_ai_app", b"frc_ai_app,frc_ai_auth",
                    b"frc_ai_app,frc_ai_auth,frc_ai_owner",
                    b"frc_ai_app,frc_ai_auth,frc_ai_verifier,frc_ai_app",
                    b"frc_ai_app,frc_ai_auth,frc_ai_verifier,",
                    b"@roles"):
            with self.subTest(bad=bad):
                raw = self.e4_hba().replace(b"frc_ai_app,frc_ai_auth,frc_ai_verifier", bad)
                with self.assertRaisesRegex(m.Blocked, "R8_HBA_TLS_ROLES"):
                    m.hba_rules(raw)

    def test_hba_rejects_exact(self):
        for old, new, marker in (
            (b"host all all 0.0.0.0/0 reject", b"host all all 127.0.0.1/32 reject", "IPV4"),
            (b"host all all 0.0.0.0/0 reject", b"host all all all reject", "IPV4"),
            (b"host all all ::/0 reject", b"host all all ::1/128 reject", "IPV6"),
            (b"host all all ::/0 reject", b"host all all ::/0 trust", "IPV6"),
        ):
            with self.subTest(new=new):
                with self.assertRaisesRegex(m.Blocked, "R8_HBA_"+marker+"_DENY"):
                    m.hba_rules(self.e4_hba().replace(old, new))

    def test_hba_first_match_and_extra_rules(self):
        rows = self.e4_hba().splitlines(keepends=True)
        for raw in (b"".join([rows[1], rows[0], *rows[2:]]),
                    b"".join([*rows[:2], rows[3], rows[2], rows[4]]),
                    b"".join([*rows[:3], rows[4], rows[3]]),
                    b"".join(rows[:-1]), self.e4_hba()+b"host all all all trust\n",
                    self.e4_hba()+b"include_dir extra\n"):
            with self.subTest(raw=raw):
                with self.assertRaises(m.Blocked):
                    m.hba_rules(raw)

    def test_hba_unsupported_syntax(self):
        for raw in (self.e4_hba().replace(b"all", b'"all"', 1),
                    self.e4_hba().replace(b"all", b"'all'", 1),
                    self.e4_hba().replace(b"all", b"a\\ll", 1),
                    self.e4_hba().replace(b"\n", b"\\\n", 1),
                    b"# comment\\\n"+self.e4_hba(),
                    self.e4_hba().replace(b" ", b"\x0b", 1),
                    self.e4_hba().replace(b"\n", b"\r", 1),
                    self.e4_hba()+b"\x00",
                    b"\xef\xbb\xbf"+self.e4_hba()):
            with self.subTest(raw=raw):
                with self.assertRaisesRegex(m.Blocked, "R8_HBA_UNSUPPORTED_SYNTAX"):
                    m.hba_rules(raw)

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

    def test_worker_command_isolated(self):
        args=list(map(str,m.worker_command("/usr/bin/python3",Path("/tmp/x"),
            Path("/tmp/x/code/caddy"),Path("/tmp/x/code/Caddyfile"),"--worker-access")))
        self.assertEqual(args[:4],["/usr/bin/python3","-I","-B","-S"])
        self.assertEqual(args[5],"--worker-access")
        with self.assertRaises(m.Blocked):
            m.worker_command("python",Path("/tmp/x"),Path("/tmp/y"),Path("/tmp/z"),"--unsafe")

    def test_worker_report_rejects_silent_failure(self):
        with contextlib.redirect_stdout(io.StringIO()) as log:
            with self.assertRaisesRegex(m.Blocked,"R8_WORKER_ENTRY_NOT_REACHED"):
                m.worker_report(subprocess.CompletedProcess([],2,b"secret arbitrary output\n"),())
        self.assertNotIn("secret",log.getvalue())
        self.assertIn("R8_WORKER_EXIT=2",log.getvalue())

    def test_worker_report_failure_stage(self):
        with contextlib.redirect_stdout(io.StringIO()) as log:
            with self.assertRaisesRegex(m.Blocked,"R8_PRIVATE_WORKER"):
                m.worker_report(subprocess.CompletedProcess([],1,
                    b"R8_WORKER_STAGE=ENTRY\nR8_WORKER_STAGE=PG_BEFORE\npassword=hidden\n"),())
        self.assertIn("R8_WORKER_STAGE=PG_BEFORE",log.getvalue())
        self.assertNotIn("password",log.getvalue())

    def test_worker_report_required_markers(self):
        with self.assertRaisesRegex(m.Blocked,"R8_PRIVATE_WORKER_MARKERS"):
            m.worker_report(subprocess.CompletedProcess([],0,b""),("R8_WORKER_ACCESS=PASS",))

    @unittest.skipUnless(os.geteuid()==0 and sys.version_info[:2]==(3,12)
                         and os.environ.get("GITHUB_ACTIONS")=="true",
                         "disposable privileged CI runner only")
    def test_real_restricted_staging_under_umask_077(self):
        previous=os.umask(0o077)
        try:
            with tempfile.TemporaryDirectory(prefix="frfinance-r8d-ci-") as d:
                work=Path(d)
                source=work/"fixture";source.mkdir()
                binary=source/"caddy";binary.write_bytes(Path("/usr/bin/true").read_bytes())
                template=source/"template";template.write_text("synthetic\n")
                (work/"pg-ca.crt").write_text("synthetic\n")
                (work/"pg-ca.crt").chmod(0o444)
                state=work/"asgi";state.mkdir(mode=0o700);os.chown(state,997,987)
                executable,tpl=m.stage_worker(work,binary,template)
                command=["/usr/bin/setpriv","--reuid=997","--regid=987",
                    "--clear-groups","--bounding-set=-all","--inh-caps=-all",
                    "--ambient-caps=-all","--no-new-privs",
                    *map(str,m.worker_command("/usr/bin/python3",work,executable,tpl,"--worker-access"))]
                child=subprocess.run(command,env=m.ENV,stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=15)
                self.assertEqual(child.returncode,0,child.stderr.decode(errors="replace"))
                self.assertIn(b"R8_WORKER_ACCESS=PASS",child.stdout)
                # Reproduce the original root-only traversal failure.
                (work/"code").chmod(0o700)
                bad=subprocess.run(command,env=m.ENV,stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=15)
                self.assertNotEqual(bad.returncode,0)
                self.assertNotIn(b"R8_WORKER_ACCESS=PASS",bad.stdout)
                print("R8D_REAL_RESTRICTED_STAGING=PASS_POSITIVE_AND_NEGATIVE",flush=True)
        finally:
            os.umask(previous)

if __name__=="__main__":unittest.main()
