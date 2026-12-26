from pathlib import Path
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch, MagicMock
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3b4_r67_supervisor as r


class SupervisorTests(unittest.TestCase):
    def setUp(self):
        self.frames = {k: k.encode() for k in r.c.ROLES}
        self.expected = r.c.manifest("d"*40, "e"*64,
            dict(zip(r.c.ROLES, ("a"*40,"b"*40,"c"*40))),
            {k:r.c.digest(v) for k,v in self.frames.items()})
        p=patch.object(r.b,"unframe",side_effect=lambda raw,head:(raw,raw))
        p.start();self.addCleanup(p.stop)

    def test_private_payload_roundtrip(self):
        raw=r.pack(self.frames,self.expected)
        self.assertEqual(r.unpack(raw,r.c.digest(raw)),(self.frames,self.expected))

    def test_tamper_truncation_and_trailing(self):
        raw=r.pack(self.frames,self.expected)
        for value in (raw[:-1],raw+b"x",raw[:-1]+b"x"):
            with self.assertRaises(r.b.Blocked):r.unpack(value,r.c.digest(value))
        with self.assertRaises(r.b.Blocked):r.unpack(raw,"f"*64)

    def test_scope_and_aggregate_limit(self):
        with self.assertRaises(r.b.Blocked):r.pack({"fresh":b"fresh"},self.expected)
        with patch.object(r.b,"MAX_CIPHER",100):
            with self.assertRaisesRegex(r.b.Blocked,"R67_AGGREGATE_LIMIT"):
                r.pack(self.frames,self.expected)

    def test_strict_worker_result(self):
        good=("\n".join([r.LOWER_MARKER,*r.old.MARKERS,r.MARKER])+"\n").encode()
        r.worker_result(0,good)
        for bad in (good+b"extra\n",good.replace(r.MARKER.encode(),b"wrong"),
                    good+good,b"\xff",good.splitlines()[-1],
                    good.split(b"\n",1)[1],good.rstrip(b"\n")):
            with self.assertRaises(r.b.Blocked):r.worker_result(0,bad)
        with self.assertRaises(r.b.Blocked):r.worker_result(1,good)

    def test_worker_failure_phase_and_guard_propagate(self):
        for phase, reason in (("NAMESPACE_INIT","PG_STARTUP"),
                              ("COMPOSE","R66_RESTORE"),
                              ("COMPOSE","R63_PRE_RESTORE_DRIFT"),
                              ("NAMESPACE_FINALIZE","PG_STOP_FAILED")):
            raw=r.worker_failure(r.b.Blocked(reason),phase)
            with self.assertRaisesRegex(r.b.Blocked,"^R67_WORKER_"+phase+"_"+reason+"$"):
                r.worker_result(1,raw)
            with self.assertRaisesRegex(r.b.Blocked,"R67_WORKER_MARKERS"):
                r.worker_result(0,raw)

    def test_worker_failure_never_releases_raw_exception(self):
        raw=r.worker_failure(ValueError("private SQL and credential"),"COMPOSE")
        self.assertNotIn(b"private",raw)
        with self.assertRaisesRegex(r.b.Blocked,"R67_WORKER_COMPOSE_WORKER_VALUE"):
            r.worker_result(1,raw)
        for value in (r.FAILURE+b"COMPOSE:SECRET=private\n",
                      r.FAILURE+b"WRONG:R66_RESTORE\n",
                      raw+raw,b"raw stderr"):
            with self.assertRaisesRegex(r.b.Blocked,"R67_WORKER_BAD_FAILURE"):
                r.worker_result(1,value)
        with self.assertRaisesRegex(r.b.Blocked,"R67_WORKER_NO_FRAME"):
            r.worker_result(1,b"")

    def test_real_historical_mount_scope_output_and_worker_contract(self):
        # Execute the real pinned mount_scope with isolated fixture paths
        # and mocked mount syscalls: not a fabricated success receipt.
        import contextlib, io, tempfile
        import frfinance_m18_15_f2b_private_rollback as m
        with tempfile.TemporaryDirectory(prefix="frfinance-f2b-r8-ci-",dir="/tmp") as tmp:
            work=Path(tmp);original=work/"original";candidate=work/"candidate"
            original.mkdir();candidate.mkdir()
            mountinfo="0 0 0:0 / "+str(candidate)+" rw - overlay overlay rw"
            captured=io.StringIO()
            with patch.object(m.os,"geteuid",return_value=0), \
                 patch.object(m.os,"getpid",return_value=1), \
                 patch.object(m.os,"readlink",return_value="private"), \
                 patch.object(m.os,"chown"), \
                 patch.object(m,"fixture_scope"), \
                 patch.object(m,"directory_identity"), \
                 patch.object(m,"private_mounts",side_effect=[[],[(str(candidate),{"rw","nosuid","nodev","noexec"},"overlay")]]), \
                 patch.object(m,"run_cmd"), \
                 patch.object(m,"protected_mount"), \
                 patch.object(m,"manifest",return_value="same"), \
                 patch.object(Path,"read_text",return_value=mountinfo), \
                 contextlib.redirect_stdout(captured):
                self.assertEqual(m.mount_scope(original,candidate,work,"parent",ci=True),work/"lower")
            prefix=captured.getvalue().encode()
        self.assertEqual(prefix,(r.LOWER_MARKER+"\n").encode())
        tail=r.worker_failure(r.b.Blocked("R66_RESTORE"),"COMPOSE")
        with self.assertRaisesRegex(r.b.Blocked,"^R67_WORKER_COMPOSE_R66_RESTORE$"):
            r.worker_result(1,prefix+tail)
        good=prefix+("\n".join([*r.old.MARKERS,r.MARKER])+"\n").encode()
        r.worker_result(0,good)
        for bad in (prefix+prefix+tail,prefix+b"SECRET\n"+tail,tail+prefix,
                    prefix+r.worker_failure(r.b.Blocked("R67_INTERNAL_SCOPE"),"SCOPE"),
                    prefix+good,prefix+tail+tail):
            with self.assertRaisesRegex(r.b.Blocked,"R67_WORKER_BAD_FAILURE"):
                r.worker_result(1,bad)
        with self.assertRaisesRegex(r.b.Blocked,"R67_WORKER_NO_FRAME_AFTER_LOWER"):
            r.worker_result(1,prefix)
        with self.assertRaisesRegex(r.b.Blocked,"R67_WORKER_MARKERS"):
            r.worker_result(0,prefix+tail)

    def test_known_command_diagnostic_and_subprocess_failure_are_sanitized(self):
        import subprocess
        prefix=(r.LOWER_MARKER+"\n").encode()
        failure=r.worker_failure(RuntimeError("COMMAND_FAILED_SETPRIV"),"NAMESPACE_INIT")
        with self.assertRaisesRegex(r.b.Blocked,"^R67_WORKER_NAMESPACE_INIT_COMMAND_FAILED_SETPRIV$"):
            r.worker_result(1,prefix+b"F1_SUBPROCESS=SETPRIV EXIT=1\n"+failure)
        for exc,expected in ((subprocess.CalledProcessError(1,["private-password"],stderr=b"private SQL"),
                              "WORKER_SUBPROCESS_EXIT"),
                             (subprocess.TimeoutExpired(["private-password"],5),"WORKER_SUBPROCESS_TIMEOUT")):
            raw=r.worker_failure(exc,"COMPOSE")
            self.assertNotIn(b"private",raw)
            with self.assertRaisesRegex(r.b.Blocked,"^R67_WORKER_COMPOSE_"+expected+"$"):
                r.worker_result(1,prefix+raw)
        with self.assertRaisesRegex(r.b.Blocked,"R67_WORKER_BAD_FAILURE"):
            r.worker_result(1,prefix+b"F1_SUBPROCESS=SECRET EXIT=1\n"+failure)

    def test_actual_worker_pipe_with_lower_marker_and_failure(self):
        fixture="import os,sys;os.write(1,bytes.fromhex(sys.argv[1]));sys.exit(int(sys.argv[2]))"
        prefix=(r.LOWER_MARKER+"\n").encode()
        for rc,raw in ((1,prefix+r.worker_failure(r.b.Blocked("R66_RESTORE"),"COMPOSE")),
                       (0,prefix+("\n".join([*r.old.MARKERS,r.MARKER])+"\n").encode())):
            actual,out=r.b.run([sys.executable,"-I","-B","-S","-c",fixture,raw.hex(),str(rc)],
                limit=65536,timeout=30)
            self.assertEqual(actual,rc)
            if rc:
                with self.assertRaisesRegex(r.b.Blocked,"^R67_WORKER_COMPOSE_R66_RESTORE$"):
                    r.worker_result(actual,out)
            else:r.worker_result(actual,out)

    def test_actual_worker_rejection_without_namespace(self):
        import subprocess
        rc,out=r.b.run([sys.executable,"-I","-B","-S",str(Path(r.__file__)),
                       "--invalid"],limit=65536,timeout=30)
        with self.assertRaisesRegex(r.b.Blocked,"R67_WORKER_SCOPE_R67_INTERNAL_MODE"):
            r.worker_result(rc,out)

    def parent(self,worker_error=False,leak=False,drift=False):
        r8=SimpleNamespace(ENV={})
        good=("\n".join([r.LOWER_MARKER,*r.old.MARKERS,r.MARKER])+"\n").encode()
        work=MagicMock(spec=Path)
        work.__str__.return_value="/tmp/frfinance-f2b-r8-f3b3b-fixture"
        work.exists.return_value=False
        with patch.object(r.delivery,"prior_absent") as prior, \
             patch.object(r.overlay,"helpers",return_value=r8), \
             patch.object(r.old,"baseline",return_value="before"), \
             patch.object(r.old,"preservation",side_effect=r.b.Blocked("DRIFT") if drift else None) as preserve, \
             patch.object(r.tempfile,"mkdtemp",return_value=str(work)), \
             patch.object(r,"Path",wraps=Path) as path, \
             patch.object(r.b,"run",return_value=(1,r.worker_failure(r.b.Blocked("R66_RESTORE"),"COMPOSE")) if worker_error else (0,good)) as run, \
             patch.object(r,"no_mounts",side_effect=r.b.Blocked("LEAK") if leak else None) as mounts, \
             patch.object(r.shutil,"rmtree") as remove:
            path.side_effect=lambda value:work if value==str(work) else Path(value)
            events=[]
            if worker_error or leak or drift:
                with self.assertRaises(r.b.Blocked):r.run_overlay(self.frames,self.expected,r.LOCK,events.append)
                self.assertNotIn("OVERLAY_CLEANED",events)
            else:
                self.assertEqual(r.run_overlay(self.frames,self.expected,r.LOCK,events.append),r.RESULT)
                self.assertEqual(events,["WORKER_START","WORKER_RETURNED","OVERLAY_CLEANED"])
            self.assertEqual(preserve.call_args.args,(r8,"before"))
            mounts.assert_called_once_with(work,r8)
            if leak:remove.assert_not_called()
            else:remove.assert_called_once_with(work)
            self.assertEqual(prior.call_args_list[0].kwargs,{"owned":r.LOCK})
            self.assertIn("--net",run.call_args.args[0])
            self.assertIn("--kill-child=SIGKILL",run.call_args.args[0])
            self.assertEqual(r.unpack(run.call_args.kwargs["payload"],
                r.c.digest(run.call_args.kwargs["payload"]))[0],self.frames)

    def test_parent_success(self):self.parent()
    def test_parent_worker_failure_cleanup(self):self.parent(worker_error=True)
    def test_parent_mount_leak_never_delete(self):self.parent(leak=True)
    def test_parent_preservation_failure(self):self.parent(drift=True)

    def test_wrong_lock_rejected_before_host(self):
        with patch.object(r.overlay,"helpers") as helper:
            with self.assertRaisesRegex(r.b.Blocked,"R67_LOCK"):
                r.run_overlay(self.frames,self.expected,Path("/tmp/other"))
            helper.assert_not_called()


if __name__=="__main__":unittest.main()
