import contextlib
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3b3c_delivery as w
import frfinance_m18_15_f3b3c_operational as m
from test_m18_15_f3b3c_catalog_diagnosis import fixture
HEAD="a"*40

def history(raw):
    return m.prior.ci_fixture(m.diag.parse(raw)[0])

class Wire(unittest.TestCase):
    def test_private_report_roundtrip(self):
        raw=fixture()
        self.assertEqual(w.report(w.wire(raw),0),raw)
        self.assertEqual(w.report(w.wire(raw,remote=False),0,remote=False),raw)
    def test_nonzero(self):
        with self.assertRaises(w.Blocked):w.report(w.wire(fixture()),1)
    def test_failure_reason_sanitized(self):
        raw=b"PRIVATE_VALUE\nF3B3B_REASON=PG_CATALOG_QUERY\n"
        self.assertEqual(w.failure_reason(raw,"REMOTE_EXIT"),"PG_CATALOG_QUERY")
        self.assertEqual(w.failure_reason(b"F3B3B_REASON=secret value\n","REMOTE_EXIT"),"REMOTE_EXIT")
        with self.assertRaisesRegex(w.Blocked,"PG_CATALOG_QUERY"):w.report(raw,1)
    def test_missing_marker(self):
        raw=w.wire(fixture()).replace((w.REMOTE[0]+"\n").encode(),b"")
        with self.assertRaises(w.Blocked):w.report(raw,0)
    def test_duplicate_marker(self):
        with self.assertRaises(w.Blocked):w.report(w.wire(fixture())+(w.REMOTE[0]+"\n").encode(),0)
    def test_duplicate_private(self):
        with self.assertRaises(w.Blocked):w.report(w.wire(fixture())+(w.PRIVATE+"aa\n").encode(),0)
    def test_unexpected_output(self):
        with self.assertRaises(w.Blocked):w.report(w.wire(fixture())+b"SECRET\n",0)
    def test_truncated(self):
        with self.assertRaises(w.Blocked):w.report(w.wire(fixture())[:-1],0)
    def test_bounded_input(self):
        rc,raw=w.bounded([sys.executable,"-c","import sys;sys.stdout.buffer.write(sys.stdin.buffer.read())"],
            payload=b"fixture",limit=32,timeout=3)
        self.assertEqual((rc,raw),(0,b"fixture"))
    def test_bounded_output(self):
        with self.assertRaisesRegex(w.Blocked,"PROCESS_OUTPUT_LIMIT"):
            w.bounded([sys.executable,"-c","print('x'*100000)"],limit=32,timeout=3)
    def test_bounded_timeout(self):
        with self.assertRaises((w.Blocked,subprocess.TimeoutExpired)):
            w.bounded([sys.executable,"-c","import time;time.sleep(5)"],limit=32,timeout=0.1,group=True)
    def test_bounded_limit(self):
        with self.assertRaises(w.Blocked):w.bounded(["unused"],limit=w.MAX_FRAME+1,timeout=1)
    def test_bundle(self):
        files={name:("test:"+name).encode() for name in w.FILES}
        with patch.dict(w.BASE_PINS,{n:w.blob(files[n]) for n in w.BASE_PINS},clear=True):
            raw=w.bundle(HEAD,files)
            self.assertEqual(w.decode_bundle(raw,HEAD),files)
            with self.assertRaises(w.Blocked):w.decode_bundle(raw,"b"*40)
            changed=json.loads(raw);changed["files"][w.MAIN]["data"]=w.b64(b"tampered")
            with self.assertRaises(w.Blocked):w.decode_bundle(w.canonical(changed),HEAD)
            changed=json.loads(raw);changed["files"]["../../bad"]=changed["files"].pop(w.MAIN)
            with self.assertRaises(w.Blocked):w.decode_bundle(w.canonical(changed),HEAD)
    def test_historical_pin(self):
        files={n:b"synthetic" for n in w.FILES}
        with self.assertRaisesRegex(w.Blocked,"HISTORICAL_BLOB_DRIFT"):w.bundle(HEAD,files)
    def test_no_helper_execution_before_hash(self):
        with self.assertRaises(w.Blocked):w.load_verified(b"raise AssertionError",w.R1_SHA,"x","x")
    def test_network_only_interface(self):
        def run():return None
        with patch.object(w,"downloaded",return_value=(Path("/unused"),b"verified")),patch.object(w,"load_verified",return_value={"HEAD":w.R1_HEAD,"recover_network":run,"native":lambda: self.fail("old trial") }):
            self.assertIs(w.network_helper(),run)
        with patch.object(w,"downloaded",return_value=(Path("/unused"),b"verified")),patch.object(w,"load_verified",return_value={"HEAD":"wrong","recover_network":run}):
            with self.assertRaises(w.Blocked):w.network_helper()
    def test_debian_locator_exactly_once(self):
        files={n:("synthetic:"+n).encode() for n in w.FILES}
        raw=fixture()
        audit={"ssh_audit":lambda dest:None}
        audit["debian"]=lambda:audit["ssh_audit"]("192.0.2.1")
        out=io.BytesIO();stream=io.TextIOWrapper(out,encoding="utf-8")
        with patch.dict(w.BASE_PINS,{n:w.blob(files[n]) for n in w.BASE_PINS},clear=True):
            payload=w.bundle(HEAD,files)
            envelope=w.canonical({"audit":w.b64(b"synthetic"),"bundle":w.b64(payload)})
            with patch.object(w,"DEBIAN_PY",sys.executable),patch.object(w.sys.stdin,"isatty",return_value=False),patch.object(w.sys,"stdout",stream),patch.object(w.resource,"setrlimit"),patch.object(w.os,"umask"),patch.object(w,"load_verified",return_value=audit),patch.object(w,"ssh_capture",return_value=raw) as ssh:
                w.debian(HEAD,envelope)
            stream.flush()
            self.assertEqual(w.report(out.getvalue(),0),raw)
            ssh.assert_called_once_with("192.0.2.1",HEAD,payload,files[w.SELF])
    def test_debian_duplicate_dispatch_rejected(self):
        files={n:("synthetic:"+n).encode() for n in w.FILES}
        audit={"ssh_audit":lambda dest:None}
        def twice():
            audit["ssh_audit"]("192.0.2.1")
            audit["ssh_audit"]("192.0.2.1")
        audit["debian"]=twice
        with patch.dict(w.BASE_PINS,{n:w.blob(files[n]) for n in w.BASE_PINS},clear=True):
            envelope=w.canonical({"audit":w.b64(b"synthetic"),"bundle":w.b64(w.bundle(HEAD,files))})
            with patch.object(w,"DEBIAN_PY",sys.executable),patch.object(w.sys.stdin,"isatty",return_value=False),patch.object(w.sys.stdout,"isatty",return_value=False),patch.object(w.resource,"setrlimit"),patch.object(w.os,"umask"),patch.object(w,"load_verified",return_value=audit),patch.object(w,"ssh_capture",return_value=fixture()) as ssh:
                with self.assertRaisesRegex(w.Blocked,"SSH_REPEAT"):w.debian(HEAD,envelope)
            ssh.assert_called_once()
    def test_granular_supervisor_diagnostics_are_not_wire(self):
        raw=fixture()
        fake=io.TextIOWrapper(io.BytesIO((w.APPROVAL+"\n").encode()))
        out=io.StringIO();err=io.StringIO()
        def checked(*args,**kwargs):
            print("R8_SOURCE_GIT_AND_CUSTODY=258_OF_258_PASS")
            print("R8_RECEIPT_CHAIN_AND_IDENTITY=PASS_NOT_FULL_MANIFEST_EQUIVALENCE")
            print("R8_R7_CONTENT_AND_CUSTODY=41810_ENTRIES_40522_FILES_PASS")
            print("R3_PRIVATE_VALUE=not-a-wire-field")
            return raw
        with patch.object(m.prior,"helpers"),patch.object(m.prior.os,"geteuid",return_value=0),patch.object(m.prior.platform,"machine",return_value="aarch64"),patch.object(m.prior.Path,"read_text",return_value="VERSION_CODENAME=noble\n"),patch.object(m.prior.sys,"stdin",fake),patch.object(m.prior.resource,"setrlimit"),patch.object(m.prior.os,"umask"),patch.object(m.prior,"capture_oracle_checked",side_effect=checked) as capture,contextlib.redirect_stdout(out),contextlib.redirect_stderr(err):
            m.prior.run_oracle(granular=True)
        capture.assert_called_once()
        self.assertEqual(w.report(out.getvalue().encode("ascii"),0,remote=False),raw)
        self.assertIn("R8_SOURCE_GIT_AND_CUSTODY",err.getvalue())
        self.assertNotIn("not-a-wire-field",out.getvalue())
        self.assertNotIn(w.PRIVATE,err.getvalue())
    def test_granular_failed_check_never_emits_report(self):
        fake=io.TextIOWrapper(io.BytesIO((w.APPROVAL+"\n").encode()))
        out=io.StringIO();err=io.StringIO()
        def failed(*args,**kwargs):
            print("R8_SOURCE_GIT_AND_CUSTODY=258_OF_258_PASS")
            raise m.prior.Blocked("HOST_OR_PGDATA_DRIFT")
        with patch.object(m.prior,"helpers"),patch.object(m.prior.os,"geteuid",return_value=0),patch.object(m.prior.platform,"machine",return_value="aarch64"),patch.object(m.prior.Path,"read_text",return_value="VERSION_CODENAME=noble\n"),patch.object(m.prior.sys,"stdin",fake),patch.object(m.prior.resource,"setrlimit"),patch.object(m.prior.os,"umask"),patch.object(m.prior,"capture_oracle_checked",side_effect=failed),contextlib.redirect_stdout(out),contextlib.redirect_stderr(err):
            with self.assertRaisesRegex(m.prior.Blocked,"HOST_OR_PGDATA_DRIFT"):
                m.prior.run_oracle(granular=True)
        self.assertEqual(out.getvalue(),"")
    def test_wire_still_rejects_real_helper_noise(self):
        raw=w.wire(fixture(),remote=False)
        with self.assertRaisesRegex(w.Blocked,"UNEXPECTED_REMOTE_OUTPUT"):
            w.report(b"R8_SOURCE_GIT_AND_CUSTODY=258_OF_258_PASS\n"+raw,0,remote=False)
    def test_granular_rejects_previous_approval(self):
        fake=io.TextIOWrapper(io.BytesIO((m.prior.APPROVAL+"\n").encode()))
        with patch.object(m.prior,"helpers") as helper,patch.object(m.prior.os,"geteuid",return_value=0),patch.object(m.prior.platform,"machine",return_value="aarch64"),patch.object(m.prior.Path,"read_text",return_value="VERSION_CODENAME=noble\n"),patch.object(m.prior.sys,"stdin",fake),patch.object(m.prior.sys.stdout,"isatty",return_value=False):
            with self.assertRaisesRegex(m.prior.Blocked,"SPECIFIC_APPROVAL"):m.prior.run_oracle(granular=True)
            helper.return_value.f1.vm_identity.assert_not_called()
    def test_ci_gate(self):
        with patch.dict(os.environ,{"GITHUB_ACTIONS":"false"}):
            with self.assertRaises(w.Blocked):w.main(["--ci-bundle",HEAD])
            with self.assertRaises(m.Blocked):m.main(["--ci-wire","a","b"])
    def test_no_mutation_mode(self):
        for arg in ("--apply","--migrate","--restore","--restart"):
            with self.assertRaises(w.Blocked):w.main([arg])
            with self.assertRaises(m.Blocked):m.main([arg])

