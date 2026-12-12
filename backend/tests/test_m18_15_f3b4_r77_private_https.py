import sys
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3b4_r77_private_https as r

ROOT=Path(__file__).resolve().parents[2]
def extra():
    return {n:(ROOT/rel).read_bytes() for n,(rel,_) in r.EXTRA.items()}

class Guards(unittest.TestCase):
    def fixture(self):
        x=r.checked_extra(extra());old=r.load_r75(x)
        ev={"approved":"a"*64,"receipt":{"candidate_entries":7,"candidate_manifest":"b"*64},
            "review":{"scope":"synthetic"}}
        prior=old.receipt_result(r.R75_HEAD,ev,r.sha(x[r.R75]),r.sha(old.journal_bytes(ev["approved"])))
        return x,old,ev,prior

    def test_exact_prior_receipt_and_tamper(self):
        x,old,ev,prior=self.fixture()
        with patch.object(r,"PRIOR_RECEIPT_SHA",r.sha(r.canonical(prior))):
            r.verify_prior(old,ev,prior,x)
            for field in ("source_head","candidate_manifest","result","authority","executor_sha256"):
                bad=dict(prior,**{field:"changed"})
                with self.assertRaises(r.Blocked):r.verify_prior(old,ev,bad,x)
        bad=dict(prior,authority="OCI")
        with patch.object(r,"PRIOR_RECEIPT_SHA",r.sha(r.canonical(bad))):
            with self.assertRaises(old.Blocked):r.verify_prior(old,ev,bad,x)

    def test_extra_exact_historical_blobs(self):
        x=extra()
        r.checked_extra(x)
        for name in x:
            with self.assertRaises(r.Blocked):r.checked_extra(dict(x,**{name:x[name]+b"x"}))
        with self.assertRaises(r.Blocked):r.checked_extra(dict(x,unexpected=b"test"))
        self.assertEqual(r.sha(x[r.R75]),"d5c0879258390e620c3624229a152245cc459b680f16b59af77227d6530cd8f1")

    def test_receipt_exact_no_promotion_or_public_listener(self):
        _,old,ev,_=self.fixture()
        head="a"*40;code="b"*64;journal=r.sha(old.journal_bytes(ev["approved"]))
        result=r.receipt_result(old,head,ev,code,journal,"c"*64)
        r.verify_result(old,r.canonical(result),head,ev,code)
        for field in ("result","authority","production","persistent_db_writes","public_listener",
                      "real_sessions","service_installations","r75_receipt_sha256","completed_intent_sha256",
                      "candidate_manifest","executor_sha256","caddy_binary_sha256"):
            with self.assertRaises(r.Blocked):
                r.verify_result(old,r.canonical(dict(result,**{field:"invalid"})),head,ev,code)

    def test_reports_require_all_markers_and_no_forged_success(self):
        markers=(*r.WORKER_MARKERS,r.NAMESPACE_MARKER)
        raw=("\n".join(markers)+"\n").encode()
        r.check_report(0,raw,markers,relay=True)
        for rc,data in ((1,raw),(0,raw+raw),(0,raw.replace(markers[0].encode(),b"")),
            (0,raw+b"R77_DIAG_NS_WORKER\n"),(1,b"R77_DIAG_FAKE\n"),
            (1,b"R77_DIAG_NS_WORKER\nR77_DIAG_NS_WORKER\n")):
            with self.assertRaises(r.Blocked):r.check_report(rc,data,markers,relay=True)
        with self.assertRaisesRegex(r.Diagnostic,"^R77_DIAG_WORKER_HTTPS$"):
            r.check_report(1,b"R77_DIAG_WORKER_HTTPS\n",markers,relay=True)

    def test_approval_bound_and_canonical_framing(self):
        h="a"*40;c="b"*64
        token=r.approval_token(h,c)
        self.assertEqual(token,r.APPROVAL+":"+h+":"+r.PRIOR_RECEIPT_SHA+":"+c)
        self.assertNotEqual(token,r.approval_token("c"*40,c))
        self.assertNotEqual(token,r.approval_token(h,"d"*64))
        with self.assertRaises(r.Blocked):r.approval_token("x",c)
        with self.assertRaises(r.Blocked):r.parse(b'{"a":1,"a":1}')
        with self.assertRaises(r.Blocked):r.parse(b'{"a": 1}')
        self.assertEqual(r.initial(b"abc"),b"\0\0\0\x03abc")

    def test_diagnostics_redact_and_preservation_precedes_success(self):
        with self.assertRaisesRegex(r.Diagnostic,"^R77_DIAG_HOST_AFTER$"):
            try:
                with r.stage("WORKER_HTTPS"):raise RuntimeError("secret password")
            finally:
                with r.stage("HOST_AFTER"):raise RuntimeError("private data")
        with self.assertRaises(r.Blocked):
            with r.stage("secret"):pass

    def test_pinned_bundle_roundtrip_and_tamper(self):
        x,old,ev,prior=self.fixture()
        raw74=(ROOT/"backend/scripts"/r.R74).read_bytes();r74=old.load_r74(raw74)
        files={n:(ROOT/r74.PAYLOAD.get(n,"backend/scripts/"+n)).read_bytes() for n in r74.PINS}
        head="a"*40;code="b"*64;plan={"synthetic":True};restore={"synthetic":True}
        with patch.object(r,"PRIOR_RECEIPT_SHA",r.sha(r.canonical(prior))), \
             patch.object(r,"checked_evidence",return_value=ev):
            token=r.approval_token(head,code)
            raw=r.pack(r74,old,head,files,raw74,x,plan,restore,prior,code,token,r.WINDOW)
            _,_,f,e,obj,out=r.unpack(raw,head,r.sha(raw))
            self.assertEqual((f,e,out),(files,x,ev))
            self.assertEqual(obj["prior"],prior)
            for key,value in (("window","invalid"),("token","invalid"),("head","c"*40)):
                tampered=r.canonical(dict(obj,**{key:value}))
                with self.assertRaises(r.Blocked):r.unpack(tampered,head,r.sha(tampered))
            with self.assertRaises(r.Blocked):r.unpack(raw,head,"f"*64)

if __name__=="__main__":unittest.main()
