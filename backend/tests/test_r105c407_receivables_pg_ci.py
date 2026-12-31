"""R105C407: compose M5800/M4410/M6600 with mocked GET and settlement.

Run after M5800 in the same isolated PG18 chain. No real provider or money.
"""
from dataclasses import replace
from datetime import date, datetime, timezone
import hashlib
import hmac
import json
import os
from urllib.parse import unquote, urlparse
from uuid import UUID

import asyncpg
import httpx
import pytest

from app.mp_orders_holds import StagingReconciliationHolds
from app.mp_orders_reservation import StagingOrdersJournal
from app.mp_orders_settlement import AuthenticatedSettlementRow
from app.mp_orders_webhook_pg import StagingSignedOrdersInbox
from app.mp_provider_account_contract import AccountPurpose, MercadoPagoAccountBinding
from app.pix_automation_contract import FinancialOperationBlocked, ObligationKind, PaymentObligation
from app.r105c397_incoming_pix import IncomingPixCandidate, MemberReceivableScope, scoped_command

TENANT, CYCLE, MEMBER, OBLIGATION = (
    UUID("ffffffff-0000-4000-8000-0000000000" + suffix)
    for suffix in ("11", "31", "21", "44")
)
ORDER = "ORD01HRYFWNYRE1MR1E60MW3X0T3Q"
PAYMENT = "PAY01HRYFXQ53Q3JPEC48MYWMR0TF"
SECRET = b"r105c407-synthetic-signature-only"
NOW = 1800000000000


def _url(name, role):
    assert os.environ.get("GITHUB_ACTIONS") == "true"
    assert os.environ.get("FRCAIXINHA_CI_ISOLATED") == "1"
    assert os.environ.get("PRODUCTION") == "BLOCKED"
    p = urlparse(os.environ[name])
    assert p.scheme == "postgresql" and p.hostname == "127.0.0.1"
    assert p.port == 5432 and p.path == "/frcaixinha_staging"
    assert unquote(p.username or "") == role
    return os.environ[name]


