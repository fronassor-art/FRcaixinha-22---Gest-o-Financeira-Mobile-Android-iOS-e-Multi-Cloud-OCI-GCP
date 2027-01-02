import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import frfinance_m18_15_f3b4_r66_encrypted_session as r


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.key = Path(self.tmp.name) / "key"
        subprocess.run(["age-keygen", "-o", str(self.key)], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.recipient = subprocess.check_output(["age-keygen", "-y", str(self.key)], text=True).strip()
        self.env = {"PATH": os.environ["PATH"], "LC_ALL": "C"}
        self.frames = {k: ("fixture-" + k).encode() for k in r.contract.ROLES}
        self.expected = r.contract.manifest("d"*40, "e"*64,
            dict(zip(r.contract.ROLES, ("a"*40, "b"*40, "c"*40))),
            {k: r.contract.digest(v) for k,v in self.frames.items()})
        p = patch.object(r.b, "unframe", side_effect=lambda raw, head: (b"archive", raw))
        p.start(); self.addCleanup(p.stop)
        p = patch.object(r.compose, "plan", return_value=frozenset({"sessions"}))
        p.start(); self.addCleanup(p.stop)
        self.records = [r.seal("age", k, self.frames[k], self.expected, self.recipient, self.env)
                        for k in r.contract.ROLES]

    def session(self, expected=None):
        return r.Session(self.expected if expected is None else expected, self.recipient)

    def receive(self, raw, session=None, key=None):
        fd, writer = os.pipe()
        def write():
            try:
                with os.fdopen(writer, "wb") as stream: stream.write(raw)
            except BrokenPipeError: pass
        thread = threading.Thread(target=write)
        thread.start()
        try:
            return (session or self.session()).receive("age", fd, key or self.key, self.env, timeout=5)
        finally:
            os.close(fd); thread.join(timeout=5)

    def test_real_age_roundtrip_and_no_plaintext_on_wire(self):
        raw = b"".join(self.records)
        for frame in self.frames.values(): self.assertNotIn(frame, raw)
        self.assertEqual(self.receive(raw), (self.frames, frozenset({"sessions"})))

    def test_missing_extra_reordered_and_truncated(self):
        for raw in (b"".join(self.records[:2]), b"".join(self.records)+b"x",
                    b"".join(self.records[::-1]), b"".join(self.records)[:-1]):
            with self.assertRaises(r.b.Blocked): self.receive(raw)

    def test_tampered_cipher_even_with_recomputed_wire_digest(self):
        cipher,_ = r.wire.decode_request(self.records[0])
        bad = r.wire.request(cipher[:-1] + bytes([cipher[-1] ^ 1]))
        with self.assertRaises(r.b.Blocked): self.receive(bad+b"".join(self.records[1:]))

    def test_wrong_challenge_and_identity(self):
        raw = b"".join(self.records)
        with self.assertRaises(r.b.Blocked):
            self.receive(raw, self.session({**self.expected, "nonce": "f"*64}))
        key = Path(self.tmp.name)/"other"
        subprocess.run(["age-keygen","-o",str(key)],check=True,
                       stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        with self.assertRaises(r.b.Blocked): self.receive(raw,key=key)

    def test_one_shot_consumed_on_failure_and_success(self):
        raw = b"".join(self.records)
        for first in (raw,b"bad"):
            session = self.session()
            if first == raw: self.receive(first,session)
            else:
                with self.assertRaises(r.b.Blocked): self.receive(first,session)
            with self.assertRaisesRegex(r.b.Blocked,"R66_SESSION_CONSUMED"):
                self.receive(raw,session)

    def test_no_eof_timeout(self):
        fd, writer = os.pipe()
        try:
            with self.assertRaisesRegex(r.b.Blocked,"R5_WIRE_TIMEOUT"):
                r.read_packets(fd, .05)
        finally: os.close(fd); os.close(writer)


class AdapterTests(unittest.TestCase):
    def test_protected_render_transaction_and_guard(self):
        frames = {k: k.encode() for k in r.contract.ROLES}
        expected = r.contract.manifest("d"*40,"e"*64,
            dict(zip(r.contract.ROLES,("a"*40,"b"*40,"c"*40))),
            {k:r.contract.digest(v) for k,v in frames.items()})
        r8 = SimpleNamespace(r3=SimpleNamespace(PG_BIN=Path("/pg")),
                             unprivileged=lambda user,*args: [str(x) for x in args])
        work=Path("/tmp/frfinance-f2b-r8-f3b3b-fixture")
        def rehearse(ref,pro,fresh,pa,fa,extract,render,report,restore,guard,*,read_metadata,typed_query):
            self.assertEqual((pa,fa),(b"protected",b"fresh"))
            with self.assertRaises(r.b.Blocked): render(fa)
            read_metadata(); typed_query(b"temporary-proof-only")
            render(pa); restore(b"protected-composed")
            return {"protected_catalog":"EXACT","current_content":"EXACT","production":"BLOCKED"}
        with patch.object(r.b,"unframe",side_effect=lambda raw,head:(raw,raw)), \
             patch.object(r.compose,"plan"), patch.object(r.compose,"rehearse",side_effect=rehearse), \
             patch.object(r.r3,"assert_overlay") as guard, patch.object(r.typed.meta,"parse",return_value=({}, {}, {})), \
             patch.object(r.b,"checked",return_value=b"sql") as call:
            r.operation(frames,expected,work,"parent")(r8,work/"lower",work/"sock",None)
            self.assertGreaterEqual(guard.call_count,5)
            self.assertEqual(call.call_count,4)
            metadata,proof,render,restore=call.call_args_list
            self.assertEqual(metadata.kwargs['payload'],r.typed.meta.sql('oracle').encode())
            self.assertEqual(proof.kwargs['payload'],b'temporary-proof-only')
            self.assertEqual(render.kwargs["payload"],b"protected")
            self.assertIn("--single-transaction",restore.args[0])
            self.assertIn("ON_ERROR_STOP=1",restore.args[0])
            self.assertNotIn("--disable-triggers",restore.args[0])
            self.assertIn(str(work/"sock"),restore.args[0])

    def test_guard_failure_before_any_process(self):
        frames = {k:k.encode() for k in r.contract.ROLES}
        expected = r.contract.manifest("d"*40,"e"*64,
            dict(zip(r.contract.ROLES,("a"*40,"b"*40,"c"*40))),
            {k:r.contract.digest(v) for k,v in frames.items()})
        with patch.object(r.b,"unframe",side_effect=lambda raw,head:(raw,raw)), \
             patch.object(r.compose,"plan"), patch.object(r.r3,"assert_overlay",side_effect=r.b.Blocked("R3_NAMESPACE")), \
             patch.object(r.b,"checked") as call:
            op=r.operation(frames,expected,Path("/tmp/fixture"),"parent")
            with self.assertRaisesRegex(r.b.Blocked,"R3_NAMESPACE"):op(None,None,None,None)
            call.assert_not_called()


if __name__=="__main__":unittest.main()
