import copy
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3b4_r17 as r
from test_m18_15_f3b4_r16 import example
B=r.b;D=r.d
def case():
    raw,a,v,role,pack=example()
    target=pack()
    tables={"fixture":(("id","value"),[])}
    bc=b"backup";ec=b"review"
    record={"schema":"FR_FINANCE_R16_V1","head":r.R16_HEAD,"capture":r.m.CAPTURE,
        "backup_cipher_sha256":B.sha(bc),"evidence_cipher_sha256":B.sha(ec),
        "target":D.b64(target),"summary":r.prior.plan(a,tables,target,a)}
    return a,role,tables,bc,ec,record
class Evidence(unittest.TestCase):
    def test_valid(self):
        a,role,t,bc,ec,v=case();self.assertEqual(r.evidence(D.canonical(v),bc,ec,a,t,a),(a,role))
    def test_wrong_head(self):
        a,role,t,bc,ec,v=case();v["head"]="a"*40
        with self.assertRaises(B.Blocked):r.evidence(D.canonical(v),bc,ec,a,t,a)
    def test_wrong_capture(self):
        a,role,t,bc,ec,v=case();v["capture"]="a"*40
        with self.assertRaises(B.Blocked):r.evidence(D.canonical(v),bc,ec,a,t,a)
    def test_cipher_binding(self):
        a,role,t,bc,ec,v=case()
        for x,y in ((b"x",ec),(bc,b"x")):
            with self.assertRaises(B.Blocked):r.evidence(D.canonical(v),x,y,a,t,a)
    def test_summary_tamper(self):
        a,role,t,bc,ec,v=case();v["summary"]["production"]="READY"
        with self.assertRaises(B.Blocked):r.evidence(D.canonical(v),bc,ec,a,t,a)
    def test_noncanonical(self):
        a,role,t,bc,ec,v=case()
        with self.assertRaises(B.Blocked):r.evidence(D.canonical(v)+b"\n",bc,ec,a,t,a)
    def test_historical_data_drift(self):
        a,role,t,bc,ec,v=case()
        target=D.unb64(v["target"],r.prior.catalog.LIMIT).replace(b"1"*64,b"2"*64)
        v["target"]=D.b64(target);v["summary"]=r.prior.plan(a,t,target,a)
        with self.assertRaises(B.Blocked):r.evidence(D.canonical(v),bc,ec,a,t,a)
    def test_match(self):
        a,role,*_=case();v=r.assess(a,a,role,a,a)
        self.assertTrue(v["source_matches_backup_both_reads"])
        self.assertEqual(v["freshness"],"MATCH_AT_TWO_READS_NOT_WRITE_FREEZE")
        self.assertEqual(v["production"],"BLOCKED")
    def test_privileges(self):
        a,role,*_=case();role.update(superuser=True,bypassrls=True,createrole=True)
        v=r.assess(a,a,role,a,a)
        self.assertEqual(v["target_role_privileges"],["superuser","bypassrls","createrole"])
        self.assertEqual(v["target_role_runtime"],"NOT_AUTHORIZED")
    def test_stable_but_stale(self):
        a,role,*_=case();z=copy.deepcopy(a);z["data"]["fixture"]=(3,"x")
        v=r.assess(a,a,role,z,z)
        self.assertTrue(v["source_stable_between_reads"])
        self.assertFalse(v["source_matches_backup_both_reads"])
        self.assertEqual(v["source_backup_differences"]["data"],["fixture"])
    def test_movement(self):
        a,role,*_=case();z=copy.deepcopy(a);z["sequences"]["fixture_id_seq"]=(3,True)
        v=r.assess(a,a,role,a,z)
        self.assertFalse(v["source_stable_between_reads"])
        self.assertEqual(v["source_between_read_differences"]["sequences"],["fixture_id_seq"])
    def test_first_diff_second_match(self):
        a,role,*_=case();z=copy.deepcopy(a);z["catalog"]["acl"]=(3,"x")
        self.assertFalse(r.assess(a,a,role,z,a)["source_matches_backup_both_reads"])
    def test_no_remote_current_claim(self):
        a,role,*_=case()
        self.assertEqual(r.assess(a,a,role,a,a)["historical_e6_parity"],"EVIDENCE_ONLY_NOT_CURRENT_REMOTE")
    def test_auth_drift(self):
        a,role,*_=case();z=copy.deepcopy(a);z["data"]["sessions"]=(1,"x")
        self.assertEqual(r.assess(a,a,role,z,z)["authentication_data_drift"],["sessions"])
    def test_catalog_and_context(self):
        a,role,*_=case();z=copy.deepcopy(a);z["catalog"]["acl"]=(1,"x");z["context"]["rls_tables"]=0
        v=r.assess(a,a,role,z,z)
        self.assertEqual(v["source_backup_differences"]["catalog"],["acl"])
        self.assertEqual(v["source_backup_differences"]["context"],["rls_tables"])
    def test_custody(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);name="F3B4_recovery_review_"+"a"*32+".age";f=p/name
            raw=b"age-encryption.org/v1\nsynthetic custody"
            f.write_bytes(raw);f.chmod(0o600)
            self.assertEqual(r.read_cipher(p,name),raw)
            f.chmod(0o644)
            with self.assertRaises(B.Blocked):r.read_cipher(p,name)
    def test_name(self):
        with self.assertRaises(B.Blocked):r.read_cipher(Path("/unused"),"../file")
    def test_no_apply(self):
        with self.assertRaises(B.Blocked):r.main(["--apply","a"*40,"x","y","z"])
if __name__=="__main__":unittest.main()
