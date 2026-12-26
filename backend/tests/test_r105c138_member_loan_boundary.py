"""Offline checks for the R105C138 source-only loan read candidate."""
from datetime import date
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import asyncpg
import pytest
from fastapi import HTTPException

from app.dependencies import AuthenticatedSession
from app.member_read_contracts import CONTRACT_SQL, fetch_member_loan_inputs
from app.models import LoanSimulateRequest
from app.routers.loans import simulate_loan_price


SQL = Path("backend/migrations/candidates/r105c138_member_loan_read_boundary.sql").read_text()
TOKEN = "s" * 64  # Synthetic; no provider or production credential.


class ReadConnection:
    def __init__(self, row=None, failure=None):
        self.row = row
        self.failure = failure
        self.calls = []

    async def fetchrow(self, statement, *args):
        self.calls.append((statement, args))
        if self.failure:
            raise self.failure
        return self.row

    async def execute(self, *args):
        raise AssertionError("loan simulation wrote to PostgreSQL")


def session(tenant, role="TENANT_MEMBER"):
    return AuthenticatedSession(str(uuid4()), role, str(tenant),
                                "ci@example.invalid", "CI", False)


def test_sql_candidate_denies_oracle_and_uses_token_bound_definer():
    assert "CANDIDATE_ONLY" in SQL and "DO_NOT_APPLY" in SQL
    assert "R105C138_POLICY_CONSUMER_CUTOVER_PENDING" in SQL
    assert "SECURITY DEFINER" in SQL
    assert "SET search_path=pg_catalog,pg_temp" in SQL
    assert "public.fr_v23_actor(p_token,p_tenant,false)" in SQL
    assert "REVOKE ALL ON FUNCTION" in SQL
    assert "GRANT EXECUTE ON FUNCTION" in SQL
    assert "R105C138_POSTFLIGHT_FAILED" in SQL
    assert "INSERT INTO" not in SQL and "DELETE FROM" not in SQL


@pytest.mark.asyncio
async def test_contract_rejects_missing_token_before_sql():
    conn = ReadConnection()
    with pytest.raises(RuntimeError, match="MEMBER_READ_TOKEN_INVALID"):
        await fetch_member_loan_inputs(conn, "short", uuid4(), None)
    assert conn.calls == []


@pytest.mark.asyncio
async def test_contract_binds_token_tenant_and_cycle():
    conn = ReadConnection({"cycle_id": uuid4()})
    tenant, cycle = uuid4(), uuid4()
    await fetch_member_loan_inputs(conn, TOKEN, tenant, cycle)
    assert conn.calls == [(CONTRACT_SQL, (TOKEN, tenant, cycle))]


@pytest.mark.asyncio
async def test_simulation_denies_another_tenant_before_sql(monkeypatch):
    monkeypatch.setenv("FRFINANCE_MEMBER_READ_CONTRACTS", "1")
    conn = ReadConnection()
    with pytest.raises(HTTPException) as error:
        await simulate_loan_price(str(uuid4()),
                                  LoanSimulateRequest(principal="500.00", term_months=3),
                                  session(uuid4()), conn, TOKEN)
    assert error.value.status_code == 403
    assert conn.calls == []


@pytest.mark.asyncio
async def test_simulation_policy_response_and_no_write(monkeypatch):
    monkeypatch.setenv("FRFINANCE_MEMBER_READ_CONTRACTS", "1")
    tenant, cycle = uuid4(), uuid4()
    conn = ReadConnection({"cycle_id": cycle, "start_date": date(2027, 1, 1),
                           "end_date": date(2027, 12, 31),
                           "monthly_interest_rate": Decimal("0.15"),
                           "max_installments": 3})
    answer = await simulate_loan_price(str(tenant),
                                       LoanSimulateRequest(principal="500.00", term_months=3,
                                                           cycle_id=cycle),
                                       session(tenant), conn, TOKEN)
    assert answer.cycle_id == cycle
    assert answer.monthly_rate == Decimal("0.15")
    assert len(answer.schedule) == 3
    assert conn.calls == [(CONTRACT_SQL, (TOKEN, tenant, cycle))]


@pytest.mark.asyncio
async def test_simulation_denies_invalid_policy_and_no_cycle(monkeypatch):
    monkeypatch.setenv("FRFINANCE_MEMBER_READ_CONTRACTS", "1")
    tenant = uuid4()
    absent = ReadConnection()
    with pytest.raises(HTTPException) as missing:
        await simulate_loan_price(str(tenant),
                                  LoanSimulateRequest(principal="500.00", term_months=3),
                                  session(tenant), absent, TOKEN)
    assert missing.value.status_code == 409
    bad = ReadConnection({"cycle_id": uuid4(), "start_date": date(2027, 1, 1),
                          "end_date": date(2027, 12, 31),
                          "monthly_interest_rate": Decimal("0.15"),
                          "max_installments": 0})
    with pytest.raises(HTTPException) as policy:
        await simulate_loan_price(str(tenant),
                                  LoanSimulateRequest(principal="500.00", term_months=3),
                                  session(tenant), bad, TOKEN)
    assert policy.value.status_code == 503


@pytest.mark.asyncio
async def test_sql_42501_is_denied_without_leaking_detail(monkeypatch):
    monkeypatch.setenv("FRFINANCE_MEMBER_READ_CONTRACTS", "1")
    tenant = uuid4()
    conn = ReadConnection(failure=asyncpg.InsufficientPrivilegeError("denied"))
    with pytest.raises(HTTPException) as error:
        await simulate_loan_price(str(tenant),
                                  LoanSimulateRequest(principal="500.00", term_months=3),
                                  session(tenant), conn, TOKEN)
    assert error.value.status_code == 403
    assert error.value.detail == "Acesso à simulação não autorizado."


@pytest.mark.asyncio
async def test_simulation_dependency_selects_attested_reader_without_legacy(monkeypatch):
    from app.routers import loans
    from app.v23_transaction import V23ReadTransaction
    monkeypatch.setenv("FRFINANCE_MEMBER_READ_CONTRACTS", "1")
    async def legacy(*args):
        raise AssertionError("legacy connection acquired")
        yield
    monkeypatch.setattr(loans, "get_rls_db_connection", legacy)
    generator = loans.loan_simulation_connection(session(uuid4()), None)
    reader = await anext(generator)
    assert isinstance(reader, V23ReadTransaction)
    with pytest.raises(StopAsyncIteration):
        await anext(generator)


@pytest.mark.asyncio
async def test_legacy_simulation_dependency_closes_original_on_failure(monkeypatch):
    from app.routers import loans
    monkeypatch.setenv("FRFINANCE_MEMBER_READ_CONTRACTS", "0")
    events = []
    connection = object()
    async def legacy(*args):
        try:
            yield connection
        finally:
            events.append("closed")
    monkeypatch.setattr(loans, "get_rls_db_connection", legacy)
    generator = loans.loan_simulation_connection(session(uuid4()), None)
    assert await anext(generator) is connection
    with pytest.raises(RuntimeError):
        await generator.athrow(RuntimeError("route failure"))
    assert events == ["closed"]
