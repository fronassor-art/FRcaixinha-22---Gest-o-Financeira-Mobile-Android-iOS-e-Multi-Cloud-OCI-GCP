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
    app.dependency_overrides[product_v23.manual_receipt_transaction]=lambda:conn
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


def test_r105c336_independent_manual_http_release(monkeypatch):
    from app.v23_transaction import require_v23_runtime_release
    from app.v23_manual_boundary import require_manual_receipt_runtime_release
    from app.v23_sql_contract import PRODUCT_SQL
    app = FastAPI()
    app.include_router(product_v23.router)
    calls = []

    class ExistingTransaction:
        async def fetchrow(self, statement, *args):
            calls.append((statement, args))
            return {"receipt_id": str(uuid4())}

    monkeypatch.setattr(product_v23, "V23Transaction", ExistingTransaction)
    tenant, receipt = uuid4(), uuid4()
    prefix = f"/tenants/{tenant}/v23"
    body = dict(request_id=str(receipt), contribution_id=str(uuid4()), cents=50,
                method="DINHEIRO", occurred="2027-01-10",
                reference="CI-REF", evidence_ref="CI-EVIDENCE")
    review = dict(request_id=str(uuid4()), occurred="2027-01-10", evidence_ref="CI-EVIDENCE")
    headers = {"Authorization": "Bearer " + "a"*64}
    with TestClient(app) as client:
        app.dependency_overrides[require_v23_runtime_release] = lambda: None
        for path, data in (("/manual-receipts", body),
                           (f"/manual-receipts/{receipt}/CONFIRM", review),
                           (f"/manual-receipts/{receipt}/CONTEST", review),
                           (f"/manual-receipts/{receipt}/REVERSE", review)):
            result = client.post(prefix+path, json=data, headers=headers)
            assert result.status_code == 503 and result.headers["cache-control"] == "no-store"
        assert not calls
        app.dependency_overrides.clear()
        app.dependency_overrides[require_manual_receipt_runtime_release] = lambda: None
        result = client.post(prefix+"/manual-receipts", json=body, headers=headers)
        assert result.status_code == 200 and len(calls) == 1
        assert calls[0][0] in PRODUCT_SQL and "fr_v23_record(" in calls[0][0]
        for action in ("CONFIRM", "CONTEST", "REVERSE"):
            result = client.post(prefix+f"/manual-receipts/{receipt}/{action}", json=review, headers=headers)
            assert result.status_code == 200 and "fr_v23_review(" in calls[-1][0]
            assert calls[-1][1][3] == action
        assert len(calls) == 4
        result = client.post(prefix+"/policies/preview", json={}, headers=headers)
        assert result.status_code == 503 and len(calls) == 4
        assert client.get(prefix+"/capabilities").json()["manual_receipts_enabled"] is False


@pytest.mark.asyncio
async def test_r105c336_manual_executor_scope_and_one_use():
    import asyncio
    from datetime import date
    from uuid import UUID
    from fastapi import HTTPException
    from app.v23_manual_boundary import ManualReceiptTransaction, RECORD, REVIEW
    from app.v23_sql_contract import PRODUCT_SQL
    args = ("a"*64, uuid4(), uuid4(), uuid4(), 15000, "DINHEIRO",
            date(2027, 1, 10), "CI-REF", "CI-EVIDENCE")
    calls = []

    class ExistingTransaction:
        async def fetchrow(self, statement, *values):
            calls.append(statement)
            await asyncio.sleep(0)
            return {"receipt_id": uuid4()}

    for statement in PRODUCT_SQL:
        if statement not in (RECORD, REVIEW):
            with pytest.raises(HTTPException):
                await ManualReceiptTransaction(ExistingTransaction()).fetchrow(statement, *args)
    for invalid in (
        args[:-1], (*args, "extra"), ("short", *args[1:]),
        (*args[:2], UUID(int=0), *args[3:]),
        (*args[:4], True, *args[5:]), (*args[:4], 0, *args[5:]),
        (*args[:5], "PIX", *args[6:]), (*args[:6], "2027-01-10", *args[7:]),
    ):
        with pytest.raises(HTTPException):
            await ManualReceiptTransaction(ExistingTransaction()).fetchrow(RECORD, *invalid)
    assert not calls
    executor = ManualReceiptTransaction(ExistingTransaction())
    results = await asyncio.gather(
        executor.fetchrow(RECORD, *args), executor.fetchrow(RECORD, *args),
        return_exceptions=True,
    )
    assert calls == [RECORD]
    assert sum(isinstance(r, HTTPException) for r in results) == 1
    with pytest.raises(HTTPException):
        await executor.fetchrow(RECORD, *args)


