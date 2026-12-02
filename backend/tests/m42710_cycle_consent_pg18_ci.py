"""M42710 integration: actual PG18 locks and signed synthetic evidence, no provider."""
import asyncio
import os
from dataclasses import replace
from datetime import timedelta
from uuid import UUID, uuid4
import asyncpg
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.annual_consent import CycleConsentDenied
from app.m42710_cycle_consent_transaction_candidate import (
    ENV,ConsentIntent,intent_message,record_consent_ci,review_operation_ci,change_membership_ci,
    _db_uuid,_lock,_snapshot,_now,_operation,_review,
)

async def denied(awaitable,reason=None):
    try:
        await awaitable
    except CycleConsentDenied as e:
        assert reason is None or str(e)==reason
    else:
        raise AssertionError("M42710_EXPECTED_DENIAL")

async def main():
    if any(os.getenv(k)!=v for k,v in ENV.items()):
        raise RuntimeError("M42710_DISPOSABLE_ONLY")
    kw=dict(host="127.0.0.1",port=5432,database="frcaixinha_ci",
            user="postgres",password="ci-test-only",
            server_settings={"frfinance.m42710_ci":"DISPOSABLE_ONLY","lock_timeout":"5s","statement_timeout":"15s"})
    a=await asyncpg.connect(**kw)
    b=await asyncpg.connect(**kw)
    low=await asyncpg.connect(**{**kw,"user":"frcaixinha_pg18_app"})
    try:
        async def seed():
            t,c,admin,am,m,u,loan=(uuid4() for _ in range(7))
            k=Ed25519PrivateKey.generate()
            now=await a.fetchval("SELECT clock_timestamp()")
            start=now-timedelta(days=2)
            await a.execute("INSERT INTO public.m42710_scope(tenant,cycle,admin_user,admin_member,terms,starts_at,ends_before) VALUES($1,$2,$3,$4,$5,$6,$7)",t,c,admin,am,"a"*64,start,now+timedelta(days=2))
            for member,actor,key in ((am,admin,Ed25519PrivateKey.generate()),(m,u,k)):
                await a.execute("INSERT INTO public.m42710_members VALUES($1,$2,$3,$4,1,$5,true,$6)",t,c,member,actor,start,key.public_key().public_bytes_raw())
            await a.execute("INSERT INTO public.m42710_operations VALUES($1,$2,$3,$4,15000)",t,c,loan,am)
            intent=ConsentIntent(t,c,m,u,uuid4(),1,1,0,"a"*64,"SIGNED")
            return t,c,loan,k,intent
        async def record(conn,k,i):
            return await record_consent_ci(conn,i,k.sign(intent_message(i)))
        t,c,l,k,i=await seed()
        assert (await review_operation_ci(a,t,c,l,"APPROVAL"))==("DENIED_CI",None)
        await denied(review_operation_ci(a,t,c,l,"PAYOUT"),"M42710_STAGE")
        await denied(record_consent_ci(a,i,b"0"*64),"M42710_PROOF")
        assert await record(a,k,i)=="RECORDED_CI_NOT_AUTHORIZED"
        assert await record(b,k,i)=="REPLAY_HISTORICAL_CI"
        await denied(record(a,k,replace(i,decision="REVOKED")),"M42710_REPLAY_CONFLICT")
        await denied(record(a,k,replace(i,request=uuid4())),"M42710_STALE_INTENT")
        # Regression: real driver-decoded UUIDs must become exact stdlib
        # UUIDs before passing the strict M42700 domain boundary.
        raw=await a.fetchval("SELECT $1::uuid",t)
        assert type(_db_uuid(raw)) is UUID and _db_uuid(raw)==t
        for invalid in (str(t),None,UUID(int=0),True):
            try:
                _db_uuid(invalid)
            except CycleConsentDenied as e:
                assert str(e)=="M42710_DB_UUID"
            else:
                raise AssertionError("M42710_DB_UUID_ACCEPTED_INVALID")
        async with a.transaction():
            locked=await _lock(a,t,c)
            view=await _snapshot(a,locked,await _now(a))
            assert all(type(x) is UUID for x in (view.scope.tenant_id,view.scope.cycle_id,
                view.scope.admin_user_id,view.scope.admin_membership_id))
            assert all(type(x) is UUID for m in view.members for x in (m.membership_id,m.user_id))
            assert all(type(x) is UUID for e in view.events for x in (e.membership_id,e.actor_id))
            raw_op=await a.fetchrow("SELECT * FROM public.m42710_operations WHERE tenant=$1 AND cycle=$2 AND loan=$3",t,c,l)
            op=_operation(raw_op)
            assert all(type(x) is UUID for x in
                       (op.tenant_id,op.cycle_id,op.loan_id,op.admin_membership_id))
            assert (op.tenant_id,op.cycle_id,op.loan_id)==(t,c,l)
            assert op.admin_membership_id==view.scope.admin_membership_id
            assert op.principal_cents==15000
            # Exercise the exact adapter used by every transactional phase.
            # An unexpected domain denial must surface its original reason here.
            preview=_review(view,op,"APPROVAL",view.observed_at)
            assert preview.stage=="APPROVAL" and preview.admin_membership_id==op.admin_membership_id
        print("M42711_DB_UUID_BOUNDARY=PASS")
        print("M42712_OPERATION_UUID_AND_DOMAIN_REVIEW=PASS")
        outcomes=await asyncio.gather(review_operation_ci(a,t,c,l,"APPROVAL"),review_operation_ci(b,t,c,l,"APPROVAL"))
        assert {x[0] for x in outcomes}=={"RECORDED_CI_NOT_AUTHORIZED","REPLAY_CURRENT_CI_NOT_AUTHORIZED"},tuple(x[0] for x in outcomes)
        assert outcomes[0][1]==outcomes[1][1]
        assert await a.fetchval("SELECT count(*) FROM public.m42710_receipts WHERE tenant=$1 AND cycle=$2",t,c)==1
        res=await review_operation_ci(a,t,c,l,"RESERVATION")
        assert res[0]=="RECORDED_CI_NOT_AUTHORIZED"
        # Verify a committed signed revocation blocks the next phase.
        # Actual concurrent lock contention is checked independently below.
        revoke=replace(i,request=uuid4(),head=1,decision="REVOKED")
        assert await record(a,k,revoke)=="RECORDED_CI_NOT_AUTHORIZED"
        assert (await review_operation_ci(b,t,c,l,"PAYOUT"))==("SUSPENDED_CI",None)
        resign=replace(i,request=uuid4(),head=2)
        assert await record(a,k,resign)=="RECORDED_CI_NOT_AUTHORIZED"
        assert (await review_operation_ci(a,t,c,l,"PAYOUT"))==("SUSPENDED_CI",None)
        assert await a.fetchval("SELECT count(*) FROM public.m42710_suspensions WHERE tenant=$1 AND cycle=$2",t,c)==1
        assert await a.fetchval("SELECT count(*) FROM public.m42710_receipts WHERE tenant=$1 AND cycle=$2 AND stage='PAYOUT'",t,c)==0
        # Independent scope, and a positive full chain.
        t2,c2,l2,k2,i2=await seed()
        await denied(review_operation_ci(a,t,c2,l2,"APPROVAL"),"M42710_SCOPE")
        await denied(record(a,k,replace(i,tenant=t2,cycle=c2)),"M42710_ACTOR")
        assert await record(a,k2,i2)=="RECORDED_CI_NOT_AUTHORIZED"
        for stage in ("APPROVAL","RESERVATION","PAYOUT"):
            assert (await review_operation_ci(a,t2,c2,l2,stage))[0]=="RECORDED_CI_NOT_AUTHORIZED"
        assert await a.fetchval("SELECT count(*) FROM public.m42710_receipts WHERE tenant=$1 AND cycle=$2 AND real_authorized",t2,c2)==0
        # Membership generation invalidates prior consent after re-entry.
        t3,c3,l3,k3,i3=await seed()
        await record(a,k3,i3)
        await review_operation_ci(a,t3,c3,l3,"APPROVAL")
        await change_membership_ci(a,t3,c3,i3.member,False)
        await change_membership_ci(a,t3,c3,i3.member,True)
        await denied(record(a,k3,i3),"M42710_ACTOR")
        assert (await review_operation_ci(a,t3,c3,l3,"RESERVATION"))==("SUSPENDED_CI",None)
        # Real contention: hold scope lock in first connection; observe b
        # blocked on its lock before releasing; no timing-only success claim.
        t4,c4,l4,k4,i4=await seed()
        await record(a,k4,i4)
        await review_operation_ci(a,t4,c4,l4,"APPROVAL")
        tx=a.transaction()
        await tx.start()
        task=None
        try:
            await a.fetchrow("SELECT * FROM public.m42710_scope WHERE tenant=$1 AND cycle=$2 FOR UPDATE",t4,c4)
            task=asyncio.create_task(review_operation_ci(b,t4,c4,l4,"RESERVATION"))
            for _ in range(100):
                if await a.fetchval("SELECT $1=ANY(pg_blocking_pids($2))",a.get_server_pid(),b.get_server_pid()):
                    break
                await asyncio.sleep(.02)
            else:
                raise AssertionError("M42710_LOCK_NOT_OBSERVED")
            # Fixture simulates committed lifecycle change, under the common lock.
            await a.execute("UPDATE public.m42710_members SET active=false,generation=generation+1 WHERE tenant=$1 AND cycle=$2 AND member=$3",t4,c4,i4.member)
            await a.execute("UPDATE public.m42710_scope SET revision=revision+1 WHERE tenant=$1 AND cycle=$2",t4,c4)
            await tx.commit()
            tx=None
            assert await task==("SUSPENDED_CI",None)
        finally:
            if tx is not None: await tx.rollback()
            if task is not None and not task.done():
                task.cancel()
                await asyncio.gather(task,return_exceptions=True)
        print("M42710_LOCK_CONTENTION=PASS")
        # ACL and immutable history.
        for table in ("scope","members","events","operations","receipts","suspensions"):
            name="public.m42710_"+table
            assert await a.fetchval("SELECT relrowsecurity AND relforcerowsecurity FROM pg_class WHERE oid=$1::text::regclass",name)
            for action in ("SELECT","INSERT","UPDATE","DELETE","TRUNCATE"):
                assert not await a.fetchval("SELECT has_table_privilege('frcaixinha_pg18_app',$1::text,$2::text)",name,action)
            try:
                await low.fetchval("SELECT count(*) FROM "+name)
            except asyncpg.InsufficientPrivilegeError: pass
            else: raise AssertionError("M42710_ACL")
        await denied(review_operation_ci(low,t,c,l,"APPROVAL"),"M42710_DISPOSABLE_ONLY")
        for stmt in ("DELETE FROM public.m42710_events","UPDATE public.m42710_receipts SET real_authorized=true","TRUNCATE public.m42710_suspensions"):
            try:
                await a.execute(stmt)
            except asyncpg.CheckViolationError: pass
            else: raise AssertionError("M42710_IMMUTABILITY")
        print("M42710_IDEMPOTENCY=PASS")
        print("M42710_REVOKE_REENTRY_ISOLATION=PASS")
        print("M42710_RLS_ACL_IMMUTABILITY=PASS")
        print("M42710_PG18_DISPOSABLE=PASS")
        print("PRODUCTION=BLOCKED")
    finally:
        await low.close()
        await b.close()
        await a.close()

if __name__=="__main__":
    asyncio.run(main())
