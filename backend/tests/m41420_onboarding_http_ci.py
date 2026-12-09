"""M41420 ASGI adapter for the existing disposable PG18 exercises, not runtime."""
from fastapi import HTTPException, Request
from fastapi.testclient import TestClient
import psycopg
from app.account_lifecycle import LifecycleDenied
from app.routers import onboarding_v23 as api
from app.v23_onboarding_execution import require_onboarding_executor, validate_onboarding_result
from app.config import settings
import os
from app.admin_license_onboarding_ci import (stage_admin_invite_ci,register_admin_ci,
    prepare_admin_checkout_ci,accept_admin_b_ci)
from app.cycle_identity_registration_ci import stage_cycle_identity_invite_ci,register_cycle_identity_ci
from m41400_cycle_identity_ci import connection
from app.onboarding_readback_ci import master_document_ci,admin_document_ci,invitation_terms_ci,offers_ci,checkout_status_ci

from app.preliminary_onboarding_ci import login_preliminary_ci,journey_ci,logout_preliminary_ci

from app.administrator_reauthentication_ci import (reauthenticate_admin_ci,administrator_readiness_ci,administrator_logout_ci,
    reauthenticate_member_ci,member_logout_ci)

from app.saas_renewal_readback_ci import renewal_overview_ci,renewal_prepare_http_ci,subscription_cancel_http_ci
from app.saas_plan_change_v23_ci import plan_change_preview_ci,freeze_plan_change_ci,accept_plan_change_ci

def fixture_executor(request: Request):
    executor=getattr(request.state,"m42810_fixture_executor",None)
    if not callable(executor):
        raise HTTPException(503,"Contratação V2.3 bloqueada.")
    return executor


