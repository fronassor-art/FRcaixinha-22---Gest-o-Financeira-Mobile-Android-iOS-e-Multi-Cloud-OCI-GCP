from uuid import uuid4
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.routers import onboarding_v23 as api

def test_runtime_always_blocks_even_with_ci_environment(monkeypatch):
    for key,value in {"GITHUB_ACTIONS":"true","FRCAIXINHA_CI_ISOLATED":"1",
                      "PIX_REAL":"OFF","PAGAMENTOS_REAIS":"OFF","ATIVACAO_REAL":"OFF"}.items():
        monkeypatch.setenv(key,value)
    app=FastAPI()
    app.include_router(api.router)
    client=TestClient(app)
    prefix="/v23/onboarding"
    assert all(v is False for k,v in client.get(prefix+"/capabilities").json().items() if k!="contract")
    tenant,cycle,doc=map(str,(uuid4(),uuid4(),uuid4()))
    document=dict(document_id=doc,document_hash="a"*64)
    register=dict(**document,invitation_token="x"*32,verification_token="y"*32,accepted=True,
                  name="CI fictício",cpf="12345678901",phone="11999990000",password="secret-CI-test-only")
    paths=[
      ("/master/invitations",dict(**document,email="ci@example.invalid",master_password="secret-CI-test-only")),
      ("/admin/registration",dict(**register,tenant_name="CI")),
      ("/admin/preliminary-login",dict(email="ci@example.invalid",password="secret-CI-test-only")),
      (f"/tenants/{tenant}/preliminary-logout",{}),
      ("/admin/reauthenticate",dict(email="ci@example.invalid",password="secret-CI-test-only",tenant=tenant)),
      ("/member/reauthenticate",dict(email="ci@example.invalid",password="secret-CI-test-only",tenant=tenant)),
      (f"/tenants/{tenant}/member-logout",{}),
      (f"/tenants/{tenant}/administrator-logout",{}),
      (f"/tenants/{tenant}/checkout",dict(price_version=doc,period="MONTHLY",accepted_cents=100,accepted=True)),
      (f"/tenants/{tenant}/contract-b",dict(**document,accepted=True)),
      (f"/tenants/{tenant}/renewal",dict(**document,request_id=cycle,predecessor=doc,price_version=doc,period="ANNUAL",cents=100,accepted=True)),
      (f"/tenants/{tenant}/plan-change/quotes",dict(request_id=cycle,target="INTERMEDIARIO")),
      (f"/tenants/{tenant}/plan-change/accept",dict(**document,request_id=cycle,offer_hash="b"*64,accepted=True)),
      (f"/tenants/{tenant}/cycles/{cycle}/member-invitations",dict(email="ci@example.invalid",joined="2027-01-10",quotas=2)),
      ("/member/registration",dict(**register,cycle=cycle,policy_hash="b"*64,joined="2027-01-10",quotas=2)),
    ]
    for path,body in paths:
        response=client.post(prefix+path,json=body)
        assert response.status_code==503
        assert response.headers["cache-control"]=="no-store"
        assert "secret-CI-test-only" not in response.text
    for path in (f'/master/documents/{doc}',f'/tenants/{tenant}/documents/{doc}',f'/tenants/{tenant}/offers',f'/tenants/{tenant}/checkout/{doc}',f'/tenants/{tenant}/preliminary-journey',f'/tenants/{tenant}/administrator-readiness/{doc}'):
        assert client.get(prefix+path).status_code==503
    assert client.get(prefix+f'/tenants/{tenant}/renewal').status_code==503
    assert client.get(prefix+f'/tenants/{tenant}/plan-change/INTERMEDIARIO').status_code==503
    assert client.post(prefix+'/invitation-terms',json=dict(invitation_token='x'*32,verification_token='y'*32)).status_code==503
    # Test schema and redaction with a fixture that cannot execute a write.
    def never(*args):
        raise AssertionError("invalid payload reached executor")
    app.dependency_overrides[api.unreleased_onboarding]=lambda:never
    for value in (False,1,"true",None):
        response=client.post(prefix+"/admin/registration",json=dict(**{k:v for k,v in register.items() if k!="accepted"},accepted=value,tenant_name="CI"))
        assert response.status_code==422
        assert "secret-CI-test-only" not in response.text and "xxxxxxxx" not in response.text
        assert response.headers["cache-control"]=="no-store"
    response=client.post(prefix+f"/tenants/{tenant}/checkout",json=dict(price_version=doc,period="MONTHLY",accepted_cents=1.5,accepted=True))
    assert response.status_code==422
    response=client.post(prefix+f"/tenants/{tenant}/checkout",json=dict(price_version=doc,period="MONTHLY",accepted_cents=100,accepted=True))
    assert response.status_code==401
    assert response.headers['cache-control']=='no-store'

    renewal=dict(**document,request_id=cycle,predecessor=doc,price_version=doc,period="MONTHLY",cents=100,accepted=True)
    for change in (dict(accepted=False),dict(cents="100"),dict(cents=True),dict(payment={"status":"approved"}),dict(reviewer_token="synthetic")):
        response=client.post(prefix+f"/tenants/{tenant}/renewal",json={**renewal,**change})
        assert response.status_code==422 and response.headers["cache-control"]=="no-store"
    assert client.post(prefix+f"/tenants/{tenant}/renewal",json=renewal).status_code==401