def test_r105c336_exact_catalog_contract_and_no_self_authorization():
    import re
    from pathlib import Path
    from app.v23_manual_boundary import (
        EXPECTED_WRITES, EXPECTED_POLICIES, verify_manual_profile_rows,
        require_reviewed_policy_digest, ManualCatalogDrift,
    )
    root = Path(__file__).resolve().parents[2]
    sql = (root / "backend/migrations/candidates/r105c322_manual_receipt_owner_acl.sql").read_text()
    grants = {(table, column.strip(), cmd)
              for cmd, cols, table in re.findall(
                  r"^GRANT (INSERT|UPDATE) \(([^)]+)\) ON public\.(\w+) TO frc_ai_v23_owner;$", sql, re.M)
              for column in cols.split(",")}
    policies = {(table, name, cmd, kind)
                for name, table, kind, cmd in re.findall(
                    r"^CREATE POLICY (r105c319_manual_\w+) ON public\.(\w+) AS "
                    r"(PERMISSIVE|RESTRICTIVE) FOR (INSERT|UPDATE) TO frc_ai_v23_owner ", sql, re.M)}
    assert grants == EXPECTED_WRITES and len(grants) == 40
    assert policies == EXPECTED_POLICIES and len(policies) == 14
    owner, grantor = "frc_ai_v23_owner", "frc_ai_owner"
    effective = [dict(table_name=t, column_name=c, command=cmd) for t,c,cmd in sorted(grants)]
    explicit = [dict(**row, grantor=grantor, grantee=owner, grantable=False) for row in effective]
    rows = [dict(tablename=t, policyname=n, cmd=cmd, permissive=k, roles=[owner],
                 qual=None if cmd=="INSERT" else ("true" if k=="PERMISSIVE" else "tenant_id IS NOT NULL"),
                 with_check="true" if k=="PERMISSIVE" else "tenant_id IS NOT NULL")
            for t,n,cmd,k in sorted(policies)]

    def validate(e=explicit, f=effective, p=rows):
        return verify_manual_profile_rows(e,f,p,owner=owner,grantor=grantor)

    digest = validate()
    require_reviewed_policy_digest(digest, digest)
    for invalid in (None, "", "0"*64, True):
        with pytest.raises(ManualCatalogDrift):
            require_reviewed_policy_digest(digest, invalid)
    for e,f,p in (
        (explicit[:-1],effective,rows),
        (explicit+[explicit[0]],effective,rows),
        ([{**explicit[0],"grantable":True},*explicit[1:]],effective,rows),
        ([{**explicit[0],"grantor":"other"},*explicit[1:]],effective,rows),
        (explicit,effective[:-1],rows),
        (explicit,effective+[dict(table_name="contributions",column_name="tenant_id",command="UPDATE")],rows),
        (explicit,effective,rows[:-1]),
        (explicit,effective,[{**rows[0],"roles":[owner,"public"]},*rows[1:]]),
    ):
        with pytest.raises(ManualCatalogDrift):
            validate(e,f,p)
    modified = [dict(r) for r in rows]
    restrictive = next(r for r in modified if r["permissive"]=="RESTRICTIVE")
    restrictive["with_check"] = "tenant_id IS NULL"
    with pytest.raises(ManualCatalogDrift):
        require_reviewed_policy_digest(validate(p=modified), digest)
    restrictive["with_check"] = "true"
    with pytest.raises(ManualCatalogDrift):
        validate(p=modified)


