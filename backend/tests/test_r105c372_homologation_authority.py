"""R105C372 offline authorization candidate tests; no DB or runtime."""
import ast
from pathlib import Path
import re
from copy import deepcopy
import unittest
from uuid import uuid4
from backend.scripts import frfinance_r105c372_homologation_authority as a

NOW = 1800000000
def uid():
    return str(uuid4())

def fixture(stage="DRAFT", **bindings):
    scope = dict(release=a.RELEASE, stage=stage, permit=uid(), official=uid(),
                 tenant=uid(), admin=uid(), reviewer=uid(), invitation=uid(), acceptance=uid(),
                 member=None, cycle=None, membership=None, contract_b=None, contract_b_sha256=None,
                 calendar=None, policy_hash=None, baseline_sha256="1"*64, draft_sha256="2"*64,
                 not_before=NOW-1, expires_at=NOW+60, policy=deepcopy(a.POLICY))
    if stage != "DRAFT":
        scope.update(contract_b=uid(), contract_b_sha256="3"*64,
                     calendar=dict(start="2027-01-10", first_due="2027-01-10",
                                   last_due="2027-12-10", closing="2027-12-20"))
    if stage == "ADMISSION":
        scope.update(member=uid(), cycle=uid(), membership=uid(), policy_hash="4"*64)
    scope.update(bindings)
    requests = []
    for name in a.ACTIONS[stage]:
        payload = {}
        if name == "ACCEPT_CONTRACT_B":
            payload = {k: scope[k] for k in ("contract_b", "contract_b_sha256")}
        elif name == "OPEN_MANUAL_CYCLE":
            payload = {k: deepcopy(scope[k]) for k in
                       ("policy", "calendar", "contract_b", "contract_b_sha256")}
        elif stage == "ADMISSION":
            payload = {k: scope[k] for k in ("cycle", "member", "membership",
                       "contract_b", "contract_b_sha256", "policy_hash")}
            payload.update(quotas=1, joined=scope["calendar"]["first_due"])
        requests.append(dict(tenant=scope["tenant"], actor=scope["member"] if
                             name == "ACCEPT_POLICY" else scope["admin"],
                             name=name, request_id=uid(), payload=payload))
    scope["actions"] = [dict(name=r["name"], request_id=r["request_id"],
                              payload_sha256=a.digest(r["payload"])) for r in requests]
    facts = {k: deepcopy(scope[k]) for k in ("official", "tenant", "admin", "reviewer",
        "invitation", "acceptance", "member", "cycle", "membership", "contract_b",
        "contract_b_sha256", "calendar", "policy_hash", "baseline_sha256", "draft_sha256")}
    facts.update(flags=deepcopy(a.FLAGS), revoked=False, canonical_identity_proof=True,
        commercial_rows=0, official_unchanged=True, synthetic_identities=True,
        external_links=0, member_count=2 if stage=="ADMISSION" else 1, existing_obligations=0,
        tenant_state="RASCUNHO_INATIVO" if stage=="DRAFT" else "ATIVO",
        admin_contract_b=stage=="ADMISSION", member_contract_b=stage=="ADMISSION",
        member_verified=stage=="ADMISSION", cycle_count=1 if stage=="ADMISSION" else 0,
        cycle_mode="MANUAL" if stage=="ADMISSION" else None,
        invite_verified=False, consent_verified=False, completed=[])
    return scope, facts, requests

def check(scope, facts, request, *, approved=None, now=NOW):
    return a.review(scope, approved_digest=a.digest(scope) if approved is None else approved,
                    facts=facts, request=request, now=now)

