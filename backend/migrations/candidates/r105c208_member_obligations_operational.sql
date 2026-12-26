-- R105C208 operational member-obligations projection.
-- OPERATIONAL_AUTHORIZATION_REQUIRED / DO_NOT_APPLY without owner approval.
BEGIN;
SET LOCAL search_path=pg_catalog,pg_temp;

DO $guard$
BEGIN
 IF current_database()<>'frcaixinha_aistudio_dev'
 OR session_user<>'frc_ai_owner'
 OR current_user<>'frc_ai_owner'
 OR current_setting('port')::integer<>5433
 OR current_setting('frfinance.m41320_ci',true) IS NOT NULL
 OR pg_catalog.inet_server_addr() IS NOT NULL
 OR current_setting('server_version_num')::integer NOT BETWEEN 180000 AND 189999
 THEN
  RAISE EXCEPTION 'R105C208_OPERATIONAL_IDENTITY_BOUNDARY';
 END IF;
END $guard$;

DO $preflight$
BEGIN
 IF pg_catalog.to_regprocedure('public.fr_v23_member_obligations(text,uuid,integer,uuid,uuid)') IS NOT NULL
 THEN RAISE EXCEPTION 'R105C208_OPERATIONAL_ALREADY_INSTALLED'; END IF;
 IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname='frc_ai_v23_owner' AND NOT rolsuper AND NOT rolbypassrls)
 OR NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname='frc_ai_app' AND rolcanlogin AND NOT rolsuper AND NOT rolbypassrls)
 THEN RAISE EXCEPTION 'R105C208_OPERATIONAL_ROLE_DRIFT'; END IF;
 -- R105C215 requires SELECT for the definer on each projected column and rejects effective SELECT for the API login.
 -- Do not mutate legacy ACLs: require the reviewed consumer cutover before installing the projection.
 IF EXISTS (
   SELECT 1 FROM (VALUES
    ('sessions','active_role'),('sessions','token_hash'),('sessions','active_tenant_id'),('sessions','user_id'),('sessions','revoked_at'),('sessions','expires_at'),
    ('cycles','id'),('cycles','tenant_id'),('cycles','year'),('cycles','start_date'),('cycles','end_date'),
    ('memberships','id'),('memberships','tenant_id'),('memberships','role'),('memberships','user_id'),('memberships','status'),
    ('fr_v23_admission','cycle_id'),('fr_v23_admission','membership_id'),
    ('contributions','id'),('contributions','tenant_id'),('contributions','cycle_id'),('contributions','membership_id'),('contributions','competence'),('contributions','due_date'),('contributions','amount_due'),('contributions','amount_paid'),('contributions','payment_status'),
    ('loans','id'),('loans','tenant_id'),('loans','cycle_id'),('loans','borrower_membership_id'),('loans','status'),('loans','disbursed_at'),
    ('loan_installments','id'),('loan_installments','tenant_id'),('loan_installments','loan_id'),('loan_installments','installment_number'),('loan_installments','due_date'),('loan_installments','principal_due'),('loan_installments','interest_due'),('loan_installments','total_due'),('loan_installments','paid_principal'),('loan_installments','paid_interest'),('loan_installments','paid_mora'),('loan_installments','paid_fine'),('loan_installments','status')
   ) AS q(rel,col)
   LEFT JOIN pg_catalog.pg_class c ON c.oid=pg_catalog.to_regclass('public.'||q.rel)
   LEFT JOIN pg_catalog.pg_attribute a ON a.attrelid=c.oid AND a.attname=q.col AND a.attnum>0 AND NOT a.attisdropped
   WHERE c.oid IS NULL OR a.attnum IS NULL OR NOT c.relrowsecurity OR NOT c.relforcerowsecurity
     OR NOT pg_catalog.has_column_privilege('frc_ai_v23_owner',c.oid,a.attnum,'SELECT')
     OR pg_catalog.has_column_privilege('frc_ai_app',c.oid,a.attnum,'SELECT')
     OR NOT EXISTS(SELECT 1 FROM pg_catalog.pg_policy p WHERE p.polrelid=c.oid AND p.polcmd IN ('r','*') AND p.polpermissive
       AND (SELECT oid FROM pg_catalog.pg_roles WHERE rolname='frc_ai_v23_owner')=ANY(p.polroles)
       AND COALESCE(pg_catalog.pg_get_expr(p.polqual,p.polrelid),'true') IN ('true','(true)'))
 ) THEN RAISE EXCEPTION 'R105C208_OPERATIONAL_COLUMN_ACL_PRESTATE'; END IF;
END $preflight$;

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
 ) OWNER TO frc_ai_v23_owner;

GRANT EXECUTE ON FUNCTION public.fr_v23_member_obligations(
 text,uuid,integer,uuid,uuid
 ) TO frc_ai_app;

DO $postflight$
BEGIN
 IF has_function_privilege('public','public.fr_v23_member_obligations(text,uuid,integer,uuid,uuid)','EXECUTE')
 OR NOT has_function_privilege('frc_ai_app','public.fr_v23_member_obligations(text,uuid,integer,uuid,uuid)','EXECUTE')
 THEN RAISE EXCEPTION 'R105C208_OPERATIONAL_POSTFLIGHT'; END IF;
 IF EXISTS (
   SELECT 1 FROM (VALUES
    ('sessions','active_role'),('sessions','token_hash'),('sessions','active_tenant_id'),('sessions','user_id'),('sessions','revoked_at'),('sessions','expires_at'),
    ('cycles','id'),('cycles','tenant_id'),('cycles','year'),('cycles','start_date'),('cycles','end_date'),
    ('memberships','id'),('memberships','tenant_id'),('memberships','role'),('memberships','user_id'),('memberships','status'),
    ('fr_v23_admission','cycle_id'),('fr_v23_admission','membership_id'),
    ('contributions','id'),('contributions','tenant_id'),('contributions','cycle_id'),('contributions','membership_id'),('contributions','competence'),('contributions','due_date'),('contributions','amount_due'),('contributions','amount_paid'),('contributions','payment_status'),
    ('loans','id'),('loans','tenant_id'),('loans','cycle_id'),('loans','borrower_membership_id'),('loans','status'),('loans','disbursed_at'),
    ('loan_installments','id'),('loan_installments','tenant_id'),('loan_installments','loan_id'),('loan_installments','installment_number'),('loan_installments','due_date'),('loan_installments','principal_due'),('loan_installments','interest_due'),('loan_installments','total_due'),('loan_installments','paid_principal'),('loan_installments','paid_interest'),('loan_installments','paid_mora'),('loan_installments','paid_fine'),('loan_installments','status')
   ) AS q(rel,col)
   JOIN pg_catalog.pg_class c ON c.oid=pg_catalog.to_regclass('public.'||q.rel)
   JOIN pg_catalog.pg_attribute a ON a.attrelid=c.oid AND a.attname=q.col AND a.attnum>0 AND NOT a.attisdropped
   WHERE NOT pg_catalog.has_column_privilege('frc_ai_v23_owner',c.oid,a.attnum,'SELECT')
      OR pg_catalog.has_column_privilege('frc_ai_app',c.oid,a.attnum,'SELECT')
 ) THEN RAISE EXCEPTION 'R105C208_OPERATIONAL_COLUMN_ACL_POSTFLIGHT'; END IF;
END $postflight$;
COMMIT;
