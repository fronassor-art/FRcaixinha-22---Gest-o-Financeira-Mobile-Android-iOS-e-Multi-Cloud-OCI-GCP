"""M39020 — FastAPI RBAC / fail-closed contract, no original PostgreSQL.

Only TestClient with overridden dependencies; no credentials or external dispatch.
"""
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.app.dependencies import AuthenticatedSession
from backend.app.routers import special_credit as module

TENANT_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
TENANT_B = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
ROOT = "/api/v1/tenants/" + TENANT_A + "/special-credit"


def client(role: str, session_tenant: str | None) -> TestClient:
    app = FastAPI()
    app.include_router(module.router, prefix="/api/v1")
    session = AuthenticatedSession(
        str(uuid4()),role,session_tenant,"nobody@example.invalid",
        "Usuário de teste",role=="MASTER")
    app.dependency_overrides[module.get_current_session] = lambda: session
    # Dummy dependency asserts no original database will be touched.
    app.dependency_overrides[module.get_rls_db_connection] = lambda: None
    return TestClient(app)


@pytest.mark.parametrize("path", ["/members","/grants","/campaigns","/opportunities","/preferences"])
def test_master_cannot_read_tenant_credit(path):
    assert client("MASTER",None).get(ROOT+path).status_code==403


@pytest.mark.parametrize("path", ["/members","/grants","/campaigns","/opportunities","/preferences"])
def test_admin_other_tenant_is_blocked(path):
    assert client("TENANT_ADMIN",TENANT_B).get(ROOT+path).status_code==403


@pytest.mark.parametrize("path,payload", [
    ("/grants",{"member_ids":[str(uuid4())],"ceiling_brl":"5000.00",
                "expires_at":"2027-01-10T00:00:00+00:00",
                "reason":"Justificativa demonstrativa de risco.","request_id":str(uuid4())}),
    ("/campaigns",{"grant_ids":[str(uuid4())],"title":"Campanha",
                   "body":"Convite para simulação, sem aprovação real.",
                   "expires_at":"2027-01-10T00:00:00+00:00","request_id":str(uuid4())}),
])
def test_member_cannot_create_admin_credit(path,payload):
    assert client("TENANT_MEMBER",TENANT_A).post(ROOT+path,json=payload).status_code==403


def test_admin_cannot_write_when_sandbox_off(monkeypatch):
    monkeypatch.delenv("FR_FINANCE_SPECIAL_CREDIT_SANDBOX",raising=False)
    response=client("TENANT_ADMIN",TENANT_A).post(ROOT+"/grants",
        json={"member_ids":[str(uuid4())],"ceiling_brl":"5000.00",
              "expires_at":"2027-01-10T00:00:00+00:00",
              "reason":"Justificativa de risco acima de vinte caracteres.",
              "request_id":str(uuid4())})
    assert response.status_code==503


def test_amount_cannot_exceed_current_price_engine():
    response=client("TENANT_ADMIN",TENANT_A).post(ROOT+"/grants",
        json={"member_ids":[str(uuid4())],"ceiling_brl":"50000.01",
              "expires_at":"2027-01-10T00:00:00+00:00",
              "reason":"Justificativa demonstrativa de risco.",
              "request_id":str(uuid4())})
    assert response.status_code==422


def test_capabilities_never_claim_delivery_or_pix(monkeypatch):
    monkeypatch.delenv("FR_FINANCE_SPECIAL_CREDIT_SANDBOX",raising=False)
    data=client("TENANT_MEMBER",TENANT_A).get(ROOT+"/capabilities").json()
    assert data["sandbox_enabled"] is False
    assert data["pix_real_enabled"] is False
    assert data["real_credit_enabled"] is False
    assert data["grants_allow_request_only"] is True
    for channel in ("PUSH","EMAIL","WHATSAPP","SMS"):
        assert data["channels"][channel]["real_delivery_enabled"] is False


def test_route_map_has_no_bank_or_provider_dispatch():
    paths={r.path for r in module.router.routes}
    assert not any("disburse" in p or "payout" in p or "dispatch" in p for p in paths)
    assert not any("send" in p or "pix" in p for p in paths)