def test_m41700_member_login_rejects_client_role_and_redacts_password():
    app=FastAPI()
    app.include_router(api.router)
    def never(*args):
        raise AssertionError("invalid member input reached executor")
    app.dependency_overrides[api.unreleased_onboarding]=lambda:never
    client=TestClient(app)
    body=dict(email="ci@example.invalid",password="private-CI-password",tenant=str(uuid4()))
    for extra in ({"role":"MASTER"},{"user_id":str(uuid4())},{"session_token":"private-CI-token"}):
        response=client.post("/v23/onboarding/member/reauthenticate",json={**body,**extra})
        assert response.status_code==422 and response.headers["cache-control"]=="no-store"
        assert "private-CI" not in response.text
    response=client.post(f"/v23/onboarding/tenants/{body['tenant']}/member-logout")
    assert response.status_code==401 and response.headers["cache-control"]=="no-store"


# R93: the original HTTP boundary must not forward malformed proofs, or
# report admission based on an incomplete/contaminated executor receipt.
def test_r93_invitation_and_registration_receipts():
    from app.v23_onboarding_execution import OnboardingExecution
    from fastapi import HTTPException
    from uuid import UUID
    import pytest

    proofs = dict(invitation_token="x"*43, verification_token="y"*48)
    cases = [
        ("INVITE_ADMIN", "z"*43, {}, ("invitation_id",)),
        ("INVITE_MEMBER", "z"*43, {}, ("invitation_id",)),
        ("REGISTER_ADMIN", None, proofs, ("user_id", "tenant_id", "acceptance_id")),
        ("REGISTER_MEMBER", None, proofs, ("user_id", "membership_id", "consent_id")),
    ]
    for operation, token, payload, fields in cases:
        good = {key: uuid4() for key in fields}
        first = fields[0]
        for result in (good, {}, {**good, first: str(good[first])},
                       {**good, first: UUID(int=0)}, {**good, first: True},
                       {**good, "active": True}, {**good, "token": "private-proof"}):
            calls = []
            def execute(*args):
                calls.append(args)
                return result
            boundary = OnboardingExecution(execute)
            if result is good:
                assert boundary(operation, token, payload) == good
            else:
                with pytest.raises(HTTPException) as exc:
                    boundary(operation, token, payload)
                assert exc.value.status_code == 503
                assert "private-proof" not in str(exc.value.detail)
            with pytest.raises(HTTPException):
                boundary(operation, token, payload)
            assert len(calls) == 1

    for operation in ("REGISTER_ADMIN", "REGISTER_MEMBER", "INVITATION_TERMS"):
        for bad in ({}, {**proofs, "verification_token": proofs["invitation_token"]},
                    {**proofs, "verification_token": "a"*31},
                    {**proofs, "verification_token": "a"*43+chr(10)},
                    {**proofs, "invitation_token": "!"*43}):
            def never(*args):
                raise AssertionError("malformed proof reached executor")
            with pytest.raises(HTTPException) as exc:
                OnboardingExecution(never)(operation, None, bad)
            assert exc.value.status_code == 403


