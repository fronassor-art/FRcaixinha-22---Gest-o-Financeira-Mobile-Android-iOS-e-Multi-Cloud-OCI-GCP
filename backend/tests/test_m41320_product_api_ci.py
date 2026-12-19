from uuid import uuid4
import pytest
from pydantic import ValidationError
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.routers import product_v23

def test_routes_fail_closed_without_provider():
    app=FastAPI()
    app.include_router(product_v23.router)
    client=TestClient(app)
    t,c,r=uuid4(),uuid4(),uuid4()
    prefix=f"/tenants/{t}/v23"
    assert client.get(prefix+"/capabilities").json()["available"] is False
    for path,body in [
        ("/cycles",dict(request_id=str(r),start="2026-12-10",first_due="2026-12-10",last_due="2027-11-10",closing="2027-12-20",quota_cents=100,admin_bps=1300,late_days=90,late_competences=3,mode="MANUAL",document_id=str(c),policy_hash="a"*64,accepted=True)),
        (f"/cycles/{c}/admissions",dict(membership_id=str(r),joined="2026-12-10",quotas=1)),
        ("/manual-receipts",dict(request_id=str(r),contribution_id=str(c),cents=50,method="DINHEIRO",occurred="2026-12-10",reference="CI-REF",evidence_ref="CI-EVIDENCE")),
        (f"/manual-receipts/{r}/CONFIRM",dict(request_id=str(c),occurred="2026-12-10",evidence_ref="CI-EVIDENCE"))
    ]:
        assert client.post(prefix+path,json=body).status_code==503
    # Read projections now reject a missing bearer before acquiring PostgreSQL.
    assert client.get(prefix+f"/manual-receipts/{r}").status_code==401
    assert client.get(prefix+f"/cycles/{c}/financial-summary").status_code==401
    assert client.get(prefix+f"/cycles/{c}/my-contributions").status_code==401
    assert client.get(prefix+f"/cycles/{c}/policy").status_code==401
    assert client.post(prefix+f"/cycles/{c}/policy-acceptance",json=dict(policy_hash="a"*64,joined="2026-12-10",quotas=1,accepted=True)).status_code==503
    for rejected in (False,1,"true",None):
        with pytest.raises(ValidationError):
            product_v23.ConsentInput(policy_hash="a"*64,joined="2026-12-10",quotas=1,accepted=rejected)
    assert client.post(prefix+"/policies/preview",json=dict(request_id=str(r),start="2026-12-10",first_due="2026-12-10",last_due="2027-11-10",closing="2027-12-20",quota_cents=100,admin_bps=1300,late_days=90,late_competences=3,mode="MANUAL",document_id=str(c))).status_code==503
    assert client.get(prefix+f"/cycles/{c}/members/{r}/contribution-position?reference_date=2027-03-11").status_code==401
    assert client.get(prefix+f"/cycles/{c}/members/{r}/capital-days-scenario?cutoff_exclusive=2027-01-12").status_code==401
    recon=prefix+f"/cycles/{c}/members/{r}/reconciliation-position"
    assert client.get(recon).status_code==401
    assert client.get(recon).headers["cache-control"]=="no-store"
    path=prefix+f"/cycles/{c}/members/{r}/exit-request"
    assert client.get(path).status_code==401
    assert client.post(path,json=dict(request_id=str(r),policy_hash="a"*64,accepted=True)).status_code==503
    assert client.get(prefix+f"/cycles/{c}/closing-basis?cutoff_exclusive=2027-01-12").status_code==401
    assert client.get(prefix+f"/cycles/{c}/expenses").status_code==401
    expense=dict(request_id=str(r),action="RECORD",cents=100,occurred="2027-01-10",reference="CI-EXP",evidence_ref="CI-EVIDENCE",accepted=True)
    assert client.post(prefix+f"/cycles/{c}/expenses",json=expense).status_code==503
    with pytest.raises(ValidationError):
        product_v23.ExpenseInput(**{**expense,"accepted":1})
    assert client.get(prefix+f"/cycles/{c}/reserves").status_code==401
    assert client.post(prefix+f"/cycles/{c}/reserves",json=dict(request_id=str(r),action="HOLD",cents=100,reason="CI reserva gerencial")).status_code==503
    assert client.get(prefix+"/cycles").status_code==401
    assert client.get(prefix+f"/cycles/{c}/workspace").status_code==401
    assert client.get(prefix+"/form-options").status_code==401
    assert client.get(prefix+f"/cycles/{c}/form-options?kind=ADMIT").status_code==401
    assert client.post(prefix+f"/cycles/{c}/invitations",json=dict(membership_id=str(r),joined="2026-12-10",quotas=1,expires_at="2027-01-01T00:00:00Z")).status_code==503
    assert client.post(prefix+f"/cycles/{c}/invitations/{r}/revoke",json={}).status_code==503
    with pytest.raises(ValidationError):
        product_v23.CycleInvitationInput(membership_id=r,joined="2026-12-10",quotas=1,expires_at="2027-01-01T00:00:00")

