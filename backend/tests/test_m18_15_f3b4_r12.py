import json
from pathlib import Path
import sys
import unittest
import tempfile
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3b4_r12 as p
from test_m18_15_f3b4_r9 import evidence
def pair():
    rel=["credentials","r",p.OWNER,False,False,"p","d",None]
    acl=[["function",json.dumps([n,", ".join(["p_user_id uuid"]*arity)]),p.OWNER,"PUBLIC",p.OWNER,"EXECUTE",False] for n,arity in p.SIGNATURES.items()]
    cons=[["credentials","test_check_"+str(i),"c","CHECK (id > 0)",True,False,False] for i in range(51)]
    index=["saas_payment_intents","saas_one_open_payment_per_preparation","CREATE INDEX x ON t (id)",True,True,True]
    left={"relations":[rel],"acl":acl,"constraints":cons,"indexes":[index]}
    right={"relations":[rel[:3]+[True,True]+rel[5:]],"policies":p.EXPECTED_POLICIES,
        "constraints":[x[:3]+["CHECK (id > 1)"]+x[4:] for x in cons],
        "indexes":[index[:2]+["CREATE INDEX x ON t (other_id)"]+index[3:]]}
    return left,right
def report(groups,delta=False):
    raw=evidence(groups)
    lines=[]
    for line in raw.splitlines():
        d=json.loads(line)
        if d["section"]=="context":
            d["rls_tables"]=int(delta);d["forced_rls_tables"]=int(delta)
        lines.append(p.r.cap.canonical(d))
    return b"\n".join(lines)+b"\n"
def run(a,z):return p.plan(report(a),report(z,True))
class Plan(unittest.TestCase):
    def test_exact(self):
        a,z=pair();v=run(a,z)
        self.assertEqual(v["candidate_security_groups"],9)
        self.assertEqual(v["remaining_groups"],52)
        self.assertEqual(v["apply"],"NOT_AUTHORIZED")
    def test_extra_grant(self):
        a,z=pair();z["acl"]=[a["acl"][0]]
        with self.assertRaises(p.b.Blocked):run(a,z)
    def test_wrong_grantee(self):
        a,z=pair();a["acl"][0][3]="frc_ai_app"
        with self.assertRaises(p.b.Blocked):run(a,z)
    def test_grant_option(self):
        a,z=pair();a["acl"][0][6]=True
        with self.assertRaises(p.b.Blocked):run(a,z)
    def test_wrong_signature(self):
        a,z=pair();a["acl"][0][1]='["rls_is_master","text"]'
        with self.assertRaises(p.b.Blocked):run(a,z)
    def test_policy_predicate(self):
        a,z=pair();z["policies"]=[x.copy() for x in z["policies"]];z["policies"][0][5]="false"
        with self.assertRaises(p.b.Blocked):run(a,z)
    def test_policy_role(self):
        a,z=pair();z["policies"]=[x.copy() for x in z["policies"]];z["policies"][0][4]=["PUBLIC"]
        with self.assertRaises(p.b.Blocked):run(a,z)
    def test_relation_downgrade(self):
        a,z=pair();z["relations"][0][4]=False
        with self.assertRaises(p.b.Blocked):run(a,z)
    def test_scope(self):
        a,z=pair();z["constraints"].pop()
        with self.assertRaises(p.b.Blocked):run(a,z)
    def test_token_spelling(self):
        self.assertEqual(p.representation("CHECK (a::varchar = 'A')","CHECK (a::text = 'A')"),"text_family_cast_spelling_review")
    def test_literal_no_rewrite(self):
        self.assertEqual(p.representation("CHECK (a = 'a::varchar')","CHECK (a = 'a::text')"),"literal_or_structure_change_review")
    def test_token_spacing(self):
        self.assertEqual(p.representation("CHECK (a = 'A')","CHECK(a='A')"),"token_equal_review")
    def test_candidate_static(self):
        self.assertEqual(p.CANDIDATE_SQL.count("REVOKE EXECUTE"),6)
        self.assertEqual(p.CANDIDATE_SQL.count("CREATE POLICY"),2)
        self.assertNotIn("CASCADE",p.CANDIDATE_SQL)
    def test_no_apply_cli(self):
        with self.assertRaises(p.b.Blocked):p.main(["--apply","a"*40,"unused"])
    def test_custody(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/("F3B4_catalog_review_"+"a"*32+".age")
            path.write_bytes(b"age-encryption.org/v1\nsynthetic review")
            path.chmod(0o600);self.assertEqual(p.read_cipher(Path(d),path.name),path.read_bytes())
            path.chmod(0o644)
            with self.assertRaises(p.b.Blocked):p.read_cipher(Path(d),path.name)
if __name__=="__main__":unittest.main()
