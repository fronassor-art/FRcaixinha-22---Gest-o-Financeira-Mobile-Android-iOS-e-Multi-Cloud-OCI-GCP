"""R105C368 isolated PG18 experiment, intentionally incompatible with Oracle.

No application imports or deployment path. Uses the R105C362 disposable
schema-shaped fixture; the commercial license predicate is unchanged.
"""
from concurrent.futures import ThreadPoolExecutor
import json
from backend.scripts import frfinance_r105c360_fixture_plan as p
from backend.tests import r105c362_inventory_pg18_ci as ci

DDL = """
BEGIN;
CREATE TABLE public.r105c368_scope_ci (
 permit_id uuid PRIMARY KEY, official_id uuid NOT NULL, tenant_id uuid NOT NULL UNIQUE,
 admin_id uuid NOT NULL, member_id uuid NOT NULL, admin_link uuid NOT NULL,
 member_link uuid NOT NULL, request_id uuid NOT NULL UNIQUE,
 not_before timestamptz NOT NULL, expires_at timestamptz NOT NULL,
 revoked boolean NOT NULL DEFAULT false,
 CHECK (expires_at > not_before AND expires_at <= not_before + interval '2 hours')
);
CREATE TABLE public.r105c368_license_ci (
 permit_id uuid PRIMARY KEY REFERENCES public.r105c368_scope_ci(permit_id),
 request_id uuid NOT NULL UNIQUE, tenant_id uuid NOT NULL UNIQUE,
 admin_id uuid NOT NULL, member_id uuid NOT NULL,
 issued_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 members_limit integer NOT NULL CHECK(members_limit=2),
 quotas_limit integer NOT NULL CHECK(quotas_limit=1),
 authority text NOT NULL CHECK(authority='CI_NONPAYMENT_ONLY')
);
CREATE FUNCTION public.r105c368_guard_ci() RETURNS void
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 IF current_database()<>'frcaixinha_ci' OR current_user<>'postgres'
 OR session_user<>'postgres' OR inet_server_addr() IS NOT NULL
 OR current_setting('port')<>'5432'
 OR current_setting('server_version_num')::int NOT BETWEEN 180000 AND 189999
 OR pg_is_in_recovery() THEN
   RAISE EXCEPTION 'R105C368_DISPOSABLE_ONLY' USING ERRCODE='42501';
 END IF;
END $$;
CREATE FUNCTION public.r105c368_provision_ci(p_permit uuid,p_request uuid,p_tenant uuid,
 p_admin uuid,p_member uuid) RETURNS text
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,pg_temp AS $$
DECLARE s public.r105c368_scope_ci%ROWTYPE; g public.r105c368_license_ci%ROWTYPE;
BEGIN
 PERFORM public.r105c368_guard_ci();
 SELECT * INTO s FROM public.r105c368_scope_ci WHERE permit_id=p_permit FOR UPDATE;
 IF NOT FOUND OR s.revoked OR clock_timestamp()<s.not_before OR clock_timestamp()>=s.expires_at
 OR p_request IS DISTINCT FROM s.request_id OR p_tenant IS DISTINCT FROM s.tenant_id
 OR p_admin IS DISTINCT FROM s.admin_id OR p_member IS DISTINCT FROM s.member_id
 OR (SELECT count(DISTINCT v) FROM unnest(ARRAY[s.official_id,s.tenant_id,s.admin_id,
 s.member_id,s.admin_link,s.member_link,s.request_id,s.permit_id]) v)<>8
 OR NOT EXISTS (SELECT 1 FROM public.tenants WHERE id=s.official_id AND note='CI_OFFICIAL')
 THEN RAISE EXCEPTION 'R105C368_SCOPE_DENIED' USING ERRCODE='42501'; END IF;
 SELECT * INTO g FROM public.r105c368_license_ci WHERE permit_id=s.permit_id;
 IF FOUND THEN
   IF g.request_id<>s.request_id OR g.tenant_id<>s.tenant_id OR g.admin_id<>s.admin_id
   OR g.member_id<>s.member_id
   OR NOT EXISTS (SELECT 1 FROM public.tenants WHERE id=s.tenant_id
      AND admin_user_id=s.admin_id AND note='CI_FICTITIOUS_NONPAYMENT')
   OR NOT EXISTS (SELECT 1 FROM public.users WHERE id=s.admin_id AND note='CI_TEST_ADMIN')
   OR NOT EXISTS (SELECT 1 FROM public.users WHERE id=s.member_id AND note='CI_TEST_MEMBER')
   OR NOT EXISTS (SELECT 1 FROM public.memberships WHERE id=s.admin_link AND tenant_id=s.tenant_id
       AND user_id=s.admin_id AND note='CI_TEST_ADMIN')
   OR NOT EXISTS (SELECT 1 FROM public.memberships WHERE id=s.member_link AND tenant_id=s.tenant_id
       AND user_id=s.member_id AND note='CI_TEST_MEMBER')
   THEN RAISE EXCEPTION 'R105C368_RECEIPT_DRIFT' USING ERRCODE='42501'; END IF;
   RETURN 'ALREADY_PROVISIONED_CI';
 END IF;
 IF (SELECT count(*) FROM public.tenants)<>1
 OR EXISTS (SELECT 1 FROM public.users WHERE id IN(s.admin_id,s.member_id))
 OR EXISTS (SELECT 1 FROM public.memberships WHERE id IN(s.admin_link,s.member_link))
 THEN RAISE EXCEPTION 'R105C368_COLLISION' USING ERRCODE='42501'; END IF;
 INSERT INTO public.users VALUES (s.admin_id,'CI_TEST_ADMIN'),(s.member_id,'CI_TEST_MEMBER');
 INSERT INTO public.tenants VALUES (s.tenant_id,s.admin_id,'CI_FICTITIOUS_NONPAYMENT');
 INSERT INTO public.memberships VALUES
    (s.admin_link,s.tenant_id,s.admin_id,'CI_TEST_ADMIN'),
    (s.member_link,s.tenant_id,s.member_id,'CI_TEST_MEMBER');
 INSERT INTO public.r105c368_license_ci(permit_id,request_id,tenant_id,admin_id,member_id,
 members_limit,quotas_limit,authority)
 VALUES(s.permit_id,s.request_id,s.tenant_id,s.admin_id,s.member_id,2,1,'CI_NONPAYMENT_ONLY');
 RETURN 'PROVISIONED_CI';
END $$;
CREATE FUNCTION public.r105c368_read_ci(p_permit uuid,p_tenant uuid,p_admin uuid)
RETURNS text LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 PERFORM public.r105c368_guard_ci();
 IF NOT EXISTS (SELECT 1 FROM public.r105c368_scope_ci s
 JOIN public.r105c368_license_ci g ON g.permit_id=s.permit_id
 JOIN public.tenants t ON t.id=g.tenant_id AND t.admin_user_id=g.admin_id
 WHERE s.permit_id=p_permit AND s.tenant_id=p_tenant AND s.admin_id=p_admin
 AND s.official_id<>p_tenant AND NOT s.revoked
 AND clock_timestamp()>=s.not_before AND clock_timestamp()<s.expires_at
 AND g.tenant_id=s.tenant_id AND g.request_id=s.request_id AND g.admin_id=s.admin_id
 AND g.member_id=s.member_id AND t.note='CI_FICTITIOUS_NONPAYMENT'
 AND EXISTS (SELECT 1 FROM public.users u WHERE u.id=s.admin_id AND u.note='CI_TEST_ADMIN')
 AND EXISTS (SELECT 1 FROM public.users u WHERE u.id=s.member_id AND u.note='CI_TEST_MEMBER')
 AND EXISTS (SELECT 1 FROM public.memberships m WHERE m.id=s.admin_link AND m.tenant_id=s.tenant_id
     AND m.user_id=s.admin_id AND m.note='CI_TEST_ADMIN')
 AND EXISTS (SELECT 1 FROM public.memberships m WHERE m.id=s.member_link AND m.tenant_id=s.tenant_id
     AND m.user_id=s.member_id AND m.note='CI_TEST_MEMBER'))
 THEN RAISE EXCEPTION 'R105C368_SCOPE_DENIED' USING ERRCODE='42501'; END IF;
 RETURN 'CI_NONPAYMENT_ONLY';
END $$;
REVOKE ALL ON TABLE public.r105c368_scope_ci,public.r105c368_license_ci FROM PUBLIC,frcaixinha_pg18_app;
REVOKE ALL ON FUNCTION public.r105c368_guard_ci(),
 public.r105c368_provision_ci(uuid,uuid,uuid,uuid,uuid),
 public.r105c368_read_ci(uuid,uuid,uuid) FROM PUBLIC,frcaixinha_pg18_app;
COMMIT;
"""


