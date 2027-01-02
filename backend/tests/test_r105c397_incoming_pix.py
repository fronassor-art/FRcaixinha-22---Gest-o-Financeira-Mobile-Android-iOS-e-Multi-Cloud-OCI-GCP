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
        self.expected_host="api.mercadopago.com"
        self.candidate=self.make()

    def make(self, transport=None, private_hop=False):
        return IncomingPixCandidate(
            transport=httpx.MockTransport(self.handler) if transport is None else transport,
            journal=self.journal,inbox=self.inbox,statements=self.statements,
            binding=self.binding,registry=self.registry,private_hop=private_hop,
        )

    def command(self):
        return scoped_command(self.scope,self.obligation,self.binding,self.registry)

    async def handler(self, req):
        assert req.url.host==self.expected_host
        if self.expected_host=="frfinance-mp-orders.internal":
            assert req.url.scheme=="http"
            assert req.headers["host"]==self.expected_host
            assert req.headers["accept-encoding"]=="identity"
            assert req.headers["connection"]=="close"
            assert not req.url.query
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

    async def test_private_hop_checkout_replay_and_get(self):
        self.expected_host="frfinance-mp-orders.internal"
        self.candidate=self.make(private_hop=True)
        first=await self.checkout()
        self.assertEqual(await self.checkout(),first)
        self.assertEqual(self.posts,1)
        self.assertIsNone(await self.preview())
        self.assertEqual(self.gets,1)
        self.paid=True
        self.statements.row=self.statement()
        plan=await self.preview()
        self.assertFalse(plan.financial_effect_applied)
        self.assertFalse(plan.ledger_written)

    async def test_private_hop_timeout_keeps_reservation(self):
        self.expected_host="frfinance-mp-orders.internal"
        self.candidate=self.make(private_hop=True)
        self.timeout=True
        with self.assertRaises(ProviderRequestBlocked):
            await self.checkout()
        self.assertIn(self.command().operation_id,self.journal.uncertain)
        with self.assertRaises(FinancialOperationBlocked):
            await self.checkout()
        self.assertEqual(self.posts,1)

    async def test_private_hop_rejects_noncanonical_and_non_synthetic(self):
        from backend.app.r105c484_private_orders_hop import (
            build_private_order_request, send_private_order,
        )
        cmd=self.command()
        cred=self.candidate._credentials(cmd)
        email="member@example.invalid"
        req=build_create_order_pix_request(command=cmd,credentials=cred,payer_email=email)
        args=dict(command=cmd,credentials=cred,payer_email=email)
        hop=build_private_order_request(request=req,**args)
        self.assertEqual(hop.content,req.content)
        self.assertEqual(hop.headers["x-idempotency-key"],cmd.idempotency_key)
        self.assertEqual(hop.url.host,"frfinance-mp-orders.internal")
        req.headers["x-idempotency-key"]="pix_"+"f"*40
        with self.assertRaises(ProviderRequestBlocked):
            build_private_order_request(request=req,**args)
        with self.assertRaises(ProviderRequestBlocked):
            build_private_order_request(request=req,**(args|{
                "credentials":replace(cred,access_token="APP_USR_NOT_A_REAL_TOKEN")}))
        with self.assertRaises(ProviderRequestBlocked):
            await send_private_order(request=req,transport=object(),**args)
        with patch.dict(os.environ,{"ENVIRONMENT":"staging"}):
            with self.assertRaises(ProviderRequestBlocked):
                build_private_order_request(request=req,**args)
        self.assertEqual(self.posts,0)

    async def test_private_hop_redirect_blocks_without_retry(self):
        requests=[]
        async def redirect(req):
            requests.append(req.url.host)
            return httpx.Response(307,headers={"location":"https://elsewhere.invalid/",
                                                "content-type":"application/json"},json={})
        self.candidate=self.make(transport=httpx.MockTransport(redirect),private_hop=True)
        with self.assertRaises(ProviderRequestBlocked):
            await self.checkout()
        with self.assertRaises(FinancialOperationBlocked):
            await self.checkout()
        self.assertEqual(requests,["frfinance-mp-orders.internal"])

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

    async def test_invalid_payer_does_not_poison_reservation(self):
        for email in ("", "not-an-email", "a@example.invalid\n", None):
            with self.assertRaises(ProviderRequestBlocked):
                await self.candidate.prepare_checkout(scope=self.scope,
                    obligation=self.obligation,payer_email=email)
        self.assertEqual(self.journal.saved,{})
        self.assertEqual(self.journal.uncertain,set())
        self.assertEqual(self.posts,0)
        await self.checkout()
        self.assertEqual(self.posts,1)

    async def test_cancelled_dispatch_is_uncertain_and_never_reposted(self):
        self.hold=asyncio.Event()
        task=asyncio.create_task(self.checkout())
        await asyncio.wait_for(self.started.wait(),timeout=2)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        key=self.command().operation_id
        self.assertIn(key,self.journal.uncertain)
        self.assertIsNone(self.journal.saved[key])
        with self.assertRaises(FinancialOperationBlocked):
            await self.checkout()
        self.assertEqual(self.posts,1)

    async def test_marker_failure_does_not_release_or_retry_cancelled_dispatch(self):
        async def unavailable(key):
            raise RuntimeError("synthetic journal unavailable")
        self.journal.mark_uncertain=unavailable
        self.hold=asyncio.Event()
        task=asyncio.create_task(self.checkout())
        await asyncio.wait_for(self.started.wait(),timeout=2)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        with self.assertRaises(FinancialOperationBlocked):
            await self.checkout()
        self.assertEqual(self.posts,1)

    async def test_forged_operation_rejected_before_journal(self):
        from backend.app.mp_orders_workflow import OrdersCollectionAutomation
        from backend.app.mp_orders_reservation import StagingOrdersJournal, OrdersStagingBlocked
        fake=replace(self.command(),idempotency_key="pix_"+"f"*40)
        workflow=OrdersCollectionAutomation(provider=self.candidate,
            journal=self.journal,statements=self.candidate)
        with self.assertRaises(FinancialOperationBlocked):
            await workflow.create(command=fake,payer_email="member@example.invalid")
        # A pool object without acquire proves the rejection precedes SQL.
        staging=StagingOrdersJournal(object(),tenant_id=T,provider_account_id="2002")
        with self.assertRaises(OrdersStagingBlocked):
            await staging.reserve_idempotent(fake)
        self.assertEqual(self.journal.saved,{})
        self.assertEqual(self.posts,0)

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


    async def test_authenticated_ci_http_member_receivables(self):
        from datetime import timedelta
        from contextlib import asynccontextmanager
        from pathlib import Path
        from fastapi import FastAPI
        from backend.app import dependencies as deps
        from backend.app.security import hash_token
        from backend.app.r105c429_http_receivables import BoundCiReceivable, create_ci_receivables_router
        from backend.app.r105c410_locked_posting import LockedAccount, LockedReceivable, prepare_locked_posting

        user,sid,foreign=UUID(int=7),UUID(int=8),UUID(int=9)
        auth_calls=[]
        resolver_calls=[]
        now=lambda: datetime.now(timezone.utc)
        auth_row=dict(user_id=user,verified_session_id=sid,active_role="TENANT_MEMBER",active_tenant_id=T,
            expires_at=now()+timedelta(minutes=10),revoked_at=None,email="synthetic@example.invalid",
            full_name="Synthetic",is_master=False,status="ACTIVE")
        class Connection:
            @asynccontextmanager
            async def transaction(self):
                yield
            async def fetchrow(self,sql,digest):
                auth_calls.append("hash")
                assert "s.token_hash=$1" in sql
                if digest!=hash_token("synthetic-ci-token"):
                    return None
                return dict(auth_row)
            async def fetch(self,sql,token):
                assert token=="synthetic-ci-token" and "auth_active_memberships" in sql
                return [dict(tenant_id=auth_row["active_tenant_id"],role=auth_row["active_role"])]
            async def fetchval(self,sql,token):
                assert token=="synthetic-ci-token" and "auth_refresh_session" in sql
                return now()+timedelta(minutes=10)
            async def close(self):
                auth_calls.append("close")
        async def connect():
            return Connection()

        payload=None
        async def read_snapshot():
            return (payload,)
        from zoneinfo import ZoneInfo
        from backend.app.v23_member_obligations_read import decode_projection, project_registered_receivable
        from backend.app.dependencies import AuthenticatedSession
        position_changes={}
        async def read_position():
            ob=bound.obligation
            data=dict(source="POSTGRESQL_RLS",tenant_id=str(T),user_id=str(user),
                role="TENANT_MEMBER",cycle_id=str(C),membership_id=str(M),year=2027,
                cycle_start="2027-01-01",cycle_end="2027-12-31",
                contributions=[],loans=[],installments=[])
            if ob.kind is ObligationKind.CONTRIBUTION:
                data["contributions"]=[dict(id=str(O),tenant_id=str(T),cycle_id=str(C),
                    membership_id=str(M),competence="2027-01",due_date="2027-01-10",
                    amount_due="150.00",amount_paid="0.00",payment_status="PENDENTE")]
            else:
                data["loans"]=[dict(id=str(L),tenant_id=str(T),cycle_id=str(C),
                    borrower_membership_id=str(M),status="DESEMBOLSADO",
                    disbursed_at="2027-01-01T00:00:00+00:00")]
                data["installments"]=[dict(id=str(O),tenant_id=str(T),loan_id=str(L),
                    installment_number=1,due_date="2027-01-10",principal_due="100.00",
                    interest_due="50.00",total_due="150.00",paid_principal="0.00",
                    paid_interest="0.00",paid_mora="0.00",paid_fine="0.00",status="PENDENTE")]
            projection=decode_projection(json.dumps(data),tenant=T,user=user,
                role="TENANT_MEMBER",year=2027,selected_cycle=C)
            session=AuthenticatedSession(str(user),"TENANT_MEMBER",str(T),
                "synthetic@example.invalid","Synthetic",False)
            result=project_registered_receivable(projection,tenant=T,year=2027,
                as_of=datetime.now(ZoneInfo("America/Belem")).date(),session=session,
                kind=ob.kind.value,obligation_id=O,loan_id=ob.loan_id)
            return {**result,**position_changes}
        bound=BoundCiReceivable(user,sid,self.scope,self.obligation,self.candidate,
                                read_registered_position=read_position)
        async def resolver(**keys):
            resolver_calls.append(keys)
            return bound  # Deliberately careless resolver; HTTP independently checks scope.
        assert 'r105c429_http_receivables' not in (Path(__file__).resolve().parents[1]/'app'/'main.py').read_text()
        app=FastAPI()
        app.include_router(create_ci_receivables_router(resolver))
        url=f"/__ci/tenants/{T}/receivables/CONTRIBUTION/{O}"
        suffix=f"?cycle_id={C}"
        headers={"Authorization":"Bearer synthetic-ci-token"}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="https://ci.invalid") as client:
            with patch.object(deps,"connect_auth_runtime",connect):
                with patch.dict(os.environ,{"ENVIRONMENT":"staging"}):
                    self.assertEqual((await client.get(url+"/quote"+suffix,headers=headers)).status_code,503)
                self.assertEqual(auth_calls,[])
                self.assertEqual((await client.get(url+"/quote"+suffix)).status_code,401)
                self.assertEqual((await client.get(url+"/quote"+suffix,headers={"Cookie":"frc_session=synthetic-ci-token"})).status_code,401)
                self.assertEqual((await client.get(url+"/quote"+suffix,headers={"Authorization":"Bearer wrong"})).status_code,401)
                self.assertEqual((await client.get(url+"/quote"+suffix,headers=[
                    ("Authorization","Bearer synthetic-ci-token"),("Authorization","Bearer wrong")])).status_code,401)
                auth_row["revoked_at"]=now()
                self.assertEqual((await client.get(url+"/quote"+suffix,headers=headers)).status_code,401)
                auth_row["revoked_at"]=None
                auth_row["active_role"]="TENANT_ADMIN"
                self.assertEqual((await client.get(url+"/quote"+suffix,headers=headers)).status_code,403)
                auth_row["active_role"]="TENANT_MEMBER"
                self.assertEqual((await client.get(url.replace(str(T),str(OTHER),1)+"/quote"+suffix,headers=headers)).status_code,403)
                auth_row["verified_session_id"]=None
                self.assertEqual((await client.get(url+"/quote"+suffix,headers=headers)).status_code,401)
                auth_row["verified_session_id"]=sid
                self.assertEqual(resolver_calls,[])
                auth_row["user_id"]=foreign
                self.assertEqual((await client.get(url+"/quote"+suffix,headers=headers)).status_code,404)
                auth_row["user_id"]=user
                self.assertEqual((await client.get(url+"/quote?cycle_id="+str(OTHER),headers=headers)).status_code,404)
                self.assertEqual((await client.get(url+"/quote"+suffix+"&member_id="+str(M),headers=headers)).status_code,422)
                self.assertEqual((await client.post(url+"/checkout"+suffix,headers=headers,json={"amount_cents":1})).status_code,422)
                self.assertEqual(self.posts,0)
                q=await client.get(url+"/quote"+suffix,headers=headers)
                self.assertEqual(q.status_code,200)
                self.assertEqual(q.headers["cache-control"],"no-store")
                self.assertEqual(q.json()["open_cents"],15000)
                self.assertIs(q.json()["pix_payable"],False)
                self.assertEqual(resolver_calls[-1]["user_id"],user)
                self.assertEqual(resolver_calls[-1]["session_id"],sid)
                self.assertEqual((await client.get(url+"/history"+suffix,headers=headers)).status_code,404)
                original=bound
                bound=replace(bound,read_registered_position=None)
                self.assertEqual((await client.post(url+"/checkout"+suffix,headers=headers)).status_code,503)
                bound=original
                for key,value in (("base_open_cents",14999),("membership_id",str(OTHER)),
                                  ("as_of","2020-01-01"),("pix_payable",True),
                                  ("base_paid_recorded_cents",False)):
                    position_changes[key]=value
                    self.assertEqual((await client.post(url+"/checkout"+suffix,headers=headers)).status_code,503)
                    position_changes.clear()
                self.assertEqual(self.posts,0)
                first=await client.post(url+"/checkout"+suffix,headers=headers)
                again=await client.post(url+"/checkout"+suffix,headers=headers)
                self.assertEqual(first.status_code,200)
                self.assertEqual(first.json(),again.json())
                self.assertEqual(self.posts,1)
                self.assertEqual(first.json()["synthetic_qr_text"],"SYNTHETIC-CI-NONPAYABLE")
                self.assertNotIn("qr_code",first.json())
                self.assertIs(first.json()["production_authorized"],False)

                # Same real plan algorithm as the PG18 commit harness, with a mock read port.
                self.paid=True
                cmd=self.command()
                checkout=await self.journal.lookup_checkout(cmd.operation_id)
                report=await self.candidate.get(command=cmd,order_id=checkout.order_id)
                st=replace(self.statement(),fee_cents=0,net_cents=15000)
                accounts=(LockedAccount(UUID(int=10),T,"1.1.1","ASSET"),
                          LockedAccount(UUID(int=11),T,"2.1.1","EQUITY"))
                plan=prepare_locked_posting(command=cmd,locked=LockedReceivable(cmd,checkout,
                    "AGUARDANDO_PROVEDOR",(),False,False,accounts),report=report,statement=st)
                bound=replace(bound,operations=((cmd,plan),),read_snapshot=read_snapshot)
                pending=await client.get(url+"/history"+suffix,headers=headers)
                self.assertEqual(pending.status_code,200)
                self.assertEqual(pending.json()["receipts"],[])
                j=plan.journal
                payload=dict(result="REPLAY",tenant_id=str(T),operation_id=cmd.operation_id,
                    obligation_id=str(O),order_id=j.order_id,payment_id=j.payment_id,
                    statement_reference=j.bank_statement_reference,statement_hash=j.source_hash,
                    journal_reference=j.journal_reference,gross_cents=15000,fee_cents=0,net_cents=15000,
                    receipt_id=str(UUID(int=12)),ledger_id=str(UUID(int=13)))
                self.assertEqual((await client.get(url+"/history"+suffix,headers=headers)).status_code,503)
                self.assertEqual((await client.post(url+"/checkout"+suffix,headers=headers)).status_code,503)
                bound=replace(bound,obligation=replace(self.obligation,already_paid_cents=15000))
                settled=await client.get(url+"/history"+suffix,headers=headers)
                self.assertEqual(settled.status_code,200)
                self.assertEqual(settled.json()["status"],"QUITADA")
                self.assertEqual(settled.json()["remaining_cents"],0)
                self.assertEqual(settled.json()["receipts"][0]["capital_cents"],15000)
                self.assertEqual((await client.post(url+"/checkout"+suffix,headers=headers)).status_code,409)
                self.assertEqual(self.posts,1)
                self.assertEqual((await client.post(url+"/payout"+suffix,headers=headers)).status_code,404)
                # Same HTTP authorizer, distinct loan/cycle/obligation branch.
                self.scope=replace(self.scope,kind=ObligationKind.LOAN_INSTALLMENT,loan_id=L)
                self.obligation=replace(self.obligation,kind=ObligationKind.LOAN_INSTALLMENT,loan_id=L)
                self.journal=Journal()
                self.candidate=self.make()
                self.paid=False
                bound=BoundCiReceivable(user,sid,self.scope,self.obligation,self.candidate,
                                        read_registered_position=read_position)
                loan_url=url.replace("CONTRIBUTION","LOAN_INSTALLMENT")
                loan_suffix=suffix+"&loan_id="+str(L)
                self.assertEqual((await client.get(loan_url+"/quote"+suffix,headers=headers)).status_code,422)
                self.assertEqual((await client.get(loan_url+"/quote"+suffix+"&loan_id="+str(OTHER),headers=headers)).status_code,404)
                loan_quote=await client.get(loan_url+"/quote"+loan_suffix,headers=headers)
                self.assertEqual(loan_quote.status_code,200)
                self.assertEqual(loan_quote.json()["obligation_kind"],"LOAN_INSTALLMENT")
                position_changes["older_installment_open"]=True
                self.assertEqual((await client.post(loan_url+"/checkout"+loan_suffix,headers=headers)).status_code,503)
                position_changes.clear()
                self.assertEqual((await client.post(loan_url+"/checkout"+loan_suffix,headers=headers)).status_code,200)
                self.assertEqual(self.posts,2)
        print("R105C429_AUTHENTICATED_CI_HTTP=PASS")


if __name__=="__main__":
    unittest.main()
