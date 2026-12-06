import json
import os
import socket
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3b3b_catalog_compare as m

def fixture(**change):
    context=dict(section="context",name="f3b3a_catalog_v1",**m.OBSERVED)
    context.update(change)
    rows=[context]+[dict(section="catalog",name=n,count=1,sha256="1"*64) for n in m.cap.CATALOG]
    return b"\n".join(m.cap.canonical(r) for r in rows)+b"\n"

def local():
    return m.ci_fixture(fixture())

def altered(*names):
    rows=[json.loads(l) for l in fixture().splitlines()]
    for r in rows:
        if r["name"] in names:r["sha256"]="2"*64
    return b"\n".join(m.cap.canonical(r) for r in rows)+b"\n"

class Compare(unittest.TestCase):
    def test_equal(self):
        self.assertEqual(m.compare(local(),fixture())["result"],"CATALOG_MATCH_REVIEW_REQUIRED")
    def test_drift(self):
        r=m.compare(local(),altered("acl","policies"))
        self.assertEqual(r["catalog_differences"],["acl","policies"])
        self.assertEqual(r["result"],"DIVERGENCE_REVIEW_REQUIRED")
    def test_context_drift(self):
        self.assertEqual(m.compare(local(),fixture(tables=75))["context_differences"],["tables"])
    def test_trial_config(self):
        r=m.compare(local(),fixture(archive_configured=False))
        self.assertEqual(r["trial_config_differences"],["archive_configured"])
        self.assertEqual(r["source_wal_archiving"],"DISABLED")
        self.assertEqual(r["rpo"],"NOT_ATTESTED")
    def test_no_key_output(self):
        r=json.dumps(m.compare(local(),fixture()))
        self.assertNotIn(local()["comparison_key_hex"],r)
        self.assertNotIn("hmac_sha256",r)
    def test_no_cutover(self):
        r=m.compare(local(),fixture())
        self.assertEqual((r["authority"],r["cutover"],r["production"],r["data_equivalence"]),
                         ("TERMUX_UNCHANGED","NOT_AUTHORIZED","BLOCKED","NOT_ATTESTED"))
    def test_receipt_head(self):
        d=local();d["head"]="a"*40
        with self.assertRaises(m.Blocked):m.compare(d,fixture())
    def test_receipt_false_status(self):
        d=local();d["production"]="GO"
        with self.assertRaises(m.Blocked):m.compare(d,fixture())
    def test_receipt_operator_context(self):
        d=local();d["context"]["tables"]=75
        with self.assertRaises(m.Blocked):m.compare(d,fixture())
    def test_receipt_missing_section(self):
        d=local();d["catalog"].pop("acl")
        with self.assertRaises(m.Blocked):m.compare(d,fixture())
    def test_receipt_wrong_key(self):
        d=local();d["comparison_key_hex"]="wrong"
        with self.assertRaises(m.Blocked):m.compare(d,fixture())
    def test_receipt_future(self):
        d=local();d["captured_utc"]="2099-01-01T00:00:00+00:00"
        with self.assertRaises(m.Blocked):m.compare(d,fixture())
    def test_receipt_duplicate(self):
        with self.assertRaises(RuntimeError):m.receipt(b'{"a":1,"a":2}\n')
    def test_receipt_permissions_and_symlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);f=p/m.RECEIPT
            f.write_bytes(m.cap.canonical(local())+b"\n");f.chmod(0o600)
            self.assertEqual(m.read_receipt(p)["head"],m.CAPTURE_HEAD)
            f.chmod(0o644)
            with self.assertRaises(m.Blocked):m.read_receipt(p)
            f.unlink();target=p/"target";target.write_bytes(b"not read")
            f.symlink_to(target)
            with self.assertRaises(OSError):m.read_receipt(p)
    def test_receipt_hardlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);f=p/m.RECEIPT
            f.write_bytes(m.cap.canonical(local())+b"\n");f.chmod(0o600)
            os.link(f,p/"alias")
            with self.assertRaises(m.Blocked):m.read_receipt(p)
    def test_wrong_receipt_name(self):
        with self.assertRaises(m.Blocked):m.read_receipt(Path("/tmp"),"other")
    def test_peer_map_positive(self):
        m.peer_mapping(b'# comment with "quotes"\nfrfinance_restore postgres frc_ai_owner\n')
    def test_peer_map_negative(self):
        for raw in (b"frfinance_restore ubuntu frc_ai_owner\n",
                    b"frfinance_restore postgres frc_ai_owner\nfrfinance_restore root frc_ai_owner\n",
                    b"frfinance_restore /.* frc_ai_owner\n",
                    b'frfinance_restore "postgres" frc_ai_owner\n',
                    b"include /etc/other\n"):
            with self.assertRaises((m.Blocked,UnicodeError)):m.peer_mapping(raw)
    def test_oracle_query_scope(self):
        sql=m.oracle_sql()
        for v in (str(m.CANDIDATE),"current_user='frc_ai_owner'","inet_server_addr() IS NULL",
                  "listen_addresses')=''","REPEATABLE READ READ ONLY","SET LOCAL row_security = on"):
            self.assertIn(v,sql)
        for v in ("FROM ONLY","row_security = off","pg_authid","COMMIT;","\\gexec"):
            self.assertNotIn(v,sql)
        self.assertTrue(sql.endswith("ROLLBACK;\n"))
    def test_settings(self):
        class Fake:PG_SETTINGS={"data_directory":str(m.CANDIDATE),"listen_addresses":"127.0.0.1","archive_mode":"off"}
        d=m.settings(Fake,Path("/tmp/private/sock"))
        self.assertEqual(d["listen_addresses"],"")
        self.assertEqual(d["unix_socket_permissions"],"0700")
        self.assertEqual(d["ident_file"],str(m.IDENT))
        self.assertEqual(Fake.PG_SETTINGS["listen_addresses"],"127.0.0.1")
    def test_settings_wrong_candidate(self):
        class Fake:PG_SETTINGS={"data_directory":"/wrong"}
        with self.assertRaises(m.Blocked):m.settings(Fake,Path("/tmp/private/sock"))
    def test_no_apply(self):
        for args in (["--apply"],["--restore"],["--termux-readonly"],["--oracle-sql"]):
            with self.assertRaises(m.Blocked):m.main(args)
    def test_ci_gate(self):
        with patch.dict(os.environ,{"GITHUB_ACTIONS":"false"}):
            with self.assertRaises(m.Blocked):m.main(["--ci-compare","a","b","match"])
    def test_bad_remote(self):
        with self.assertRaises(RuntimeError):m.compare(local(),fixture()[:-1])
    def test_direct_terminal_rejected(self):
        with patch.object(m,"helpers"),patch.object(m.os,"geteuid",return_value=0),patch.object(m.platform,"machine",return_value="aarch64"),patch.object(m.Path,"read_text",return_value="VERSION_CODENAME=noble\n"),patch.object(m.sys.stdin,"isatty",return_value=True),patch.object(m.subprocess,"Popen") as launch:
            with self.assertRaises(m.Blocked) as exc:m.run_oracle()
            self.assertEqual(str(exc.exception),"PRIVATE_PIPE_REQUIRED")
        launch.assert_not_called()
    def test_review_no_oracle(self):
        with patch.object(m,"run_oracle") as f:
            self.assertEqual(m.main(["--review"]),0)
        f.assert_not_called()

