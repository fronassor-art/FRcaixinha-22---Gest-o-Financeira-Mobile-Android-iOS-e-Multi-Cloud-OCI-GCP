import hashlib
import os
from pathlib import Path
import sys
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3b4_backup as b
import frfinance_m18_15_f3b4_r2 as r
from test_m18_15_f3b4_backup import fixture, HEAD

RECIPIENT="age1"+"q"*58
CIPHER=b"age-encryption.org/v1\nfixture"
DIGEST=hashlib.sha256(CIPHER).hexdigest()

def changed(raw, section):
    import json
    lines=[]
    for line in raw.splitlines():
        row=json.loads(line)
        if row.get("name")==section:
            row["sha256"]="f"*64
        lines.append(b.cap.canonical(row))
    return b"\n".join(lines)+b"\n"

class Restore(unittest.TestCase):
    def test_prerequisites(self):r.preflight(fixture(),fixture())
    def test_globals(self):
        for section in r.REQ_GLOBAL:
            with self.subTest(section=section), self.assertRaisesRegex(b.Blocked,"R2_GLOBAL_"):
                r.preflight(fixture(),changed(fixture(),section))
    def test_drift_allowed_before_restore(self):
        r.preflight(fixture(),changed(fixture(),"fixture"))
    def test_post_restore_drift_blocked(self):
        with self.assertRaisesRegex(b.Blocked,"R2_POST_RESTORE_MISMATCH"):
            r.verify(fixture(),changed(fixture(),"fixture"))
    def test_exact_restore(self):
        self.assertEqual(r.verify(fixture(),fixture()),{"context":0,"catalog":0,"data":0,"sequences":0})
    def test_archive_configuration(self):
        with self.assertRaisesRegex(b.Blocked,"R2_CONTEXT_ARCHIVE_MODE"):
            r.preflight(fixture(),fixture().replace(b'"archive_mode":"off"',b'"archive_mode":"on"'))
    def test_execute_no_write_on_global_mismatch(self):
        plain=b.frame(HEAD,b"PGDMPfixture",fixture())
        with patch.dict(os.environ,{"GITHUB_ACTIONS":"true"}), patch.object(r,"verify") as verify:
            with self.assertRaises(b.Blocked):
                r.execute_ci(plain,HEAD,lambda:changed(fixture(),"memberships"),lambda _:self.fail("write"))
            verify.assert_not_called()
    def test_execute_blocks_outside_ci(self):
        with patch.dict(os.environ,{"GITHUB_ACTIONS":"false"}),self.assertRaisesRegex(b.Blocked,"R2_CI_ONLY"):
            r.execute_ci(b"",HEAD,lambda:self.fail("read"),lambda _:self.fail("write"))
    def test_restore_failure_no_retry(self):
        plain=b.frame(HEAD,b"PGDMPfixture",fixture())
        attempts=[]
        def fail(archive):
            attempts.append(archive)
            raise b.Blocked("FIXTURE_RESTORE_FAILED")
        with patch.dict(os.environ,{"GITHUB_ACTIONS":"true"}),self.assertRaisesRegex(b.Blocked,"FIXTURE_RESTORE_FAILED"):
            r.execute_ci(plain,HEAD,fixture,fail)
        self.assertEqual(len(attempts),1)
    def test_oracle_query_identity(self):
        q=r.oracle_capture_sql()
        self.assertIn("inet_server_addr() IS NULL",q)
        self.assertIn("default_transaction_read_only",q)
        self.assertIn("frcaixinha_aistudio_dev",q)
        self.assertIn("SET LOCAL row_security=off",q)
        self.assertTrue(q.endswith("ROLLBACK;\n"))
        self.assertNotIn("127.0.0.1",q)
    def test_session_success_no_replay(self):
        session=r.Session(HEAD,HEAD,RECIPIENT)
        with patch.object(r.r1,"open_sealed",return_value=b"private") as op:
            self.assertEqual(session.receive("age",CIPHER,Path("/key"),DIGEST,None),b"private")
            with self.assertRaisesRegex(b.Blocked,"R2_SESSION_CONSUMED"):
                session.receive("age",CIPHER,Path("/key"),DIGEST,None)
            self.assertEqual(op.call_count,1)
    def test_digest_failure_consumes(self):
        session=r.Session(HEAD,HEAD,RECIPIENT)
        with patch.object(r.r1,"open_sealed") as op:
            with self.assertRaisesRegex(b.Blocked,"R2_TRANSPORT_DIGEST"):
                session.receive("age",CIPHER,Path("/key"),"0"*64,None)
            with self.assertRaisesRegex(b.Blocked,"R2_SESSION_CONSUMED"):
                session.receive("age",CIPHER,Path("/key"),DIGEST,None)
            op.assert_not_called()
    def test_decryption_failure_consumes(self):
        session=r.Session(HEAD,HEAD,RECIPIENT)
        with patch.object(r.r1,"open_sealed",side_effect=b.Blocked("AGE_DECRYPT")) as op:
            with self.assertRaisesRegex(b.Blocked,"AGE_DECRYPT"):
                session.receive("age",CIPHER,Path("/key"),DIGEST,None)
            with self.assertRaisesRegex(b.Blocked,"R2_SESSION_CONSUMED"):
                session.receive("age",CIPHER,Path("/key"),DIGEST,None)
            self.assertEqual(op.call_count,1)
    def test_concurrent_dispatch(self):
        session=r.Session(HEAD,HEAD,RECIPIENT);results=[];barrier=threading.Barrier(2)
        def worker():
            barrier.wait(timeout=5)
            try:session.receive("age",CIPHER,Path("/key"),DIGEST,None);results.append("ok")
            except b.Blocked as e:results.append(str(e))
        with patch.object(r.r1,"open_sealed",return_value=b"private") as op:
            threads=[threading.Thread(target=worker) for _ in range(2)]
            for t in threads:t.start()
            for t in threads:t.join(5);self.assertFalse(t.is_alive())
            self.assertEqual(op.call_count,1)
        self.assertCountEqual(results,["ok","R2_SESSION_CONSUMED"])
    def test_session_challenge_distinct(self):
        self.assertNotEqual(r.Session(HEAD,HEAD,RECIPIENT).challenge,r.Session(HEAD,HEAD,RECIPIENT).challenge)

if __name__=="__main__":unittest.main()