class Local(unittest.TestCase):
    def test_approval_before_connection(self):
        with patch.object(m.delivery,"bounded") as run:
            with self.assertRaisesRegex(m.Blocked,"SPECIFIC_APPROVAL"):m.capture_source(HEAD,"no")
        run.assert_not_called()
    def test_exact_source_query(self):
        with patch.object(m.cap,"preflight"),patch.object(m.delivery,"bounded",return_value=(0,fixture())) as run:
            self.assertEqual(m.capture_source(HEAD,w.APPROVAL),fixture())
        self.assertEqual(run.call_args.kwargs["payload"],m.diag.sql("termux").encode())
        self.assertIn("default_transaction_read_only=on",run.call_args.kwargs["env"]["PGOPTIONS"])
        self.assertIn("127.0.0.1",run.call_args.args[0])
    def test_connection_failure_no_receipt(self):
        with patch.object(m.cap,"preflight"),patch.object(m.delivery,"bounded",return_value=(1,b"")):
            with self.assertRaises(m.Blocked):m.capture_source(HEAD,w.APPROVAL)
    def test_private_record(self):
        left=fixture("private_name");right=fixture("private_name",change="acl")
        record,summary=m.receipt_record(HEAD,left,right,history(left))
        self.assertEqual(summary["catalog_differences"],["acl"])
        self.assertNotIn("private_name",json.dumps(summary))
        self.assertIn("private_name",json.dumps(record["objects"]))
        self.assertNotIn(history(left)["comparison_key_hex"],json.dumps(record))
        self.assertEqual(summary["production"],"BLOCKED")
    def test_custody_and_hmac(self):
        left=fixture();right=fixture(change="relations")
        h=history(left)
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);name,summary=m.finalize(p,HEAD,left,right,h)
            f=p/name;raw=f.read_bytes()
            self.assertEqual(stat.S_IMODE(f.stat().st_mode),0o600)
            key=bytes.fromhex(h["comparison_key_hex"])
            self.assertEqual(m.validate_record(raw,key)["summary"],summary)
            with self.assertRaises(m.Blocked):m.validate_record(raw.replace(b"BLOCKED",b"RELEASED"),key)
            with self.assertRaises(m.Blocked):m.validate_record(raw,b"x"*32)
    def test_insecure_receipt_dir(self):
        left=fixture();h=history(left)
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);p.chmod(0o755)
            with self.assertRaises(RuntimeError):m.finalize(p,HEAD,left,left,h)
            self.assertEqual(list(p.iterdir()),[])
    def test_historical_drift_preserved(self):
        left=fixture(change="acl");right=fixture()
        _,summary=m.receipt_record(HEAD,left,right,history(right))
        self.assertEqual(summary["historical_source"],"SOURCE_DRIFT_REVIEW_REQUIRED")
        self.assertEqual(summary["repair"],"NOT_AUTHORIZED")
    def test_bad_oracle_payload(self):
        left=fixture()
        with self.assertRaises((RuntimeError,ValueError)):m.receipt_record(HEAD,left,b"bad\n",history(left))
    def test_granular_and_prior_queries(self):
        sql=m.diag.sql("oracle")
        self.assertTrue(sql.startswith(m.prior.oracle_sql()[:-len("ROLLBACK;\n")]))
        self.assertEqual(sql.count("'section','object'"),5)
        self.assertIn("REPEATABLE READ READ ONLY",sql)
        self.assertIn("SET LOCAL row_security = on",sql)

if __name__=="__main__":unittest.main()
