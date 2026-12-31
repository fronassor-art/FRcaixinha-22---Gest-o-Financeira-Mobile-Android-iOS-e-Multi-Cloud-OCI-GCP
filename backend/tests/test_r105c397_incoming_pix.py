"""Integrated synthetic receivables, no PostgreSQL, network, or production token."""
import asyncio
from dataclasses import replace
from datetime import date, datetime, timezone
import hashlib
import hmac
import json
import os
import unittest
from unittest.mock import patch
from uuid import UUID

import httpx

from backend.app.mp_orders_api import build_create_order_pix_request
from backend.app.mp_orders_settlement import AuthenticatedSettlementRow
from backend.app.mp_pix_execution import ProviderCredentials, ProviderRequestBlocked
from backend.app.mp_provider_account_contract import AccountPurpose, MercadoPagoAccountBinding
from backend.app.pix_automation_contract import (
    FinancialOperationBlocked, LoanDueComponents, ObligationKind, PaymentObligation,
    build_pix_command,
)
from backend.app.r105c397_incoming_pix import (
    IncomingPixCandidate, MemberReceivableScope, scoped_command,
)

T,C,M,O,L,OTHER = (UUID(int=i) for i in range(1,7))
ORD="ORD01HRYFWNYRE1MR1E60MW3X0T2P"
PAY="PAY01HRYFXQ53Q3JPEC48MYWMR0TE"
NOW=1800000000000
SECRET=b"synthetic-ci-webhook-key-only"
AT=datetime(2027,1,10,tzinfo=timezone.utc)
ENV=dict(ENVIRONMENT="ci", FRCAIXINHA_CI_ISOLATED="1",
         PIX_REAL="OFF", PAGAMENTOS_REAIS="OFF", ATIVACAO_REAL="OFF", PRODUCTION="BLOCKED")


class Journal:
    def __init__(self):
        self.lock=asyncio.Lock()
        self.saved={}
        self.uncertain=set()

    async def reserve_idempotent(self, cmd):
        async with self.lock:
            if cmd.operation_id in self.saved:
                return "EXISTS"
            self.saved[cmd.operation_id]=None
            return "NEW"

    async def lookup_checkout(self, key):
        return self.saved.get(key)

    async def write_checkout(self, cmd, checkout):
        self.saved[cmd.operation_id]=checkout

    async def mark_uncertain(self, key):
        self.uncertain.add(key)

    async def atomic_post_once(self, **kwargs):
        raise AssertionError("financial posting forbidden in R105C397")


class Inbox:
    def __init__(self):
        self.events={}

    async def persist_event(self, event):
        if event.event_id in self.events:
            if self.events[event.event_id]!=event:
                return "CONFLICT"
            return "REPLAY"
        self.events[event.event_id]=event
        return "INSERTED"


class Statements:
    def __init__(self):
        self.row=None
        self.calls=0

    async def fetch(self, **kwargs):
        self.calls+=1
        return self.row


class IncomingPixTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.env=patch.dict(os.environ,ENV)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.scope=MemberReceivableScope(T,C,M,O,ObligationKind.CONTRIBUTION,None,
                                         "TENANT_MEMBER",True,True,True)
        self.obligation=PaymentObligation(
            T,C,M,O,ObligationKind.CONTRIBUTION,15000,0,date(2027,1,10),
            "contract-2027-v1","2002","HOMOLOGACAO",
        )
        self.binding=MercadoPagoAccountBinding(
            "2002",AccountPurpose.TENANT_FINANCIAL,T,True,True,"HOMOLOGACAO",True,
        )
        self.registry=(self.binding,)
        self.journal=Journal()
        self.inbox=Inbox()
        self.statements=Statements()
        self.posts=0
        self.gets=0
        self.paid=False
        self.timeout=False
        self.bad_payment=False
        self.hold=None
        self.started=asyncio.Event()
        self.candidate=self.make()

    def make(self, transport=None):
        return IncomingPixCandidate(
            transport=httpx.MockTransport(self.handler) if transport is None else transport,
            journal=self.journal,inbox=self.inbox,statements=self.statements,
            binding=self.binding,registry=self.registry,
        )

    def command(self):
        return scoped_command(self.scope,self.obligation,self.binding,self.registry)

    async def handler(self, req):
        assert req.url.host=="api.mercadopago.com"
        assert req.headers["authorization"]=="Bearer R105C397-SYNTHETIC-NOT-A-TOKEN"
        cmd=self.command()
        if req.method=="POST":
            self.posts+=1
            assert req.url.path=="/v1/orders"
            assert req.headers["x-idempotency-key"]==cmd.idempotency_key
            body=json.loads(req.content)
            assert body["external_reference"]==cmd.external_reference
            assert body["total_amount"]=="150.00"
            self.started.set()
            if self.hold is not None:
                await self.hold.wait()
            if self.timeout:
                raise httpx.ReadTimeout("synthetic ambiguous outcome")
            processed=False
        else:
            assert req.method=="GET" and req.url.path=="/v1/orders/"+ORD
            self.gets+=1
            processed=self.paid
        status="processed" if processed else "action_required"
        detail="accredited" if processed else "waiting_transfer"
        return httpx.Response(200 if req.method=="GET" else 201,json={
            "id":ORD,"type":"online","processing_mode":"automatic",
            "external_reference":cmd.external_reference,"total_amount":"150.00",
            "live_mode":False,"user_id":"2002","status":status,"status_detail":detail,
            "transactions":{"payments":[{
                "id":("PAY"+"Z"*24 if self.bad_payment else PAY),
                "amount":"150.00","status":status,"status_detail":detail,
                "payment_method":{"id":"pix","type":"bank_transfer",
                                  "qr_code":"NONPAYABLE-SYNTHETIC-CI-ONLY",
                                  "qr_code_base64":""},
            }]},
        })

    async def checkout(self):
        return await self.candidate.prepare_checkout(
            scope=self.scope,obligation=self.obligation,payer_email="member@example.invalid")

    def notification(self, *, order=ORD, live=False, status="processed",
                     signature=None, seller="2002"):
        request="r105c397-ci-request"
        data={"id":"synthetic-event-1","type":"order","api_version":"v1",
              "action":"order.processed","user_id":seller,"live_mode":live,
              "data":{"id":order,"status":status}}
        digest=hmac.new(SECRET,f"id:{order};request-id:{request};ts:{NOW};".encode(),
                        hashlib.sha256).hexdigest()
        return dict(raw=json.dumps(data).encode(),data_id=order,query_type="order",
                    request_id=request,signature=signature or f"ts={NOW},v1={digest}",
                    webhook_secret=SECRET,now_ms=NOW)

    def statement(self):
        return AuthenticatedSettlementRow(
            T,"2002",ORD,PAY,self.command().external_reference,
            "SYNTHETIC-STMT-CI-1","a"*64,"BRL",15000,300,14700,
            "SETTLED",AT,AT,True,True,True,
        )

    async def preview(self, **changes):
        args=dict(scope=self.scope,obligation=self.obligation,**self.notification())
        args.update(changes)
        return await self.candidate.notification_preview(**args)

    async def test_contribution_pending_get_and_statement_then_balanced_preview(self):
        checkout=await self.checkout()
        self.assertIsNone(checkout.qr_code_base64)
        self.assertEqual(await self.checkout(),checkout)
        self.assertEqual(self.posts,1)
        self.assertIsNone(await self.preview())
        self.assertEqual(self.statements.calls,0)
        self.paid=True
        self.assertIsNone(await self.preview())
        self.statements.row=self.statement()
        plan=await self.preview()
        self.assertEqual((plan.debits,plan.credits),(15000,15000))
        self.assertEqual(plan.net_cents,14700)
        self.assertFalse(plan.ledger_written)
        self.assertFalse(plan.financial_effect_applied)
        self.assertEqual(len(self.inbox.events),1)
        for _ in range(10):
            self.assertEqual(await self.preview(),plan)
        self.assertEqual(self.posts,1)

    async def test_loan_allocation_interest_mora_fine_then_principal(self):
        self.scope=replace(self.scope,kind=ObligationKind.LOAN_INSTALLMENT,loan_id=L)
        self.obligation=replace(self.obligation,kind=ObligationKind.LOAN_INSTALLMENT,loan_id=L)
        await self.checkout()
        self.paid=True
        self.statements.row=self.statement()
        due=LoanDueComponents(O,T,L,1000,200,100,13700)
        plan=await self.preview(loan_due=due)
        credits={line.purpose.value:line.cents for line in plan.lines if line.side=="CR"}
        self.assertEqual(credits,{"TENANT_LOAN_RECEIVABLE":13700,
                                 "TENANT_LOAN_INTEREST_REVENUE":1000,
                                 "TENANT_LOAN_MORA_REVENUE":200,
                                 "TENANT_LOAN_FINE_REVENUE":100})
        with self.assertRaises(FinancialOperationBlocked):
            await self.preview(loan_due=replace(due,installment_id=OTHER))

    async def test_concurrent_requests_one_post_and_replay(self):
        self.hold=asyncio.Event()
        first=asyncio.create_task(self.checkout())
        await self.started.wait()
        try:
            with self.assertRaises(FinancialOperationBlocked):
                await self.checkout()
        finally:
            self.hold.set()
        checkout=await first
        self.assertEqual(await self.checkout(),checkout)
        self.assertEqual(self.posts,1)

    async def test_uncertain_post_blocks_second_post(self):
        self.timeout=True
        with self.assertRaises(ProviderRequestBlocked):
            await self.checkout()
        self.assertIn(self.command().operation_id,self.journal.uncertain)
        with self.assertRaises(FinancialOperationBlocked):
            await self.checkout()
        self.assertEqual(self.posts,1)

    async def test_foreign_scope_and_roles_denied_before_provider(self):
        for changes in (dict(tenant_id=OTHER),dict(cycle_id=OTHER),dict(member_id=OTHER),
                        dict(obligation_id=OTHER),dict(role="MASTER"),dict(role="TENANT_ADMIN"),
                        dict(contract_accepted=False),dict(membership_active=False),
                        dict(cycle_open=False)):
            with self.subTest(changes=changes),self.assertRaises(FinancialOperationBlocked):
                await self.candidate.prepare_checkout(
                    scope=replace(self.scope,**changes),obligation=self.obligation,
                    payer_email="member@example.invalid")
        self.assertEqual(self.posts,0)

    async def test_signature_live_mode_other_order_and_seller_denied(self):
        await self.checkout()
        for changes in (self.notification(signature="ts=1800000000000,v1="+"0"*64),
                        self.notification(live=True),
                        self.notification(order="ORD"+"Z"*24),
                        self.notification(seller="9999")):
            with self.subTest(changes=list(changes)),self.assertRaises(ValueError):
                await self.preview(**changes)
        self.assertEqual(self.gets,0)
        self.assertEqual(self.inbox.events,{})

    async def test_get_payment_mismatch_and_independent_statement_mismatch(self):
        await self.checkout()
        self.paid=True
        self.bad_payment=True
        with self.assertRaises(FinancialOperationBlocked):
            await self.preview()
        self.bad_payment=False
        self.statements.row=replace(self.statement(),collector_id="9999")
        with self.assertRaises(FinancialOperationBlocked):
            await self.preview()

    async def test_replayed_checkout_wrong_amount_or_settled_denied(self):
        checkout=await self.checkout()
        for bad in (replace(checkout,amount_cents=14999),replace(checkout,bank_reconciled=True)):
            self.journal.saved[checkout.operation_id]=bad
            with self.assertRaises(FinancialOperationBlocked):
                await self.checkout()
        self.assertEqual(self.posts,1)

    async def test_out_of_order_status_does_not_confirm_payment(self):
        await self.checkout()
        self.assertIsNone(await self.preview(**self.notification(status="action_required")))
        self.assertEqual(self.gets,1)
        self.assertEqual(self.statements.calls,0)

    def test_ci_and_environment_boundaries(self):
        with patch.dict(os.environ,{"PIX_REAL":"ON"}):
            with self.assertRaises(RuntimeError):
                self.make()
        with patch.dict(os.environ,{"ENVIRONMENT":"staging"}):
            with self.assertRaises(FinancialOperationBlocked):
                self.make()
        with self.assertRaises(FinancialOperationBlocked):
            self.make(transport=object())
        with self.assertRaises(FinancialOperationBlocked):
            scoped_command(self.scope,replace(self.obligation,environment="PRODUCAO"),
                           self.binding,self.registry)
        with self.assertRaises(ProviderRequestBlocked):
            build_create_order_pix_request(
                command=build_pix_command(self.obligation),
                credentials=ProviderCredentials("2002","SYNTHETIC-TEST-ONLY",
                    "PRODUCAO",True,True),payer_email="member@example.invalid")


if __name__=="__main__":
    unittest.main()
