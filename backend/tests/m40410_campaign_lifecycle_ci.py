"""M40410: original FastAPI campaign lifecycle in ephemeral CI only.

No original Termux DB or external delivery. For positive-path API testing,
the sandbox predicate is monkeypatched IN THIS TEST PROCESS ONLY; all
actual env flags remain OFF. Never execute on a phone, staging or production.
"""
import os
from datetime import date,datetime,timedelta,timezone
from unittest.mock import patch
from uuid import UUID
from concurrent.futures import ThreadPoolExecutor

from m40380_real_auth_credit_rls_ci import require_ci,DB,A,B,ACTORS,LINKS,TABLES
from m40400_same_tenant_rls_ci import A2,GRANT_A2,CAMPAIGN_A2,RECIPIENT_A2,CYCLE_A,MEMBERSHIP_A2

FIRST_CAMPAIGN=UUID("40380202-0000-4000-8000-000000000001")
FIRST_RECIPIENT=UUID("40380303-0000-4000-8000-000000000001")
GRANT_A1=UUID("40380101-0000-4000-8000-000000000001")

def main():
    require_ci()  # Must be called BEFORE any DB/client import.
    import psycopg
    from fastapi.testclient import TestClient
    from app.main import app
    from app.routers import special_credit

    assert os.getenv("FR_FINANCE_SPECIAL_CREDIT_SANDBOX")=="NO"
    assert not special_credit._enabled()
    assert not app.dependency_overrides
    with psycopg.connect(host="127.0.0.1",port=5432,dbname=DB,
            user="postgres",password="postgres",connect_timeout=3) as pg:
        proof=pg.execute(
            "SELECT current_database(),session_user,inet_server_port(),"
            "current_setting('frfinance.m40380_ci',true),"
            "current_setting('server_version_num')::int").fetchone()
        assert proof[:4]==(DB,"postgres",5432,"DISPOSABLE_ONLY")
        assert 180000<=proof[4]<190000
        assert pg.execute("SELECT count(*) FROM public.users").fetchone()[0]==6
        for table in TABLES:
            assert pg.execute("SELECT count(*) FROM public."+table).fetchone()[0]==3
            assert pg.execute(
                "SELECT relrowsecurity,relforcerowsecurity FROM pg_class "
                "WHERE oid=%s::regclass",("public."+table,)).fetchone()==(True,True)
        # Existing fixtures from M40380/M40400 use next-year cycles.
        # CI-only: convert synthetic cycles into this calendar year.
        # Never change financial cycle in Termux.
        today=date.today()
        year=today.year
        # Disposable fixture: keep seven-day grants valid
        # even when the CI runs during the year transition.
        cycle_end=max(date(year,12,31),today+timedelta(days=10))
        settlement=cycle_end+timedelta(days=10)
        pg.execute(
            "UPDATE public.cycles "
            "SET year=%s,start_date=%s,end_date=%s,settlement_date=%s "
            "WHERE tenant_id IN (%s,%s) AND year=%s",
            (year,date(year,1,1),cycle_end,
             settlement,A,B,year+1))
        pg.commit()
        assert pg.execute("SELECT count(*) FROM public.cycles "
            "WHERE tenant_id IN (%s,%s) AND status='ABERTO' "
            "AND start_date<=CURRENT_DATE AND end_date>=CURRENT_DATE",
            (A,B)).fetchone()[0]==2
        assert pg.execute("SELECT count(*) FROM public.loans").fetchone()[0]==0
        assert pg.execute("SELECT count(*) FROM public.ledger_transactions").fetchone()[0]==0

    # Reuse the M40380 disposable fixture only after checking its PG18 identity.
    app.state.frfinance_ci_disposable_read_test = True
    counter=0
    def expect(resp,code,label):
        nonlocal counter
        assert resp.status_code==code,(label,resp.status_code,resp.text[:140])
        counter+=1
        return resp.json() if code<400 else None
    def login(client,name,uid,role,tenant):
        body={"usernameOrEmail":str(uid)+"@example.com",
              "password":"m40380-synthetic-password","requestedRole":role}
        if tenant is not None:body["requestedTenantId"]=str(tenant)
        data=expect(client.post("/api/v1/auth/login",json=body),200,"login:"+name)
        return {"Authorization":"Bearer "+data["token"]}
    def api(client,method,tenant,path,headers,body=None):
        kw={"headers":headers}
        if body is not None:kw["json"]=body
        return client.request(method,"/api/v1/tenants/"+str(tenant)+
                              "/special-credit"+path,**kw)

    # Test only: in-memory patch, not environment/configuration/production code.
    with patch.object(special_credit,"_enabled",return_value=True):
      with TestClient(app) as client:
        admin=login(client,"admin_a",ACTORS["admin_a"],"TENANT_ADMIN",A)
        member=login(client,"member_a",ACTORS["member_a"],"TENANT_MEMBER",A)
        member2=login(client,"member_a2",A2,"TENANT_MEMBER",A)
        other=login(client,"member_b",ACTORS["member_b"],"TENANT_MEMBER",B)

        cap=expect(api(client,"GET",A,"/capabilities",admin),
                   200,"sandbox CI capabilities")
        assert cap["sandbox_enabled"] is True
        assert cap["real_credit_enabled"] is False
        assert cap["pix_real_enabled"] is False
        assert all(not x["real_delivery_enabled"] for x in cap["channels"].values())
        counter+=4
        before=expect(api(client,"GET",A,"/campaigns",admin),200,"admin campaigns")
        assert {str(x["id"]) for x in before}>={str(FIRST_CAMPAIGN),str(CAMPAIGN_A2)}
        counter+=1
        mine=expect(api(client,"GET",A,"/opportunities",member),200,"member A")
        mine2=expect(api(client,"GET",A,"/opportunities",member2),200,"member A2")
        foreign=expect(api(client,"GET",B,"/opportunities",other),200,"member B")
        assert {x["recipient_id"] for x in mine}=={str(FIRST_RECIPIENT)}
        assert {x["recipient_id"] for x in mine2}=={str(RECIPIENT_A2)}
        assert len(foreign)==1
        counter+=3
        expect(api(client,"GET",B,"/opportunities",member),403,"wrong tenant")
        expect(api(client,"GET",A,"/campaigns",member),403,"member admin only")
        expect(api(client,"POST",A,f"/opportunities/{RECIPIENT_A2}/reply",
                   member,{"status":"INTERESTED"}),409,"member A cannot reply A2")
        expect(api(client,"POST",A,f"/opportunities/{FIRST_RECIPIENT}/reply",
                   member2,{"status":"DECLINED"}),409,"member A2 cannot reply A")

        interested=expect(
          api(client,"POST",A,f"/opportunities/{FIRST_RECIPIENT}/reply",
              member,{"status":"INTERESTED"}),200,"interested A")
        declined=expect(
          api(client,"POST",A,f"/opportunities/{RECIPIENT_A2}/reply",
              member2,{"status":"DECLINED"}),200,"declined A2")
        assert interested=={"status":"INTERESTED","loan_created":False}
        assert declined=={"status":"DECLINED","loan_created":False}
        counter+=2
        expect(api(client,"POST",A,f"/opportunities/{FIRST_RECIPIENT}/reply",
                   member,{"status":"DECLINED"}),409,"reply not reversible")
        expect(api(client,"POST",A,f"/opportunities/{RECIPIENT_A2}/reply",
                   member2,{"status":"INTERESTED"}),409,"reply cannot repeat")

        opted=expect(api(client,"POST",A,"/preferences",member,
                         {"channel":"PUSH","opted_in":False}),
                     200,"push opted out")
        assert opted["external_dispatch"] is False
        state=expect(api(client,"GET",A,"/preferences",member),
                     200,"preferences read")
        assert state["preferences"]["PUSH"] is False
        assert state["external_dispatch"] is False
        counter+=3
        # M41920: retry preserves consent timestamp/audit; opt-out is granular.
        def pref_snapshot():
            with psycopg.connect(host="127.0.0.1",port=5432,dbname=DB,user="postgres",password="postgres",connect_timeout=3) as p:
                row=p.execute("SELECT opted_in,changed_at FROM public.special_credit_preferences WHERE tenant_id=%s AND user_id=%s AND channel='PUSH'",(A,ACTORS["member_a"])).fetchone()
                audits=p.execute("SELECT count(*) FROM public.special_credit_audit WHERE tenant_id=%s AND actor_id=%s AND action='MARKETING_PREFERENCE_CHANGED'",(A,ACTORS["member_a"])).fetchone()[0]
                queue=p.execute("SELECT count(*) FROM public.special_credit_outbox WHERE tenant_id=%s",(A,)).fetchone()[0]
                return row,audits,queue
        before_pref=pref_snapshot()
        expect(api(client,"POST",A,"/preferences",member,{"channel":"PUSH","opted_in":False}),200,"same opt-out")
        assert pref_snapshot()==before_pref
        expect(api(client,"POST",A,"/preferences",member,{"channel":"EMAIL","opted_in":True}),200,"independent email consent")
        assert pref_snapshot()[0]==before_pref[0] and pref_snapshot()[2]==before_pref[2]
        expect(api(client,"POST",A,"/preferences",member,{"channel":"EMAIL","opted_in":False}),200,"email opt-out")
        expect(api(client,"POST",A,"/preferences",member,{"channel":"PUSH","opted_in":True}),200,"new opt-in")
        reopt=pref_snapshot()
        assert reopt[0][0] is True and reopt[0][1]>before_pref[0][1] and reopt[2]==before_pref[2]
        expect(api(client,"POST",A,"/preferences",member,{"channel":"PUSH","opted_in":False}),200,"final opt-out")
        assert pref_snapshot()[0][0] is False and pref_snapshot()[2]==before_pref[2]
        print("M41920_GRANULAR_CONSENT_IDEMPOTENT_REPLAY_NO_RETROACTIVE_QUEUE=PASS")

        current=datetime.now(timezone.utc)
        bad_grant={"member_ids":[str(RECIPIENT_A2)],
                   "ceiling_brl":"1800.00",
                   "expires_at":(current-timedelta(days=1)).isoformat(),
                   "reason":"M40410 synthetic invalid expiry never real credit",
                   "request_id":"40401010-0000-4000-8000-000000000001"}
        expect(api(client,"POST",A,"/grants",admin,bad_grant),
               422,"expired grant must fail")
        expired_campaign={"grant_ids":[str(GRANT_A1)],
           "title":"M40410 expired",
           "body":"Offline synthetic expired campaign must fail",
           "expires_at":(current-timedelta(days=1)).isoformat(),
           "request_id":"40401010-0000-4000-8000-000000000002"}
        expect(api(client,"POST",A,"/campaigns",admin,expired_campaign),
               422,"expired campaign must fail")
        after_cycle={**expired_campaign,
            "expires_at":(cycle_end+timedelta(days=3)).isoformat()+"T12:00:00Z",
            "request_id":"40401010-0000-4000-8000-000000000003"}
        expect(api(client,"POST",A,"/campaigns",admin,after_cycle),
               422,"cross-cycle campaign must fail")

        published=expect(
          api(client,"POST",A,f"/campaigns/{CAMPAIGN_A2}/publish",admin,{}),
          200,"repeat published should be non-delivering")
        assert published["external_dispatch"] is False
        assert published["in_app"] is True
        counter+=2
        cancelled=expect(
          api(client,"POST",A,f"/campaigns/{CAMPAIGN_A2}/cancel",admin,{}),
          200,"cancel A2")
        assert cancelled["status"]=="CANCELLED"
        counter+=1
        expect(api(client,"POST",A,f"/campaigns/{CAMPAIGN_A2}/cancel",admin,{}),
               409,"cannot cancel twice")
        gone=expect(api(client,"GET",A,"/opportunities",member2),200,"cancel hides")
        assert gone==[],"Cancelled campaigns must disappear from opportunities"
        counter+=1
        revoked=expect(
          api(client,"POST",A,f"/grants/{GRANT_A2}/revoke",admin,{}),
          200,"revoke A2")
        assert revoked["status"]=="REVOKED"
        counter+=1
        expect(api(client,"POST",A,f"/grants/{GRANT_A2}/revoke",admin,{}),
               409,"cannot revoke twice")
        # M41901: real RLS SELECT and same-key concurrent API calls. A second
        # overlapping synthetic cycle exists only in the disposable runner.
        cycle2=UUID("41901001-0000-4000-8000-000000000001")
        with psycopg.connect(host="127.0.0.1",port=5432,dbname=DB,user="postgres",password="postgres",connect_timeout=3) as pg2:
            pg2.execute("INSERT INTO public.cycles(id,tenant_id,year,start_date,end_date,settlement_date) VALUES(%s,%s,%s,%s,%s,%s)",
                (cycle2,A,year+1,today-timedelta(days=1),today+timedelta(days=20),today+timedelta(days=25)))
        options=expect(api(client,"GET",A,"/cycle-options",admin),200,"two explicit cycles")
        assert {x["cycle_id"] for x in options["items"]}=={str(CYCLE_A),str(cycle2)}
        assert options["external_dispatch"] is False and options["real_credit_enabled"] is False
        expect(api(client,"GET",A,"/cycle-options",member),403,"member no admin options")
        batch={"member_ids":[str(LINKS["member_a"]),str(MEMBERSHIP_A2)],"ceiling_brl":"750.00",
               "expires_at":(datetime.now(timezone.utc)+timedelta(days=2)).isoformat(),
               "reason":"M41901 synthetic batch only; never financial approval",
               "request_id":"41901002-0000-4000-8000-000000000001"}
        expect(api(client,"POST",A,"/grants",admin,batch),409,"ambiguous legacy cycle")
        batch["cycle_id"]=str(cycle2)
        expect(api(client,"POST",A,"/grants",admin,{**batch,"cycle_id":"bbbbcccc-bbbb-4bbb-8bbb-bbbbbbbbbbbb"}),409,"foreign cycle")
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures=[executor.submit(api,client,"POST",A,"/grants",admin,batch) for _ in range(2)]
            responses=[expect(f.result(),200,"same key concurrent batch") for f in futures]
        assert responses[0]==responses[1] and len(responses[0]["grants"])==2
        assert responses[0]["real_credit_enabled"] is False
        expect(api(client,"POST",A,"/grants",admin,{**batch,"member_ids":batch["member_ids"][:1]}),409,"subset replay")
        expect(api(client,"POST",A,"/grants",admin,{**batch,"cycle_id":str(CYCLE_A)}),409,"different cycle replay")
        ids=[g["grant_id"] for g in responses[0]["grants"]]
        draft={"cycle_id":str(cycle2),"grant_ids":ids,"title":"M41901 ciclo explícito",
               "body":"Somente simulação CI, nenhum crédito ou envio real.",
               "expires_at":(datetime.now(timezone.utc)+timedelta(days=1)).isoformat(),
               "request_id":"41901003-0000-4000-8000-000000000001"}
        expect(api(client,"POST",A,"/campaigns",admin,{**draft,"cycle_id":str(CYCLE_A)}),409,"grants from another cycle")
        created=expect(api(client,"POST",A,"/campaigns",admin,draft),200,"draft in explicit cycle")
        replay=expect(api(client,"POST",A,"/campaigns",admin,draft),200,"draft replay")
        assert created["id"]==replay["id"] and replay["created"] is False
        with psycopg.connect(host="127.0.0.1",port=5432,dbname=DB,user="postgres",password="postgres",connect_timeout=3) as proof:
            assert proof.execute("SELECT count(*) FROM public.special_credit_grants WHERE tenant_id=%s AND cycle_id=%s",(A,cycle2)).fetchone()[0]==2
            assert proof.execute("SELECT count(*) FROM public.special_credit_recipients WHERE campaign_id=%s",(UUID(created["id"]),)).fetchone()[0]==2
            assert proof.execute("SELECT count(*) FROM public.special_credit_outbox WHERE campaign_id=%s",(UUID(created["id"]),)).fetchone()[0]==0
        print("M41901_MULTI_CYCLE_RLS_CONCURRENT_BATCH_DRAFT_NO_DISPATCH=PASS")
        for who in (admin,member,member2,other):
            expect(client.post("/api/v1/auth/logout",headers=who),200,"logout")
    assert not special_credit._enabled(),"CI patch leaked outside scoped context"
    with psycopg.connect(host="127.0.0.1",port=5432,dbname=DB,
            user="postgres",password="postgres",connect_timeout=3) as verify:
        states=verify.execute(
            "SELECT user_id,response_status FROM public.special_credit_recipients "
            "WHERE id IN (%s,%s)",(FIRST_RECIPIENT,RECIPIENT_A2)).fetchall()
        assert dict(states)=={ACTORS["member_a"]:"INTERESTED",A2:"DECLINED"}
        counter+=1
        assert verify.execute(
            "SELECT count(*) FROM public.special_credit_outbox "
            "WHERE state<>'BLOCKED_EXTERNAL'").fetchone()[0]==0
        counter+=1
        assert verify.execute("SELECT count(*) FROM public.special_credit_outbox"
            ).fetchone()[0]==3
        counter+=1
        assert verify.execute("SELECT count(*) FROM public.loans").fetchone()[0]==0
        assert verify.execute("SELECT count(*) FROM public.ledger_transactions").fetchone()[0]==0
        counter+=2
        assert verify.execute("SELECT status FROM public.special_credit_campaigns"
            " WHERE id=%s",(CAMPAIGN_A2,)).fetchone()[0]=="CANCELLED"
        assert verify.execute("SELECT status FROM public.special_credit_grants"
            " WHERE id=%s",(GRANT_A2,)).fetchone()[0]=="REVOKED"
        counter+=2
    print("M40410_SANDBOX_PREDICATE=PATCHED_IN_CI_PROCESS_ONLY")
    print("M40410_CAMPAIGN_INTEREST_DECLINE_CANCEL_REVOKE=PASS")
    print("M40410_EXPIRED_AND_CROSS_CYCLE_REQUESTS=DENIED")
    print("M40410_DUPLICATE_REPLIES=DENIED")
    print("M40410_OTHER_MEMBER_AND_TENANT_ACCESS=DENIED")
    print("M40410_EXTERNAL_OUTBOX=BLOCKED")
    print("M40410_REAL_LOANS_AND_LEDGER_WRITES=NONE")
    print("M40410_CASE_ASSERTIONS="+str(counter))
    print("M40410_TERMUX_DATABASE=NOT_CONNECTED")
    print("M40410_REAL_PAYMENTS=OFF")
    print("M40410_PRODUCTION=BLOCKED")

if __name__=="__main__":
    main()