class SocketMode(unittest.TestCase):
    def test_decimal_equivalent(self):
        self.assertTrue(m.config_matches("unix_socket_permissions","0700","448"))
    def test_octal_equivalent(self):
        self.assertTrue(m.config_matches("unix_socket_permissions","0700","0700"))
    def test_reject_other_modes(self):
        for value in ("0777","511","0750","488","0701","449","0600","384","700","0448","0o700","448 ","+448",""):
            with self.subTest(value=value):
                self.assertFalse(m.config_matches("unix_socket_permissions","0700",value))
    def test_no_expected_mode_drift(self):
        self.assertFalse(m.config_matches("unix_socket_permissions","0777","0777"))
    def test_no_other_config_relaxation(self):
        self.assertFalse(m.config_matches("port","5433","05433"))
        self.assertFalse(m.config_matches("listen_addresses","","127.0.0.1"))
        self.assertTrue(m.config_matches("archive_mode","off","off"))
    def test_actual_socket_custody(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"sock";p.mkdir(mode=0o700)
            with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as sock:
                endpoint=p/".s.PGSQL.5433";sock.bind(str(endpoint));endpoint.chmod(0o700)
                m.socket_custody(p,os.geteuid(),os.getegid())
                endpoint.chmod(0o770)
                with self.assertRaises(m.Blocked):m.socket_custody(p,os.geteuid(),os.getegid())
                endpoint.chmod(0o700);p.chmod(0o750)
                with self.assertRaises(m.Blocked):m.socket_custody(p,os.geteuid(),os.getegid())
    def test_socket_wrong_owner(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"sock";p.mkdir(mode=0o700)
            with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as sock:
                endpoint=p/".s.PGSQL.5433";sock.bind(str(endpoint));endpoint.chmod(0o700)
                with self.assertRaises(m.Blocked):m.socket_custody(p,os.geteuid()+1,os.getegid())
    def test_non_socket_and_symlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"sock";p.mkdir(mode=0o700)
            endpoint=p/".s.PGSQL.5433";endpoint.touch(mode=0o700)
            with self.assertRaises(m.Blocked):m.socket_custody(p,os.geteuid(),os.getegid())
            endpoint.unlink()
            with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as sock:
                target=p/"real";sock.bind(str(target));target.chmod(0o700);endpoint.symlink_to(target)
                with self.assertRaises(m.Blocked):m.socket_custody(p,os.geteuid(),os.getegid())
    def test_real_binary_cli_gate(self):
        with patch.dict(os.environ,{"GITHUB_ACTIONS":"false"}):
            with self.assertRaises(m.Blocked):m.main(["--ci-socket-mode","accept"])

if __name__=="__main__":unittest.main()