def test_r105c340_reviewed_oracle_profile_and_distinct_successor():
    import asyncio
    from fastapi import HTTPException
    import json
    import re
    from pathlib import Path
    from app import v23_manual_boundary as m
    from app.v23_read_boundary import (
        READ_EXECUTE, R105C138_READ_EXECUTE, R105C174_READ_EXECUTE,
        R105C215_SIGNATURE, R105C231_READ_EXECUTE, R105C244_SIGNATURE,
    )
    evidence = json.loads(Path(__file__).with_name("r105c339_oracle_policy_rows.json").read_text())
    policies = evidence["policies"]
    assert evidence["digest"] == m.ORACLE_REVIEWED_POLICY_DIGEST
    candidate = (Path(__file__).resolve().parents[1] / "migrations/candidates/r105c322_manual_receipt_owner_acl.sql").read_text()
    assert dict(re.findall(r"\('public\.(fr_v23_\w+\([^']+\))','([0-9a-f]{64})'\)",candidate)) == m.ORACLE_CRITICAL_HASHES
    assert m.ORACLE_PREDECESSOR_EXECUTE == (
        READ_EXECUTE | {R105C138_READ_EXECUTE,R105C215_SIGNATURE,R105C244_SIGNATURE}
        | R105C174_READ_EXECUTE | R105C231_READ_EXECUTE
    )
    assert len(m.ORACLE_PREDECESSOR_EXECUTE) == 22
    assert len(m.ORACLE_PREDECESSOR_EXECUTE | m.ORACLE_MANUAL_EXECUTE) == 24
    effective = [dict(table_name=t,column_name=c,command=v)
                 for t,c,v in sorted(m.EXPECTED_WRITES)]
    explicit = [dict(**row, grantor="frc_ai_owner",grantee="frc_ai_v23_owner",grantable=False)
                for row in effective]
    full_writes = effective + [dict(table_name=t,column_name=c,command=v)
                              for t,c,v in sorted(m.ORACLE_LOCK_WRITES)]
    digest = m.verify_manual_profile_rows(explicit,effective,policies,
                                          owner="frc_ai_v23_owner",grantor="frc_ai_owner")
    m.require_reviewed_policy_digest(digest,m.ORACLE_REVIEWED_POLICY_DIGEST)
    tampered = [dict(row) for row in policies]
    limit = next(r for r in tampered if r["permissive"] == "RESTRICTIVE")
    limit["with_check"] = "tenant_id IS NOT NULL"
    with pytest.raises(m.ManualCatalogDrift):
        m.require_reviewed_policy_digest(
            m.verify_manual_profile_rows(explicit,effective,tampered,
                owner="frc_ai_v23_owner",grantor="frc_ai_owner"),
            m.ORACLE_REVIEWED_POLICY_DIGEST,
        )

    def functions(successor):
        allowed = m.ORACLE_PREDECESSOR_EXECUTE | (m.ORACLE_MANUAL_EXECUTE if successor else set())
        signatures = m.ORACLE_PREDECESSOR_EXECUTE | set(m.ORACLE_CRITICAL_HASHES)
        return [dict(signature=sig, owner="frc_ai_v23_owner", security_definer=True,
                     config=["search_path=pg_catalog, pg_temp"], sha256=m.ORACLE_CRITICAL_HASHES.get(sig,"0"*64),
                     app_execute=sig in allowed, owner_execute=True, public_execute=False)
                for sig in sorted(signatures)] + [
                    dict(signature="rls_user_active_tenants(uuid)",owner_execute=False)
                ]

    for successor in (False,True):
        rows = functions(successor)
        m.verify_oracle_manual_functions(rows,successor=successor)
        with pytest.raises(m.ManualCatalogDrift):
            m.verify_oracle_manual_functions(rows,successor=not successor)
        for field,value in (("sha256","0"*64),("security_definer",False),
                            ("config",[]),("public_execute",True),("owner_execute",False)):
            altered = [dict(row) for row in rows]
            record = next(r for r in altered if r["signature"].startswith("fr_v23_record("))
            record[field] = value
            with pytest.raises(m.ManualCatalogDrift):
                m.verify_oracle_manual_functions(altered,successor=successor)
        for sig in ("fr_v23_actor(text,uuid,boolean)","fr_v23_receipt(text,uuid,uuid)"):
            altered = [dict(row) for row in rows]
            row = next(r for r in altered if r["signature"] == sig)
            row["app_execute"] = not row["app_execute"]
            with pytest.raises(m.ManualCatalogDrift):
                m.verify_oracle_manual_functions(altered,successor=successor)
        altered = [dict(row) for row in rows]
        altered[-1]["owner_execute"] = True
        with pytest.raises(m.ManualCatalogDrift):
            m.verify_oracle_manual_functions(altered,successor=successor)

    class Connection:
        def __init__(self, successor=False, *, in_transaction=True, mode=True,
                     identity=True, writes=full_writes, policy_rows=policies, wrong_execute=False,
                     bad_direct=False):
            self.in_transaction = in_transaction
            self.scalars = iter((mode,identity,True,14,0,0))
            direct = [dict(signature=sig, grantor="frc_ai_v23_owner",
                           privilege_type="EXECUTE", is_grantable=bad_direct)
                      for sig in sorted(m.ORACLE_MANUAL_EXECUTE)] if successor else []
            if bad_direct and not successor:
                direct = [dict(signature=next(iter(m.ORACLE_MANUAL_EXECUTE)),
                               grantor="frc_ai_v23_owner", privilege_type="EXECUTE",
                               is_grantable=False)]
            self.rows = iter((explicit,effective,policy_rows,writes,
                              functions(not successor if wrong_execute else successor),direct))
            self.successor = successor
            self.calls = []
        def is_in_transaction(self):
            return self.in_transaction
        async def fetchval(self, statement, *args):
            self.calls.append(statement)
            if "current_database()" in statement:
                assert args == ("frcaixinha_aistudio_dev","frc_ai_app" if self.successor else "frc_ai_owner",
                                5433,False,self.successor)
            return next(self.scalars)
        async def fetch(self, statement, *args):
            self.calls.append(statement)
            return next(self.rows)

    for successor, check in ((False,m.attest_oracle_manual_predecessor),
                             (True,m.attest_oracle_manual_successor)):
        connection = Connection(successor)
        asyncio.run(check(connection))
        assert len(connection.calls) == 12
        assert all(query.lstrip().startswith("SELECT") for query in connection.calls)
        for kwargs in (dict(in_transaction=False),dict(mode=False),dict(identity=False),
                       dict(writes=full_writes[:-1]),dict(policy_rows=tampered),
                       dict(wrong_execute=True),dict(bad_direct=True)):
            with pytest.raises(m.ManualCatalogDrift):
                asyncio.run(check(Connection(successor,**kwargs)))

    with pytest.raises(HTTPException) as denied:
        asyncio.run(m.require_manual_receipt_runtime_release())
    assert denied.value.status_code == 503


