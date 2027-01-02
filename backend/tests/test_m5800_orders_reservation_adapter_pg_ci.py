"""M5800: real M5100 adapter against disposable PostgreSQL 18 only."""
from datetime import date
import asyncio
import os
from urllib.parse import unquote, urlparse
from uuid import UUID

import asyncpg
import pytest

from app.mp_orders_api import OrdersPixCheckout
from app.mp_orders_reservation import StagingOrdersJournal
from app.pix_automation_contract import (
    ObligationKind, PaymentObligation, build_pix_command,
)

TENANT = UUID("ffffffff-0000-4000-8000-000000000011")
CYCLE = UUID("ffffffff-0000-4000-8000-000000000031")
MEMBER = UUID("ffffffff-0000-4000-8000-000000000021")
OBLIGATION = UUID("ffffffff-0000-4000-8000-000000000044")
UNCERTAIN_OBLIGATION = UUID("ffffffff-0000-4000-8000-000000000045")
ORDER = "ORD01HRYFWNYRE1MR1E60MW3X0T3Q"
PAYMENT = "PAY01HRYFXQ53Q3JPEC48MYWMR0TF"


def _required_url(name: str, expected_user: str) -> str:
    assert os.environ.get("GITHUB_ACTIONS") == "true"
    assert os.environ.get("FRCAIXINHA_CI_ISOLATED") == "1"
    assert os.environ.get("PRODUCTION") == "BLOCKED"
    url = os.environ[name]
    parsed = urlparse(url)
    assert parsed.scheme == "postgresql"
    assert parsed.hostname == "127.0.0.1"
    assert parsed.port == 5432
    assert unquote(parsed.path.lstrip("/")) == "frcaixinha_staging"
    assert unquote(parsed.username or "") == expected_user
    return url


def _command(obligation_id: UUID):
    obligation = PaymentObligation(
        TENANT, CYCLE, MEMBER, obligation_id, ObligationKind.CONTRIBUTION,
        15000, 0, date(2027, 3, 10), "policy-2027-ci", "2002", "HOMOLOGACAO",
    )
    return build_pix_command(obligation)


@pytest.mark.asyncio
async def test_python_journal_calls_real_m038_functions_and_never_posts():
    worker_url = _required_url(
        "CI_M5800_WORKER_URL", "frcaixinha_mp_financial_worker"
    )
    admin_url = _required_url("CI_M5800_ADMIN_URL", "postgres")

    admin = await asyncpg.connect(admin_url)
    worker_pool = await asyncpg.create_pool(worker_url, min_size=1, max_size=8)
    try:
        identity = await admin.fetchrow(
            "SELECT current_database() AS db, current_setting('server_version_num')::int AS version"
        )
        assert identity["db"] == "frcaixinha_staging"
        assert identity["version"] >= 180000

        ledger_before = await admin.fetchval(
            "SELECT count(*) FROM public.ledger_entries"
        )
        journal = StagingOrdersJournal(
            worker_pool, tenant_id=TENANT, provider_account_id="2002"
        )
        command = _command(OBLIGATION)

        results = await asyncio.gather(
            *(journal.reserve_idempotent(command) for _ in range(12))
        )
        assert results.count("NEW") == 1
        assert results.count("EXISTS") == 11

        checkout = OrdersPixCheckout(
            operation_id=command.operation_id, order_id=ORDER, payment_id=PAYMENT,
            amount_cents=command.amount_cents, status="action_required",
            status_detail="waiting_transfer", qr_code="SYNTHETIC-NONPAYABLE-PG18",
            qr_code_base64=None, ticket_url=None,
        )
        await journal.write_checkout(command, checkout)
        await journal.write_checkout(command, checkout)
        restored = await journal.lookup_checkout(command.operation_id)
        assert restored == checkout

        async with worker_pool.acquire() as conn:
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await conn.fetchval(
                    "SELECT count(*) FROM public.mp_pix_collection_operations_staging"
                )

        uncertain = _command(UNCERTAIN_OBLIGATION)
        assert await journal.reserve_idempotent(uncertain) == "NEW"
        await journal.mark_uncertain(uncertain.operation_id)
        assert await journal.lookup_checkout(uncertain.operation_id) is None
        assert await journal.reserve_idempotent(uncertain) == "EXISTS"

        assert await admin.fetchval(
            "SELECT count(*) FROM public.ledger_entries"
        ) == ledger_before
        assert await admin.fetchval(
            "SELECT count(*) FROM public.mp_pix_receipts_staging"
        ) == 0
        assert await admin.fetchval(
            "SELECT count(*) FROM public.mp_pix_settlement_evidence_staging"
        ) == 0
    finally:
        await worker_pool.close()
        await admin.close()
