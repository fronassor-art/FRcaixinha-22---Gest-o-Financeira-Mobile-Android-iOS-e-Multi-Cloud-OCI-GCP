import copy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3b4_r63_fresh_compose as r
from frfinance_m18_15_f3b4_r15 import parse_data

class Composition(unittest.TestCase):
    def setUp(self):
        self.old={"sessions":(("id","value"),[(b"1",b"old")]),
                  "stable":(("id",),[(b"1",)])}
        self.new=copy.deepcopy(self.old)
        self.new["sessions"]=(("id","value"),[(b"1",b"new\n\\.\t'"),(b"2",None)])
        self.seq={"stable_id_seq":(9,True)}
        self.template=(b"CREATE TABLE public.sessions (id integer, value text);\n"
            b"COPY public.sessions (id, value) FROM stdin;\n1\told\n\\.\n"
            b"COPY public.stable (id) FROM stdin;\n1\n\\.\n"
            b"SELECT pg_catalog.setval('public.stable_id_seq', 9, true);\n"
            b"ALTER TABLE public.sessions FORCE ROW LEVEL SECURITY;\n")
        self.changed=frozenset({"sessions"})
    def run_compose(self,template=None):
        return r.compose(self.template if template is None else template,
                         self.old,self.seq,self.new,self.seq,self.changed)
    def test_exact_data_escaping(self):
        out=self.run_compose()
        self.assertIn(b"ALTER TABLE public.sessions FORCE ROW LEVEL SECURITY;\n",out)
        self.assertIn(b"COPY public.stable (id) FROM stdin;\n1\n\\.\n",out)
        self.assertNotIn(b"new\n",out)
        body=out.split(b"COPY public.sessions (id, value) FROM stdin;\n")[1].split(b"\n\\.\n")[0]
        parsed,_=parse_data(b"COPY public.sessions (id, value) FROM stdin;\n"+body+b"\n\\.\n")
        self.assertEqual(parsed["sessions"],self.new["sessions"])
    def test_missing_duplicate_and_tampered_template(self):
        for v in (self.template.replace(b"1\told",b"1\tbad"),
                  self.template.replace(b"COPY public.stable (id) FROM stdin;\n1\n\\.\n",b""),
                  self.template+self.template,self.template.replace(b", 9, true",b", 8, true")):
            with self.assertRaises(r.b.Blocked):self.run_compose(v)
    def test_outside_scope_and_column_drift(self):
        self.new["stable"]=(("id",),[(b"2",)])
        with self.assertRaises(r.b.Blocked):self.run_compose()
        self.new["stable"]=self.old["stable"]
        self.new["sessions"]=(("value","id"),[(b"x",b"1")])
        with self.assertRaises(r.b.Blocked):self.run_compose()
    def test_sequence_drift(self):
        with self.assertRaises(r.b.Blocked):
            r.compose(self.template,self.old,self.seq,self.new,{"stable_id_seq":(10,True)},self.changed)
    def test_null_empty_and_metacommands(self):
        for v in (None,b"",b"\\N",b"\\.",b"\n\\! echo bad", "ação".encode()):
            self.assertEqual(r.data.field(r.field(v)),v)

class Fingerprints(unittest.TestCase):
    def setUp(self):
        self.base={"context":{"tables":2},"catalog":{"acl":"old"},
                   "data":{"sessions":(1,"a"),"stable":(1,"b")},"sequences":{"seq":(1,True)}}
        self.protected=copy.deepcopy(self.base);self.protected["catalog"]["acl"]="protected"
        self.fresh=copy.deepcopy(self.base);self.fresh["data"]["sessions"]=(2,"c")
    def test_scope_and_postcondition(self):
        actual=copy.deepcopy(self.protected);actual["data"]=self.fresh["data"]
        with patch.object(r.retained,"content"),patch.object(r.b,"parse",side_effect=lambda x:x):
            self.assertEqual(r.plan(self.base,self.protected,self.fresh),frozenset({"sessions"}))
            r.verify_result(self.protected,self.fresh,actual)
            actual["catalog"]=self.base["catalog"]
            with self.assertRaises(r.b.Blocked):r.verify_result(self.protected,self.fresh,actual)
    def test_no_unapproved_changes(self):
        with patch.object(r.retained,"content"),patch.object(r.b,"parse",side_effect=lambda x:x):
            for section,key,value in (("data","stable",(2,"x")),("catalog","acl","new"),
                                      ("sequences","seq",(2,True)),("context","tables",3)):
                fresh=copy.deepcopy(self.fresh);fresh[section][key]=value
                with self.assertRaises(r.b.Blocked):r.plan(self.base,self.protected,fresh)
if __name__=="__main__":unittest.main()
