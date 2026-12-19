import copy
import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3b4_r15 as r
DUMP=b"\\restrict abc123\nSET row_security = off;\nCOPY public.fixture (id, value) FROM stdin;\n1\talpha\n2\t\\N\n\\.\nSELECT pg_catalog.setval('public.fixture_id_seq', 2, true);\n\\unrestrict abc123\n"
def reports():
    source={"context":{"tables":2},"catalog":{"acl":(1,"a")},"data":{"parent":(1,"a"),"child":(1,"b")},"sequences":{"child_seq":(1,True)}}
    target=copy.deepcopy(source)
    target["data"]={k:(0,r.EMPTY) for k in source["data"]}
    return source,target
class Recovery(unittest.TestCase):
    def test_parse(self):
        t,s=r.parse_data(DUMP);self.assertEqual(t,{"fixture":(("id","value"),[(b"1",b"alpha"),(b"2",None)])})
        self.assertEqual(s,{"fixture_id_seq":(2,True)})
    def test_escaped_values(self):
        self.assertEqual(r.field(br"a\tb\nc\r\\\141\x62"),b"a\tb\nc\r\\ab")
        self.assertEqual(r.field(br"\\N"),br"\N")
    def test_unicode(self):self.assertEqual(r.field("Belém".encode()),"Belém".encode())
    def test_bad_escape(self):
        for v in (br"\q",br"\x",br"\400",br"\000",b"\xff",b"abc\\"):
            with self.subTest(v=v),self.assertRaises(r.b.Blocked):r.field(v)
    def test_truncated(self):
        with self.assertRaises(r.b.Blocked):r.parse_data(DUMP.split(b"\\.\n")[0])
    def test_duplicate(self):
        with self.assertRaises(r.b.Blocked):r.parse_data(DUMP.replace(b"\\unrestrict abc123\n",b"COPY public.fixture (id) FROM stdin;\n1\n\\.\n\\unrestrict abc123\n"))
    def test_statement(self):
        with self.assertRaises(r.b.Blocked):r.parse_data(DUMP+b"DROP TABLE fixture;\n")
    def test_width(self):
        with self.assertRaises(r.b.Blocked):r.parse_data(DUMP.replace(b"1\talpha",b"1"))
    def test_restrict(self):
        with self.assertRaises(r.b.Blocked):r.parse_data(DUMP.replace(b"\\unrestrict abc123",b"\\unrestrict other"))
    def test_wrong_schema(self):
        with self.assertRaises(r.b.Blocked):r.parse_data(DUMP.replace(b"COPY public.",b"COPY other."))
    def test_coverage(self):
        t,s=r.parse_data(DUMP)
        expected={"data":{"fixture":(2,"a")},"sequences":s}
        r.coverage(t,s,expected)
        expected["data"]["fixture"]=(1,"a")
        with self.assertRaises(r.b.Blocked):r.coverage(t,s,expected)
    def test_seq_coverage(self):
        t,s=r.parse_data(DUMP)
        with self.assertRaises(r.b.Blocked):r.coverage(t,s,{"data":{"fixture":(2,"a")},"sequences":{}})
    def test_order(self):
        a,z=reports();self.assertEqual(r.plan(a,z,z,[("child","parent")]),["parent","child"])
    def test_matching_skip(self):
        a,z=reports();z["data"]["parent"]=a["data"]["parent"]
        self.assertEqual(r.plan(a,z,z,[("child","parent")]),["child"])
    def test_conflict(self):
        a,z=reports();z["data"]["parent"]=(1,"wrong")
        with self.assertRaises(r.b.Blocked):r.plan(a,z,z,[])
    def test_cycle(self):
        a,z=reports()
        with self.assertRaises(r.b.Blocked):r.plan(a,z,z,[("child","parent"),("parent","child")])
    def test_self_cycle(self):
        a,z=reports()
        with self.assertRaises(r.b.Blocked):r.plan(a,z,z,[("child","child")])
    def test_sequence_drift(self):
        a,z=reports();z["sequences"]["child_seq"]=(2,True)
        with self.assertRaises(r.b.Blocked):r.plan(a,z,z,[])
    def test_catalog_drift(self):
        a,z=reports();old=copy.deepcopy(z);z["catalog"]["acl"]=(2,"b")
        with self.assertRaises(r.b.Blocked):r.plan(a,z,old,[])
    def test_render_injection(self):
        value=b"'; DROP TABLE users; --\n\\q"
        sql=r.render({"fixture":(("value",),[(value,)])},["fixture"],{"fixture":("value",)})
        self.assertNotIn(b"DROP TABLE",sql)
        self.assertEqual(sql.count(b"\n"),1)
        self.assertIn(b"\\x27",sql)
    def test_render_columns(self):
        t,_=r.parse_data(DUMP)
        with self.assertRaises(r.b.Blocked):r.render(t,["fixture"],{"fixture":("value","id")})
    def test_post_mismatch(self):
        a,z=reports();actual=copy.deepcopy(a);r.verify(a,z,actual)
        actual["data"]["child"]=(1,"changed")
        with self.assertRaises(r.b.Blocked):r.verify(a,z,actual)
    def test_no_apply(self):
        with self.assertRaises(r.b.Blocked):r.main(["--apply","a"*40,"x","y"])
if __name__=="__main__":unittest.main()
