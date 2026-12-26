import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3b2_semantic_review as m

def fixture():
    rows=[dict(section="meta",name="f3b2_ci_v1",count=1,sha256="0"*64)]
    rows += [dict(section="catalog",name=n,count=2,sha256="1"*64) for n in m.CATALOG]
    rows += [dict(section="data",name="table",count=3,sha256="2"*64)]
    return rows
def raw(rows):
    return ("\n".join(json.dumps(r) for r in rows)+"\n").encode()

class TestSemantic(unittest.TestCase):
    def test_equal(self):
        self.assertEqual(m.compare(raw(fixture()),raw(fixture()))["result"],"MATCH_REVIEW_REQUIRED")
    def test_order(self):
        self.assertEqual(m.compare(raw(fixture()),raw(list(reversed(fixture()))))["result"],"MATCH_REVIEW_REQUIRED")
    def test_same_count_drift(self):
        b=fixture();b[-1]["sha256"]="3"*64
        r=m.compare(raw(fixture()),raw(b));self.assertEqual((r["data_drift"],r["catalog_drift"]),(1,0))
    def test_catalog_drift(self):
        b=fixture();b[1]["sha256"]="3"*64
        r=m.compare(raw(fixture()),raw(b));self.assertEqual((r["data_drift"],r["catalog_drift"]),(0,1))
    def test_scope_drift(self):
        b=fixture();b[-1]["name"]="other"
        self.assertTrue(m.compare(raw(fixture()),raw(b))["scope_drift"])
    def test_missing_catalog(self):
        with self.assertRaises(m.Blocked):m.parse(raw(fixture()[:1]+fixture()[2:]))
    def test_missing_data(self):
        with self.assertRaises(m.Blocked):m.parse(raw(fixture()[:-1]))
    def test_meta_count(self):
        a=fixture();a[0]["count"]=2
        with self.assertRaises(m.Blocked):m.parse(raw(a))
    def test_duplicate(self):
        a=fixture()
        with self.assertRaises(m.Blocked):m.parse(raw(a+a[-1:]))
    def test_json_duplicate_key(self):
        with self.assertRaises(m.Blocked):m.parse(b'{"name":"a","name":"b"}\n')
    def test_truncated(self):
        with self.assertRaises(m.Blocked):m.parse(raw(fixture())[:-1])
    def test_limit(self):
        a=fixture();a[-1]["count"]=m.LIMIT+1
        with self.assertRaises(m.Blocked):m.parse(raw(a))
    def test_bool(self):
        a=fixture();a[-1]["count"]=True
        with self.assertRaises(m.Blocked):m.parse(raw(a))
    def test_bad_hash(self):
        a=fixture();a[-1]["sha256"]="not-hash"
        with self.assertRaises(m.Blocked):m.parse(raw(a))
    def test_meta(self):
        a=fixture();a[0]["name"]="other"
        with self.assertRaises(m.Blocked):m.parse(raw(a))
    def test_false_acceptance(self):
        r=m.compare(raw(fixture()),raw(fixture()))
        self.assertEqual((r["authority"],r["cutover"],r["production"]),("TERMUX_UNCHANGED","NOT_AUTHORIZED","BLOCKED"))
    def test_no_operational_mode(self):
        for args in (["--apply"],["--oracle-readonly"],["--termux-readonly"],["--restore"]):
            with self.assertRaises(m.Blocked):m.main(args)
    def test_ci_gate(self):
        with patch.dict(os.environ,{"GITHUB_ACTIONS":"false"}):
            with self.assertRaises(m.Blocked):m.main(["--ci-sql"])
    def test_sql_scope(self):
        s=m.sql()
        for term in ("REPEATABLE READ READ ONLY","current_database()='frfinance_f2b_ci'",
                     "SET LOCAL row_security = off","FROM ONLY %I.%I","LIMIT 100001",
                     "ROLLBACK;","pg_get_functiondef","aclexplode","pg_auth_members"):
            self.assertIn(term,s)
        self.assertNotIn("pg_authid",s)
        self.assertTrue(s.endswith("ROLLBACK;\n"))

if __name__=="__main__":unittest.main()
