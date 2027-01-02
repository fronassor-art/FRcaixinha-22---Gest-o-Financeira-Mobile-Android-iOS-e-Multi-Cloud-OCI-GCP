"""Offline review of exact Pix Orders ingress to a future private egress."""
import copy
from datetime import date
from dataclasses import replace
import hashlib
import json
import unittest
from uuid import UUID

import httpx

from backend.app.mp_orders_api import build_create_order_pix_request, build_read_order_pix_request
from backend.app.mp_pix_execution import ProviderCredentials, ProviderRequestBlocked
from backend.app.pix_automation_contract import PaymentObligation, ObligationKind, build_pix_command
from backend.app.r105c480_orders_egress_review import review_order_request
from backend.scripts import frfinance_r105c480_orders_caddy_review as caddy
from backend.scripts.frfinance_r105c386_caddy_candidate import compose as identity

ORD="ORD01HRYFWNYRE1MR1E60MW3X0T2P"
TOKEN="APP_USR_SYNTHETIC_NOT_REAL_480"
EMAIL="member@example.invalid"

def uid(n): return UUID(int=n)
def digest(b): return hashlib.sha256(b).hexdigest()

class EgressReview(unittest.TestCase):
    def setUp(self):
        self.command=build_pix_command(PaymentObligation(
            tenant_id=uid(1),cycle_id=uid(2),member_id=uid(3),obligation_id=uid(4),
            kind=ObligationKind.CONTRIBUTION,expected_cents=15000,already_paid_cents=0,
            due_date=date(2027,1,10),terms_version="signed-ci-480",
            provider_account_id="2002",environment="HOMOLOGACAO"))
        self.credentials=ProviderCredentials(account_id="2002",access_token=TOKEN,
              account_binding_verified=True,capability_in=True,environment="HOMOLOGACAO")
        self.args=dict(command=self.command,credentials=self.credentials)
        self.post=build_create_order_pix_request(**self.args,payer_email=EMAIL)
        self.get=build_read_order_pix_request(**self.args,order_id=ORD)

    def check(self,req,**args):
        return review_order_request(request=req,**self.args,**args)

    def blocked(self,req,**args):
        with self.assertRaisesRegex(ProviderRequestBlocked,"^R105C480_ORDERS_EGRESS_REVIEW_BLOCKED$") as exc:
            self.check(req,**args)
        self.assertNotIn(TOKEN,str(exc.exception))
        self.assertNotIn(EMAIL,str(exc.exception))

    def clone(self,req,**kw):
        d=dict(method=req.method,url=str(req.url),headers=req.headers.raw,content=req.content)
        d.update(kw)
        return httpx.Request(**d)

    def test_positive_post_get_and_no_authority(self):
        for req,kwargs,op in ((self.post,{"payer_email":EMAIL},"CREATE_PIX_ORDER"),
                              (self.get,{"order_id":ORD},"READ_PIX_ORDER")):
            result=self.check(req,**kwargs)
            self.assertEqual(result.operation,op)
            self.assertTrue(result.request_shape_verified)
            self.assertFalse(result.network_authorized)
            self.assertFalse(result.financial_effect_applied)
            self.assertNotIn(TOKEN,repr(result))
            self.assertNotIn(ORD,repr(result))

    def test_wrong_methods_urls_and_modes(self):
        for method,url in (
            ("GET",str(self.post.url)),("PUT",str(self.post.url)),
            ("POST","http://api.mercadopago.com/v1/orders"),
            ("POST","https://api.mercadopago.com.evil.invalid/v1/orders"),
            ("POST","https://api.mercadopago.com:8443/v1/orders"),
            ("POST","https://user@api.mercadopago.com/v1/orders"),
            ("POST","https://api.mercadopago.com/v1/orders?x=1"),
            ("POST","https://api.mercadopago.com/v1/orders#fragment"),
            ("POST","https://api.mercadopago.com/v1/orders/"),
            ("POST","https://api.mercadopago.com/v1/payments"),
            ("POST","https://api.mercadopago.com/v1/orders/%2e"),
        ):
            with self.subTest(method=method,url=url):
                self.blocked(self.clone(self.post,method=method,url=url),payer_email=EMAIL)
        self.blocked(self.get,order_id=ORD+"A")
        self.blocked(self.get,order_id=ORD,payer_email=EMAIL)
        self.blocked(self.get)

    def test_payload_strict(self):
        body=json.loads(self.post.content)
        for change in ({"total_amount":"1.00"},{"processing_mode":"manual"},
                       {"external_reference":"other"},{"seller_id":"2003"},
                       {"notification_url":"https://example.invalid"},{"payer":{"email":"x@example.invalid"}},
                       {"transactions":{"payments":[{"amount":"150.00","payment_method":{"id":"card"}}]}}):
            self.blocked(self.clone(self.post,content=json.dumps(body|change).encode()),payer_email=EMAIL)
        self.blocked(self.clone(self.get,content=b"{}"),order_id=ORD)

    def test_forged_canonical_reference(self):
        fake=replace(self.command,idempotency_key="pix_"+"f"*40)
        req=build_create_order_pix_request(command=fake,credentials=self.credentials,payer_email=EMAIL)
        with self.assertRaises(ProviderRequestBlocked):
            review_order_request(request=req,command=fake,credentials=self.credentials,payer_email=EMAIL)

    def test_headers_strict(self):
        for header,value in (("authorization","Bearer DIFFERENT_SYNTHETIC"),("host","evil.invalid"),
                             ("x-idempotency-key","pix_"+"a"*40),("content-type","text/plain")):
            h=[(k,v) for k,v in self.post.headers.raw if k.decode().lower()!=header]
            self.blocked(self.clone(self.post,headers=h+[(header,value)]),payer_email=EMAIL)
        for extra in ((b"Authorization",b"Bearer DUPLICATE"),(b"X-Idempotency-Key",b"pix_duplicate"),
                      (b"Cookie",b"session=synthetic"),(b"X-Forwarded-Host",b"evil.invalid")):
            self.blocked(self.clone(self.post,headers=self.post.headers.raw+[extra]),payer_email=EMAIL)
        self.blocked(self.clone(self.get,extensions={"timeout":{}}),order_id=ORD)

