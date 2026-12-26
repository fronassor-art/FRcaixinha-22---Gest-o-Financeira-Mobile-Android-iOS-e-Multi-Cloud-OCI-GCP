from pathlib import Path

from backend.scripts.frfinance_m42540_release_schema_plan import member_contract_inventory

SQL = Path('backend/migrations/candidates/r105c123_member_read_contracts.sql').read_text()


def test_candidate_is_explicitly_non_operational():
    assert 'CANDIDATE_ONLY' in SQL
    assert 'DO_NOT_APPLY' in SQL
    assert 'OPERATIONAL_AUTHORIZATION_REQUIRED' in SQL
    assert 'SECURITY INVOKER' in SQL
    assert 'SET search_path = pg_catalog, pg_temp' in SQL


def test_candidate_is_read_only_and_bound_to_tenant_cycle():
    upper = SQL.upper()
    assert 'INSERT ' not in upper
    assert 'UPDATE ' not in upper
    assert 'DELETE ' not in upper
    assert 'LEDGER' not in upper
    assert 'C.TENANT_ID = P_TENANT_ID' in upper
    assert 'C.ID = P_CYCLE_ID' in upper
    assert "C.STATUS = 'ABERTO'" in upper
    assert "P.STATUS = 'ACTIVE'" in upper

import os
import uuid
from datetime import date
from decimal import Decimal
import pytest
from app.dependencies import AuthenticatedSession
from app.models import LoanSimulateRequest
from app.routers.loans import simulate_loan_price


class ContractConnection:
    def __init__(self):
        self.calls = []
        self.cycle_id = uuid.uuid4()
    async def fetchrow(self, sql, *args):
        self.calls.append((sql, args))
        assert 'fr_v23_member_loan_simulation_inputs' in sql
        return {'cycle_id': self.cycle_id, 'start_date': date(2027, 1, 1),
                'end_date': date(2027, 12, 31), 'monthly_interest_rate': Decimal('0.15'),
                'max_installments': 3}
    async def execute(self, *args, **kwargs):
        raise AssertionError('simulation must not write')


@pytest.mark.asyncio
async def test_simulation_uses_server_owned_candidate_contract(monkeypatch):
    monkeypatch.setenv("FRFINANCE_MEMBER_READ_CONTRACTS", "1")
    conn = ContractConnection()
    tenant = str(uuid.uuid4())
    session = AuthenticatedSession(str(uuid.uuid4()), "TENANT_MEMBER", tenant,
                                   "member@example.invalid", "Member", False)
    result = await simulate_loan_price(
        tenant, LoanSimulateRequest(principal="500.00", term_months=3), session, conn, "t" * 32
    )
    assert result.monthly_rate == Decimal("0.15")
    assert len(conn.calls) == 1
    assert conn.calls[0][1] == ("t" * 32, uuid.UUID(tenant), None)
    assert "public.cycles" not in conn.calls[0][0]
    assert "public.policies" not in conn.calls[0][0]


def test_inventory_classifies_member_contract_without_applying_it():
    row = member_contract_inventory()[0]
    assert row["path"].endswith("r105c123_member_read_contracts.sql")
    assert row["classification"] == "CANDIDATE_ONLY"
    assert row["application"] == "DO_NOT_APPLY"
    assert row["prerequisite"] == "OPERATIONAL_AUTHORIZATION_REQUIRED"
    assert row["apply_authorized"] is False


def test_relation_diagnostic_identifies_each_failed_condition_without_secrets():
    from app.v23_read_boundary import EXPECTED_V23_READ_RELATIONS, v23_relation_diagnostics
    name = sorted(EXPECTED_V23_READ_RELATIONS)[0]
    row = {"relation_name": name, "schema_name": "public", "relkind": "r",
           "rls": True, "force_rls": False, "app_table_privileges": [],
           "app_column_privilege": False, "public_privilege": False,
           "owner_name": "postgres", "v23_owner_select": True,
           "v23_owner_select_policy": True, "v23_owner_no_restrictive_filter": True}
    problems = v23_relation_diagnostics([row], EXPECTED_V23_READ_RELATIONS,
                                        relation_owner="frc_ai_owner")
    item = next(p for p in problems if p.get("relation") == name)
    assert item["failed"] == ["force_rls", "owner"]
    assert all("password" not in str(p).lower() for p in problems)