def client_for(reviewer_token=None, reviewer_tenant=None):
    # Opaque delivery token is captured only inside this fixture, never in HTTP.
    delivery={}
    def execute(op,token,p):
        try:
            with connection() as conn:
                if op=="PLAN_CHANGE_PREVIEW": return plan_change_preview_ci(conn,token=token,**p)
                if op=="PLAN_CHANGE_QUOTE": return freeze_plan_change_ci(conn,token=token,**p)
                if op=="PLAN_CHANGE_ACCEPT": return accept_plan_change_ci(conn,token=token,**p)
                if op=="RENEWAL_OVERVIEW": return renewal_overview_ci(conn,token=token,**p)
                if op=="RENEWAL_PREPARE": return renewal_prepare_http_ci(conn,token=token,**p)
                if op=="SUBSCRIPTION_CANCEL": return subscription_cancel_http_ci(conn,token=token,**p)
                if op=="MEMBER_REAUTHENTICATE": return reauthenticate_member_ci(conn,**p)
                if op=="MEMBER_LOGOUT": return member_logout_ci(conn,token,**p)
                if op=="ADMIN_REAUTHENTICATE": return reauthenticate_admin_ci(conn,**p)
                if op=="ADMIN_READINESS": return administrator_readiness_ci(conn,token,**p)
                if op=="ADMIN_LOGOUT": return administrator_logout_ci(conn,token,**p)
                if op=="PRELIMINARY_LOGIN": return login_preliminary_ci(conn,**p)
                if op=="PRELIMINARY_JOURNEY": return journey_ci(conn,token,**p)
                if op=="PRELIMINARY_LOGOUT": return logout_preliminary_ci(conn,token,**p)
                if op=="MASTER_DOCUMENT": return master_document_ci(conn,token,**p)
                if op=="ADMIN_DOCUMENT": return admin_document_ci(conn,token,**p)
                if op=="INVITATION_TERMS":
                    with conn.transaction():
                        return validate_onboarding_result(op,invitation_terms_ci(conn,**p))
                if op=="OFFERS": return offers_ci(conn,token,**p)
                if op=="CHECKOUT_STATUS": return checkout_status_ci(conn,token,**p)
                if op=="INVITE_ADMIN":
                    with conn.transaction():
                        inv,raw=stage_admin_invite_ci(conn,master_token=token,
                            reviewer_token=reviewer_token,reviewer_tenant=reviewer_tenant,**p)
                        receipt=validate_onboarding_result(op,{"invitation_id":inv})
                    # Do not expose even the synthetic delivery token before commit.
                    delivery[str(inv)]=raw
                    return receipt
                if op=="REGISTER_ADMIN":
                    with conn.transaction():
                        actor,tenant,acc=register_admin_ci(conn,**p)
                        return validate_onboarding_result(op,{"user_id":actor,"tenant_id":tenant,"acceptance_id":acc})
                if op=="CHECKOUT":
                    prep,intent=prepare_admin_checkout_ci(conn,admin_token=token,**p)
                    return {"preparation_id":prep,"intent_id":intent}
                if op=="ACCEPT_B":
                    return {"acceptance_id":accept_admin_b_ci(conn,admin_token=token,**p)}
                if op=="INVITE_MEMBER":
                    with conn.transaction():
                        inv,raw=stage_cycle_identity_invite_ci(conn,admin_token=token,**p)
                        receipt=validate_onboarding_result(op,{"invitation_id":inv})
                    delivery[str(inv)]=raw
                    return receipt
                if op=="REGISTER_MEMBER":
                    with conn.transaction():
                        actor,member,consent=register_cycle_identity_ci(conn,**p)
                        return validate_onboarding_result(op,{"user_id":actor,"membership_id":member,"consent_id":consent})
                raise AssertionError("unexpected operation")
        except (LifecycleDenied,psycopg.errors.InsufficientPrivilege) as exc:
            raise HTTPException(403,"Contratação fora do escopo.",headers={"Cache-Control":"no-store"}) from None
        except (psycopg.errors.CheckViolation,psycopg.errors.UniqueViolation):
            raise HTTPException(409,"Conflito de contratação.",headers={"Cache-Control":"no-store"}) from None
    # Use the original app, including its middleware and canonical prefix.
    # Keep reviewer/delivery fixture state per client, not in app globals.
    # The wrapper only exists in this test module and cannot be selected by HTTP.
    if (os.getenv("GITHUB_ACTIONS")!="true" or os.getenv("FRCAIXINHA_CI_ISOLATED")!="1"
        or os.getenv("PGDATABASE")!="frcaixinha_ci" or os.getenv("PGPORT")!="5432"
        or any(os.getenv(k)!="OFF" for k in ("PIX_REAL","PAGAMENTOS_REAIS","ATIVACAO_REAL"))):
        raise RuntimeError("M42810_DISPOSABLE_ONLY")
    from app.main import app
    if api.unreleased_onboarding in app.dependency_overrides:
        raise RuntimeError("M42810_ORIGINAL_EXECUTOR_OVERRIDDEN")
    app.dependency_overrides[require_onboarding_executor]=fixture_executor

    async def isolated_client_scope(scope,receive,send):
        if scope["type"]=="http":
            scope=dict(scope)
            # Existing fixtures call the relative onboarding paths; exercise
            # /api/v1 on the original app without changing their scenario data.
            if scope["path"].startswith("/v23/onboarding/"):
                scope["path"]=settings.API_V1_STR+scope["path"]
                scope["raw_path"]=scope["path"].encode("ascii")
            scope["state"]={**scope.get("state",{}),"m42810_fixture_executor":execute}
        await app(scope,receive,send)
    return TestClient(isolated_client_scope),delivery

def post(client,path,body,token=None,status=200):
    from fastapi.encoders import jsonable_encoder
    response=client.post("/v23/onboarding"+path,json=jsonable_encoder(body),
                         headers={"Authorization":"Bearer "+token} if token else {})
    assert response.status_code==status,(path,response.status_code,status)
    assert response.headers.get("cache-control")=="no-store"
    result=response.json()
    assert not any("token" in k or "password" in k for k in result)
    return result

def get(client,path,token,status=200):
    response=client.get("/v23/onboarding"+path,headers={"Authorization":"Bearer "+token})
    assert response.status_code==status,(path,response.status_code,status)
    assert response.headers.get("cache-control")=="no-store"
    return response.json()