class TestAuthority(unittest.TestCase):
    def test_all_review_stages_never_runtime(self):
        for stage in a.ACTIONS:
            scope, facts, requests = fixture(stage)
            for i, req in enumerate(requests):
                if i:
                    facts["admin_contract_b"]=True
                    facts["invite_verified"]=True
                if i==2:
                    facts["consent_verified"]=True
                result=check(scope,facts,req)
                self.assertEqual(result["status"],"REVIEW_ONLY_MATCH")
                self.assertIs(result["runtime_authorized"],False)
                self.assertEqual(result["commercial_license"],"UNCHANGED")
                facts["completed"].append(deepcopy(scope["actions"][i]))
            with self.assertRaises(a.Denied):
                check(scope,facts,requests[-1])

    def test_trust_scope_and_expiry(self):
        s,f,[r]=fixture()
        approved=a.digest(s)
        for key,value in (("tenant",s["official"]),("admin",s["reviewer"]),
                          ("reviewer",s["admin"]),("expires_at",NOW+7201),
                          ("baseline_sha256","5"*64),("stage","CYCLE")):
            with self.subTest(key=key):
                altered=deepcopy(s); altered[key]=value
                with self.assertRaises(a.Denied):
                    check(altered,f,r,approved=approved)
        for now in (s["not_before"]-1,s["expires_at"],True):
            with self.assertRaises(a.Denied):
                check(s,f,r,now=now)
        with self.assertRaises(a.Denied):
            check(s,f,r,approved="0"*64)

    def test_untrusted_facts_denied(self):
        s,f,[r]=fixture()
        for key,value in (("revoked",True),("official_unchanged",False),
            ("canonical_identity_proof",False),("synthetic_identities",False),
            ("commercial_rows",1),("commercial_rows",False),("external_links",1),
            ("member_count",2),("existing_obligations",1),("tenant",s["official"]),
            ("invitation",uid()),("acceptance",uid()),("tenant_state","ATIVO"),
            ("cycle_count",1),("draft_sha256","9"*64)):
            with self.subTest(key=key):
                altered=deepcopy(f); altered[key]=value
                with self.assertRaises(a.Denied):
                    check(s,altered,r)
        for key in a.FLAGS:
            altered=deepcopy(f); altered["flags"][key]="ON"
            with self.assertRaises(a.Denied):
                check(s,altered,r)
        altered=deepcopy(f); altered["unknown"]=True
        with self.assertRaises(a.Denied):
            check(s,altered,r)

    def test_requests_cross_tenant_role_and_commercial(self):
        s,f,[r]=fixture()
        for key,value in (("tenant",s["official"]),("actor",s["reviewer"]),
                          ("name","PAY"),("name","RECORD"),("name","GRANT_EXECUTE"),
                          ("request_id",uid()),("payload",{"mode":"HYBRID"})):
            altered=deepcopy(r); altered[key]=value
            with self.assertRaises(a.Denied):
                check(s,f,altered)

    def test_order_contract_and_policy(self):
        s,f,rs=fixture("CYCLE")
        with self.assertRaises(a.Denied):
            check(s,f,rs[1])
        f["completed"]=[deepcopy(s["actions"][0])]
        with self.assertRaises(a.Denied):
            check(s,f,rs[1])
        f["admin_contract_b"]=True
        check(s,f,rs[1])
        for key,value in (("mode","HYBRID"),("quota_cents",14999),("admin_bps",1600),("quotas",2)):
            altered=deepcopy(rs[1]); altered["payload"]["policy"][key]=value
            # Even a newly matching digest cannot bypass fixed policy.
            ss=deepcopy(s); ss["actions"][1]["payload_sha256"]=a.digest(altered["payload"])
            with self.assertRaises(a.Denied):
                check(ss,f,altered)

    def test_member_binding_and_consent(self):
        s,f,rs=fixture("ADMISSION")
        f["completed"]=deepcopy(s["actions"][:1])
        with self.assertRaises(a.Denied):
            check(s,f,rs[1])
        f["invite_verified"]=True
        check(s,f,rs[1])
        bad=deepcopy(rs[1]); bad["actor"]=s["admin"]
        with self.assertRaises(a.Denied):
            check(s,f,bad)
        f["completed"]=deepcopy(s["actions"][:2])
        with self.assertRaises(a.Denied):
            check(s,f,rs[2])
        f["consent_verified"]=True
        check(s,f,rs[2])
        for key in ("membership","cycle","policy_hash","member"):
            bad=deepcopy(rs[2]); bad["payload"][key]=uid()
            with self.assertRaises(a.Denied):
                check(s,f,bad)

    def test_scope_structural_rejections(self):
        s,f,[r]=fixture()
        for key,value in (("official",s["tenant"]),("permit",s["admin"]),
                          ("policy",dict(a.POLICY,quota_cents=True)),("actions",[]),
                          ("stage",[]),("not_before",True)):
            bad=deepcopy(s); bad[key]=value
            with self.assertRaises(a.Denied):
                check(bad,f,r)
        bad=deepcopy(s); bad["actions"][0]["request_id"]=s["permit"]
        with self.assertRaises(a.Denied):
            check(bad,f,r)

    def test_canonical_bound_sql_parameters(self):
        # psycopg parses percent markers in parameterized queries even
        # inside SQL string literals; keep the email suffix a bound value.
        path=Path(__file__).with_name("r105c370_canonical_nonpayment_ci.py")
        tree=ast.parse(path.read_text(encoding="utf-8"))
        fn=next(n for n in tree.body if isinstance(n,ast.FunctionDef)
                and n.name=="exercise_authority_candidate")
        queries=[n for n in ast.walk(fn) if isinstance(n,ast.Call)
                 and isinstance(n.func,ast.Attribute) and n.func.attr=="execute"]
        self.assertEqual(len(queries),2)
        for call in queries:
            self.assertEqual(len(call.args),2)
            sql,params=call.args
            self.assertIsInstance(sql,ast.Constant)
            self.assertIsInstance(params,ast.Tuple)
            self.assertIsNone(re.search(r"%(?![sbt%])",sql.value))
            self.assertEqual(sql.value.count("%s"),len(params.elts))
        query=next(call for call in queries if "u.email LIKE" in call.args[0].value)
        self.assertIn("u.email LIKE %s",query.args[0].value)
        self.assertEqual(query.args[1].elts[0].value,"%@example.invalid")