def test_m41660_private_product_boundary_and_ambiguous_transport():
    app=FastAPI()
    app.include_router(product_v23.router)
    client=TestClient(app)
    tenant,cycle,receipt=map(str,(uuid4(),uuid4(),uuid4()))
    prefix=f"/tenants/{tenant}/v23"
    assert client.get(prefix+"/capabilities").headers["cache-control"]=="no-store"
    assert client.get(prefix+"/cycles").headers["cache-control"]=="no-store"

    class Connection:
        calls=0
        result={"payload":"{}"}
        failure=None
        async def fetchrow(self,*args):
            self.calls+=1
            if self.failure:
                raise self.failure
            return self.result

    conn=Connection()
    app.dependency_overrides[product_v23.unreleased_transaction]=lambda:conn
    app.dependency_overrides[product_v23.read_only_transaction]=lambda:conn
    headers={"Authorization":"Bearer "+"a"*64}
    body=dict(request_id=receipt,contribution_id=cycle,cents=50,method="DINHEIRO",
              occurred="2026-12-10",reference="private-CI-reference",evidence_ref="private-CI-evidence")
    invalid=client.post(prefix+"/manual-receipts",json={**body,"cents":"private-CI-value"},headers=headers)
    assert invalid.status_code==422 and invalid.headers["cache-control"]=="no-store"
    assert "private-CI" not in invalid.text and conn.calls==0
    unauth=client.get(prefix+"/cycles")
    assert unauth.status_code==401 and unauth.headers["cache-control"]=="no-store"
    assert conn.calls==0
    for payload in ("not-json","[]","null",None):
        conn.result={"payload":payload}
        response=client.get(prefix+"/cycles",headers=headers)
        assert response.status_code==503 and response.headers["cache-control"]=="no-store"
        assert "not-json" not in response.text
    conn.result={"payload":"{}"}
    response=client.get(prefix+"/cycles",headers=headers)
    assert response.status_code==200 and response.headers["cache-control"]=="no-store"
    for failure in (TimeoutError("private-CI-DSN"),OSError("private-CI-secret")):
        conn.failure=failure
        before=conn.calls
        response=client.post(prefix+"/manual-receipts",json=body,headers=headers)
        assert response.status_code==503 and response.headers["cache-control"]=="no-store"
        assert "private-CI" not in response.text and conn.calls==before+1


