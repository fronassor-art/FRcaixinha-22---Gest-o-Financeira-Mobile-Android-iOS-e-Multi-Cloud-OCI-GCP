"""M601–M760: endpoints reais de auditoria — permissão + SQL somente leitura."""
from datetime import date
from decimal import Decimal
from uuid import UUID
import pytest
from fastapi import HTTPException

from app.dependencies import AuthenticatedSession
from app.routers.financial_integrity_previews import get_tenant_financial_integrity_preview

T=UUID(int=10001)
B=UUID(int=10002)
CID=UUID(int=10003)
ADMIN=UUID(int=10004)
MEM=UUID(int=10005)
PAY=UUID(int=10006)
TX=UUID(int=10007)
POL=UUID(int=10008)



@pytest.fixture(autouse=True)
def authenticated_projection_adapter(monkeypatch):
    from app.v23_transaction import V23ReadTransaction
    from app.v23_previews_read import INTEGRITY_STATEMENT
    import json
    async def fetchrow(_self, statement, token, tenant, year):
        assert statement == INTEGRITY_STATEMENT
        db=token
        cycle=await db.fetchrow("SELECT c.id,c.year,c.status,c.start_date,c.end_date FROM public.cycles c",T,year)
        if cycle is None:
            return {"payload":json.dumps({"error":"CYCLE_NOT_FOUND"})}
        members=await db.fetch("SELECT id,tenant_id,user_id,role,status FROM public.memberships WHERE tenant_id=$1",T)
        contributions=await db.fetch("SELECT id,tenant_id,cycle_id,membership_id,competence,amount_due,amount_paid,payment_status FROM public.contributions WHERE tenant_id=$1",T)
        policies=await db.fetch("SELECT id,tenant_id,cycle_id,version,admin_pct,member_pct,contribution_per_quota,status FROM public.policies WHERE tenant_id=$1",T)
        accounts=await db.fetch("SELECT account_code FROM public.ledger_accounts WHERE tenant_id=$1",T)
        ledger=await db.fetch("SELECT t.id,t.tenant_id,t.reference_id,count(e.id) FROM public.ledger_transactions t WHERE t.tenant_id=$1",T)
        def encode(row):
            return {k:(str(v) if isinstance(v,UUID) else str(v) if isinstance(v,Decimal) else v.isoformat() if hasattr(v,"isoformat") else v) for k,v in row.items()}
        payload={"source":"POSTGRESQL_RLS","tenant_id":str(T),"user_id":str(ADMIN),"role":"TENANT_ADMIN",
          "cycle":{"id":str(CID),"year":year,"status":cycle["status"],"start_date":cycle["start_date"].isoformat(),"end_date":cycle["end_date"].isoformat()},
          "members":[encode(x) for x in members],"contributions":[encode(x) for x in contributions],
          "policies":[encode(x) for x in policies],"account_codes":[x["account_code"] for x in accounts],
          "ledger":[encode(x) for x in ledger]}
        return {"payload":json.dumps(payload)}
    monkeypatch.setattr(V23ReadTransaction,"fetchrow",fetchrow)

def session(role="TENANT_ADMIN",tenant=T):
    return AuthenticatedSession(str(ADMIN),role,
        str(tenant) if tenant else None,"admin@example.invalid",
        "Fictício",role=="MASTER")


class ReadDB:
    def __init__(self, *, paid=True, missing_cycle=False, cycle_year=2027, start=None, end=None, competence="2027-01"):
        self.paid=paid
        self.missing_cycle=missing_cycle
        self.cycle_year=cycle_year
        self.start=start or date(cycle_year,1,1)
        self.end=end or date(cycle_year,12,31)
        self.competence=competence
        self.calls=[]
    async def fetchrow(self,query,*args):
        self.calls.append(("fetchrow",query,args))
        assert "FROM public.cycles" in query
        assert args==(T,self.cycle_year)
        if self.missing_cycle:
            return None
        return dict(id=CID,year=self.cycle_year,status="ABERTO",
                    start_date=self.start,end_date=self.end)
    async def fetch(self,query,*args):
        self.calls.append(("fetch",query,args))
        assert args[0]==T
        if "FROM public.memberships" in query:
            return [
              dict(id=MEM,tenant_id=T,user_id=ADMIN,role="TENANT_MEMBER",status="ATIVA"),
              dict(id=ADMIN,tenant_id=T,user_id=ADMIN,role="TENANT_ADMIN",status="ATIVA")]
        if "FROM public.contributions" in query:
            return [dict(id=PAY,tenant_id=T,cycle_id=CID,membership_id=MEM,
                competence=self.competence,amount_due=Decimal("150.00"),
                amount_paid=Decimal("150.00") if self.paid else Decimal("0.00"),
                payment_status="QUITADA" if self.paid else "PENDENTE")]
        if "FROM public.policies" in query:
            return [dict(id=POL,tenant_id=T,cycle_id=CID,version=1,
                         admin_pct=Decimal("15.00"),member_pct=Decimal("85.00"),
                         contribution_per_quota=Decimal("150.00"),status="ACTIVE")]
        if "FROM public.ledger_accounts" in query:
            return [dict(account_code=x) for x in
                    ("1.1.1","1.2.1","2.1.1","2.2.1","4.1.1")]
        if "FROM public.ledger_transactions" in query:
            if not self.paid:return []
            return [dict(id=TX,tenant_id=T,reference_id=str(PAY),
                         entries=2,dr_entries=1,cr_entries=1,
                         dr_cents=15000,cr_cents=15000,
                         cash_dr_cents=15000,capital_cr_cents=15000,
                         invalid_entries=0)]
        raise AssertionError("Query não auditada")
    async def execute(self,*_):
        raise AssertionError("Tentativa inesperada de escrita")


