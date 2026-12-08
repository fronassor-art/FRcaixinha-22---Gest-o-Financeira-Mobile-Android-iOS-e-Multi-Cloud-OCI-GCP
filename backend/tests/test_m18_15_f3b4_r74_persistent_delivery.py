import os
import io
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3b4_r74_persistent_delivery as r
import frfinance_m18_15_f3b4_r73_oracle_persistent as supervisor
import frfinance_m18_15_f3b4_backup as backup

class Transport(unittest.TestCase):
    def test_exact_stage_union_and_real_blobs(self):
        pins={}
        for p in (supervisor.transport.PINS,supervisor.r59.PINS,supervisor.EXTRA_PINS):
            pins.update(p)
        pins[supervisor.SELF]=r.PINS[supervisor.SELF]
        self.assertEqual(pins,r.PINS)
        root=Path(__file__).resolve().parents[2]
        files={n:(root/r.PAYLOAD.get(n,"backend/scripts/"+n)).read_bytes() for n in pins}
        self.assertEqual(r.checked_files(files),files)
        with self.assertRaisesRegex(r.Blocked,"R74_STAGE_PIN"):
            r.checked_files({**files,supervisor.SELF:b"tamper"})
        with self.assertRaisesRegex(r.Blocked,"R74_STAGE_SCOPE"):
            r.checked_files({**files,"unexpected.py":b"x"})
    def test_frame_and_limits(self):
        with tempfile.TemporaryFile() as f:
            r.send(f.fileno(),b"F",r.canonical({"seq":1}))
            f.seek(0);self.assertEqual(r.recv(f.fileno(),{b"F"}),(b"F",b'{"seq":1}'))
            f.seek(0)
            with self.assertRaisesRegex(r.Blocked,"R74_RECORD"):r.recv(f.fileno(),{b"A"})
    def test_duplicate_and_noncanonical(self):
        for raw in (b'{"a":1,"a":2}',b'{"a": 1}'):
            with self.assertRaises(r.Blocked):r.parse(raw)
    def test_review_never_apply_and_digest(self):
        n="1"*64;d="2"*64
        obj={"nonce":n,"digest":d,"token":"REVIEW_ONLY"}
        self.assertFalse(r.decision(obj,n,d,"review","-"))
        for changed in ({**obj,"token":r.APPLY_TOKEN+":"+d},{**obj,"digest":"3"*64},{**obj,"nonce":"4"*64}):
            with self.assertRaises(r.Blocked):r.decision(changed,n,d,"review","-")
        self.assertTrue(r.decision({**obj,"token":r.APPLY_TOKEN+":"+d},n,d,"apply",d))
        with self.assertRaises(r.Blocked):r.decision(obj,n,d,"apply",d)
    def test_review_receipt_cannot_claim_restore(self):
        n="1"*64;d="2"*64
        obj={"nonce":n,"plan_sha256":d,"authority":"TERMUX_UNCHANGED","production":"BLOCKED",
            "result":"REVIEW_ONLY_NO_WRITE"}
        self.assertEqual(r.validate_receipt(obj,n,d,"review"),obj)
        for bad in ({**obj,"production":"READY"},{**obj,"result":"PERSISTENT_CANDIDATE_VERIFIED_NOT_PROMOTED"},
                    {**obj,"candidate_entries":1}):
            with self.assertRaises(r.Blocked):r.validate_receipt(bad,n,d,"review")
    def test_plan_drift(self):
        core=Mock();plan={"host":{}}
        core.apply_plan.return_value=plan
        d=r.sha(r.canonical(plan))
        self.assertEqual(r.plan_message(core,plan,{},"a"*64,"b"*40,"c"*64,"d"*64,"apply",d)["digest"],d)
        with self.assertRaisesRegex(r.Blocked,"R74_APPROVED_PLAN_DRIFT"):
            r.plan_message(core,plan,{},"a"*64,"b"*40,"c"*64,"d"*64,"apply","e"*64)
    def test_eof_and_failure_frame(self):
        a,b=socket.socketpair()
        with a,b:
            a.sendall(b"x");a.shutdown(socket.SHUT_WR)
            with self.assertRaisesRegex(r.Blocked,"R74_TRAILING"):r.eof(b.fileno())
        self.assertEqual(r.remote_reason(b'{"reason":"R74_FAILED"}'),"R74_FAILED")
        with self.assertRaises(r.Blocked):r.remote_reason(b'{"reason":"private message"}')
    def test_native_cli_shape(self):
        with patch.object(r.resource,"setrlimit"),patch.object(r.os,"umask"),patch.object(r,"native") as run:
            r.main(["--native-review",*["x"]*7])
            run.assert_called_once_with("review",*["x"]*7,"-")
        with patch.object(r.resource,"setrlimit"),patch.object(r.os,"umask"):
            with self.assertRaisesRegex(r.Blocked,"R74_MODE"):r.main(["--apply"])
    def test_plan_json_argument_keeps_stdin_untouched(self):
        raw=r.canonical({"apply":"NOT_AUTHORIZED","version":1})
        digest=r.sha(raw)
        stream=Mock()
        self.assertEqual(r.read_review_plan(digest,raw.decode(),stream=stream),r.parse(raw))
        stream.readline.assert_not_called()
    def test_plan_input_blank_line_then_plan(self):
        raw=r.canonical({"apply":"NOT_AUTHORIZED","version":1})
        stream=io.StringIO("\n \nR71_PLAN="+raw.decode()+"\nAPPROVAL\n")
        self.assertEqual(r.read_review_plan(r.sha(raw),stream=stream),r.parse(raw))
        self.assertEqual(stream.readline(),"APPROVAL\n")
    def test_plan_input_empty_eof_and_digest_mismatch(self):
        raw=r.canonical({"apply":"NOT_AUTHORIZED","version":1})
        digest=r.sha(raw)
        for stream,reason in ((io.StringIO(""),"R74_PLAN_INPUT_EOF"),
            (io.StringIO("\n\n\n\n"),"R74_PLAN_INPUT_EMPTY")):
            with self.assertRaisesRegex(r.Blocked,reason):r.read_review_plan(digest,stream=stream)
        for value,reason in (("","R74_PLAN_INPUT_EMPTY"),("x"*(r.MAX_CTL+100),"R74_JSON_LIMIT"),
            ('{"apply":"AUTHORIZED","version":1}',"R74_REVIEW_DIGEST"),
            ('{"apply": "NOT_AUTHORIZED","version":1}',"R74_CANONICAL")):
            with self.assertRaisesRegex(r.Blocked,reason):r.read_review_plan(digest,value)
    def test_native_plan_json_cli_shape(self):
        with patch.object(r.resource,"setrlimit"),patch.object(r.os,"umask"),patch.object(r,"native") as run:
            r.main(["--native-review",*["x"]*7,"--plan-json","{}"])
            run.assert_called_once_with("review",*["x"]*7,"-",plan_json="{}")
            run.reset_mock()
            r.main(["--native-apply",*["x"]*8,"--plan-json","{}"])
            run.assert_called_once_with("apply",*["x"]*8,plan_json="{}")
            run.reset_mock()
            with self.assertRaisesRegex(r.Blocked,"R74_MODE"):
                r.main(["--remote","x","x","--plan-json","{}"])
            run.assert_not_called()
    def test_real_age_roundtrip_and_role_nonce_rejection(self):
        self.assertIsNotNone(shutil.which("age"))
        self.assertIsNotNone(shutil.which("age-keygen"))
        with tempfile.TemporaryDirectory() as tmp:
            key=Path(tmp)/"key"
            subprocess.run(["age-keygen","-o",str(key)],check=True,capture_output=True)
            recipient=subprocess.check_output(["age-keygen","-y",str(key)],text=True).strip()
            env={"PATH":os.environ["PATH"],"LC_ALL":"C"}
            n="1"*64;raw=b"synthetic fingerprint data, not credentials"
            enc=r.seal(backup,"age",n,"fresh-read:1",raw,recipient,env)
            self.assertNotIn(raw,enc)
            self.assertEqual(r.open_cipher(backup,"age",n,"fresh-read:1",enc,key,env),raw)
            for nonce,role in (("2"*64,"fresh-read:1"),(n,"fresh-read:2"),(n,"physical")):
                with self.assertRaisesRegex(r.Blocked,"R74_CIPHER_BINDING"):
                    r.open_cipher(backup,"age",nonce,role,enc,key,env)
            enc2=enc[:-1]+bytes([enc[-1]^1])
            with self.assertRaises(RuntimeError):r.open_cipher(backup,"age",n,"fresh-read:1",enc2,key,env)
    def test_relay_review_sequence_real_pipes(self):
        self.exercise_relay("review",4)
    def test_relay_apply_sequence_real_pipes(self):
        self.exercise_relay("apply",8)
    def exercise_relay(self,mode,count):
        # Stub remote protocol, but real process/pipes and actual AGE-looking
        # opaque payloads. No SSH, no DB, no operational authority.
        code="""import sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
import frfinance_m18_15_f3b4_r74_persistent_delivery as r
i=sys.stdin.fileno();o=sys.stdout.fileno()
r.recv(i,{b'B'});r.send(o,b'O',b'offer')
for _ in r.ROLES:r.recv(i,{b'D'})
for j in range(1,int(sys.argv[3])+1):
 r.send(o,b'F',r.canonical({'seq':j}));r.recv(i,{b'f'})
 if j==2:
  r.send(o,b'P',b'plan');r.recv(i,{b'X' if sys.argv[2]=="review" else b'A'})
r.send(o,b'R',b'receipt')
"""
        left,right=socket.socketpair();errors=[]
        def relay():
            try:r.relay([sys.executable,"-B","-c",code,str(Path(r.__file__).parent),mode,str(count)],
                b"bundle",right.fileno(),right.fileno(),mode)
            except BaseException as exc:errors.append(exc)
            finally:right.close()
        worker=threading.Thread(target=relay);worker.start()
        try:
            self.assertEqual(r.recv(left.fileno(),{b"O"}),(b"O",b"offer"))
            for _ in r.ROLES:r.send(left.fileno(),b"D",b"age-encryption.org/v1\nopaque")
            for j in range(1,count+1):
                self.assertEqual(r.recv(left.fileno(),{b"F"})[1],r.canonical({"seq":j}))
                r.send(left.fileno(),b"f",b"age-encryption.org/v1\nopaque")
                if j==2:
                    self.assertEqual(r.recv(left.fileno(),{b"P"})[1],b"plan")
                    r.send(left.fileno(),b"X" if mode=="review" else b"A",b"decision")
            self.assertEqual(r.recv(left.fileno(),{b"R"})[1],b"receipt")
        finally:left.close();worker.join(timeout=10)
        self.assertFalse(worker.is_alive());self.assertEqual(errors,[])
    def test_relay_premature_success_rejected(self):
        code="""import sys
sys.path.insert(0,sys.argv[1])
import frfinance_m18_15_f3b4_r74_persistent_delivery as r
i=sys.stdin.fileno();o=sys.stdout.fileno()
r.recv(i,{b'B'});r.send(o,b'O',b'offer')
for _ in r.ROLES:r.recv(i,{b'D'})
r.send(o,b'R',b'premature')
"""
        left,right=socket.socketpair();errors=[]
        def relay():
            try:r.relay([sys.executable,"-B","-c",code,str(Path(r.__file__).parent)],
                b"bundle",right.fileno(),right.fileno(),"review")
            except BaseException as exc:errors.append(exc)
            finally:right.close()
        worker=threading.Thread(target=relay);worker.start()
        try:
            r.recv(left.fileno(),{b"O"})
            for _ in r.ROLES:r.send(left.fileno(),b"D",b"age-encryption.org/v1\nopaque")
            with self.assertRaisesRegex(r.Blocked,"R74_EOF"):r.recv(left.fileno(),{b"R"},10)
        finally:left.close();worker.join(timeout=10)
        self.assertFalse(worker.is_alive())
        self.assertEqual([str(e) for e in errors],["R74_PREMATURE_RECEIPT"])
if __name__=="__main__":unittest.main()
