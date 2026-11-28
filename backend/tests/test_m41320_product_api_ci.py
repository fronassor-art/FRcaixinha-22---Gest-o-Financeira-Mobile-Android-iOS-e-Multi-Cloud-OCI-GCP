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
    assert client.get(prefix+f"/manual-receipts/{r}").status_code==503
    assert client.get(prefix+f"/cycles/{c}/financial-summary").status_code==503
    assert client.get(prefix+f"/cycles/{c}/my-contributions").status_code==503
    assert client.get(prefix+f"/cycles/{c}/policy").status_code==503
    assert client.post(prefix+f"/cycles/{c}/policy-acceptance",json=dict(policy_hash="a"*64,joined="2026-12-10",quotas=1,accepted=True)).status_code==503
    for rejected in (False,1,"true",None):
        with pytest.raises(ValidationError):
            product_v23.ConsentInput(policy_hash="a"*64,joined="2026-12-10",quotas=1,accepted=rejected)
    assert client.post(prefix+"/policies/preview",json=dict(request_id=str(r),start="2026-12-10",first_due="2026-12-10",last_due="2027-11-10",closing="2027-12-20",quota_cents=100,admin_bps=1300,late_days=90,late_competences=3,mode="MANUAL",document_id=str(c))).status_code==503
    assert client.get(prefix+f"/cycles/{c}/members/{r}/contribution-position?reference_date=2027-03-11").status_code==503
    assert client.get(prefix+f"/cycles/{c}/members/{r}/capital-days-scenario?cutoff_exclusive=2027-01-12").status_code==503
    recon=prefix+f"/cycles/{c}/members/{r}/reconciliation-position"
    assert client.get(recon).status_code==503
    assert client.get(recon).headers["cache-control"]=="no-store"
    path=prefix+f"/cycles/{c}/members/{r}/exit-request"
    assert client.get(path).status_code==503
    assert client.post(path,json=dict(request_id=str(r),policy_hash="a"*64,accepted=True)).status_code==503
    assert client.get(prefix+f"/cycles/{c}/closing-basis?cutoff_exclusive=2027-01-12").status_code==503
    assert client.get(prefix+f"/cycles/{c}/expenses").status_code==503
    expense=dict(request_id=str(r),action="RECORD",cents=100,occurred="2027-01-10",reference="CI-EXP",evidence_ref="CI-EVIDENCE",accepted=True)
    assert client.post(prefix+f"/cycles/{c}/expenses",json=expense).status_code==503
    with pytest.raises(ValidationError):
        product_v23.ExpenseInput(**{**expense,"accepted":1})
    assert client.get(prefix+f"/cycles/{c}/reserves").status_code==503
    assert client.post(prefix+f"/cycles/{c}/reserves",json=dict(request_id=str(r),action="HOLD",cents=100,reason="CI reserva gerencial")).status_code==503
    assert client.get(prefix+"/cycles").status_code==503
    assert client.get(prefix+f"/cycles/{c}/workspace").status_code==503
    assert client.get(prefix+"/form-options").status_code==503
    assert client.get(prefix+f"/cycles/{c}/form-options?kind=ADMIT").status_code==503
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