def test_r105c342_candidate_pair_is_exact_and_never_executes():
    import json
    from pathlib import Path
    from app import v23_manual_boundary as boundary
    import hashlib
    from app.v23_manual_execute_candidate import render_manual_execute_candidates
    evidence = json.loads(Path(__file__).with_name("r105c339_oracle_policy_rows.json").read_text())
    rows = evidence["policies"]
    forward, inverse = render_manual_execute_candidates(rows)
    assert (forward,inverse) == render_manual_execute_candidates(reversed(rows))
    assert hashlib.sha256(forward.encode()).hexdigest()=="8a0a97dcb412744987a0b915b89dc48012f469732b5993b9cb73243a4b6435ff"
    assert hashlib.sha256(inverse.encode()).hexdigest()=="0676fd272df1d08f25a21d4188d8d176dc770e673ba6879f6da6b453c196a5fe"
    assert forward.splitlines()[1] == "BEGIN;" and inverse.splitlines()[1] == "BEGIN;"
    assert forward.endswith("COMMIT;\n") and inverse.endswith("COMMIT;\n")
    grants = [line for line in forward.splitlines() if line.startswith("GRANT ")]
    revokes = [line for line in inverse.splitlines() if line.startswith("REVOKE ")]
    assert grants == ["GRANT EXECUTE ON FUNCTION public."+s+" TO frc_ai_app;"
                      for s in sorted(boundary.ORACLE_MANUAL_EXECUTE)]
    assert revokes == ["REVOKE EXECUTE ON FUNCTION public."+s+" FROM frc_ai_app RESTRICT;"
                       for s in sorted(boundary.ORACLE_MANUAL_EXECUTE)]
    assert not any(line.startswith(("GRANT ","ALTER ","INSERT ","UPDATE ","DELETE "))
                   for line in inverse.splitlines())
    assert not any(line.startswith(("REVOKE ","ALTER ","INSERT ","UPDATE ","DELETE "))
                   for line in forward.splitlines())
    for sql in (forward,inverse):
        assert sql.count("DO $r105c342$") == 2
        for guard in ("IDENTITY","ROLE","EXECUTE","DIRECT_EXECUTE","CRITICAL",
                      "RELATIONS","COLUMN_ACL","EXPLICIT_ACL","POLICY","PUBLIC_OR_HELPER"):
            assert sql.count("RAISE EXCEPTION 'R105C342_"+guard+"'") == 2
    changed = [dict(row) for row in rows]
    next(row for row in changed if row["permissive"]=="RESTRICTIVE")["with_check"]="tenant_id IS NOT NULL"
    with pytest.raises(boundary.ManualCatalogDrift):
        render_manual_execute_candidates(changed)