def test_environment_gate_requires_exclusive_local_pg18(monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr(module,"settings",SimpleNamespace(
        DATABASE_URL="postgresql://frc_ai_app@127.0.0.1:5433/frcaixinha_aistudio_dev"))
    monkeypatch.setenv("FRCAIXINHA_TEST_AUTH","1")
    monkeypatch.setenv("FR_FINANCE_SPECIAL_CREDIT_SANDBOX","YES")
    monkeypatch.setenv("ENVIRONMENT","development")
    assert module._enabled() is True
    monkeypatch.setenv("ENVIRONMENT","production")
    assert module._enabled() is False
    monkeypatch.setenv("ENVIRONMENT","development")
    monkeypatch.setattr(module,"settings",SimpleNamespace(
        DATABASE_URL="postgresql://frc_ai_app@127.0.0.1:5432/another_db"))
    assert module._enabled() is False


# M40953 — strict consent and simulation input; no database or channel.
@pytest.mark.parametrize("value", ["true", "false", 1, 0, None])
def test_m40953_only_explicit_boolean_consent(value):
    response = client("TENANT_MEMBER", TENANT_A).post(ROOT+"/preferences",
        json={"channel":"PUSH","opted_in":value})
    assert response.status_code == 422

@pytest.mark.parametrize("value", [True, "2", 2.0, 0, 7])
def test_m40953_simulation_term_must_be_exact_integer(value):
    response = client("TENANT_MEMBER", TENANT_A).post(ROOT+"/simulate",
        json={"grant_id":str(uuid4()),"principal":"1000.00","term_months":value})
    assert response.status_code == 422

@pytest.mark.parametrize("changes", [
    {"title":"    "}, {"body":" " * 20}, {"title":"Oferta\ninválida"},
    {"body":"Mensagem\tinválida"},
])
def test_m40953_campaign_requires_meaningful_clean_text(changes):
    response = client("TENANT_ADMIN", TENANT_A).post(ROOT+"/campaigns",
        json={"grant_ids":[str(uuid4())],"title":"Campanha válida",
              "body":"Convite para simulação, sem aprovação real.",
              "expires_at":"2027-01-10T00:00:00+00:00",
              "request_id":str(uuid4()),**changes})
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_special_simulation_uses_attested_policy_projection(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from decimal import Decimal
    from starlette.requests import Request
    from backend.app.v23_transaction import V23ReadTransaction

    tenant = __import__("uuid").UUID(TENANT_A)
    member = AuthenticatedSession(str(uuid4()), "TENANT_MEMBER", TENANT_A,
                                  "member@example.invalid", "Membro", False)
    now = datetime.now(timezone.utc)
    row = {"id": uuid4(), "status": "ACTIVE",
           "expires_at": now + timedelta(days=1), "ceiling_brl": Decimal("1000.00"),
           "member_status": "ATIVA", "start_date": (now.date()-timedelta(days=365)),
           "end_date": (now.date()+timedelta(days=365)), "cycle_status": "ABERTO",
           "cycle_id": uuid4()}
    class Connection:
        def __init__(self): self.calls = []
        async def fetchrow(self, statement, *args):
            self.calls.append(statement)
            return row
    conn = Connection()
    async def policy(read_conn, token, requested_tenant, cycle_id):
        assert isinstance(read_conn, V23ReadTransaction)
        assert token == "synthetic-token-0123456789abcdef"
        assert requested_tenant == tenant and cycle_id == row["cycle_id"]
        return {"monthly_interest_rate": Decimal("0.15"), "max_installments": 3}
    monkeypatch.setenv("FRFINANCE_MEMBER_READ_CONTRACTS", "1")
    monkeypatch.setattr(module, "_authorize", lambda *args: None)
    monkeypatch.setattr(module, "fetch_member_loan_inputs", policy)
    req = Request({"type":"http", "method":"POST", "path":"/simulate",
                   "headers":[(b"authorization",b"Bearer synthetic-token-0123456789abcdef")]})
    answer = await module.simulate_special(tenant, module.SpecialSimulation(
        grant_id=row["id"], principal=Decimal("500.00"), term_months=3), req, member, conn)
    assert answer["approved"] is False and answer["reserved"] is False
    assert answer["disbursed"] is False
    assert len(answer["simulation"].schedule) == 3
    assert len(conn.calls) == 1 and "public.policies" not in conn.calls[0]
