"""M39081 — campaigns require an ABERTO cycle within its real date interval.

Uses fake RLS DB, never the phone's PostgreSQL or any external provider.
"""
import asyncio
from datetime import date, timedelta
from uuid import UUID

import pytest
from fastapi import HTTPException

from backend.app.routers.special_credit import _cycle


TENANT = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
CYCLE = UUID("aaaacccc-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
OTHER_CYCLE = UUID("bbbbcccc-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
OTHER_TENANT = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")


class Cursor:
    def __init__(self, date_state="current"):
        self.date_state = date_state
        self.query = None
        self.tenant = None
        self.cycle_id = None

    async def fetchrow(self, query, tenant, cycle_id):
        self.query = query
        self.tenant = tenant
        self.cycle_id = cycle_id
        assert "start_date<=CURRENT_DATE" in query
        assert "end_date>=CURRENT_DATE" in query
        assert "status='ABERTO'" in query
        assert "FROM public.cycles WHERE tenant_id=$1" in query
        assert "($2::uuid IS NULL OR id=$2)" in query
        assert "($2::uuid IS NOT NULL OR (SELECT count(*) FROM public.cycles cy" in query
        assert "cy.tenant_id=$1 AND cy.status='ABERTO'" in query
        assert "cy.start_date<=CURRENT_DATE AND cy.end_date>=CURRENT_DATE)=1)" in query
        # Synthetic DB: emulate the actual SQL predicates, not real PG evidence.
        if tenant != TENANT or self.date_state not in ("current", "ambiguous"):
            return None
        if cycle_id is None and self.date_state == "ambiguous":
            return None
        if cycle_id not in (None, CYCLE):
            return None
        return {"id": CYCLE, "end_date": date.today() + timedelta(days=40)}


@pytest.mark.parametrize("state", ["future", "expired", "closed", "absent"])
@pytest.mark.parametrize("cycle_id", [None, CYCLE])
def test_no_future_or_expired_cycle_can_authorize_member_grants(state, cycle_id):
    db = Cursor(state)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(_cycle(db, TENANT, cycle_id))
    assert exc.value.status_code == 409
    assert "vigente" in str(exc.value.detail)
    assert db.tenant == TENANT
    assert db.cycle_id == cycle_id


@pytest.mark.parametrize("cycle_id", [None, CYCLE])
def test_current_open_cycle_can_be_used_in_synthetic_flow(cycle_id):
    db = Cursor("current")
    row = asyncio.run(_cycle(db, TENANT, cycle_id))
    assert row["id"] == CYCLE
    assert row["end_date"] > date.today()
    assert db.cycle_id == cycle_id


@pytest.mark.parametrize("state,tenant,cycle_id", [
    ("ambiguous", TENANT, None),
    ("current", TENANT, OTHER_CYCLE),
    ("current", OTHER_TENANT, CYCLE),
    ("current", OTHER_TENANT, None),
])
def test_cycle_scope_and_ambiguous_legacy_selection_fail_closed(state, tenant, cycle_id):
    db = Cursor(state)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(_cycle(db, tenant, cycle_id))
    assert exc.value.status_code == 409
    assert db.tenant == tenant
    assert db.cycle_id == cycle_id


def test_explicit_current_cycle_resolves_synthetic_ambiguity():
    db = Cursor("ambiguous")
    assert asyncio.run(_cycle(db, TENANT, CYCLE))["id"] == CYCLE


def test_current_cycle_gate_not_satisfied_by_next_year_preview():
    from backend.app.routers import cycle_contribution_price as opening
    # Cycle opening is a separate authorized write. Neither preview nor
    # having status ABERTO lets credit campaigns start before start_date.
    import inspect
    source = inspect.getsource(opening.opening_preview)
    assert "date(payload.year,1,1)" in source
    assert "FR_FINANCE_CYCLE_OPEN_ENABLED" in source
    assert "preconditions_satisfied" in source
    cycle_source = inspect.getsource(_cycle)
    assert "start_date<=CURRENT_DATE" in cycle_source


def test_read_only_preflight_and_nothing_real_activated():
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    preflight = (root/"backend/scripts/frfinance_m39080_credit_campaign_cycle_readonly.py").read_text()
    contract = (root/"backend/app/routers/special_credit.py").read_text()
    assert "CURRENT_DATE" in preflight
    assert "M39080_DATABASE_WRITES=NONE" in preflight
    assert "real_credit_enabled\": False" in contract
    assert "pix_real_enabled\": False" in contract
    assert "'BLOCKED_EXTERNAL'" in contract