@pytest.mark.asyncio
async def test_r105c342_manual_same_transaction_order_and_denials(monkeypatch):
    from datetime import date
    from fastapi import HTTPException
    from app import v23_transaction as tx, v23_manual_boundary as boundary
    from app.v23_read_boundary import V23ReadAttestationError
    tenant, request, contribution, receipt, cycle = (uuid4() for _ in range(5))
    record = ("a"*64,tenant,request,contribution,15000,"DINHEIRO",date(2027,1,10),"CI-REF","CI-EVIDENCE")
    review = ("a"*64,tenant,receipt,"CONFIRM",request,date(2027,1,10),"CI-EVIDENCE")
    phases = []
    class Connection:
        async def fetchrow(self, statement, *args):
            if statement in boundary.MANUAL_STATEMENTS:
                phases.append("mutation")
                return {"receipt_id":receipt} if statement==boundary.RECORD else {"state":"CONFIRMED"}
            assert statement == tx._FINANCIAL_RECEIPT
            phases.append("readback")
            assert args == (record[0],tenant,receipt)
            return dict(receipt_id=receipt,contribution_id=contribution,cycle_id=cycle,
                        amount_cents=15000,method="DINHEIRO",occurred=record[6],
                        state="CONFIRMED",origin="MANUAL",bank_reconciled=False)
    conn = Connection()
    async def manual(candidate):
        assert candidate is conn
        phases.append("manual_catalog")
    async def read(candidate, **kwargs):
        assert candidate is conn
        assert kwargs == dict(owner_name="frc_ai_v23_owner",relation_owner="frc_ai_owner",
                              disposable_ci=False,require_obligations=True,manual_successor=True)
        phases.append("read_catalog")
    monkeypatch.setattr(boundary,"attest_oracle_manual_successor",manual)
    monkeypatch.setattr(tx,"verify_v23_read_catalog",read)
    original_release = boundary.require_manual_receipt_runtime_release
    with pytest.raises(HTTPException) as denied:
        await tx._execute_attested_oracle_manual_call(conn,boundary.RECORD,*record)
    assert denied.value.status_code==503 and not phases
    async def isolated_release():
        return None
    monkeypatch.setattr(boundary,"require_manual_receipt_runtime_release",isolated_release)
    for statement,args,expected in (
        (boundary.RECORD,record,{"receipt_id":receipt}),
        (boundary.REVIEW,review,{"state":"CONFIRMED"}),
    ):
        phases.clear()
        assert await tx._execute_attested_oracle_manual_call(conn,statement,*args)==expected
        assert phases==["manual_catalog","read_catalog","mutation","readback"]
    phases.clear()
    with pytest.raises(HTTPException):
        await tx._execute_attested_oracle_manual_call(conn,"SELECT 1",*record)
    assert not phases
    async def manual_denied(candidate):
        phases.append("manual_denied")
        raise boundary.ManualCatalogDrift("MANUAL_TEST")
    monkeypatch.setattr(boundary,"attest_oracle_manual_successor",manual_denied)
    with pytest.raises(boundary.ManualCatalogDrift):
        await tx._execute_attested_oracle_manual_call(conn,boundary.RECORD,*record)
    assert phases==["manual_denied"]
    phases.clear()
    monkeypatch.setattr(boundary,"attest_oracle_manual_successor",manual)
    async def read_denied(candidate, **kwargs):
        phases.append("read_denied")
        raise V23ReadAttestationError("V23_READ_CATALOG_INVALID")
    monkeypatch.setattr(tx,"verify_v23_read_catalog",read_denied)
    with pytest.raises(V23ReadAttestationError):
        await tx._execute_attested_oracle_manual_call(conn,boundary.RECORD,*record)
    assert phases==["manual_catalog","read_denied"]
    phases.clear()
    monkeypatch.setattr(tx,"verify_v23_read_catalog",read)
    good = conn.fetchrow
    async def mismatched(statement, *args):
        row = await good(statement,*args)
        if statement==tx._FINANCIAL_RECEIPT:
            row["amount_cents"]+=1
        return row
    monkeypatch.setattr(conn,"fetchrow",mismatched)
    with pytest.raises(HTTPException):
        await tx._execute_attested_oracle_manual_call(conn,boundary.RECORD,*record)
    assert phases==["manual_catalog","read_catalog","mutation","readback"]
    monkeypatch.setattr(boundary,"require_manual_receipt_runtime_release",original_release)
    with pytest.raises(HTTPException) as denied:
        await boundary.require_manual_receipt_runtime_release()
    assert denied.value.status_code==503


