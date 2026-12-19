import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3b4_r14 as r
from test_m18_15_f3b4_r12 import pair,report
from test_m18_15_f3b4_r13 import A,B

EXPANDED="CHECK (((length(btrim(reason)) >= 8) AND (length(btrim(reason)) <= 160)) AND (reason = btrim(reason)))"
def fixture():
    a,z=pair()
    for i in range(50):
        a["constraints"][i][3]=A
        z["constraints"][i][3]=B
    a["constraints"][50]=[*r.KEY,"c",r.CANONICAL,True,False,False]
    z["constraints"][50]=[*r.KEY,"c",EXPANDED,True,False,False]
    prefix="CREATE UNIQUE INDEX saas_one_open_payment_per_preparation ON public.saas_payment_intents USING btree (preparation_id) WHERE "
    a["indexes"][0][2]=prefix+A[6:]
    z["indexes"][0][2]=prefix+B[6:]
    return a,z
class Reason(unittest.TestCase):
    def test_canonical(self):self.assertTrue(r.matches_rule(r.CANONICAL))
    def test_expanded(self):self.assertTrue(r.matches_rule(EXPANDED))
    def test_qualified(self):
        self.assertTrue(r.matches_rule(EXPANDED.replace("length(","pg_catalog.length(").replace("btrim(","pg_catalog.btrim(")))
    def test_minimum(self):self.assertFalse(r.matches_rule(EXPANDED.replace(">= 8",">= 7")))
    def test_maximum(self):self.assertFalse(r.matches_rule(EXPANDED.replace("<= 160","<= 161")))
    def test_exclusive(self):self.assertFalse(r.matches_rule(EXPANDED.replace(">= 8","> 8")))
    def test_trim_removed(self):self.assertFalse(r.matches_rule("CHECK (length(btrim(reason)) BETWEEN 8 AND 160)"))
    def test_trim_changed(self):self.assertFalse(r.matches_rule(EXPANDED.replace("btrim(","ltrim(")))
    def test_other_schema(self):self.assertFalse(r.matches_rule(EXPANDED.replace("btrim(","public.btrim(")))
    def test_other_column(self):self.assertFalse(r.matches_rule(EXPANDED.replace("reason","description")))
    def test_or(self):self.assertFalse(r.matches_rule(EXPANDED.replace(" AND (reason"," OR (reason")))
    def test_custom_function(self):self.assertFalse(r.matches_rule(EXPANDED.replace("length(","custom_length(")))
    def test_cast(self):self.assertFalse(r.matches_rule(EXPANDED.replace("btrim(reason)","btrim(reason::varchar)")))
    def test_injection(self):self.assertFalse(r.matches_rule(EXPANDED+"; DROP TABLE x"))
    def test_review(self):
        a,z=fixture();out=r.review(report(a),report(z,True))
        self.assertEqual(out["structure_candidates"],52)
        self.assertEqual(out["unresolved_groups"],0)
        self.assertEqual(out["semantic_equivalence"],"NOT_PROVEN")
        self.assertEqual(out["exact_restore_gate"],"UNCHANGED_R3")
    def test_review_mismatch(self):
        a,z=fixture();z["constraints"][50][3]=EXPANDED.replace("<= 160","<= 161")
        out=r.review(report(a),report(z,True))
        self.assertEqual(out["structure_candidates"],51)
        self.assertEqual(out["unresolved_groups"],1)
        self.assertEqual(out["restore"],"NOT_AUTHORIZED")
    def test_scope(self):
        a,z=fixture();z["constraints"][0][3]=B.replace("OPEN","CLOSED")
        with self.assertRaises(r.b.Blocked):r.review(report(a),report(z,True))
    def test_no_apply(self):
        with self.assertRaises(r.b.Blocked):r.main(["--apply","a"*40,"unused"])
if __name__=="__main__":unittest.main()