# M42853: exercise real FastAPI routing with an injected SQL readback, never
# enable the runtime release dependency or execute any financial command.
def test_m42853_financial_readbacks_fail_closed():
    import json
    app=FastAPI()
    app.include_router(product_v23.router)
    tenant,cycle,member,actor=map(str,(uuid4(),uuid4(),uuid4(),uuid4()))
    prefix=f"/tenants/{tenant}/v23/cycles/{cycle}"
    headers={"Authorization":"Bearer "+"a"*64}
    scope=dict(tenant_id=tenant,cycle_id=cycle,user_id=actor,role="TENANT_ADMIN")
    summary=dict(cycle_id=cycle,obligation_cents=15000,paid_cents=6000,
                 manual_documented_cents=3000,member_capital_documented_cents=6000,
                 manual_pending_cents=2000,contested_receipts=1,bank_reconciled=False)
    own={k:v for k,v in summary.items() if k not in ("manual_documented_cents","member_capital_documented_cents")}
    own["membership_id"]=member
    reserves=dict(documented_cents=3000,contested_cents=1000,reserved_cents=1000,
                  unreserved_documented_cents=1000,reserve_deficit_cents=0,
                  bank_available_cents=0,bank_reconciled=False,payout_authorized=False)
    expenses=dict(**scope,pending_cents=100,documented_cents=3000,reversed_cents=0,
                  bank_reconciled=False,profit_eligible=False,production_authorized=False)
    closing=dict(**scope,basis="DOCUMENTARY_CLOSING_REVIEW_CURRENT_EVIDENCE",
        policy_hash="a"*64,cycle_start="2026-12-10",capital_days_cents="12000",
        cutoff_exclusive="2027-01-12",admin_bps=1500,member_bps=8500,
        current_capital_cents=6000,current_documented_cash_cents=3000,current_documented_expense_cents=3000,
        contested_receipt_cents=1000,reserved_cents=1000,reserve_deficit_cents=0,
        journal_transactions=2,journal_at_or_after_cutoff=1,admitted_members=1,capital_at_cutoff_cents=6000,
        pending_expense_cents=100,reversed_expense_cents=0,pending_receipt_cents=2000,
        realized_revenue_cents=None,recognized_loss_cents=None,eligible_net_profit_cents=None,
        admin_distribution_cents=None,member_distribution_cents=None,cutoff_approved=False,
        eligibility_decided=False,bank_reconciled=False,payout_authorized=False,production_authorized=False)
    recon=dict(**scope,membership_id=member,basis="DOCUMENTARY_CHANNEL_REVIEW",mode="HYBRID",
        policy_hash="a"*64,document_id=str(uuid4()),
        obligation_count=2,obligation_cents=15000,manual_documented_cents=6000,unpaid_cents=9000,
        manual_pending_cents=2000,manual_contested_cents=0,active_pix_count=1,active_pix_cents=1000,
        terminal_pix_attempts=0,pix_obligation_count=1,historical_manual_overlap_count=0,
        status="REVIEW_REQUIRED",provider_verified_cents=None,independent_statement_cents=None,
        bank_reconciled=False,provider_get_verified=False,manual_fallback_authorized=False,
        ledger_written=False,financial_effect_applied=False,payment_marked_paid=False,production_authorized=False)
    item=dict(contribution_id=str(uuid4()),membership_id=member,competence="2027-01",
              due_date="2027-01-10",due_cents=15000,paid_cents=6000,
              payment_status="PARCIAL",pending_manual_cents=2000)
    workspace=dict(**scope,membership_id=None,summary=summary,reserves=reserves,
                   offset=0,has_more=False,items=[item],policy={})
    member_workspace=dict(**{**workspace,"role":"TENANT_MEMBER","membership_id":member,
                             "summary":own,"reserves":None})
    class Readback:
        calls=0
        result=None
        async def fetchrow(self,*args):
            self.calls+=1
            return self.result
    conn=Readback()
    app.dependency_overrides[product_v23.unreleased_transaction]=lambda:conn
    app.dependency_overrides[product_v23.read_only_transaction]=lambda:conn
    with TestClient(app) as client:
        cases=[
          ("/financial-summary",summary,False,[{"cycle_id":str(uuid4())},{"paid_cents":True},
           {"paid_cents":16000},{"member_capital_documented_cents":5999},{"manual_documented_cents":6001},
           {"manual_pending_cents":9001},{"bank_reconciled":True}]),
          ("/my-contributions",own,False,[{"membership_id":None},{"manual_documented_cents":1},{"paid_cents":-1}]),
          ("/reserves",reserves,False,[{"unreserved_documented_cents":1001},{"reserve_deficit_cents":1},
           {"bank_available_cents":1},{"payout_authorized":True}]),
          ("/expenses",expenses,True,[{"tenant_id":str(uuid4())},{"role":"TENANT_MEMBER"},
           {"documented_cents":-1},{"profit_eligible":True}]),
          ("/closing-basis?cutoff_exclusive=2027-01-12",closing,True,[{"cutoff_exclusive":"2027-01-13"},
           {"current_documented_expense_cents":2999},{"member_bps":8400},{"journal_at_or_after_cutoff":3},
           {"eligible_net_profit_cents":0},{"payout_authorized":True},{"policy_hash":"G"*64},
           {"cycle_start":"2027-01-12"},{"cycle_start":"2026-02-30"},{"capital_days_cents":"05999"},
           {"capital_days_cents":"5999"},{"capital_days_cents":12000},{"admitted_members":0},
           {"contested_receipt_cents":6001,"reserve_deficit_cents":4001},{"unexpected":True}]),
          (f"/members/{member}/reconciliation-position",recon,True,[{"membership_id":str(uuid4())},
           {"unpaid_cents":8999},{"provider_verified_cents":0},{"payment_marked_paid":True},
           {"active_pix_cents":9001},{"status":"DOCUMENTARY_ONLY"},{"mode":"MANUAL"},
           {"mode":"MERCADO_PAGO"},{"policy_hash":"a"*63},{"document_id":None},
           {"manual_contested_cents":6001},{"pix_obligation_count":2},
           {"historical_manual_overlap_count":1},{"active_pix_count":2,"active_pix_cents":1,
             "pix_obligation_count":2},{"unexpected":True}]),
          ("/workspace",workspace,True,[{"cycle_id":str(uuid4())},{"offset":1},{"has_more":True},
           {"summary":{**summary,"manual_documented_cents":2999}},{"items":[item,item]}]),
          ("/workspace",member_workspace,True,[{"reserves":reserves},{"summary":summary},
           {"items":[{**item,"membership_id":str(uuid4())}]}]),
        ]
        for path,valid,encoded,changes in cases:
            for change in [None,*changes]:
                row=valid if change is None else {**valid,**change}
                conn.result={"payload":json.dumps(row)} if encoded else row
                before=conn.calls
                response=client.get(prefix+path,headers=headers)
                assert response.status_code==(200 if change is None else 503), (path,change,response.text)
                assert response.headers["cache-control"]=="no-store"
                assert conn.calls==before+1
                if change is None:
                    assert response.json()==valid
                else:
                    assert response.json()=={"detail":"Resultado financeiro inconsistente; revisão necessária."}
    # Documentary shortage is a real review state, not a negative bank balance.
    assert product_v23._financial_reserves({**reserves,"contested_cents":6000,
        "unreserved_documented_cents":0,"reserve_deficit_cents":4000})["reserve_deficit_cents"]==4000