def _r105c351_staging_env():
    dsn = "postgresql://frc_ai_app:unit-only@127.0.0.1:5433/frcaixinha_aistudio_dev?sslmode=verify-full"
    return dsn, {
        "DATABASE_URL": dsn, "ENVIRONMENT": "staging",
        "FRFINANCE_MEMBER_READONLY_PILOT": "1",
        "FRFINANCE_MEMBER_READ_CONTRACTS": "1",
        "PRODUCTION": "BLOCKED",
        "PIX_REAL": "OFF", "PAGAMENTOS_REAIS": "OFF", "ATIVACAO_REAL": "OFF",
        "FR_FINANCE_REAL_PAYMENTS": "OFF", "FR_FINANCE_PIX_REAL": "0",
        "FR_FINANCE_REAL_USER_ACTIVATION": "0",
        "FRFINANCE_V23_READ_EXECUTE_PROFILE": "R105C342_SUCCESSOR",
    }


def test_r105c351_staging_binding_and_direct_acl_are_exact():
    from fastapi import HTTPException
    from app import v23_transaction as tx, v23_manual_boundary as m
    dsn, env = _r105c351_staging_env()
    assert tx._manual_oracle_binding(dsn, env) == (
        "frc_ai_app", "frcaixinha_app_role", "frcaixinha_aistudio_dev", 5433
    )
    for changed in (
        {"FRFINANCE_V23_READ_EXECUTE_PROFILE": "R105C342_TRANSITION"},
        {"FRFINANCE_V23_READ_EXECUTE_PROFILE": ""},
        {"ENVIRONMENT": "production"}, {"ENVIRONMENT": "development"},
        {"FRCAIXINHA_TEST_AUTH": "1"}, {"FRCAIXINHA_CI_ISOLATED": "1"},
        {"GITHUB_ACTIONS": "true"}, {"FRFINANCE_MEMBER_READONLY_PILOT": "0"},
        {"FR_FINANCE_PIX_REAL": "1"}, {"PIX_REAL": "ON"},
        {"DATABASE_URL": dsn.replace("verify-full","disable")},
    ):
        with pytest.raises(HTTPException):
            tx._manual_oracle_binding(dsn, dict(env, **changed))
    direct = [dict(signature=sig,grantor="frc_ai_v23_owner",
                   privilege_type="EXECUTE",is_grantable=False)
              for sig in sorted(m.ORACLE_MANUAL_EXECUTE)]
    m.verify_oracle_manual_direct_acl([],successor=False)
    m.verify_oracle_manual_direct_acl(direct,successor=True)
    for altered in (
        direct[:1], direct + direct[:1],
        [dict(direct[0],is_grantable=True),direct[1]],
        [dict(direct[0],grantor="frc_ai_owner"),direct[1]],
        [dict(direct[0],privilege_type="UPDATE"),direct[1]],
        [{}],
    ):
        with pytest.raises(m.ManualCatalogDrift):
            m.verify_oracle_manual_direct_acl(altered,successor=True)
    with pytest.raises(m.ManualCatalogDrift):
        m.verify_oracle_manual_direct_acl(direct,successor=False)


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [
    None, "gate", "binding", "role", "manual_catalog", "read_catalog",
    "readback", "config", "release_withdrawn", "commit",
    "scope", "permit_changed", "lease_recheck",
])
@pytest.mark.parametrize("operation", ["record", "review"])
async def test_r105c351_original_pool_manual_transaction_is_dormant_and_atomic(monkeypatch, failure, operation):
    from datetime import date
    from fastapi import HTTPException
    from contextlib import contextmanager
    from app import v23_transaction as tx, v23_manual_boundary as m, runtime_role_boundary as roles
    from app import v23_manual_release as release_module
    from app.v23_read_boundary import V23ReadAttestationError
    from app.routers import product_v23
    dsn, env = _r105c351_staging_env()
    monkeypatch.setattr(tx.settings,"DATABASE_URL",dsn)
    monkeypatch.setattr(tx.os,"environ",env)
    if failure == "binding":
        env["FRFINANCE_V23_READ_EXECUTE_PROFILE"] = "R105C342_TRANSITION"
    events = []
    tenant, request, contribution, receipt, cycle = (uuid4() for _ in range(5))
    occurred = date(2027,1,10)
    statement = m.RECORD if operation == "record" else m.REVIEW
    args = (("a"*64,tenant,request,contribution,15000,"DINHEIRO",
             occurred,"CI-REF","CI-EVIDENCE") if operation == "record"
            else ("a"*64,tenant,receipt,"CONFIRM",request,occurred,"CI-EVIDENCE"))
    ack = {"receipt_id":receipt} if operation == "record" else {"state":"CONFIRMED"}
    class Transaction:
        async def __aenter__(self):
            events.append("begin")
        async def __aexit__(self, exc_type, exc, tb):
            if exc_type:
                events.append("rollback")
            elif failure == "commit":
                events.append("commit_unknown")
                raise TimeoutError()
            else:
                events.append("commit")
    class Connection:
        def transaction(self, **kwargs):
            assert kwargs == dict(isolation="repeatable_read",readonly=False)
            return Transaction()
        async def execute(self, statement):
            assert statement in (
                "SET LOCAL search_path=pg_catalog, pg_temp",
                "SET LOCAL lock_timeout='5s'",
                "SET LOCAL statement_timeout='25s'",
            )
            events.append(statement)
        async def fetchrow(self, sql, *values):
            if sql == statement:
                assert values == args
                events.append("mutation")
                return ack
            assert sql == tx._FINANCIAL_RECEIPT
            assert values == (args[0],tenant,receipt)
            events.append("readback")
            if failure == "config":
                env["FRFINANCE_V23_READ_EXECUTE_PROFILE"] = "R105C342_TRANSITION"
            return dict(receipt_id=receipt,contribution_id=contribution,cycle_id=cycle,
                        amount_cents=15001 if failure=="readback" else 15000,
                        method="DINHEIRO",occurred=occurred,
                        state=("PENDING" if operation=="record" or failure=="readback"
                               else "CONFIRMED"),
                        origin="MANUAL",bank_reconciled=False)
    conn = Connection()
    class Acquire:
        async def __aenter__(self): return conn
        async def __aexit__(self,*args): return False
    class Pool:
        def acquire(self): return Acquire()
    async def pool():
        events.append("pool")
        return Pool()
    permit = object()
    async def release():
        events.append("gate")
        if failure == "release_withdrawn" and events.count("gate") == 3:
            raise HTTPException(503,"closed")
        if failure == "permit_changed" and events.count("gate") == 3:
            return object()
        return permit
    class Lease:
        def recheck(self, current_env, current_tenant, action):
            assert current_tenant == tenant
            assert action == ("RECORD" if operation=="record" else "CONFIRM")
            events.append("recheck")
            if failure == "lease_recheck":
                raise release_module.ManualReleaseDenied("TEST_LEASE")
    @contextmanager
    def hold(current_env, *, tenant, action, expected):
        assert expected is permit and tenant == args[1]
        assert action == ("RECORD" if operation=="record" else "CONFIRM")
        if failure == "scope":
            raise release_module.ManualReleaseDenied("TEST_SCOPE")
        events.append("lock")
        try:
            yield Lease()
        finally:
            events.append("unlock")
    if failure == "gate":
        # Exercise the actual gate and actual host-lock implementation, not
        # the scoped transaction double. Make the non-Oracle host explicit.
        monkeypatch.setattr(release_module.socket,"gethostname",lambda:"ci-not-oracle")
    else:
        monkeypatch.setattr(release_module,"hold_manual_release",hold)
    async def role(connection, binding):
        assert connection is conn
        assert binding[0] == "frc_ai_app"
        events.append("role")
        if failure == "role":
            raise roles.RuntimeRoleBlocked("TEST_ROLE")
    async def manual(connection):
        assert connection is conn
        events.append("manual_catalog")
        if failure == "manual_catalog":
            raise m.ManualCatalogDrift("TEST_MANUAL")
    async def read(connection, **kwargs):
        assert connection is conn
        assert kwargs == dict(owner_name="frc_ai_v23_owner", relation_owner="frc_ai_owner",
                              disposable_ci=False,require_obligations=True,manual_successor=True)
        events.append("read_catalog")
        if failure == "read_catalog":
            raise V23ReadAttestationError("TEST_READ")
    monkeypatch.setattr(tx,"get_db_pool",pool)
    monkeypatch.setattr(roles,"verify",role)
    monkeypatch.setattr(m,"attest_oracle_manual_successor",manual)
    monkeypatch.setattr(tx,"verify_v23_read_catalog",read)
    if failure != "gate":
        monkeypatch.setattr(m,"require_manual_receipt_runtime_release",release)
    executor = await product_v23.manual_receipt_transaction(None)
    assert isinstance(executor,tx.OracleManualReceiptTransaction)
    if failure is None:
        assert await executor.fetchrow(statement,*args) == ack
        assert events == [
            "gate","lock","pool","begin",
            "SET LOCAL search_path=pg_catalog, pg_temp",
            "SET LOCAL lock_timeout='5s'",
            "SET LOCAL statement_timeout='25s'",
            "role","gate","manual_catalog","read_catalog","mutation","readback","gate","recheck","commit","unlock"
        ]
    else:
        with pytest.raises(TimeoutError if failure=="commit" else HTTPException):
            await executor.fetchrow(statement,*args)
        assert "commit" not in events
        assert events.count("mutation") <= 1
        if failure in ("gate","binding","scope"):
            assert "pool" not in events
        elif failure != "commit":
            assert events[-2:] == ["rollback","unlock"]
        else:
            assert events[-2:] == ["commit_unknown","unlock"]
        if failure in ("role","manual_catalog","read_catalog"):
            assert "mutation" not in events
    with pytest.raises(HTTPException):
        await executor.fetchrow(statement,*args)
    assert events.count("pool") <= 1
