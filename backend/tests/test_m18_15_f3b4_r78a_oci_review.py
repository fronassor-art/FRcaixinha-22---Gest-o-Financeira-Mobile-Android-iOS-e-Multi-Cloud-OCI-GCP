"""R78-A host review tests, no SSH or database. Synthetic proof never accepted in production."""
import copy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from types import SimpleNamespace

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"backend/scripts"))
import frfinance_m18_15_f3b4_r78a_oci_review as a
import frfinance_m18_15_f3b4_r69_persistent_review as r69

class Review(unittest.TestCase):
    def setUp(self):
        self.ev={"approved":"1"*64,"receipt":{"candidate_manifest":"2"*64,"candidate_entries":1671},
                 "review":{"kind":"fixture"}}
        self.r75=SimpleNamespace(journal_bytes=lambda _:b"journal")
        self.https={"source_head":a.R77_HEAD,"executor_sha256":a.HTTPS_CODE,
            "r75_receipt_sha256":a.PRIOR_RECEIPT_SHA,"restore_plan_sha256":self.ev["approved"],
            "candidate_manifest":self.ev["receipt"]["candidate_manifest"],"candidate_entries":1671,
            "completed_intent_sha256":a.sha(b"journal"),
            "host_review_sha256":a.sha(a.canonical(self.ev["review"])),"caddy_binary_sha256":"3"*64,
            "result":"PRIVATE_HTTPS_POOL_VERIFIED_OVERLAY_DISCARDED","authority":"TERMUX_UNCHANGED",
            "production":"BLOCKED","persistent_db_writes":"NONE","public_listener":"NONE",
            "real_sessions":"NONE","service_installations":"NONE"}
        self.deploy={"review_head":a.R78_HEAD,"r77_head":a.R77_HEAD,
            "r77_receipt_sha256":a.sha(a.canonical(self.https)),"decision":"PLAN_ONLY_NO_APPLY",
            "authority":"TERMUX_UNCHANGED","production":"BLOCKED","bind":"127.0.0.1",
            **{k:False for k in ("install_authorized","start_authorized","rollback_authorized",
                "cutover_authorized","production_authorized","public_https_authorized")}}
        self.first=({"state":"fixture"},(1671,"2"*64),"4"*64)
        self.cap=r69.capacity((1671,100000,120000),20*2**30,20*2**30,True)
        self.observed=a.assess(self.first,self.first,self.cap,self.cap,r69.capacity)

    def pins(self,deploy=None,https=None):
        return patch.multiple(a,PLAN_SHA=a.sha(a.canonical(self.deploy if deploy is None else deploy)),
            HTTPS_SHA=a.sha(a.canonical(self.https if https is None else https)))

    def test_exact_assets(self):
        a.checked_extra({n:(ROOT/rel).read_bytes() for n,(rel,_) in a.EXTRA.items()})
        self.assertEqual(a.sha((ROOT/"backend/scripts"/a.R77).read_bytes()),a.HTTPS_CODE)

    def test_fixture_not_operational(self):
        with self.assertRaisesRegex(a.Blocked,"R78A_PLAN_PIN"):
            a.checked_deploy(self.r75,self.ev,self.deploy,self.https)

    def test_bound_historical_chain(self):
        with self.pins():a.checked_deploy(self.r75,self.ev,self.deploy,self.https)
        bad=dict(self.https,candidate_entries=1672)
        plan=dict(self.deploy,r77_receipt_sha256=a.sha(a.canonical(bad)))
        with self.pins(plan,bad),self.assertRaisesRegex(a.Blocked,"R78A_HTTPS_BINDING"):
            a.checked_deploy(self.r75,self.ev,plan,bad)

    def test_reject_permission_even_if_rehashed(self):
        for key in ("install_authorized","start_authorized","cutover_authorized",
                    "rollback_authorized","production_authorized","public_https_authorized"):
            plan=dict(self.deploy,**{key:True})
            with self.subTest(key=key),self.pins(plan),self.assertRaisesRegex(a.Blocked,"R78A_PLAN_SCOPE"):
                a.checked_deploy(self.r75,self.ev,plan,self.https)

    def test_changed_plan_hash(self):
        with self.pins(),self.assertRaisesRegex(a.Blocked,"R78A_PLAN_PIN"):
            a.checked_deploy(self.r75,self.ev,dict(self.deploy,extra="x"),self.https)

    def test_approval_binding(self):
        self.assertEqual(a.approval_token("b"*40,"c"*64),
            a.APPROVAL+":"+"b"*40+":"+a.PLAN_SHA+":"+"c"*64)
        with self.assertRaises(a.Blocked):a.approval_token("0"*40,"c"*64)

    def test_stable_host_capacity_minima(self):
        low=r69.capacity((1671,100000,120000),18*2**30,18*2**30,True)
        result=a.assess(self.first,self.first,self.cap,low,r69.capacity)
        self.assertEqual(result["capacity"],low)

    def test_host_drift_rejected(self):
        with self.assertRaisesRegex(a.Blocked,"R78A_HOST_DRIFT"):
            a.assess(self.first,({"state":"changed"},self.first[1],self.first[2]),self.cap,self.cap,r69.capacity)

    def test_capacity_drift_and_insufficient_space_rejected(self):
        for cap in (r69.capacity((1671,100001,120000),20*2**30,20*2**30,True),
                    r69.capacity((1671,100000,120000),0,0,True)):
            with self.subTest(cap=cap),self.assertRaises(a.Blocked):
                a.assess(self.first,self.first,self.cap,cap,r69.capacity)

    def test_receipt_exact_and_no_apply(self):
        obj=a.receipt_result(None,None,"b"*40,self.ev,"c"*64,self.observed)
        a.verify_result(None,None,a.canonical(obj),"b"*40,self.ev,"c"*64)
        self.assertEqual(obj["database_connections"],"NONE")
        self.assertEqual(obj["deployment"],"NOT_AUTHORIZED")
        self.assertEqual(obj["oci_cloud_rules"],"NOT_REATTESTED_BY_HOST_REVIEW")
        for key,value in (("service_starts","YES"),("package_installations","YES"),
                          ("authority","OCI"),("production","READY")):
            with self.subTest(key=key),self.assertRaises(a.Blocked):
                a.verify_result(None,None,a.canonical(dict(obj,**{key:value})),"b"*40,self.ev,"c"*64)

    def test_false_capacity_and_bool_rejected(self):
        for key,value in (("pg_free_bytes",0),("archive_budget_bytes",1),("candidate_entries",True)):
            obs=copy.deepcopy(self.observed);obs["capacity"][key]=value
            with self.subTest(key=key),self.assertRaises(a.Blocked):
                a.receipt_result(None,None,"b"*40,self.ev,"c"*64,obs)

    def test_frame_limits_and_duplicate_fields(self):
        self.assertEqual(a.initial(b"x"),b"\x00\x00\x00\x01x")
        for raw in (b"",b"x"*(a.LIMIT+1)):
            with self.assertRaises(a.Blocked):a.initial(raw)
        with self.assertRaises(a.Blocked):a.parse(b'{"x":1,"x":1}')

if __name__=="__main__":unittest.main()