@pytest.mark.asyncio
async def test_durable_reservation_inbox_hold_and_balanced_preview():
    admin = await asyncpg.connect(_url("CI_M5800_ADMIN_URL", "postgres"))
    financial = await asyncpg.create_pool(
        _url("CI_M5800_WORKER_URL", "frcaixinha_mp_financial_worker")
    )
    webhook = await asyncpg.create_pool(
        _url("CI_M4410_WEBHOOK_WORKER_URL", "frcaixinha_mp_webhook_ingest")
    )
    try:
        assert int(await admin.fetchval("SHOW server_version_num")) // 10000 == 18
        tables = ("ledger_entries", "mp_pix_receipts_staging",
                  "mp_pix_settlement_evidence_staging")
        before = [await admin.fetchval("SELECT count(*) FROM public." + t) for t in tables]
        scope = MemberReceivableScope(
            TENANT, CYCLE, MEMBER, OBLIGATION, ObligationKind.CONTRIBUTION,
            None, "TENANT_MEMBER", True, True, True,
        )
        obligation = PaymentObligation(
            TENANT, CYCLE, MEMBER, OBLIGATION, ObligationKind.CONTRIBUTION,
            15000, 0, date(2027, 3, 10), "policy-2027-ci", "2002", "HOMOLOGACAO",
        )
        binding = MercadoPagoAccountBinding(
            "2002", AccountPurpose.TENANT_FINANCIAL, TENANT, True, True,
            "HOMOLOGACAO", True,
        )
        command = scoped_command(scope, obligation, binding, (binding,))
        journal = StagingOrdersJournal(financial, tenant_id=TENANT, provider_account_id="2002")
        inbox = StagingSignedOrdersInbox(webhook, tenant_id=TENANT, provider_account_id="2002")

        class Statements:
            row = None
            async def fetch(self, **kwargs):
                assert kwargs == dict(tenant_id=TENANT, provider_account_id="2002",
                                      order_id=ORDER, payment_id=PAYMENT)
                return self.row

        statements = Statements()
        calls = []
        async def handler(req):
            calls.append(req.method)
            assert req.method == "GET"
            assert str(req.url) == "https://api.mercadopago.com/v1/orders/" + ORDER
            assert req.headers["authorization"] == "Bearer R105C397-SYNTHETIC-NOT-A-TOKEN"
            return httpx.Response(200, json={
                "id": ORDER, "type": "online", "processing_mode": "automatic",
                "external_reference": command.external_reference, "total_amount": "150.00",
                "live_mode": False, "user_id": "2002", "status": "processed",
                "status_detail": "accredited", "transactions": {"payments": [{
                    "id": PAYMENT, "amount": "150.00", "status": "processed",
                    "status_detail": "accredited", "payment_method": {
                        "id": "pix", "type": "bank_transfer",
                    },
                }]},
            })

        candidate = IncomingPixCandidate(
            transport=httpx.MockTransport(handler), journal=journal, inbox=inbox,
            statements=statements, binding=binding, registry=(binding,),
            holds=StagingReconciliationHolds(journal),
        )
        checkout = await candidate.prepare_checkout(
            scope=scope, obligation=obligation, payer_email="member@example.invalid"
        )
        assert checkout.order_id == ORDER and checkout.payment_id == PAYMENT
        assert not calls
        raw = json.dumps({
            "id": "r105c407-event", "type": "order", "api_version": "v1",
            "action": "order.processed", "user_id": "2002", "live_mode": False,
            "data": {"id": ORDER, "status": "processed"},
        }).encode()
        request_id = "r105c407-request"
        signature = hmac.new(
            SECRET, f"id:{ORDER};request-id:{request_id};ts:{NOW};".encode(),
            hashlib.sha256,
        ).hexdigest()
        args = dict(scope=scope, obligation=obligation, raw=raw, data_id=ORDER,
                    query_type="order", request_id=request_id,
                    signature=f"ts={NOW},v1={signature}", webhook_secret=SECRET, now_ms=NOW)
        assert await candidate.notification_preview(**args) is None
        assert await candidate.notification_preview(**args) is None
        at = datetime(2027, 3, 10, tzinfo=timezone.utc)
        statement = AuthenticatedSettlementRow(
            TENANT, "2002", ORDER, PAYMENT, command.external_reference,
            "R105C407-SYNTHETIC", "a"*64, "BRL", 15000, 300, 14700,
            "SETTLED", at, at, True, True, True,
        )
        statements.row = replace(statement, collector_id="9999")
        with pytest.raises(FinancialOperationBlocked):
            await candidate.notification_preview(**args)
        statements.row = statement
        plan = await candidate.notification_preview(**args)
        assert plan.debits == plan.credits == 15000
        assert plan.net_cents == 14700
        assert not plan.ready_for_database_commit
        assert not plan.ledger_written and not plan.bank_reconciled
        for _ in range(10):
            assert await candidate.notification_preview(**args) == plan
        assert calls == ["GET"]*14
        assert await admin.fetchval(
            "SELECT count(*) FROM public.mp_signed_order_inbox_staging "
            "WHERE tenant_id=$1 AND event_id='N_r105c407-event'", TENANT
        ) == 1
        holds = await admin.fetch(
            "SELECT reason_code, evidence_fingerprint, financial_effect_applied "
            "FROM public.mp_orders_reconciliation_holds_staging "
            "WHERE tenant_id=$1 AND operation_id=$2", TENANT, command.operation_id
        )
        assert {r["reason_code"] for r in holds} == {"BANK_MISSING", "STATUS_CONFLICT"}
        assert all(r["evidence_fingerprint"] == hashlib.sha256(raw).hexdigest()
                   and not r["financial_effect_applied"] for r in holds)
        assert [await admin.fetchval("SELECT count(*) FROM public." + t) for t in tables] == before
        with pytest.raises(FinancialOperationBlocked):
            await journal.atomic_post_once(command=command, bank=None, loan_allocation=None)
    finally:
        await webhook.close()
        await financial.close()
        await admin.close()
