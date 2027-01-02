"""M4410: PostgreSQL staging adapter for authenticated Orders inbox."""
from __future__ import annotations
import os
import re
from uuid import UUID
from .mp_orders_webhook import SignedOrderEvent
from .pix_automation_contract import FinancialOperationBlocked

CONTRACT = "AI_STUDIO_M4410_SIGNED_ORDERS_INBOX_ADAPTER_V1"
_SELLER = re.compile(r"[0-9]{1,40}\Z")
_EVENT = re.compile(r"N_[A-Za-z0-9_-]{1,80}\Z")
_REQUEST = re.compile(r"[A-Za-z0-9._:-]{1,120}\Z")
_ORDER = re.compile(r"ORD[A-Z0-9]{12,77}\Z")
_HASH = re.compile(r"[0-9a-f]{64}\Z")


class OrdersInboxBlocked(FinancialOperationBlocked):
    pass


class StagingSignedOrdersInbox:
    """Call the restricted M4500 function; never mark paid or post ledger."""

    def __init__(self, pool, *, tenant_id: UUID, provider_account_id: str):
        if (os.environ.get("GITHUB_ACTIONS") != "true"
                or os.environ.get("FRCAIXINHA_CI_ISOLATED") != "1"
                or os.environ.get("PRODUCTION") != "BLOCKED"):
            raise OrdersInboxBlocked("M4410 is CI/staging only")
        if (type(tenant_id) is not UUID or type(provider_account_id) is not str
                or not _SELLER.fullmatch(provider_account_id)):
            raise OrdersInboxBlocked("Webhook worker scope invalid")
        self._pool = pool
        self._tenant_id = tenant_id
        self._provider_account_id = provider_account_id

    def _check_event(self, event: SignedOrderEvent) -> None:
        if (type(event) is not SignedOrderEvent
                or event.tenant_id != self._tenant_id
                or event.provider_account_id != self._provider_account_id
                or not _EVENT.fullmatch(event.event_id)
                or not _REQUEST.fullmatch(event.request_id)
                or not _ORDER.fullmatch(event.order_id)
                or not _HASH.fullmatch(event.payload_sha256)
                or event.live_mode is not False
                or event.source != "SIGNED_ORDER_WEBHOOK_UNSETTLED"
                or event.bank_reconciled is not False
                or event.ledger_written is not False
                or event.payment_marked_paid is not False):
            raise OrdersInboxBlocked("Signed event does not match staging scope")

    async def persist_event(self, event: SignedOrderEvent) -> str:
        self._check_event(event)
        async with self._pool.acquire() as conn:
            async with conn.transaction():
                valid = await conn.fetchval(
                    "SELECT current_database()='frcaixinha_staging' "
                    "AND session_user='frcaixinha_mp_webhook_ingest' "
                    "AND current_user='frcaixinha_mp_webhook_ingest' "
                    "AND current_setting('server_version_num')::int >= 180000 "
                    "AND to_regprocedure('public.mp_staging_append_signed_order("
                    "uuid,character varying,character varying,character varying,"
                    "character varying,character varying,character varying,"
                    "character varying,boolean)') IS NOT NULL"
                )
                if valid is not True:
                    raise OrdersInboxBlocked("Dedicated staging inbox unavailable")
                result = await conn.fetchval(
                    "SELECT public.mp_staging_append_signed_order("
                    "$1,$2,$3,$4,$5,$6,$7,$8,$9)",
                    event.tenant_id, event.provider_account_id,
                    event.event_id, event.request_id, event.order_id,
                    event.action, event.observed_status,
                    event.payload_sha256, event.live_mode,
                )
                if result not in ("INSERTED", "REPLAY"):
                    raise OrdersInboxBlocked("Inbox result not recognized")
                return result