@pytest.mark.asyncio
async def test_authenticated_admin_gets_registered_not_bank_reconciled():
    db=ReadDB()
    r=await get_tenant_financial_integrity_preview(T,2027,session(),db)
    assert r.source=="POSTGRESQL_RLS_REGISTERED_NOT_BANK_RECONCILED"
    assert r.scope=="TENANT_ADMIN_READ_ONLY"
    assert r.status=="REGISTERED_INTEGRITY_ONLY"
    assert r.findings==()
    assert r.member_role_links==1 and r.admin_role_links==1
    assert r.members_distinct==1 and r.members_links==2
    assert r.registered_paid_cents==r.linked_payment_cents==15000
    assert r.ledger_dr_cents==r.ledger_cr_cents==15000
    assert r.quota_value_cents==15000
    assert (r.admin_percent,r.member_percent)==("15.00","85.00")
    assert r.no_bank_evidence and not r.bank_reconciled
    assert r.cash_available_cents is None
    assert r.master_saas_revenue_cents is None
    assert not r.transfer_authorized
    assert not r.closing_authorized
    assert len(db.calls)==6
    assert all(k=="fetchrow" or k=="fetch" for k,_,__ in db.calls)


@pytest.mark.asyncio
async def test_empty_ledger_for_zero_payments_is_not_a_failure_but_no_cash_proof():
    db=ReadDB(paid=False)
    r=await get_tenant_financial_integrity_preview(T,2027,session(),db)
    assert r.status=="REGISTERED_INTEGRITY_ONLY"
    assert r.ledger_transactions==0
    assert r.registered_paid_cents==0 and r.registered_open_cents==15000
    assert not r.bank_reconciled


@pytest.mark.asyncio
async def test_master_member_cross_tenant_rejected_without_sql():
    for user in (session("MASTER",None),session("TENANT_MEMBER"),
                 session("TENANT_ADMIN",B)):
        db=ReadDB()
        with pytest.raises(HTTPException) as exc:
            await get_tenant_financial_integrity_preview(T,2027,user,db)
        assert exc.value.status_code==403
        assert db.calls==[]


@pytest.mark.asyncio
async def test_missing_cycle_and_invalid_year_blocked():
    db=ReadDB(missing_cycle=True)
    with pytest.raises(HTTPException) as err:
        await get_tenant_financial_integrity_preview(T,2027,session(),db)
    assert err.value.status_code==404
    db2=ReadDB()
    with pytest.raises(HTTPException) as err:
        await get_tenant_financial_integrity_preview(T,2101,session(),db2)
    assert err.value.status_code==422
    assert db2.calls==[]


@pytest.mark.asyncio
async def test_bound_more_than_500_members_fails_closed():
    class Many(ReadDB):
        async def fetch(self,query,*args):
            if "FROM public.memberships" in query:
                return [dict(id=UUID(int=i+1),tenant_id=T,
                  user_id=UUID(int=i+1),role="TENANT_MEMBER",status="ATIVA")
                  for i in range(501)]
            return await super().fetch(query,*args)
    with pytest.raises(HTTPException) as err:
        await get_tenant_financial_integrity_preview(T,2027,session(),Many())
    assert err.value.status_code==503


@pytest.mark.asyncio
async def test_member_overpayment_fails_closed():
    class Overpay(ReadDB):
        async def fetch(self,query,*args):
            if "FROM public.contributions" in query:
                return [dict(id=PAY,tenant_id=T,cycle_id=CID,membership_id=MEM,
                    competence="2027-01",amount_due=Decimal("150.00"),
                    amount_paid=Decimal("151.00"),payment_status="QUITADA")]
            return await super().fetch(query,*args)
    with pytest.raises(HTTPException) as exc:
        await get_tenant_financial_integrity_preview(
            T,2027,session(),Overpay())
    assert exc.value.status_code==503


def test_route_is_get_only_and_session_protected():
    from app.main import app
    matches=[route for route in app.routes
      if getattr(route,"path","").endswith("/financial-integrity/preview")]
    assert len(matches)==1
    assert matches[0].methods=={"GET"}
    from pathlib import Path
    source=(Path(__file__).resolve().parents[1]/"app"/"routers"/"financial_integrity_previews.py").read_text()
    for relation in ("cycles","memberships","contributions","policies","ledger_accounts","ledger_transactions","ledger_entries"):
        assert f"FROM public.{relation}" not in source


@pytest.mark.asyncio
async def test_interannual_cycle_december_2026_through_december_2027_is_accepted():
    db=ReadDB(cycle_year=2026,start=date(2026,12,1),end=date(2027,12,31),competence="2027-12")
    result=await get_tenant_financial_integrity_preview(T,2026,session(),db)
    assert result.status=="REGISTERED_INTEGRITY_ONLY" and result.registered_due_cents==15000

@pytest.mark.asyncio
async def test_interannual_cycle_rejects_competence_after_contract_window():
    db=ReadDB(cycle_year=2026,start=date(2026,12,1),end=date(2027,12,31),competence="2028-01")
    with pytest.raises(HTTPException) as err:
        await get_tenant_financial_integrity_preview(T,2026,session(),db)
    assert err.value.status_code==503