def test_r93_invitation_readback_integrity_and_no_extra_fields():
    from app.v23_onboarding_execution import OnboardingExecution
    from fastapi import HTTPException
    from hashlib import sha256
    from datetime import date
    import pytest

    proofs = dict(invitation_token="x"*43, verification_token="y"*48)
    text = "Contrato sintético B"
    document = dict(document_id=uuid4(), kind="TENANT_MEMBERSHIP", version="CI",
                    document_hash=sha256(text.encode()).hexdigest(), text=text, ci_only=True)
    terms = dict(cycle=uuid4(), policy_hash="a"*64, joined=date(2027, 1, 10), quotas=2)
    good = dict(invitation_id=uuid4(), role="TENANT_MEMBER", document=document, terms=terms)
    admin = dict(good, role="TENANT_ADMIN", terms=None,
                 document=dict(document, kind="PLATFORM_LICENSE"))
    for valid in (good, admin):
        assert OnboardingExecution(lambda *a: valid)("INVITATION_TERMS", None, proofs) == valid
    for bad in (dict(good, role="MASTER"), dict(good, terms=None),
                dict(admin, terms=terms), dict(good, token="private"),
                dict(good, document=dict(document, text="alterado")),
                dict(good, document=dict(document, ci_only=False)),
                dict(good, document=dict(document, password="private")),
                dict(good, terms=dict(terms, quotas=True)),
                dict(good, terms=dict(terms, joined="2027-01-10")),
                dict(good, terms=dict(terms, tenant="private"))):
        with pytest.raises(HTTPException) as exc:
            OnboardingExecution(lambda *a: bad)("INVITATION_TERMS", None, proofs)
        assert exc.value.status_code == 503 and "private" not in str(exc.value.detail)


def test_r93_concurrent_single_request_and_ambiguous_result():
    from app.v23_onboarding_execution import OnboardingExecution
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from fastapi import HTTPException

    calls = []
    start = Barrier(2)
    def execute(*args):
        calls.append(args)
        raise TimeoutError("private commit outcome")
    boundary = OnboardingExecution(execute)
    def attempt():
        start.wait(timeout=5)
        try:
            boundary("INVITE_MEMBER", "z"*43, {})
        except HTTPException as exc:
            return exc.status_code, exc.detail
        raise AssertionError("unconfirmed result accepted")
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: attempt(), range(2)))
    assert results == [(503, "Resultado de contratação não confirmado.")]*2
    assert len(calls) == 1

def test_r95_metadata_precedes_text_and_integrity():
    from app.v23_onboarding_execution import assemble_invitation_readback
    from datetime import date
    from hashlib import sha256
    from fastapi import HTTPException
    import pytest
    text="Termos sintéticos B"
    m=dict(invitation_id=uuid4(),role="TENANT_MEMBER",document_id=uuid4(),
           kind="TENANT_MEMBERSHIP",version="CI",document_hash=sha256(text.encode()).hexdigest(),
           source_reference="CI_M41430_B",cycle=uuid4(),policy_hash="a"*64,
           joined=date(2027,1,10),quotas=2)
    calls=[]
    def resolver(*args):
        calls.append(args)
        return text
    for bad in ({**m,"token_hash":"x"*64},{**m,"quotas":True},{**m,"cycle":None},
                {**m,"kind":"PLATFORM_LICENSE"},{**m,"document_id":str(m["document_id"])},
                {**m,"document_hash":"bad"},{**m,"role":"MASTER"}):
        with pytest.raises(HTTPException) as exc:
            assemble_invitation_readback(bad,resolver)
        assert exc.value.status_code==503
    assert calls==[]
    result=assemble_invitation_readback(m,resolver)
    assert calls==[(m["document_id"],m["document_hash"],m["source_reference"])]
    assert result["document"]["text"]==text and result["terms"]["quotas"]==2
    assert "source_reference" not in result["document"]
    with pytest.raises(HTTPException):
        assemble_invitation_readback(m,lambda *a:"adulterado")
