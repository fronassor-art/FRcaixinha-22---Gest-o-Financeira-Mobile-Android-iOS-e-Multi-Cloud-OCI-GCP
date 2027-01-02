import hashlib
import json
from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3b4_r9 as r
from test_m18_15_f3b4_backup import fixture

def evidence(groups):
    lines=[]
    for line in fixture().splitlines():
        row=json.loads(line)
        if row["section"] not in ("context","catalog"):continue
        if row["section"]=="catalog" and row["name"] in r.SECTIONS:
            name=row["name"]
            body=json.dumps(groups.get(name,[]),ensure_ascii=False)
            row["count"]=len(groups.get(name,[]))
            row["sha256"]=hashlib.sha256(body.encode()).hexdigest()
            lines.append({"section":"detail","name":name,"body":body})
        lines.append(row)
    return b"\n".join(r.cap.canonical(row) for row in lines)+b"\n"

REL=["credentials","r","owner",True,True,"p","d",None]
CON=["credentials","c_check","c","CHECK (id > 0)",True,False,False]
POL=["credentials","deny","r",True,["app"],"false",None]
ACL=["function","[\"auth\", \"uuid\"]","owner","app","owner","EXECUTE",False]

class Review(unittest.TestCase):
    def test_same(self):
        a=evidence({"relations":[REL],"constraints":[CON],"policies":[POL],"acl":[ACL]})
        result=r.review(a,a)
        self.assertTrue(all(not x for x in result["counts"].values()))
        self.assertEqual(result["restore"],"NOT_AUTHORIZED_BY_REVIEW")
    def test_rls_downgrade(self):
        weak=REL.copy();weak[3:5]=[False,False]
        result=r.review(evidence({"relations":[weak]}),evidence({"relations":[REL]}))
        self.assertEqual(result["counts"]["relations"],{"source_rls_weaker":1})
        self.assertFalse(result["credentials_source"]["force"])
        self.assertTrue(result["credentials_candidate"]["force"])
    def test_rls_reverse(self):
        weak=REL.copy();weak[4]=False
        self.assertEqual(r.review(evidence({"relations":[REL]}),evidence({"relations":[weak]}))["counts"]["relations"],{"candidate_rls_weaker":1})
    def test_validation_difference(self):
        x=CON.copy();x[4]=False
        self.assertEqual(r.review(evidence({"constraints":[x]}),evidence({"constraints":[CON]}))["counts"]["constraints"],{"source_unvalidated":1})
    def test_validation_reverse(self):
        x=CON.copy();x[4]=False
        self.assertEqual(r.review(evidence({"constraints":[CON]}),evidence({"constraints":[x]}))["counts"]["constraints"],{"candidate_unvalidated":1})
    def test_definition_change(self):
        x=CON.copy();x[3]="CHECK (id > 1)"
        self.assertEqual(r.review(evidence({"constraints":[x]}),evidence({"constraints":[CON]}))["counts"]["constraints"],{"definition_changed":1})
    def test_grants(self):
        x=ACL.copy();x[3]="other"
        v=r.review(evidence({"acl":[x]}),evidence({"acl":[ACL]}))["counts"]["acl"]
        self.assertEqual(v,{"grant_sets_changed":1,"source_only_grant_entries":1,"candidate_only_grant_entries":1})
    def test_policy_extra(self):
        self.assertEqual(r.review(evidence({}),evidence({"policies":[POL]}))["counts"]["policies"],{"candidate_only":1})
    def test_tamper(self):
        a=evidence({"relations":[REL]})
        with self.assertRaisesRegex(r.diag.Blocked,"R9_DEFINITION_BINDING"):r.parse(a.replace(b"credentials",b"credentialx"))
    def test_missing(self):
        a=evidence({})
        with self.assertRaisesRegex(r.diag.Blocked,"R9_COVERAGE"):
            r.parse(b"\n".join(x for x in a.splitlines() if json.loads(x).get("section")!="detail")+b"\n")
    def test_duplicate(self):
        a=evidence({})
        with self.assertRaisesRegex(r.diag.Blocked,"R9_DETAIL"):r.parse(a+next(x for x in a.splitlines() if json.loads(x).get("section")=="detail")+b"\n")
    def test_public_no_definitions(self):
        v=json.dumps(r.review(evidence({"acl":[ACL]}),evidence({})))
        self.assertNotIn("EXECUTE",v);self.assertNotIn("uuid",v)
    def test_no_operational_cli(self):
        with self.assertRaises(r.diag.Blocked):r.main(["--oracle"])
    def test_read_only_query(self):
        for mode in ("ci","termux","oracle"):
            q=r.sql(mode);self.assertIn("REPEATABLE READ READ ONLY",q);self.assertTrue(q.endswith("ROLLBACK;\n"))
            self.assertNotIn("FROM ONLY",q)
if __name__=="__main__":unittest.main()