def main():
    cid = ci.service()
    # R105C362 has already restored the synthetic official fixture exactly.
    official = ci.sql(cid, "SELECT id::text FROM public.tenants WHERE note='CI_OFFICIAL';")
    p.uuid_value(official)
    draft = p.proposed(official, 2027)
    before = json.loads(ci.sql(cid, ci.ci_envelope(draft)))
    p.review(draft, before)
    ids = draft["ids"]
    permit, request = ci.uid(), ci.uid()
    q = ci.quote
    tenant, admin, member = (ids[k] for k in ("tenant","admin","member"))
    call = "SELECT public.r105c368_provision_ci(" + ",".join(map(q,(permit,request,tenant,admin,member))) + ");"
    read = "SELECT public.r105c368_read_ci(" + ",".join(map(q,(permit,tenant,admin))) + ");"
    ci.sql(cid, DDL)
    ci.sql(cid, call, failure="R105C368_SCOPE_DENIED")
    scope = ",".join(map(q,(permit,official,tenant,admin,member,ids["admin_membership"],ids["member_membership"],request)))
    ci.sql(cid, "INSERT INTO public.r105c368_scope_ci VALUES ("+scope+
           ",clock_timestamp()-interval '1 second',clock_timestamp()+interval '30 minutes',false);")
    wrong = "SELECT public.r105c368_provision_ci(" + ",".join(map(q,(permit,request,official,admin,member))) + ");"
    ci.sql(cid, wrong, failure="R105C368_SCOPE_DENIED")
    ci.sql(cid, "SET ROLE frcaixinha_pg18_app;\n"+call, failure="permission denied")
    ci.sql(cid,f"INSERT INTO public.users VALUES ({q(member)},'CI_COLLISION');")
    ci.sql(cid,call,failure="R105C368_COLLISION")
    ci.sql(cid,f"DELETE FROM public.users WHERE id={q(member)};")
    print("R105C368_SCOPE_COLLISION_AND_APP_DENIAL=PASS")
    # Rollback leaves no grant or new tenant, including all identity/link rows.
    ci.require(ci.sql(cid, "BEGIN;\n"+call+"\nROLLBACK;")=="PROVISIONED_CI","ROLLBACK_CANDIDATE")
    ci.require(ci.sql(cid,"SELECT count(*) FROM public.r105c368_license_ci;")=="0","ROLLBACK_GRANT")
    ci.require(json.loads(ci.sql(cid,ci.ci_envelope(draft)))==before,"ROLLBACK_OFFICIAL")
    print("R105C368_ATOMIC_ROLLBACK=PASS")
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes=list(pool.map(lambda _:ci.sql(cid,call),range(2)))
    ci.require(sorted(outcomes)==["ALREADY_PROVISIONED_CI","PROVISIONED_CI"],"CONCURRENT_IDEMPOTENCY")
    ci.require(ci.sql(cid,call)=="ALREADY_PROVISIONED_CI","REPLAY")
    ci.require(ci.sql(cid,"SELECT count(*) FROM public.r105c368_license_ci;")=="1","SINGLE_GRANT")
    wrong_request = "SELECT public.r105c368_provision_ci(" + ",".join(map(q,(permit,ci.uid(),tenant,admin,member))) + ");"
    ci.sql(cid,wrong_request,failure="R105C368_SCOPE_DENIED")
    print("R105C368_CONCURRENCY_REPLAY=PASS")
    ci.require(ci.sql(cid,read)=="CI_NONPAYMENT_ONLY","GRANT_READBACK")
    wrong_read="SELECT public.r105c368_read_ci("+",".join(map(q,(permit,official,admin)))+");"
    ci.sql(cid,wrong_read,failure="R105C368_SCOPE_DENIED")
    after=json.loads(ci.sql(cid,ci.ci_envelope(draft)))
    ci.require(after["tenant_count"]==2 and after["candidate_count"]==1,"FIXTURE_TENANT_COUNT")
    p.compare_official(before["official_fingerprints"],after["official_fingerprints"])
    ci.require(after["execute"]==before["execute"],"EXECUTE_UNCHANGED")
    ci.require(ci.sql(cid,"SELECT to_regclass('public.saas_payment_intents') IS NULL "
                     "AND to_regclass('public.saas_license_entitlements') IS NULL;")=="t",
               "NO_COMMERCIAL_FIXTURE")
    ci.sql(cid,f"UPDATE public.memberships SET note='CI_CHANGED' WHERE id={q(ids['member_membership'])};")
    ci.sql(cid,read,failure="R105C368_SCOPE_DENIED")
    ci.sql(cid,call,failure="R105C368_RECEIPT_DRIFT")
    ci.sql(cid,f"UPDATE public.memberships SET note='CI_TEST_MEMBER' WHERE id={q(ids['member_membership'])};")
    ci.require(ci.sql(cid,read)=="CI_NONPAYMENT_ONLY","READBACK_RESTORED")
    print("R105C368_NONPAYMENT_AND_OFFICIAL_SCOPE=PASS")
    # Expire and revoke independently; preserve grant history.
    ci.sql(cid,f"UPDATE public.r105c368_scope_ci SET not_before=clock_timestamp()-interval '5 minutes',"
           f"expires_at=clock_timestamp()-interval '1 minute' WHERE permit_id={q(permit)};")
    ci.sql(cid,read,failure="R105C368_SCOPE_DENIED")
    ci.sql(cid,f"UPDATE public.r105c368_scope_ci SET not_before=clock_timestamp()-interval '1 second',"
           f"expires_at=clock_timestamp()+interval '30 minutes',revoked=true WHERE permit_id={q(permit)};")
    ci.sql(cid,read,failure="R105C368_SCOPE_DENIED")
    ci.sql(cid,call,failure="R105C368_SCOPE_DENIED")
    ci.require(ci.sql(cid,"SELECT count(*) FROM public.r105c368_license_ci;")=="1","HISTORY_PRESERVED")
    final=json.loads(ci.sql(cid,ci.ci_envelope(draft)))
    p.compare_official(before["official_fingerprints"],final["official_fingerprints"])
    print("R105C368_EXPIRY_REVOCATION_HISTORY=PASS")
    print("R105C368=DISPOSABLE_NONPAYMENT_PROVISIONING_PASS")


if __name__=="__main__":
    main()
