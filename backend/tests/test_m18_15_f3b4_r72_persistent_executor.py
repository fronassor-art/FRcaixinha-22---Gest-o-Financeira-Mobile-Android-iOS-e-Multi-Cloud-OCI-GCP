from pathlib import Path
import json
import sys
import tempfile
import unittest
from unittest.mock import Mock,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3b4_r72_persistent_executor as r

def host():
    return dict(original_manifest="a"*64,candidate_manifest="b"*64,source_manifest="c"*64,
        journal_sha256="d"*64,host_sha256="e"*64,rollback_cipher_sha256="f"*64,
        target_start_exclusion="COOPERATIVE_WINDOW_ATTESTED",capacity="REMEASURED_PASS",
        source_freshness="RECHECKED_NOT_FREEZE",physical_backup_verified="EXACT_CANDIDATE_MATCH")

def reviewed(h):
    return {"operation":"PERSISTENT_E6_REVIEW_ONLY","target":"EXISTING_E6_CANDIDATE",
        "apply":"NOT_AUTHORIZED","authority":"TERMUX_UNCHANGED","production":"BLOCKED",
        "write_exclusion":"NOT_ATTESTED","r70_manifest_sha256":h["candidate_manifest"],
        "r70_cipher_sha256":h["rollback_cipher_sha256"]}

class Lifecycle(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name).resolve()/"intent.jsonl"
        self.host=host();self.reviewed=reviewed(self.host);self.review_pin=r.sha(r.canonical(self.reviewed))
        self.plan=r.apply_plan(self.reviewed,self.review_pin,"2"*40,"3"*64,self.host)
        self.digest=r.sha(r.canonical(self.plan));self.events=[]
        self.steps={n:Mock(side_effect=lambda n=n:self.events.append(n))
            for n in ("guard","start","transaction","verify","stop","offline")}
        self.steps["observe"]=Mock(return_value=self.host)
    def run_it(self,token=None):
        return r.execute(self.plan,self.digest,token or r.TOKEN+":"+self.digest,
            self.path,reviewed=self.reviewed,**self.steps)
    def phases(self):
        return [json.loads(l)["phase"] for l in self.path.read_text().splitlines()]
    def test_success_and_replay(self):
        result=self.run_it();self.assertEqual(result["production"],"BLOCKED")
        self.assertEqual(self.phases(),list(r.PHASES))
        self.assertEqual(self.events,["start","guard","transaction","guard","verify","guard","stop","offline"])
        with self.assertRaises(FileExistsError):self.run_it()
        self.steps["start"].assert_called_once()
    def test_wrong_approval_or_drift_no_start(self):
        with self.assertRaisesRegex(r.Blocked,"R72_APPROVAL"):self.run_it("wrong")
        self.steps["observe"].return_value={**self.host,"candidate_manifest":"9"*64}
        with self.assertRaisesRegex(r.Blocked,"R72_PRESTART_DRIFT"):self.run_it()
        self.assertFalse(self.path.exists());self.steps["start"].assert_not_called()
    def test_partial_start_stop_and_retained_intent(self):
        self.steps["start"].side_effect=RuntimeError("startup")
        with self.assertRaises(RuntimeError):self.run_it()
        self.steps["stop"].assert_called_once()
        self.steps["transaction"].assert_not_called()
        self.assertEqual(self.phases(),["INTENT","STARTING"])
    def test_transaction_failure_never_complete(self):
        self.steps["transaction"].side_effect=RuntimeError("transaction")
        with self.assertRaises(RuntimeError):self.run_it()
        self.steps["stop"].assert_called_once();self.steps["offline"].assert_not_called()
        self.assertEqual(self.phases(),["INTENT","STARTING","TRANSACTION"])
    def test_postcondition_and_offline_failure(self):
        self.steps["offline"].side_effect=RuntimeError("checksums")
        with self.assertRaises(RuntimeError):self.run_it()
        self.assertEqual(self.phases(),list(r.PHASES[:5]))
    def test_start_exclusion_and_backup_required(self):
        for key,value in (("target_start_exclusion","UNKNOWN"),("capacity","LOW"),
            ("physical_backup_verified","NOT_PROVED"),("source_freshness","DRIFT")):
            with self.assertRaisesRegex(r.Blocked,"R72_HOST_GATE"):
                r.apply_plan(self.reviewed,self.review_pin,"2"*40,"3"*64,{**self.host,key:value})
    def test_reject_different_physical_backup_and_manifest(self):
        for key in ("candidate_manifest","rollback_cipher_sha256"):
            with self.assertRaisesRegex(r.Blocked,"R72_ROLLBACK_BINDING"):
                r.apply_plan(self.reviewed,self.review_pin,"2"*40,"3"*64,{**self.host,key:"9"*64})
        altered={**self.reviewed,"apply":"AUTHORIZED"}
        with self.assertRaisesRegex(r.Blocked,"R72_PLAN_PIN"):
            r.apply_plan(altered,self.review_pin,"2"*40,"3"*64,self.host)
    def test_review_binding(self):
        frames={"reference":b"r","protected":b"p","fresh":b"f"}
        record={"remote":{"spec":{"frame_sha256":{k:r.sha(v) for k,v in frames.items()}}}}
        receipt=r.sha(r.canonical(record))
        meta={"plan":"a"*64,"manifest_sha256":"b"*64,"archive_sha256":"c"*64,"entries":1674}
        report=b"report";changed={"sessions"}
        plan=r.review.bind("2"*40,receipt,record,"a"*64,"d"*64,meta,changed,report,"e"*64,
            "2026-12-08T04:06:51+00:00")
        def validate(p):
            return r.validate_review(p,r.sha(r.canonical(p)),record=record,receipt_pin=receipt,
                physical_frame=b"frame",physical_pin="d"*64,frames=frames,head="2"*40,code_pin="e"*64,r70=Mock())
        with patch.object(r.review,"verify_physical",return_value=meta),patch.object(r.review,
                "verify_frames",return_value=({"fresh":report},changed)):
            self.assertEqual(validate(plan)[1],changed)
            with self.assertRaisesRegex(r.Blocked,"R72_REVIEW_BINDING"):
                validate({**plan,"apply":"AUTHORIZED"})
    def test_no_operational_cli(self):
        import subprocess
        p=subprocess.run([sys.executable,"-B",r.__file__,"--apply"],capture_output=True)
        self.assertNotEqual(p.returncode,0);self.assertIn(b"R72_NO_OPERATIONAL_CLI",p.stderr)

if __name__=="__main__":unittest.main()
