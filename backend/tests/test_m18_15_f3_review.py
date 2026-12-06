import contextlib
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3_review as m

class F3Review(unittest.TestCase):
    def test_pins(self):
        self.assertEqual(m.verify_templates(Path(__file__).resolve().parents[2]),5)
    def test_altered_template(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            p=root/next(iter(m.PINS));p.parent.mkdir(parents=True)
            p.write_bytes(b"altered")
            with self.assertRaises(m.Blocked):m.verify_templates(root)
    def test_symlink(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            p=root/next(iter(m.PINS));p.parent.mkdir(parents=True)
            q=root/"other";q.write_bytes(b"x");p.symlink_to(q)
            with self.assertRaises(m.Blocked):m.verify_templates(root)
    def test_receipt_remote_pass_transport_fail(self):
        self.assertEqual(m.reconcile_receipt(m.REMOTE_MARKERS,1),"REMOTE_PASS_TRANSPORT_REVIEW")
    def test_receipt_clean_still_review(self):
        self.assertEqual(m.reconcile_receipt(m.REMOTE_MARKERS,0),"REMOTE_PASS_REVIEW_REQUIRED")
    def test_receipt_missing(self):
        for marker in m.REMOTE_MARKERS:
            self.assertEqual(m.reconcile_receipt(m.REMOTE_MARKERS-{marker},0),"INCOMPLETE_OR_FAILED")
    def test_receipt_conflict(self):
        for marker in ("R8_REMOTE_EXIT=1","R8_BLOCKED=Blocked","R8_REASON=FAIL"):
            self.assertEqual(m.reconcile_receipt(m.REMOTE_MARKERS|{marker},0),"INCOMPLETE_OR_FAILED")
    def test_receipt_invalid_exit(self):
        for v in (True,-1,256,"0"):
            with self.assertRaises(m.Blocked):m.reconcile_receipt(m.REMOTE_MARKERS,v)
    def test_property_parser(self):
        self.assertEqual(m.parse_properties("LoadState=loaded\nActiveState=inactive\n"),
                         {"LoadState":"loaded","ActiveState":"inactive"})
    def test_property_ambiguous(self):
        for raw in ("LoadState=loaded\nLoadState=masked\nActiveState=inactive",
                    "LoadState=loaded\nSecret=hidden\nActiveState=inactive",
                    "LoadState=loaded","LoadState loaded\nActiveState=inactive"):
            with self.assertRaises(m.Blocked):m.parse_properties(raw)
    def test_missing_unit(self):
        self.assertEqual(m.service_summary({"LoadState":"not-found","ActiveState":"inactive"},m.UNIT)["state"],"NOT_FOUND")
    def test_active_blocks(self):
        for active in ("active","activating","deactivating","reloading","unknown"):
            with self.assertRaises(m.Blocked):
                m.service_summary({"LoadState":"loaded","ActiveState":active},m.UNIT)
    def test_raw_secret_never_exported(self):
        p={"LoadState":"loaded","ActiveState":"inactive","ExecStart":"secret-token",
           "EnvironmentFiles":"secret-path","UnitFileState":"enabled","Restart":"on-failure"}
        report=m.service_summary(p,m.UNIT)
        self.assertNotIn("secret",str(report))
        self.assertEqual(report["boot_enabled"],"YES")
        self.assertEqual(report["restart"],"REVIEW_REQUIRED")
    def test_query_exact_read_only(self):
        with patch.object(m.subprocess,"run",return_value=subprocess.CompletedProcess([],0,
            b"LoadState=loaded\nActiveState=inactive\n",b"")) as call:
            m.query_unit(m.UNIT)
            args=call.call_args.args[0]
            self.assertEqual(args[:3],["/usr/bin/systemctl","show","--no-pager"])
            self.assertEqual(args[-2:],["--",m.UNIT])
            self.assertNotIn("--property=Environment",args)
        with self.assertRaises(m.Blocked):m.query_unit("other.service")
    def test_no_apply_mode(self):
        for arg in ([],["--apply"],["--start"],["--review","--apply"]):
            with self.assertRaises(m.Blocked):m.main(arg)
    def test_review_never_authorizes(self):
        with patch.object(m,"inventory") as live, contextlib.redirect_stdout(io.StringIO()) as buf:
            self.assertEqual(m.main(["--review"]),0)
        live.assert_not_called()
        self.assertIn("F3_DEPLOYMENT=NOT_AUTHORIZED",buf.getvalue())
        self.assertIn("F3_PRODUCTION=BLOCKED",buf.getvalue())
    def test_real_cli_exit(self):
        p=Path(m.__file__)
        for args,code in ((["--review"],0),(["--apply"],1)):
            child=subprocess.run([sys.executable,"-B",str(p),*args],
                capture_output=True,timeout=10)
            self.assertEqual(child.returncode,code)
            self.assertNotIn(b"BLOCKED=SystemExit",child.stdout)

if __name__=="__main__":unittest.main()
