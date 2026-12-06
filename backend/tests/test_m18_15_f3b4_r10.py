import json
from pathlib import Path
import sys
import unittest
import tempfile
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3b4_r10 as m
from test_m18_15_f3b4_r9 import evidence,REL,CON
from test_m18_15_f3b4_backup import fixture
d=m.delivery
H="a"*40
C="b"*40
class ReviewDelivery(unittest.TestCase):
    def test_legacy_wire(self):self.assertEqual(d.report(d.wire(b"fixture"),0),b"fixture")
    def test_new_wire(self):self.assertEqual(d.report(d.wire(b"fixture",definitions=True),0,definitions=True),b"fixture")
    def test_cross_mode_rejected(self):
        for mode in (True,False):
            with self.assertRaises(d.Blocked):d.report(d.wire(b"fixture",definitions=mode),0,definitions=not mode)
    def test_exit_rejected(self):
        with self.assertRaises(d.Blocked):d.report(d.wire(b"fixture",definitions=True),1,definitions=True)
    def test_noise_rejected(self):
        with self.assertRaises(d.Blocked):d.report(d.wire(b"fixture",definitions=True)+b"extra\n",0,definitions=True)
    def test_missing_marker(self):
        raw=d.wire(b"fixture",definitions=True)
        with self.assertRaises(d.Blocked):d.report(raw[raw.index(b"\n")+1:],0,definitions=True)
    def test_scope(self):
        self.assertEqual(len(d.FILES),16);self.assertEqual(len(d.DEFINITION_FILES),17)
        with self.assertRaises(d.Blocked):d.bundle(H,{n:b"x" for n in d.DEFINITION_FILES})
        with self.assertRaises(d.Blocked):d.bundle(H,{n:b"x" for n in d.FILES},definitions=True)
    def test_evidence(self):
        a=evidence({"relations":[REL]})
        raw=m.evidence(H,C,a,a)
        self.assertEqual(m.decode_evidence(raw,H,C)["production"],"BLOCKED")
    def test_evidence_summary_tamper(self):
        a=evidence({});raw=m.evidence(H,C,a,a)
        obj=json.loads(raw);obj["summary"]["production"]="PASS"
        with self.assertRaises(m.b.Blocked):m.decode_evidence(d.canonical(obj),H,C)
    def test_evidence_wrong_capture(self):
        a=evidence({})
        with self.assertRaises(m.b.Blocked):m.decode_evidence(m.evidence(H,C,a,a),H,H)
    def test_source_drift(self):
        with self.assertRaises(m.b.Blocked):m.bind_source(fixture(),evidence({"relations":[REL]}))
    def test_validation_suffix(self):
        weak=CON.copy();weak[3]+=" NOT VALID";weak[4]=False
        self.assertEqual(m.review.review(evidence({"constraints":[weak]}),evidence({"constraints":[CON]}))["counts"]["constraints"],{"source_unvalidated":1})
    def test_distinct_publication(self):
        with tempfile.TemporaryDirectory() as directory:
            name=m.b.persist(Path(directory),b"age-encryption.org/v1\nsynthetic review only",kind="catalog_review")
            self.assertTrue(name.startswith("F3B4_catalog_review_"))
            self.assertEqual((Path(directory)/name).stat().st_mode&0o777,0o600)
    def test_invalid_kind(self):
        with self.assertRaises(m.b.Blocked):m.b.persist(Path("/unused"),b"x",kind="../bad")
if __name__=="__main__":unittest.main()
