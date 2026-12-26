import copy
import contextlib
import io
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3b4_r16 as r
from test_m18_15_f3b4_backup import fixture
D=r.d;B=r.b;C=r.catalog
def example():
    raw=fixture()
    source=B.parse(raw)
    v={"section":"r16_table","name":"fixture","columns":[["id","","a",True],["value","","",True]],
        "rls":True,"force":True,"insert":True,"triggers":[],"dependencies":[]}
    role={"section":"r16_role","name":"frc_ai_owner","superuser":False,"bypassrls":False,"createrole":False}
    def pack(base=raw,table=v,account=role):
        return base+D.canonical(table)+b"\n"+D.canonical(account)+b"\n"
    return raw,source,v,role,pack
class RecoveryPlan(unittest.TestCase):
    def test_wire(self):
        raw=D.wire(b"fixture",definitions="recovery")
        self.assertEqual(D.report(raw,0,definitions="recovery"),b"fixture")
        self.assertIn(b"21_OF_21_PASS",raw)
        self.assertIn(b"APPLICATION_ROWS=FINGERPRINTS_ONLY",raw)
    def test_cross_mode(self):
        for mode in (False,True):
            with self.assertRaises(D.Blocked):D.report(D.wire(b"x",definitions="recovery"),0,definitions=mode)
            with self.assertRaises(D.Blocked):D.report(D.wire(b"x",definitions=mode),0,definitions="recovery")
    def test_wire_noise(self):
        with self.assertRaises(D.Blocked):D.report(D.wire(b"x",definitions="recovery")+b"extra\n",0,definitions="recovery")
    def test_scope(self):
        self.assertEqual(len(D.RECOVERY_FILES),21)
        self.assertEqual(len(D.DEFINITION_FILES),17)
        with self.assertRaises(D.Blocked):D.bundle("a"*40,{n:b"x" for n in D.DEFINITION_FILES},definitions="recovery")
    def test_entrypoint(self):
        for mode in ("--remote-recovery","--debian-recovery"):
            out=io.StringIO();raw=D.wire(b"x",definitions="recovery")
            with patch.object(D,"main",side_effect=lambda _: (print(raw.decode(),end=""),0)[1]),patch.object(D.signal,"signal") as sig,contextlib.redirect_stdout(out):
                self.assertEqual(D.entrypoint([mode,"a"*40]),0)
            self.assertEqual(out.getvalue().encode(),raw);self.assertEqual(sig.call_count,3)
    def test_parse(self):
        raw,a,v,role,pack=example()
        p,t,q=C.parse(pack())
        self.assertEqual(p,a);self.assertEqual(t["fixture"],v);self.assertEqual(q,role)
    def test_missing(self):
        raw,a,v,role,pack=example()
        with self.assertRaises(B.Blocked):C.parse(raw+D.canonical(role)+b"\n")
    def test_scope_fk(self):
        raw,a,v,role,pack=example();v["dependencies"]=[["other","fixture"]]
        with self.assertRaises(B.Blocked):C.parse(pack())
    def test_bad_rls(self):
        raw,a,v,role,pack=example();v["force"]=False
        with self.assertRaises(B.Blocked):C.parse(pack())
    def test_dup_columns(self):
        raw,a,v,role,pack=example();v["columns"]*=2
        with self.assertRaises(B.Blocked):C.parse(pack())
    def test_role(self):
        raw,a,v,role,pack=example();role["name"]="other"
        with self.assertRaises(B.Blocked):C.parse(pack())
    def test_matching(self):
        raw,a,v,role,pack=example()
        p=r.plan(a,{"fixture":(("id","value"),[])},pack(),a)
        self.assertEqual(p["matching_tables"],1);self.assertEqual(p["restore"],"NOT_AUTHORIZED")
    def empty(self):
        raw,a,v,role,pack=example()
        raw=raw.replace(b'"count":2,"name":"fixture"',b'"count":0,"name":"fixture"').replace(b"1"*64,B.sha(b"").encode())
        return raw,a,v,role,pack
    def test_empty(self):
        raw,a,v,role,pack=self.empty()
        p=r.plan(a,{"fixture":(("id","value"),[])},pack(raw),a)
        self.assertEqual(p["empty_load_candidates"],["fixture"])
        self.assertEqual(p["load_order_candidate"],["fixture"])
    def test_conflict(self):
        raw,a,v,role,pack=example()
        p=r.plan(a,{"fixture":(("id","value"),[])},pack(raw.replace(b"1"*64,b"2"*64)),a)
        self.assertEqual(p["conflicting_tables"],["fixture"]);self.assertEqual(p["planner_blocker"],"R15_TARGET_DATA_CONFLICT")
    def test_seq(self):
        raw,a,v,role,pack=self.empty()
        p=r.plan(a,{"fixture":(("id","value"),[])},pack(raw.replace(b'"last_value":2',b'"last_value":3')),a)
        self.assertTrue(p["sequence_drift"]);self.assertEqual(p["planner_blocker"],"R15_SEQUENCE_DRIFT")
    def test_column_trigger_privilege(self):
        raw,a,v,role,pack=self.empty()
        v["columns"][1][3]=False;v["triggers"]=[["trigger","D",False,True]]
        role["bypassrls"]=True
        p=r.plan(a,{"fixture":(("id","wrong"),[])},pack(raw),a)
        for k in ("column_drift","rls_or_insert_review","insert_trigger_review","disabled_trigger_review"):
            self.assertEqual(p[k],["fixture"])
        self.assertTrue(p["target_role_privileged"])
    def test_catalog_drift(self):
        raw,a,v,role,pack=example()
        expected=copy.deepcopy(a);expected["catalog"]["acl"]=(1,"x")
        with self.assertRaises(B.Blocked):r.plan(a,{"fixture":(("id","value"),[])},pack(),expected)
    def test_sql_readonly(self):
        for mode in ("ci","oracle"):
            q=C.sql(mode)
            self.assertTrue(q.endswith("ROLLBACK;\n"))
            self.assertIn("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;",q)
            self.assertIn("has_column_privilege",q)
            self.assertNotIn("SET ROLE",q)
            self.assertNotIn("ALTER TABLE",q)
    def test_no_apply(self):
        with self.assertRaises(B.Blocked):r.main(["--apply","a"*40,"x","y"])
if __name__=="__main__":unittest.main()
