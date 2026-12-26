import contextlib
import io
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3b4_r78b4_trigger_review as p
import frfinance_m18_15_f3b4_r78b3_payload_review as prior

class TestP4(unittest.TestCase):
    def test_p3_executor_immutable(self):
        self.assertEqual(p.sha(Path(prior.__file__).read_bytes()),p.P4_PRIOR_CODE)
        self.assertNotEqual(p.approval_token("a"*40,"b"*64),prior.approval_token("a"*40,"b"*64))
        self.assertIn(p.sha(p.canonical(p.P4_METADATA)),p.approval_token("a"*40,"b"*64))
    def test_transcribed_paths_counts_and_kind(self):
        rows=p.p4_rows()
        self.assertEqual(rows["/usr/bin"],{"kind":"DIRECTORY"})
        self.assertEqual(rows["/usr/bin/caddy"],{"kind":"REGULAR"})
        self.assertEqual(rows["/usr/share/doc/libnss3-tools/changelog.Debian.gz"],{"kind":"SYMLINK"})
        self.assertEqual(len(p.P4_FILES["caddy"]),33)
        self.assertEqual(len(p.P4_FILES["libnss3-tools"]),43)
    def test_shared_diversion_distinguished_from_file(self):
        rows=p.p4_rows()
        raw=b"/bin\n/bin.usr-is-merged\nbase-files\n/lib\n/lib.usr-is-merged\nbase-files\n/usr/bin/caddy\n/usr/bin/caddy.distrib\nlocal\n"
        records=p.p4_diversions(raw,rows)
        self.assertEqual(len(records),3)
        self.assertEqual(records[0]["classification"],"SHARED_DIRECTORY_REVIEW")
        self.assertEqual(records[1]["classification"],"SHARED_DIRECTORY_REVIEW")
        self.assertEqual(records[2]["classification"],"FILE_CONFLICT_REVIEW_REQUIRED")
    def test_diversion_scope_and_malformed(self):
        self.assertEqual(p.p4_diversions(b"/opt/a\n/opt/b\nother\n",p.p4_rows()),[])
        for raw in (b"/bin\n",b"/bin\n/../bad\nbase-files\n",b"/bin\n/bin.old\nbad owner\n"):
            with self.subTest(raw=raw),self.assertRaises(p.Blocked):p.p4_diversions(raw,p.p4_rows())
    def test_hooks_no_raw_commands_or_proxy_export(self):
        secret="private-command-should-not-be-exported"
        raw='Acquire::https::Proxy "https://'+secret+'";\nDPkg::Post-Invoke:: "'+secret+'";\nDPkg::Pre-Install-Pkgs:: "x";\n'
        result=p.p4_hook_inventory(raw)
        self.assertEqual(set(result),{"DPkg::Post-Invoke::","DPkg::Pre-Install-Pkgs::"})
        self.assertNotIn(secret,str(result))
        self.assertEqual(result["DPkg::Post-Invoke::"],[p.sha(raw.splitlines()[1].encode())])
    def test_pending_status_trigger_fields(self):
        self.assertEqual(p.p4_status_pending(b"Package: fixture\nTriggers-Pending: foo\nTriggers-Awaited: bar\n"),2)
        self.assertEqual(p.p4_status_pending(b"Package: fixture\nStatus: install ok installed\n"),0)
    def test_p3_metadata_drift_rejected_before_new_reads(self):
        with patch.object(p,"p3_metadata",return_value={}):
            with self.assertRaisesRegex(p.Blocked,"P4_P3_METADATA_DRIFT"):
                p.p4_collect(None,p.p4_rows())
    def test_report_no_install(self):
        out=io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(p.emit_native_result(b"{}",{"result":p.P4_RESULT}),6)
        self.assertIn("R78B2P4_INSTALLATION=NOT_AUTHORIZED",out.getvalue())
        self.assertIn("R78B2P4_PRODUCTION=BLOCKED",out.getvalue())
    def test_bad_observation_blocks_report(self):
        with self.assertRaises(p.Diagnostic):
            p.p4_report(None,None,"a"*40,{},"b"*64,{"p4":{},"b2_preinstall":{},"host_witness_sha256":"c"*64})
    def test_transport_requires_p4_at_both_hops(self):
        self.assertEqual(Path(p.__file__).read_text().count('req(verified["result"]==P4_RESULT,"P4_EXPECTED_REPORT")'),2)
if __name__=="__main__":unittest.main()
