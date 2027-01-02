"""R105C374: transaction/replay candidate on the existing disposable PG18.

Uses the reduced R105C362 fixture, not canonical financial schema. No
runtime import, migration, network DSN or deployment path. Scope records
are trusted CI fixtures; they are NOT operational permits or signatures.
"""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
import time

from backend.scripts import frfinance_r105c360_fixture_plan as plan
from backend.scripts import frfinance_r105c372_homologation_authority as authority
from backend.tests import r105c362_inventory_pg18_ci as ci
from backend.tests.test_r105c372_homologation_authority import fixture, check

DDL = """
BEGIN;
DO $guard$ BEGIN PERFORM public.r105c368_guard_ci(); END; $guard$;
CREATE TABLE public.r105c374_state_ci (
 tenant uuid PRIMARY KEY, official uuid NOT NULL, admin uuid NOT NULL,
 member uuid NOT NULL, membership uuid NOT NULL, cycle uuid NOT NULL,
 step int NOT NULL DEFAULT 0 CHECK(step BETWEEN 0 AND 6),
 CHECK(tenant<>official AND admin<>member)
);
CREATE TABLE public.r105c374_permit_ci (
 permit uuid PRIMARY KEY, tenant uuid NOT NULL REFERENCES public.r105c374_state_ci(tenant),
 stage text NOT NULL CHECK(stage IN ('DRAFT','CYCLE','ADMISSION')),
 scope jsonb NOT NULL, binding text NOT NULL CHECK(length(binding)=64),
 requests jsonb NOT NULL, revoked boolean NOT NULL DEFAULT false,
 UNIQUE(tenant,stage)
);
CREATE TABLE public.r105c374_journal_ci (
 request_id uuid PRIMARY KEY, tenant uuid NOT NULL REFERENCES public.r105c374_state_ci(tenant),
 permit uuid NOT NULL REFERENCES public.r105c374_permit_ci(permit),
 ordinal int NOT NULL CHECK(ordinal BETWEEN 0 AND 5), request jsonb NOT NULL,
 UNIQUE(tenant,ordinal)
);
CREATE TABLE public.r105c374_reference_ci (
 official uuid PRIMARY KEY, evidence jsonb NOT NULL
);
CREATE FUNCTION public.r105c374_assert_ci(p_tenant uuid) RETURNS void
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,pg_temp AS $$
DECLARE s public.r105c374_state_ci%ROWTYPE; v jsonb; expected jsonb;
BEGIN
 PERFORM public.r105c368_guard_ci();
 SELECT * INTO STRICT s FROM public.r105c374_state_ci WHERE tenant=p_tenant;
 SELECT evidence INTO STRICT expected FROM public.r105c374_reference_ci WHERE official=s.official;
 SELECT evidence INTO STRICT v FROM public.r105c374_inventory_ci;
 IF (v->'official_fingerprints' IS DISTINCT FROM expected->'official_fingerprints'
 OR v->'execute' IS DISTINCT FROM expected->'execute'
 OR NOT EXISTS(SELECT 1 FROM public.tenants WHERE id=s.official AND note='CI_OFFICIAL')
 OR NOT EXISTS(SELECT 1 FROM public.tenants WHERE id=s.tenant AND admin_user_id=s.admin
   AND note=CASE WHEN s.step=0 THEN 'CI_R374_DRAFT' ELSE 'CI_R374_ACTIVE' END)
 OR NOT EXISTS(SELECT 1 FROM public.users WHERE id=s.admin AND note='CI_R374_ADMIN')
 OR (SELECT count(*) FROM public.memberships WHERE user_id=s.admin AND tenant_id=s.tenant AND note='CI_R374_ADMIN')<>1
 OR EXISTS(SELECT 1 FROM public.memberships WHERE user_id IN(s.admin,s.member) AND tenant_id<>s.tenant)
 OR (SELECT count(*) FROM public.memberships WHERE tenant_id=s.tenant)
   <>(CASE WHEN s.step<3 THEN 1 ELSE
     CASE WHEN EXISTS(SELECT 1 FROM public.memberships WHERE id=s.membership
        AND tenant_id=s.tenant AND user_id=s.member AND note='CI_R374_MEMBER') THEN 2 ELSE 1 END END)
 OR (s.step>=4 AND NOT EXISTS(SELECT 1 FROM public.memberships WHERE id=s.membership
       AND tenant_id=s.tenant AND user_id=s.member AND note='CI_R374_MEMBER'))
 OR (s.step>=4 AND NOT EXISTS(SELECT 1 FROM public.users WHERE id=s.member AND note='CI_R374_MEMBER'))
 OR (SELECT count(*) FROM public.cycles WHERE tenant_id=s.tenant)<>(CASE WHEN s.step>=3 THEN 1 ELSE 0 END)
 OR (s.step>=3 AND NOT EXISTS(SELECT 1 FROM public.cycles WHERE id=s.cycle AND tenant_id=s.tenant AND note='CI_R374_MANUAL'))
 OR (SELECT count(*) FROM public.fr_v23_policy WHERE tenant_id=s.tenant)<>(CASE WHEN s.step>=3 THEN 1 ELSE 0 END)
 OR (s.step>=3 AND NOT EXISTS(SELECT 1 FROM public.fr_v23_policy WHERE tenant_id=s.tenant
   AND request_id=(SELECT request_id FROM public.r105c374_journal_ci WHERE tenant=s.tenant AND ordinal=2)
   AND note=(SELECT (request->'payload')::text FROM public.r105c374_journal_ci WHERE tenant=s.tenant AND ordinal=2)))
 OR (SELECT count(*) FROM public.r105c374_journal_ci WHERE tenant=s.tenant)<>s.step
 OR EXISTS(SELECT 1 FROM public.r105c374_journal_ci WHERE tenant=s.tenant AND ordinal>=s.step)
 OR EXISTS(SELECT 1 FROM public.r105c374_journal_ci j JOIN public.r105c374_permit_ci g ON g.permit=j.permit
   WHERE j.tenant=s.tenant AND (g.tenant<>s.tenant OR j.request->>'request_id' IS DISTINCT FROM j.request_id::text
   OR j.request IS DISTINCT FROM g.requests->(j.ordinal-CASE g.stage WHEN 'DRAFT' THEN 0 WHEN 'CYCLE' THEN 1 ELSE 3 END)))
 OR (SELECT count(*) FROM public.contributions WHERE tenant_id=s.tenant)<>(CASE WHEN s.step=6 THEN 12 ELSE 0 END)
 OR (SELECT count(*) FROM public.fr_v23_admission WHERE cycle_id=s.cycle)<>(CASE WHEN s.step=6 THEN 1 ELSE 0 END)
 OR (s.step=6 AND NOT EXISTS(SELECT 1 FROM public.fr_v23_admission
     WHERE cycle_id=s.cycle AND membership_id=s.membership AND note='CI_R374_ADMISSION'))
 OR to_regclass('public.saas_payment_intents') IS NOT NULL
 OR to_regclass('public.saas_license_entitlements') IS NOT NULL)
 THEN RAISE EXCEPTION 'R105C374_FACTS_DENIED' USING ERRCODE='42501'; END IF;
 IF s.step=6 AND EXISTS (
   SELECT jsonb_build_object('member',s.member,'cycle',s.cycle,'cents',15000,
          'due',(DATE '2027-01-10'+make_interval(months=>i))::date)::text
     FROM generate_series(0,11) i
   EXCEPT
   SELECT note FROM public.contributions WHERE tenant_id=s.tenant
 ) THEN RAISE EXCEPTION 'R105C374_OBLIGATION_DRIFT' USING ERRCODE='42501'; END IF;
END $$;
CREATE FUNCTION public.r105c374_execute_ci(p_permit uuid,p_binding text,p_request jsonb)
RETURNS text LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,pg_temp AS $$
DECLARE g public.r105c374_permit_ci%ROWTYPE; s public.r105c374_state_ci%ROWTYPE;
 prior public.r105c374_journal_ci%ROWTYPE; pos int; offset_step int; name text; rid uuid;
BEGIN
 PERFORM public.r105c368_guard_ci();
 -- Lock all model data in a fixed order in this disposable experiment.
 -- This is intentionally not a production lock strategy.
 LOCK TABLE public.tenants,public.users,public.memberships,public.cycles,
 public.quotas,public.contributions,public.fr_v23_policy,public.fr_v23_admission,
 public.fr_v23_receipts,public.fr_v23_events,public.ledger_accounts,
 public.ledger_transactions,public.ledger_entries,public.pix_payment_intents
 IN SHARE ROW EXCLUSIVE MODE;
 SELECT * INTO g FROM public.r105c374_permit_ci WHERE permit=p_permit FOR UPDATE;
 IF NOT FOUND OR g.revoked OR g.binding IS DISTINCT FROM p_binding
 OR g.scope->>'permit' IS DISTINCT FROM p_permit::text
 OR g.scope->>'stage' IS DISTINCT FROM g.stage
 OR g.scope->>'tenant' IS DISTINCT FROM g.tenant::text
 OR floor(extract(epoch FROM clock_timestamp())) NOT BETWEEN
     (g.scope->>'not_before')::bigint AND (g.scope->>'expires_at')::bigint-1
 THEN RAISE EXCEPTION 'R105C374_SCOPE_DENIED' USING ERRCODE='42501'; END IF;
 SELECT * INTO STRICT s FROM public.r105c374_state_ci WHERE tenant=g.tenant FOR UPDATE;
 PERFORM public.r105c374_assert_ci(s.tenant);
 IF g.scope->>'official' IS DISTINCT FROM s.official::text
 OR g.scope->>'admin' IS DISTINCT FROM s.admin::text
 OR p_request->>'tenant' IS DISTINCT FROM s.tenant::text
 OR s.tenant=s.official
 OR (g.stage='ADMISSION' AND (g.scope->>'member' IS DISTINCT FROM s.member::text
   OR g.scope->>'cycle' IS DISTINCT FROM s.cycle::text
   OR g.scope->>'membership' IS DISTINCT FROM s.membership::text))
 THEN RAISE EXCEPTION 'R105C374_SCOPE_DENIED' USING ERRCODE='42501'; END IF;
 SELECT (ordinality-1)::int INTO pos FROM jsonb_array_elements(g.requests) WITH ORDINALITY t(val,ordinality)
 WHERE val=p_request;
 IF NOT FOUND THEN RAISE EXCEPTION 'R105C374_REQUEST_DENIED' USING ERRCODE='42501'; END IF;
 name:=p_request->>'name'; rid:=(p_request->>'request_id')::uuid;
 offset_step:=CASE g.stage WHEN 'DRAFT' THEN 0 WHEN 'CYCLE' THEN 1 ELSE 3 END;
 IF ((g.scope->'actions'->pos->>'name') IS DISTINCT FROM name
 OR (g.scope->'actions'->pos->>'request_id') IS DISTINCT FROM rid::text
 OR p_request->>'actor' IS DISTINCT FROM
   (CASE WHEN name='ACCEPT_POLICY' THEN s.member::text ELSE s.admin::text END))
 THEN RAISE EXCEPTION 'R105C374_REQUEST_DENIED' USING ERRCODE='42501'; END IF;
 SELECT * INTO prior FROM public.r105c374_journal_ci WHERE request_id=rid;
 IF FOUND THEN
   IF prior.tenant<>s.tenant OR prior.permit<>p_permit OR prior.ordinal<>offset_step+pos
      OR prior.request IS DISTINCT FROM p_request OR s.step<=prior.ordinal
   THEN RAISE EXCEPTION 'R105C374_REPLAY_DRIFT' USING ERRCODE='42501'; END IF;
   RETURN 'REPLAY_CI';
 END IF;
 IF s.step<>offset_step+pos THEN RAISE EXCEPTION 'R105C374_ORDER_DENIED' USING ERRCODE='42501'; END IF;
 CASE s.step
 WHEN 0 THEN
   UPDATE public.tenants SET note='CI_R374_ACTIVE' WHERE id=s.tenant AND note='CI_R374_DRAFT';
 WHEN 1 THEN NULL; -- Contract B represented by ordered journal only in reduced model.
 WHEN 2 THEN
   IF p_request->'payload'->'policy' IS DISTINCT FROM
      '{"mode":"MANUAL","quota_cents":15000,"admin_bps":1500,"member_bps":8500,"late_days":90,"late_competences":3,"quotas":1}'::jsonb
   THEN RAISE EXCEPTION 'R105C374_POLICY_DENIED' USING ERRCODE='42501'; END IF;
   INSERT INTO public.cycles VALUES(s.cycle,s.tenant,'CI_R374_MANUAL');
   INSERT INTO public.fr_v23_policy VALUES(gen_random_uuid(),s.tenant,(p_request->'payload')::text,rid);
 WHEN 3 THEN
   IF NOT EXISTS(SELECT 1 FROM public.memberships m JOIN public.users u ON u.id=m.user_id
     WHERE m.id=s.membership AND m.tenant_id=s.tenant AND m.user_id=s.member
     AND m.note='CI_R374_MEMBER' AND u.note='CI_R374_MEMBER')
   THEN RAISE EXCEPTION 'R105C374_MEMBER_DENIED' USING ERRCODE='42501'; END IF;
 WHEN 4 THEN NULL; -- Consent represented by the member-bound journal.
 WHEN 5 THEN
   INSERT INTO public.fr_v23_admission VALUES(s.cycle,s.membership,'CI_R374_ADMISSION');
   INSERT INTO public.contributions
    SELECT gen_random_uuid(),s.tenant,jsonb_build_object('member',s.member,'cycle',s.cycle,
          'cents',15000,'due',(DATE '2027-01-10'+make_interval(months=>i))::date)::text
    FROM generate_series(0,11) i;
 ELSE RAISE EXCEPTION 'R105C374_ORDER_DENIED' USING ERRCODE='42501';
 END CASE;
 INSERT INTO public.r105c374_journal_ci VALUES(rid,s.tenant,p_permit,s.step,p_request);
 UPDATE public.r105c374_state_ci SET step=step+1 WHERE tenant=s.tenant;
 PERFORM public.r105c374_assert_ci(s.tenant);
 RETURN 'APPLIED_CI';
END $$;
REVOKE ALL ON TABLE public.r105c374_state_ci,public.r105c374_permit_ci,
 public.r105c374_journal_ci,public.r105c374_reference_ci FROM PUBLIC,frcaixinha_pg18_app;
REVOKE ALL ON FUNCTION public.r105c374_assert_ci(uuid),
 public.r105c374_execute_ci(uuid,text,jsonb) FROM PUBLIC,frcaixinha_pg18_app;
COMMIT;
"""