class CaddyReview(unittest.TestCase):
    def setUp(self):
        self.base=identity({"admin":{"disabled":True},"apps":{"http":{"servers":{
            "srv0":{"listen":["10.0.1.46:443"],"routes":[]}}}}})
        self.raw=json.dumps(self.base).encode()
        self.gate=("CONFIG_HASH = "+repr(digest(self.raw))+"\n").encode()

    def compose(self,raw=None,gate=None,**kw):
        raw=self.raw if raw is None else raw
        gate=self.gate if gate is None else gate
        return caddy.compose_review(raw,gate,**(dict(expected_config_sha256=digest(raw),
                  expected_gate_sha256=digest(gate))|kw))

    def test_pinned_candidate_only_adds_private_orders_server(self):
        result=self.compose()
        self.assertFalse(result["network_authorized"])
        self.assertFalse(result["deployment_authorized"])
        self.assertFalse(result["binary_validation"])
        obj=json.loads(result["candidate"])
        srv=obj["apps"]["http"]["servers"].pop(caddy.SERVER)
        self.assertEqual(obj,self.base)
        self.assertEqual(srv["listen"],[caddy.LISTEN])
        self.assertNotIn("logs",srv)
        for route in srv["routes"][:2]:
            proxy=route["handle"][-1]
            self.assertEqual(proxy["upstreams"],[{"dial":"api.mercadopago.com:443"}])
            self.assertEqual(proxy["transport"]["tls"],{"server_name":"api.mercadopago.com"})
            self.assertNotIn("load_balancing",proxy)
            self.assertTrue(route["terminal"])
        self.assertEqual(srv["routes"][-1]["handle"][0]["status_code"],404)
        self.assertEqual(result["candidate_gate"].replace(result["candidate_config_sha256"].encode(),
                         digest(self.raw).encode()),self.gate)

    def test_only_two_raw_uri_shapes(self):
        self.assertEqual(caddy.route_review(caddy.HOST,"POST","/v1/orders"),"CREATE_PIX_ORDER")
        self.assertEqual(caddy.route_review(caddy.HOST,"GET","/v1/orders/"+ORD),"READ_PIX_ORDER")
        for method,path in (("POST","/v1/orders?x=1"),("POST","/v1/orders/"),("GET","/v1/orders"),
                            ("GET","/v1/orders/"+ORD+"?x=1"),("GET","/v1/orders/%4f"+ORD[1:]),
                            ("GET","/v1/orders/"+ORD+"\n"),("GET","/v1/orders/../"+ORD),
                            ("GET","/v1/payments/123"),("POST","/v1/payouts"),("POST","/oauth/token"),
                            ("GET","/users/me"),("DELETE","/v1/orders/"+ORD),("CONNECT","/v1/orders")):
            self.assertIsNone(caddy.route_review(caddy.HOST,method,path))
        self.assertIsNone(caddy.route_review("frfinance-mp-identity.internal","POST","/v1/orders"))

    def test_drift_and_hash_failure(self):
        with self.assertRaises(ValueError):
            self.compose(expected_config_sha256="0"*64)
        with self.assertRaises(ValueError):
            self.compose(expected_gate_sha256="0"*64)
        for mutation in ("extra_listener","identity","admin"):
            obj=copy.deepcopy(self.base)
            srv=obj["apps"]["http"]["servers"]
            if mutation=="extra_listener": srv["extra"]={"listen":[":9999"]}
            if mutation=="identity": srv[caddy.IDENTITY_SERVER]["routes"]=[]
            if mutation=="admin": obj["admin"]["disabled"]=False
            raw=json.dumps(obj).encode()
            with self.assertRaises(ValueError):
                self.compose(raw=raw,gate=("H="+repr(digest(raw))).encode())
        with self.assertRaises(ValueError):
            self.compose(gate=self.gate+self.gate)

if __name__=="__main__":
    unittest.main()
