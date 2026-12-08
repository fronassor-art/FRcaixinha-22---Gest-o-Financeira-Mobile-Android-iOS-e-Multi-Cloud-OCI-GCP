import os
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3b4_r75_private_integration as r

def fixture():
    h={k:"1"*64 for k in ("original_manifest","candidate_manifest","source_manifest","journal_sha256","host_sha256","rollback_cipher_sha256")}
    h.update(candidate_manifest="2"*64,target_start_exclusion="COOPERATIVE_WINDOW_ATTESTED",
        capacity="REMEASURED_PASS",source_freshness="RECHECKED_NOT_FREEZE",physical_backup_verified="EXACT_CANDIDATE_MATCH")
    p={"version":1,"review_sha256":"3"*64,"source_head":r.RESTORE_HEAD,"executor_sha256":"4"*64,"host":h,
        "operation":"RESTORE_EXISTING_E6_ONLY","authority":"TERMUX_UNCHANGED","cutover":"NOT_AUTHORIZED","production":"BLOCKED"}
    d=r.sha(r.canonical(p))
    q={"authority":"TERMUX_UNCHANGED","candidate_entries":1,"candidate_manifest":"5"*64,"nonce":"6"*64,
        "original":"UNCHANGED","plan_sha256":d,"production":"BLOCKED","result":"PERSISTENT_CANDIDATE_VERIFIED_NOT_PROMOTED",
        "source":"TERMUX_RECHECKED_NOT_FREEZE"}
    return p,q,d
class Guards(unittest.TestCase):
    def test_receipt(self):
        p,q,d=fixture()
        self.assertEqual(r.evidence(p,q,d)["approved"],d)
        for k,v in (("production","READY"),("original","CHANGED"),("candidate_manifest",p["host"]["candidate_manifest"]),
            ("plan_sha256","a"*64),("candidate_entries",True),("result","REVIEW_ONLY_NO_WRITE")):
            with self.assertRaises(r.Blocked):r.evidence(p,{**q,k:v},d)
    def test_plan_drift_and_scope(self):
        p,q,d=fixture()
        with self.assertRaises(r.Blocked):r.evidence({**p,"cutover":"AUTHORIZED"},q,d)
        bad={**p,"cutover":"AUTHORIZED"};digest=r.sha(r.canonical(bad))
        with self.assertRaises(r.Blocked):r.evidence(bad,{**q,"plan_sha256":digest},digest)
    def test_completed_intent_only(self):
        _,_,d=fixture()
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"intent";raw=r.journal_bytes(d)
            p.write_bytes(raw);p.chmod(0o600)
            self.assertEqual(r.completed_journal(p,d,uid=os.geteuid()),r.sha(raw))
            for v in (raw.splitlines(keepends=True)[0],raw+b"\n",raw.replace(b"COMPLETE",b"FAILED")):
                p.write_bytes(v)
                with self.assertRaises(r.Blocked):r.completed_journal(p,d,uid=os.geteuid())
            p.write_bytes(raw);p.chmod(0o644)
            with self.assertRaises(r.Blocked):r.completed_journal(p,d,uid=os.geteuid())
            p.chmod(0o600);link=Path(tmp)/"link";link.symlink_to(p)
            with self.assertRaises(r.Blocked):r.completed_journal(link,d,uid=os.geteuid())
    def test_receipt_exact_journal_binding(self):
        p,q,d=fixture();ev=r.evidence(p,q,d)
        result=r.receipt_result("7"*40,ev,"8"*64,r.sha(r.journal_bytes(d)))
        self.assertEqual(r.verify_result(r.canonical(result),"7"*40,ev,"8"*64),result)
        for k,v in (("completed_intent_sha256","9"*64),("persistent_db_writes","UNKNOWN"),("candidate_manifest","9"*64)):
            with self.assertRaises(r.Blocked):r.verify_result(r.canonical({**result,k:v}),"7"*40,ev,"8"*64)
    def test_pool_real_metadata(self):
        row={"role":"frc_ai_app","login":"frc_ai_app","db":"frcaixinha_aistudio_dev","ro":"on","default_ro":"on",
            "rls":"on","ssl":True,"tls":"TLSv1.3","pid":11,"version":180006}
        self.assertEqual(r.app_row(row),11)
        for k,v in (("role","frc_ai_owner"),("db","postgres"),("ro","off"),("default_ro","off"),("rls","off"),
            ("ssl",False),("tls","TLSv1.1"),("version",170000)):
            with self.assertRaises(r.Blocked):r.app_row({**row,k:v})
    def test_exact_r74_bundle_pin_and_roundtrip(self):
        root=Path(__file__).resolve().parents[2]
        raw74=(root/"backend/scripts"/r.R74).read_bytes();old=r.load_r74(raw74)
        files={n:(root/old.PAYLOAD.get(n,"backend/scripts/"+n)).read_bytes() for n in old.PINS}
        p,q,d=fixture();ev=r.evidence(p,q,d);head="7"*40;code="8"*64
        raw=r.pack(old,head,files,raw74,ev,code,r.APPROVAL+":"+d,r.WINDOW)
        self.assertEqual(r.unpack(raw,head,r.sha(raw))[1],files)
        for token,window in ((r.APPROVAL,r.WINDOW),(r.APPROVAL+":"+d,"")):
            with self.assertRaises(r.Blocked):r.pack(old,head,files,raw74,ev,code,token,window)
        with self.assertRaises(r.Blocked):r.load_r74(raw74+b"x")
    def test_no_duplicate_or_trailing_metadata(self):
        for raw in (b'{"a":1,"a":1}',b'{"a": 1}',b'{"a":1}\n'):
            with self.assertRaises(r.Blocked):r.parse(raw)
if __name__=="__main__":unittest.main()