def literal(value):
    # Only locally constructed, synthetic JSON strings. No CLI input.
    return "'" + value.replace("'", "''") + "'"

def jb(value):
    return literal(json.dumps(value, sort_keys=True, ensure_ascii=True,
                              separators=(",", ":"))) + "::jsonb"

def main():
    cid=ci.service()
    q=ci.quote
    def sql(source, failure=None):
        return ci.sql(cid,source,failure=failure)
    official=sql("SELECT id::text FROM public.tenants WHERE note='CI_OFFICIAL';")
    draft=plan.proposed(official,2027)
    before=json.loads(sql(ci.ci_envelope(draft)))
    tenant,admin,member=(draft["ids"][k] for k in ("tenant","admin","member"))
    admin_link=draft["ids"]["admin_membership"]
    membership=draft["ids"]["member_membership"]
    cycle=ci.uid()
    # R105C368 has already executed in the same service. This is a different
    # synthetic test case, not another database or a second authoritative tenant.
    ci.require(before["candidate_count"]==0 and before["collisions"]==0,
               "CI_CANDIDATE_COLLISION")
    query=[line for line in ci.ci_envelope(draft).splitlines()
           if line.startswith("SELECT jsonb_build_object('identity'")]
    ci.require(len(query)==1,"INVENTORY_QUERY")
    sql("CREATE VIEW public.r105c374_inventory_ci(evidence) AS "+query[0]+"\n"
        "REVOKE ALL ON public.r105c374_inventory_ci FROM PUBLIC,frcaixinha_pg18_app;")
    sql(DDL)
    sql("BEGIN;\nINSERT INTO public.r105c374_reference_ci VALUES("+q(official)+","+jb(before)+");\n"
        f"INSERT INTO public.users VALUES({q(admin)},'CI_R374_ADMIN');\n"
        f"INSERT INTO public.tenants VALUES({q(tenant)},{q(admin)},'CI_R374_DRAFT');\n"
        f"INSERT INTO public.memberships VALUES({q(admin_link)},{q(tenant)},{q(admin)},'CI_R374_ADMIN');\n"
        "INSERT INTO public.r105c374_state_ci(tenant,official,admin,member,membership,cycle) VALUES("+
        ",".join(map(q,(tenant,official,admin,member,membership,cycle)))+");\nCOMMIT;")
    assert_cmd=f"SELECT public.r105c374_assert_ci({q(tenant)});"
    def progress(n):
        ci.require(sql(f"SELECT step FROM public.r105c374_state_ci WHERE tenant={q(tenant)};")==str(n),
                   "MODEL_STEP")
        ci.require(sql(f"SELECT count(*) FROM public.r105c374_journal_ci WHERE tenant={q(tenant)};")==str(n),
                   "JOURNAL_COUNT")
        sql(assert_cmd)
    progress(0)
    now=int(time.time())
    common=dict(official=official,tenant=tenant,admin=admin,reviewer=ci.uid(),
                invitation=ci.uid(),acceptance=ci.uid(),
                baseline_sha256=plan.digest(before),draft_sha256=plan.digest(draft),
                not_before=now-1,expires_at=now+900)
    d,df,dr=fixture("DRAFT",**common)
    c,cf,cr=fixture("CYCLE",**common)
    a,af,ar=fixture("ADMISSION",**common,member=member,membership=membership,cycle=cycle,
                    contract_b=c["contract_b"],contract_b_sha256=c["contract_b_sha256"],
                    calendar=deepcopy(c["calendar"]),policy_hash=authority.digest(cr[1]["payload"]))
    def install(scope,facts,requests):
        # Exercise the actual R105C372 pure decision contract. The inputs
        # here are synthetic facts. The SQL adapter separately verifies
        # the locked fixture state before consuming the approved request.
        for i,request in enumerate(requests):
            if i:
                facts["admin_contract_b"]=True
                facts["invite_verified"]=True
            if i==2:
                facts["consent_verified"]=True
            result=check(scope,facts,request,now=now)
            ci.require(result["runtime_authorized"] is False,"REVIEW_ONLY")
            facts["completed"].append(deepcopy(scope["actions"][i]))
        sql("INSERT INTO public.r105c374_permit_ci(permit,tenant,stage,scope,binding,requests) VALUES("+
            ",".join((q(scope["permit"]),q(tenant),literal(scope["stage"]),jb(scope),
                      literal(authority.digest(scope)),jb(requests)))+");")
    def call(scope,request,binding=None):
        return "SELECT public.r105c374_execute_ci("+",".join((q(scope["permit"]),
            literal(authority.digest(scope) if binding is None else binding),jb(request)))+");"
    def outcome(cmd,expected):
        ci.require(sql(cmd)==expected,"EXECUTOR_RESULT")
    def race(cmd):
        with ThreadPoolExecutor(max_workers=2) as pool:
            result=list(pool.map(lambda _:sql(cmd),range(2)))
        ci.require(sorted(result)==["APPLIED_CI","REPLAY_CI"],
                   "CONCURRENT_EXACTLY_ONCE")
    sql(call(d,dr[0]),failure="R105C374_SCOPE_DENIED")
    install(d,df,dr)
    first=call(d,dr[0])
    sql("SET ROLE frcaixinha_pg18_app;\n"+first,failure="permission denied")
    sql(call(d,dict(dr[0],tenant=official)),failure="R105C374_SCOPE_DENIED")
    sql(call(d,dict(dr[0],actor=common["reviewer"])),failure="R105C374_REQUEST_DENIED")
    sql(call(d,dr[0],binding="0"*64),failure="R105C374_SCOPE_DENIED")
    outcome("BEGIN;\n"+first+"\nROLLBACK;","APPLIED_CI")
    progress(0)
    race(first)
    progress(1)
    outcome(first,"REPLAY_CI")  # recovery after discarded response
    print("R105C374_DRAFT_ATOMIC_CONCURRENT_REPLAY=PASS")
    install(c,cf,cr)
    sql(call(c,cr[1]),failure="R105C374_ORDER_DENIED")
    outcome(call(c,cr[0]),"APPLIED_CI")
    progress(2)
    invalid=deepcopy(cr[1]);invalid["payload"]["policy"]["mode"]="HYBRID"
    sql(call(c,invalid),failure="R105C374_REQUEST_DENIED")
    outcome("BEGIN;\n"+call(c,cr[1])+"\nROLLBACK;","APPLIED_CI")
    progress(2)
    race(call(c,cr[1]))
    progress(3)
    print("R105C374_MANUAL_CYCLE_ATOMIC_ORDER=PASS")
    install(a,af,ar)
    sql(call(a,ar[0]),failure="R105C374_MEMBER_DENIED")
    # Identity enrollment is explicitly synthetic fixture setup, not part
    # of the executor or a substitute for real identity proof.
    sql("BEGIN;\n"+f"INSERT INTO public.users VALUES({q(member)},'CI_R374_MEMBER');\n"
        f"INSERT INTO public.memberships VALUES({q(membership)},{q(tenant)},{q(member)},'CI_R374_MEMBER');\nCOMMIT;")
    sql(call(a,ar[2]),failure="R105C374_ORDER_DENIED")
    outcome(call(a,ar[0]),"APPLIED_CI")
    progress(4)
    sql(call(a,dict(ar[1],actor=admin)),failure="R105C374_REQUEST_DENIED")
    outcome(call(a,ar[1]),"APPLIED_CI")
    progress(5)
    admit=call(a,ar[2])
    outcome("BEGIN;\n"+admit+"\nROLLBACK;","APPLIED_CI")
    progress(5)
    race(admit)
    progress(6)
    outcome(admit,"REPLAY_CI")
    print("R105C374_ADMISSION_12_OBLIGATIONS_ATOMIC_CONCURRENT=PASS")
    # A committed response may be lost, but replay must refuse drift,
    # expiry or revocation, not repeat the mutation.
    sql(f"UPDATE public.cycles SET note='CI_DRIFT' WHERE id={q(cycle)};")
    sql(admit,failure="R105C374_FACTS_DENIED")
    sql(f"UPDATE public.cycles SET note='CI_R374_MANUAL' WHERE id={q(cycle)};")
    progress(6)
    permit=q(a["permit"])
    sql(f"UPDATE public.r105c374_permit_ci SET scope=jsonb_set(scope,'{{expires_at}}',"
        f"to_jsonb({now-1})) WHERE permit={permit};")
    sql(admit,failure="R105C374_SCOPE_DENIED")
    sql(f"UPDATE public.r105c374_permit_ci SET scope={jb(a)},revoked=true WHERE permit={permit};")
    sql(admit,failure="R105C374_SCOPE_DENIED")
    progress(6)
    print("R105C374_EXPIRY_REVOCATION_AND_DRIFT=PASS")
    after=json.loads(sql(ci.ci_envelope(draft)))
    plan.compare_official(before["official_fingerprints"],after["official_fingerprints"])
    ci.require(before["execute"]==after["execute"],"CI_EXECUTE_PROFILE")
    print("R105C374_OFFICIAL_14_HASHES_24_EXECUTE_UNCHANGED=PASS")
    print("R105C374=REDUCED_TRANSACTION_EXECUTOR_CI_PASS")


if __name__=="__main__":
    main()
