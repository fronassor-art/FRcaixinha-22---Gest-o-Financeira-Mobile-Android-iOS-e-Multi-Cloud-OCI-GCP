"""M4410/M4400: signed Orders HTTP path to isolated PG18 inbox."""
from __future__ import annotations
import hashlib
import hmac
import json
import os
from urllib.parse import unquote, urlparse
from uuid import UUID
import asyncpg
import httpx
import pytest
from fastapi import FastAPI
from app.mp_orders_webhook import create_orders_staging_router
from app.mp_orders_webhook_pg import StagingSignedOrdersInbox
from app.mp_webhook_staging_runtime import SellerContext

TENANT = UUID("ffffffff-0000-4000-8000-000000000011")
SECRET = b"synthetic-webhook-secret-for-pg18-ci-only"


def _url(name: str, role: str) -> str:
    assert os.environ.get("GITHUB_ACTIONS") == "true"
    assert os.environ.get("FRCAIXINHA_CI_ISOLATED") == "1"
    assert os.environ.get("PRODUCTION") == "BLOCKED"
    parsed = urlparse(os.environ[name])
    assert parsed.scheme == "postgresql" and parsed.hostname == "127.0.0.1"
    assert parsed.port == 5432
    assert unquote(parsed.path.lstrip("/")) == "frcaixinha_staging"
    assert unquote(parsed.username or "") == role
    return os.environ[name]


def _signed(*, event_id="evt-m4410-1", action="order.processed",
            status="processed", seller="2002", live=False,
            request_id="req-m4410-1"):
    order_id = "ORD01HRYFWNYRE1MR1E60MW3X0T2P"
    raw = json.dumps({
        "id": event_id, "user_id": seller, "type": "order",
        "api_version": "v1", "action": action, "live_mode": live,
        "data": {"id": order_id, "status": status},
    }, separators=(",", ":")).encode()
    ts = "1798675200"
    manifest = f"id:{order_id};request-id:{request_id};ts:{ts};".encode()
    digest = hmac.new(SECRET, manifest, hashlib.sha256).hexdigest()
    return order_id, raw, request_id, f"ts={ts},v1={digest}"


@pytest.mark.asyncio
async def test_signed_orders_route_is_durable_idempotent_and_financially_inert():
    admin = await asyncpg.connect(_url("CI_M4410_ADMIN_URL", "postgres"))
    pool = await asyncpg.create_pool(
        _url("CI_M4410_WEBHOOK_WORKER_URL", "frcaixinha_mp_webhook_ingest"),
        min_size=1, max_size=4,
    )
    try:
        identity = await admin.fetchrow(
            "SELECT current_database() AS db, "
            "current_setting('server_version_num')::int AS version"
        )
        assert identity["db"] == "frcaixinha_staging" and identity["version"] >= 180000
        ledger_before = await admin.fetchval("SELECT count(*) FROM public.ledger_entries")
        receipts_before = await admin.fetchval(
            "SELECT count(*) FROM public.mp_pix_receipts_staging"
        )
        inbox = StagingSignedOrdersInbox(
            pool, tenant_id=TENANT, provider_account_id="2002"
        )
        seller = SellerContext(TENANT, "2002", "ocid1.vaultsecret.oc1.ci-fake-only")
        calls = {"resolve": 0, "secret": 0}

        async def resolve_account(seller_id):
            calls["resolve"] += 1
            return seller if seller_id == "2002" else None

        async def load_secret(account):
            calls["secret"] += 1
            assert account == seller
            return SECRET

        app = FastAPI()
        app.include_router(create_orders_staging_router(
            resolve_account=resolve_account, load_signing_secret=load_secret,
            persist_event=inbox.persist_event,
            now_ms=lambda: 1798675200000, allow_live_ingest=False,
        ))
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="https://api.example.invalid",
        ) as client:
            order_id, raw, request_id, signature = _signed()
            query = {"data.id": order_id, "type": "order"}
            headers = {
                "content-type": "application/json",
                "x-request-id": request_id, "x-signature": signature,
            }
            first = await client.post(
                "/integrations/mercadopago/orders", params=query,
                headers=headers, content=raw,
            )
            replay = await client.post(
                "/integrations/mercadopago/orders", params=query,
                headers=headers, content=raw,
            )
            assert first.status_code == replay.status_code == 200
            assert first.json() == {
                "receipt": "INSERTED", "bank_reconciled": False,
                "ledger_written": False, "financial_effect_applied": False,
            }
            assert replay.json()["receipt"] == "REPLAY"

            bad = await client.post(
                "/integrations/mercadopago/orders", params=query,
                headers={**headers, "x-signature": "ts=1798675200,v1="+"0"*64},
                content=raw,
            )
            wrong = _signed(event_id="evt-m4410-other", seller="2003",
                            request_id="req-m4410-other")
            wrong_seller = await client.post(
                "/integrations/mercadopago/orders",
                params={"data.id": wrong[0], "type": "order"},
                headers={"content-type": "application/json",
                         "x-request-id": wrong[2], "x-signature": wrong[3]},
                content=wrong[1],
            )
            live = _signed(event_id="evt-m4410-live", live=True,
                           request_id="req-m4410-live")
            live_response = await client.post(
                "/integrations/mercadopago/orders",
                params={"data.id": live[0], "type": "order"},
                headers={"content-type": "application/json",
                         "x-request-id": live[2], "x-signature": live[3]},
                content=live[1],
            )
            conflict = _signed(event_id="evt-m4410-1",
                               action="order.canceled", status="canceled")
            conflict_response = await client.post(
                "/integrations/mercadopago/orders",
                params={"data.id": conflict[0], "type": "order"},
                headers={"content-type": "application/json",
                         "x-request-id": conflict[2], "x-signature": conflict[3]},
                content=conflict[1],
            )
            assert bad.status_code == wrong_seller.status_code == 401
            assert live_response.status_code == 401
            assert conflict_response.status_code == 503

        assert calls == {"resolve": 6, "secret": 5}
        assert await admin.fetchval(
            "SELECT count(*) FROM public.mp_signed_order_inbox_staging "
            "WHERE tenant_id=$1 AND event_id='N_evt-m4410-1'", TENANT
        ) == 1
        assert await admin.fetchval(
            "SELECT count(*) FROM public.mp_signed_order_inbox_staging "
            "WHERE tenant_id=$1 AND (source<>'SIGNED_ORDER_WEBHOOK_UNSETTLED' "
            "OR live_mode OR bank_reconciled OR ledger_written OR payment_marked_paid)",
            TENANT,
        ) == 0
        async with pool.acquire() as conn:
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await conn.fetchval(
                    "SELECT count(*) FROM public.mp_signed_order_inbox_staging"
                )
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await conn.fetchval("SELECT count(*) FROM public.ledger_entries")
        assert await admin.fetchval("SELECT count(*) FROM public.ledger_entries") == ledger_before
        assert await admin.fetchval(
            "SELECT count(*) FROM public.mp_pix_receipts_staging"
        ) == receipts_before
    finally:
        await pool.close()
        await admin.close()
