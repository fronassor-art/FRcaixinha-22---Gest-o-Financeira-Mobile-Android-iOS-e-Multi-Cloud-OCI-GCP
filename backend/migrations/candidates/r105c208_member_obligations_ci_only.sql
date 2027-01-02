-- R105C208: disposable PG18 candidate.
-- Not authorized for operational application.
BEGIN;
SET LOCAL search_path=pg_catalog,pg_temp;

DO $guard$
BEGIN
 IF current_database()<>'frcaixinha_ci'
 OR session_user<>'postgres'
 OR current_user<>'postgres'
 OR current_setting('frfinance.m41320_ci',true)
    IS DISTINCT FROM 'DISPOSABLE_ONLY'
 OR current_setting('server_version_num')::integer
    NOT BETWEEN 180000 AND 189999
 THEN
  RAISE EXCEPTION 'R105C208_IDENTITY_BOUNDARY';
 END IF;
END $guard$;

CREATE FUNCTION public.fr_v23_member_obligations(
 p_token text,
 p_tenant uuid,
 p_year integer,
 p_cycle uuid,
 p_member uuid
)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path=pg_catalog,pg_temp
AS $$DECLARE
 a uuid;
 r text;
 c uuid;
 cycle_start date;
 cycle_end date;
 m uuid;
 n bigint;
 cr jsonb;
 lr jsonb;
 ir jsonb;
BEGIN
 a:=public.fr_v23_actor(p_token,p_tenant,false);

 SELECT s.active_role INTO STRICT r
 FROM public.sessions s
 WHERE s.token_hash=encode(
 public.digest(p_token,'sha256'),'hex')
 AND s.active_tenant_id=p_tenant
 AND s.user_id=a
 AND s.revoked_at IS NULL
 AND s.expires_at>clock_timestamp();

 IF r IS NULL OR r NOT IN ('TENANT_ADMIN','TENANT_MEMBER')
 OR p_year IS NULL
 OR p_year NOT BETWEEN 2020 AND 2100
 THEN
  RAISE EXCEPTION 'denied' USING ERRCODE='42501';
 END IF;

 IF (r='TENANT_MEMBER' AND p_member IS NOT NULL)
 OR (r='TENANT_ADMIN' AND p_member IS NULL)
 THEN
  RAISE EXCEPTION 'denied' USING ERRCODE='42501';
 END IF;

 SELECT count(*) INTO n
 FROM public.cycles x
 WHERE x.tenant_id=p_tenant AND x.year=p_year
 AND (p_cycle IS NULL OR x.id=p_cycle);

 IF n=0 THEN
  RETURN jsonb_build_object('error','CYCLE_NOT_FOUND');
 ELSIF n<>1 THEN
  RETURN jsonb_build_object('error','AMBIGUOUS_CYCLE');
 END IF;

 SELECT x.id,x.start_date,x.end_date
 INTO STRICT c,cycle_start,cycle_end
 FROM public.cycles x
 WHERE x.tenant_id=p_tenant AND x.year=p_year
 AND (p_cycle IS NULL OR x.id=p_cycle);

 IF cycle_start IS NULL OR cycle_end IS NULL
 OR extract(year FROM cycle_start)::integer<>p_year
 OR cycle_end<cycle_start THEN
  RAISE EXCEPTION 'invalid cycle window' USING ERRCODE='22023';
 END IF;

 SELECT count(*) INTO n
 FROM public.memberships x
 WHERE x.tenant_id=p_tenant
 AND x.role='TENANT_MEMBER'
 AND (
 (r='TENANT_MEMBER' AND x.user_id=a
 AND x.status='ATIVA')
 OR (r='TENANT_ADMIN' AND x.id=p_member)
 );

 IF n=0 THEN
  RETURN jsonb_build_object('error','MEMBER_NOT_FOUND');
 ELSIF n<>1 THEN
  RAISE EXCEPTION 'ambiguous membership'
  USING ERRCODE='22023';
 END IF;

 SELECT x.id INTO STRICT m
 FROM public.memberships x
 WHERE x.tenant_id=p_tenant
 AND x.role='TENANT_MEMBER'
 AND (
 (r='TENANT_MEMBER' AND x.user_id=a
 AND x.status='ATIVA')
 OR (r='TENANT_ADMIN' AND x.id=p_member)
 );


 IF NOT EXISTS (
  SELECT 1 FROM public.fr_v23_admission ad
  WHERE ad.cycle_id=c AND ad.membership_id=m
 ) THEN
  RAISE EXCEPTION 'denied' USING ERRCODE='42501';
 END IF;

 SELECT coalesce(jsonb_agg(to_jsonb(x)),
 '[]'::jsonb) INTO cr
 FROM (
 SELECT id,tenant_id,cycle_id,membership_id,
 competence,due_date,
 amount_due::text AS amount_due,
 amount_paid::text AS amount_paid,
 payment_status
 FROM public.contributions
 WHERE tenant_id=p_tenant
 AND cycle_id=c AND membership_id=m
 ORDER BY competence,id LIMIT 501
 ) x;

 SELECT coalesce(jsonb_agg(to_jsonb(x)),
 '[]'::jsonb) INTO lr
 FROM (
 SELECT id,tenant_id,cycle_id,
 borrower_membership_id,status,disbursed_at
 FROM public.loans
 WHERE tenant_id=p_tenant
 AND cycle_id=c AND borrower_membership_id=m
 ORDER BY id LIMIT 501
 ) x;

 SELECT coalesce(jsonb_agg(to_jsonb(x)),
 '[]'::jsonb) INTO ir
 FROM (
 SELECT i.id,i.tenant_id,i.loan_id,
 i.installment_number,i.due_date,
 i.principal_due::text AS principal_due,
 i.interest_due::text AS interest_due,
 i.total_due::text AS total_due,
 i.paid_principal::text AS paid_principal,
 i.paid_interest::text AS paid_interest,
 i.paid_mora::text AS paid_mora,
 i.paid_fine::text AS paid_fine,
 i.status
 FROM public.loan_installments i
 JOIN public.loans l
 ON l.id=i.loan_id AND l.tenant_id=i.tenant_id
 WHERE l.tenant_id=p_tenant
 AND l.cycle_id=c AND l.borrower_membership_id=m
 ORDER BY i.loan_id,i.installment_number
 LIMIT 501
 ) x;

 -- Cycle obligations may span calendar years.

 IF jsonb_array_length(cr)>500
 OR jsonb_array_length(lr)>500
 OR jsonb_array_length(ir)>500
 THEN
  RAISE EXCEPTION 'row ceiling'
  USING ERRCODE='22023';
 END IF;

 RETURN jsonb_build_object(
 'source','POSTGRESQL_RLS',
 'tenant_id',p_tenant,'user_id',a,'role',r,
 'cycle_id',c,'membership_id',m,'year',p_year,
 'cycle_start',cycle_start,'cycle_end',cycle_end,
 'contributions',cr,'loans',lr,'installments',ir
 );
END$$;

REVOKE ALL ON FUNCTION
 public.fr_v23_member_obligations(
 text,uuid,integer,uuid,uuid
 ) FROM PUBLIC;

ALTER FUNCTION public.fr_v23_member_obligations(
 text,uuid,integer,uuid,uuid
 ) OWNER TO frcaixinha_pg18_v23_owner_ci;

-- EXECUTE and relation ACL intentionally withheld
-- until reviewed together with runtime attestation.
COMMIT;
