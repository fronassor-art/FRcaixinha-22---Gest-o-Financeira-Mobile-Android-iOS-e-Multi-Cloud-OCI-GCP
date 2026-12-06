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

class EntrypointRegression(unittest.TestCase):
    """Test the actual entrypoint lifecycle, not merely wire()/report()."""
    def invoke(self,mode,*,failure=None,public=False):
        import contextlib
        import io
        from unittest.mock import patch
        raw=d.wire(b"fixture",definitions=mode.endswith("-definitions"))
        out=io.StringIO()
        def execute(args):
            self.assertEqual(args,[mode,H])
            if failure:raise failure
            if not public:print(raw.decode("ascii"),end="")
            return 0
        with patch.object(d,"main",side_effect=execute),patch.object(d.signal,"signal") as signals,contextlib.redirect_stdout(out):
            rc=d.entrypoint([mode,H])
        return rc,out.getvalue().encode(),raw,signals
    def test_remote_definitions_no_trailer(self):
        rc,out,raw,_=self.invoke("--remote-definitions")
        self.assertEqual(out,raw)
        self.assertEqual(d.report(out,rc,definitions=True),b"fixture")
    def test_debian_definitions_no_trailer(self):
        rc,out,raw,_=self.invoke("--debian-definitions")
        self.assertEqual(out,raw)
        self.assertEqual(d.report(out,rc,definitions=True),b"fixture")
    def test_both_hops_strict(self):
        rc,out,_,_=self.invoke("--remote-definitions")
        left=d.report(out,rc,definitions=True)
        rc,out,_,_=self.invoke("--debian-definitions")
        self.assertEqual(d.report(out,rc,definitions=True),left)
    def test_legacy_modes_no_trailer(self):
        for mode in ("--remote","--debian"):
            rc,out,raw,_=self.invoke(mode)
            self.assertEqual(out,raw)
            self.assertEqual(d.report(out,rc),b"fixture")
    def test_all_private_modes_install_signals(self):
        from unittest.mock import call
        for mode in d.PRIVATE_MODES:
            _,_,_,signals=self.invoke(mode)
            self.assertEqual(signals.call_args_list,[call(sig,d.interrupted) for sig in
                (d.signal.SIGTERM,d.signal.SIGINT,d.signal.SIGHUP)])
    def test_failure_no_receipt(self):
        for mode in d.PRIVATE_MODES:
            rc,out,_,_=self.invoke(mode,failure=d.Blocked("PRIOR_WORKSPACE"))
            self.assertEqual(rc,1)
            self.assertIn(b"F3B3C_DELIVERY_REASON=PRIOR_WORKSPACE\n",out)
            self.assertIn(b"F3B3C_DELIVERY_PRODUCTION=BLOCKED\n",out)
            self.assertNotIn(b"PRIVATE_REPORT=",out)
            with self.assertRaisesRegex(d.Blocked,"PRIOR_WORKSPACE"):
                d.report(out,rc,definitions=mode.endswith("-definitions"))
    def test_interruption_no_receipt(self):
        rc,out,_,_=self.invoke("--remote-definitions",failure=KeyboardInterrupt("F3B3C_INTERRUPTED"))
        self.assertEqual(rc,1)
        self.assertNotIn(b"PRIVATE_REPORT=",out)
    def test_public_mode_retains_status(self):
        rc,out,_,_=self.invoke("--termux",public=True)
        self.assertEqual(rc,0)
        self.assertEqual(out,b"F3B3C_DELIVERY_PRODUCTION=BLOCKED\n")
    def test_original_bad_trailer_still_rejected(self):
        for mode in ("--remote-definitions","--debian-definitions"):
            rc,out,_,_=self.invoke(mode)
            with self.assertRaisesRegex(d.Blocked,"UNEXPECTED_REMOTE_OUTPUT"):
                d.report(out+b"F3B3C_DELIVERY_PRODUCTION=BLOCKED\n",rc,definitions=True)

if __name__=="__main__":unittest.main()
