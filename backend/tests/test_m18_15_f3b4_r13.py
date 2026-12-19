import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3b4_r13 as r
from test_m18_15_f3b4_r12 import pair,report
A="CHECK (((status)::text = ANY ((ARRAY['OPEN'::character varying, 'PENDING'::character varying])::text[])))"
B="CHECK (status::text = ANY (ARRAY['OPEN'::text, 'PENDING'::text]))"
MATCH="restricted_structure_match_review"
DIFF="restricted_structure_diff_review"
class Structure(unittest.TestCase):
    def test_array_cast(self):self.assertEqual(r.classification(A,B,"constraint"),MATCH)
    def test_literal_cast_chain(self):
        self.assertEqual(r.check("CHECK (status::text = ('OPEN'::varchar)::text)"),r.check("CHECK (status::text='OPEN'::text)"))
    def test_parentheses(self):self.assertEqual(r.check("CHECK (((status)))"),r.check("CHECK (status)"))
    def test_operator(self):self.assertEqual(r.classification(A,B.replace(" = "," <> "),"constraint"),DIFF)
    def test_quantifier(self):self.assertEqual(r.classification(A,B.replace("ANY","ALL"),"constraint"),DIFF)
    def test_literal(self):self.assertEqual(r.classification(A,B.replace("OPEN","CLOSED"),"constraint"),DIFF)
    def test_column_cast(self):self.assertEqual(r.classification(A,B.replace("status::text","status::varchar"),"constraint"),DIFF)
    def test_array_result_type(self):self.assertEqual(r.classification(A,B.replace("'OPEN'::text, 'PENDING'::text","'OPEN'::varchar, 'PENDING'::varchar"),"constraint"),DIFF)
    def test_null_semantics(self):
        self.assertNotEqual(r.check("CHECK (status IS NULL)"),r.check("CHECK (status IS NOT NULL)"))
    def test_boolean_precedence(self):
        self.assertNotEqual(r.check("CHECK (a OR b AND c)"),r.check("CHECK ((a OR b) AND c)"))
    def test_unknown_function(self):
        self.assertEqual(r.classification("CHECK (random()=1)","CHECK (random()=1)","constraint"),"unsupported_review")
    def test_injection(self):
        self.assertEqual(r.classification(B+"; DROP TABLE users",B,"constraint"),"unsupported_review")
    def test_typmod(self):
        self.assertEqual(r.classification("CHECK (status::varchar(1)='A')",B,"constraint"),"unsupported_review")
    def test_collation(self):
        self.assertEqual(r.classification('CHECK (status COLLATE "C" = '+ "'A')",B,"constraint"),"unsupported_review")
    def test_array_unknown(self):
        self.assertEqual(r.classification("CHECK (status::text = ANY (ARRAY['OPEN','PENDING']))",B,"constraint"),DIFF)
    def test_index_prefix(self):
        prefix="CREATE UNIQUE INDEX idx ON public.pay USING btree (preparation_id) WHERE "
        a=prefix+A[6:];z=prefix+B[6:]
        self.assertEqual(r.classification(a,z,"index"),MATCH)
        self.assertEqual(r.classification(a,z.replace("preparation_id","other_id"),"index"),DIFF)
    def test_index_not_unique(self):
        self.assertEqual(r.classification("CREATE INDEX idx ON public.pay USING btree (id) WHERE status='OPEN'","CREATE INDEX idx ON public.pay USING btree (id) WHERE status='OPEN'","index"),"unsupported_review")
    def test_shape_private(self):
        pattern=r.pattern("CHECK (private_col='hidden_value')","CHECK (other_col<>'other_hidden')")
        for x in ("private_col","hidden_value","other_col","other_hidden"):self.assertNotIn(x,pattern)
    def test_review_never_authorizes(self):
        a,z=pair();out=r.review(report(a),report(z,True))
        self.assertEqual(out["groups"],52)
        self.assertEqual(out["semantic_equivalence"],"NOT_PROVEN")
        self.assertEqual(out["apply"],"NOT_AUTHORIZED")
        self.assertEqual(out["restore"],"NOT_AUTHORIZED")
    def test_depth(self):
        self.assertEqual(r.classification("CHECK ("+"("*100+"status"+")"*100+")",B,"constraint"),"unsupported_review")
    def test_no_apply_mode(self):
        with self.assertRaises(r.b.Blocked):r.main(["--apply","a"*40,"unused"])
if __name__=="__main__":unittest.main()
