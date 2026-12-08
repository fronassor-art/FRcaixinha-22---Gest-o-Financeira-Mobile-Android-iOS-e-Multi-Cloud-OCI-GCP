from pathlib import Path
import sys
import unittest
from unittest.mock import Mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3b4_r71_restore_plan as r

class Review(unittest.TestCase):
    def setUp(self):
        self.frames={x:x.encode() for x in r.ROLES}
        self.record={"remote":{"spec":{"frame_sha256":{x:r.sha(v) for x,v in self.frames.items()},
            "captures":dict(zip(r.ROLES,("a"*40,"b"*40,"c"*40)))}}}
        self.meta={"plan":"d"*64,"manifest_sha256":"e"*64,"archive_sha256":"f"*64,"entries":1674}
        self.backup=Mock();self.backup.unframe.side_effect=lambda frame,head:(b"archive",frame)
        self.compose=Mock();self.compose.plan.return_value={"sessions"}
    def test_frame_binding_and_scope(self):
        reports,changed=r.verify_frames(self.record,self.frames,self.backup,self.compose)
        self.assertEqual(reports,self.frames);self.assertEqual(changed,{"sessions"})
        with self.assertRaisesRegex(r.Blocked,"R71_FRAME_HASH"):
            r.verify_frames(self.record,{**self.frames,"fresh":b"other"},self.backup,self.compose)
        self.compose.plan.return_value={"ledger"}
        with self.assertRaisesRegex(r.Blocked,"R71_CHANGE_SCOPE"):
            r.verify_frames(self.record,self.frames,self.backup,self.compose)
    def test_physical_binding(self):
        r70=Mock();r70.unpack.return_value=(self.meta,b"archive")
        self.assertEqual(r.verify_physical(b"frame","d"*64,"e"*64,1674,r70),self.meta)
        for digest,count in (("a"*64,1674),("e"*64,1673)):
            with self.assertRaisesRegex(r.Blocked,"R71_PHYSICAL_MANIFEST"):
                r.verify_physical(b"frame","d"*64,digest,count,r70)
    def test_two_observations_and_drift(self):
        good=dict.fromkeys(("context","catalog","data","sequences"),0)
        self.backup.compare.return_value=good
        read=Mock(return_value=b"report");r.verify_observations(self.backup,b"expected",read)
        self.assertEqual(read.call_count,2)
        self.backup.compare.side_effect=[good,{**good,"data":1}]
        with self.assertRaisesRegex(r.Blocked,"R71_FRESH_DRIFT"):
            r.verify_observations(self.backup,b"expected",read)
    def bind(self,physical="1"*64,report=b"fresh",changed=frozenset({"sessions"})):
        return r.bind("2"*40,r.sha(r.canonical(self.record)),self.record,"d"*64,
            physical,self.meta,changed,report,"3"*64,"2026-12-08T00:00:00+00:00")
    def test_plan_not_apply_or_freeze_and_digest_changes(self):
        p=self.bind()
        self.assertEqual(p["apply"],"NOT_AUTHORIZED");self.assertEqual(p["write_exclusion"],"NOT_ATTESTED")
        self.assertEqual(p["remote_recheck"],"REQUIRED");self.assertEqual(p["authority"],"TERMUX_UNCHANGED")
        for q in (self.bind(physical="4"*64),self.bind(report=b"other"),self.bind(changed={"notification_inbox"})):
            self.assertNotEqual(r.sha(r.canonical(p)),r.sha(r.canonical(q)))
        with self.assertRaisesRegex(r.Blocked,"R71_BIND_SCOPE"):self.bind(changed={"ledger"})
    def test_no_apply_or_remote_cli(self):
        for mode in ("--apply","--remote","--start","--rollback","--promote"):
            with self.assertRaisesRegex(r.Blocked,"R71_REVIEW_ONLY"):r.main([mode])
if __name__=="__main__":unittest.main()
