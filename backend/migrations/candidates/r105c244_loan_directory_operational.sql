-- R105C244: authenticated read of the existing loan-list response. Candidate only.
-- No table grants, revocations, DML or financial algorithm change.
BEGIN;
SET LOCAL search_path=pg_catalog,pg_temp;
SET LOCAL lock_timeout='5s';
SET LOCAL statement_timeout='60s';
DO $guard$
DECLARE v23_name text; app_name text; rel_owner text; v23_oid oid; app_oid oid; fn record;
BEGIN
 IF current_setting('server_version_num')::integer NOT BETWEEN 180000 AND 189999
 THEN RAISE EXCEPTION 'R105C244_PG18_REQUIRED'; END IF;
 IF current_database()='frcaixinha_ci' AND session_user='postgres' AND current_user='postgres'
   AND current_setting('frfinance.m41320_ci',true)='DISPOSABLE_ONLY'
 THEN v23_name:='frcaixinha_pg18_v23_owner_ci'; app_name:='frcaixinha_pg18_app'; rel_owner:='postgres';
 ELSIF current_database()='frcaixinha_aistudio_dev' AND session_user='frc_ai_owner'
   AND current_user='frc_ai_owner' AND current_setting('port')::integer=5433
   AND current_setting('frfinance.m41320_ci',true) IS NULL AND inet_server_addr() IS NULL
 THEN v23_name:='frc_ai_v23_owner'; app_name:='frc_ai_app'; rel_owner:='frc_ai_owner';
 ELSE RAISE EXCEPTION 'R105C244_IDENTITY_BOUNDARY'; END IF;
 SELECT oid INTO STRICT v23_oid FROM pg_roles WHERE rolname=v23_name AND NOT rolcanlogin
 AND NOT rolsuper AND NOT rolbypassrls AND NOT rolcreaterole AND NOT rolcreatedb AND NOT rolreplication;
 SELECT oid INTO STRICT app_oid FROM pg_roles WHERE rolname=app_name AND rolcanlogin
 AND NOT rolsuper AND NOT rolbypassrls;
 IF EXISTS (SELECT 1 FROM pg_auth_members WHERE roleid=v23_oid OR member=v23_oid)
 THEN RAISE EXCEPTION 'R105C244_ROLE_CUSTODY'; END IF;
 IF to_regprocedure('public.fr_v23_loan_directory(text,uuid)') IS NOT NULL
 THEN RAISE EXCEPTION 'R105C244_ALREADY_INSTALLED'; END IF;
 IF NOT EXISTS (SELECT 1 FROM pg_proc p WHERE p.oid=to_regprocedure('public.fr_v23_actor(text,uuid,boolean)')
 AND p.proowner=v23_oid AND p.prosecdef AND p.proconfig=ARRAY['search_path=pg_catalog, pg_temp']
 AND encode(sha256(convert_to(pg_get_functiondef(p.oid),'UTF8')),'hex')='a2e1b0e63ede8d93c15df7be99d6af9de397e665cb41325891b94a24bc383d61')
 THEN RAISE EXCEPTION 'R105C244_ACTOR_DRIFT'; END IF;
 IF EXISTS (SELECT 1 FROM (VALUES
   ('sessions','active_role'),
   ('sessions','token_hash'),
   ('sessions','active_tenant_id'),
   ('sessions','user_id'),
   ('sessions','revoked_at'),
   ('sessions','expires_at'),
   ('loans','id'),
   ('loans','tenant_id'),
   ('loans','cycle_id'),
   ('loans','borrower_membership_id'),
   ('loans','is_admin_loan'),
   ('loans','principal'),
   ('loans','monthly_rate'),
   ('loans','term_months'),
   ('loans','monthly_payment'),
   ('loans','last_payment'),
   ('loans','total_interest'),
   ('loans','status'),
   ('loans','created_at'),
   ('loans','disbursed_at'),
   ('memberships','id'),
   ('memberships','tenant_id'),
   ('memberships','user_id'),
   ('memberships','role'),
   ('memberships','status'),
   ('users','id'),
   ('users','full_name'),
   ('loan_installments','id'),
   ('loan_installments','tenant_id'),
   ('loan_installments','loan_id'),
   ('loan_installments','installment_number'),
   ('loan_installments','due_date'),
   ('loan_installments','principal_due'),
   ('loan_installments','interest_due'),
   ('loan_installments','total_due'),
   ('loan_installments','paid_principal'),
   ('loan_installments','paid_interest'),
   ('loan_installments','paid_mora'),
   ('loan_installments','paid_fine'),
   ('loan_installments','status')
 ) q(rel,col)
 LEFT JOIN pg_class c ON c.oid=to_regclass('public.'||q.rel)
 LEFT JOIN pg_attribute a ON a.attrelid=c.oid AND a.attname=q.col AND a.attnum>0 AND NOT a.attisdropped
 WHERE c.oid IS NULL OR a.attnum IS NULL OR c.relkind<>'r' OR pg_get_userbyid(c.relowner)<>rel_owner
 OR NOT c.relrowsecurity OR NOT c.relforcerowsecurity
 OR NOT has_column_privilege(v23_oid,c.oid,a.attnum,'SELECT')
 OR EXISTS(SELECT 1 FROM unnest(ARRAY['SELECT','INSERT','UPDATE','DELETE','TRUNCATE','REFERENCES','TRIGGER']) p WHERE has_table_privilege(app_oid,c.oid,p))
 OR has_any_column_privilege(app_oid,c.oid,'SELECT,INSERT,UPDATE,REFERENCES')
 OR NOT EXISTS(SELECT 1 FROM pg_policy p WHERE p.polrelid=c.oid AND p.polcmd IN ('r','*')
   AND p.polpermissive AND v23_oid=ANY(p.polroles) AND coalesce(pg_get_expr(p.polqual,p.polrelid),'true') IN ('true','(true)'))
 OR EXISTS(SELECT 1 FROM pg_policy p WHERE p.polrelid=c.oid AND p.polcmd IN ('r','*')
   AND NOT p.polpermissive AND (0=ANY(p.polroles) OR v23_oid=ANY(p.polroles))
   AND coalesce(pg_get_expr(p.polqual,p.polrelid),'true') NOT IN ('true','(true)'))
 ) THEN RAISE EXCEPTION 'R105C244_COLUMN_ACL_OR_RLS_PRESTATE'; END IF;
END $guard$;
CREATE FUNCTION public.fr_v23_loan_directory(p_token text,p_tenant uuid)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE a uuid; r text; loans_json jsonb; installments_json jsonb;
BEGIN
 a:=public.fr_v23_actor(p_token,p_tenant,false);
 SELECT s.active_role INTO STRICT r FROM public.sessions s
 WHERE s.token_hash=encode(public.digest(p_token,'sha256'),'hex')
   AND s.active_tenant_id=p_tenant AND s.user_id=a
   AND s.revoked_at IS NULL AND s.expires_at>clock_timestamp();
 IF r IS NULL OR r NOT IN ('TENANT_ADMIN','TENANT_MEMBER')
 THEN RAISE EXCEPTION 'denied' USING ERRCODE='42501'; END IF;
 SELECT coalesce(jsonb_agg(to_jsonb(x) ORDER BY x.created_at DESC,x.id),'[]'::jsonb)
 INTO loans_json FROM (
   SELECT l.id,l.tenant_id,l.cycle_id,l.borrower_membership_id,u.full_name AS borrower_name,
          l.is_admin_loan,l.principal::text AS principal,l.monthly_rate::text AS monthly_rate,
          l.term_months,l.monthly_payment::text AS monthly_payment,l.last_payment::text AS last_payment,
          l.total_interest::text AS total_interest,l.status,l.created_at,l.disbursed_at
   FROM public.loans l
   JOIN public.memberships m ON m.id=l.borrower_membership_id AND m.tenant_id=l.tenant_id
   JOIN public.users u ON u.id=m.user_id
   WHERE l.tenant_id=p_tenant
     AND (r='TENANT_ADMIN' OR (m.user_id=a AND m.role='TENANT_MEMBER' AND m.status='ATIVA'))
   ORDER BY l.created_at DESC,l.id LIMIT 501
 ) x;
 IF jsonb_array_length(loans_json)>500
 THEN RAISE EXCEPTION 'loan read ceiling' USING ERRCODE='22023'; END IF;
 SELECT coalesce(jsonb_agg(to_jsonb(x) ORDER BY x.loan_id,x.installment_number,x.id),'[]'::jsonb)
 INTO installments_json FROM (
   SELECT i.id,i.tenant_id,i.loan_id,i.installment_number,i.due_date,
     i.principal_due::text AS principal_due,i.interest_due::text AS interest_due,
     i.total_due::text AS total_due,i.paid_principal::text AS paid_principal,
     i.paid_interest::text AS paid_interest,i.paid_mora::text AS paid_mora,
     i.paid_fine::text AS paid_fine,i.status
   FROM public.loan_installments i
   JOIN public.loans l ON l.id=i.loan_id AND l.tenant_id=i.tenant_id
   JOIN public.memberships m ON m.id=l.borrower_membership_id AND m.tenant_id=l.tenant_id
   JOIN public.users u ON u.id=m.user_id
   WHERE i.tenant_id=p_tenant
     AND (r='TENANT_ADMIN' OR (m.user_id=a AND m.role='TENANT_MEMBER' AND m.status='ATIVA'))
   ORDER BY i.loan_id,i.installment_number,i.id LIMIT 6001
 ) x;
 IF jsonb_array_length(installments_json)>6000
 THEN RAISE EXCEPTION 'installment read ceiling' USING ERRCODE='22023'; END IF;
 RETURN jsonb_build_object('source','POSTGRESQL_RLS','tenant_id',p_tenant,
    'user_id',a,'role',r,'loans',loans_json,'installments',installments_json);
EXCEPTION WHEN no_data_found OR too_many_rows THEN
 RAISE EXCEPTION 'denied' USING ERRCODE='42501';
END $$;
DO $post$
DECLARE v23_name text; app_name text; rel_owner text; v23_oid oid; app_oid oid; fn record;
BEGIN
 IF current_setting('server_version_num')::integer NOT BETWEEN 180000 AND 189999
 THEN RAISE EXCEPTION 'R105C244_PG18_REQUIRED'; END IF;
 IF current_database()='frcaixinha_ci' AND session_user='postgres' AND current_user='postgres'
   AND current_setting('frfinance.m41320_ci',true)='DISPOSABLE_ONLY'
 THEN v23_name:='frcaixinha_pg18_v23_owner_ci'; app_name:='frcaixinha_pg18_app'; rel_owner:='postgres';
 ELSIF current_database()='frcaixinha_aistudio_dev' AND session_user='frc_ai_owner'
   AND current_user='frc_ai_owner' AND current_setting('port')::integer=5433
   AND current_setting('frfinance.m41320_ci',true) IS NULL AND inet_server_addr() IS NULL
 THEN v23_name:='frc_ai_v23_owner'; app_name:='frc_ai_app'; rel_owner:='frc_ai_owner';
 ELSE RAISE EXCEPTION 'R105C244_IDENTITY_BOUNDARY'; END IF;
 SELECT oid INTO STRICT v23_oid FROM pg_roles WHERE rolname=v23_name AND NOT rolcanlogin
 AND NOT rolsuper AND NOT rolbypassrls AND NOT rolcreaterole AND NOT rolcreatedb AND NOT rolreplication;
 SELECT oid INTO STRICT app_oid FROM pg_roles WHERE rolname=app_name AND rolcanlogin
 AND NOT rolsuper AND NOT rolbypassrls;
 IF EXISTS (SELECT 1 FROM pg_auth_members WHERE roleid=v23_oid OR member=v23_oid)
 THEN RAISE EXCEPTION 'R105C244_ROLE_CUSTODY'; END IF;
 EXECUTE format('ALTER FUNCTION public.fr_v23_loan_directory(text,uuid) OWNER TO %I',v23_name);
 REVOKE ALL ON FUNCTION public.fr_v23_loan_directory(text,uuid) FROM PUBLIC;
 EXECUTE format('GRANT EXECUTE ON FUNCTION public.fr_v23_loan_directory(text,uuid) TO %I',app_name);
 SELECT p.* INTO STRICT fn FROM pg_proc p WHERE p.oid=to_regprocedure('public.fr_v23_loan_directory(text,uuid)');
 IF fn.proowner<>v23_oid OR NOT fn.prosecdef
 OR fn.proconfig IS DISTINCT FROM ARRAY['search_path=pg_catalog, pg_temp']
 OR encode(sha256(convert_to(pg_get_functiondef(fn.oid),'UTF8')),'hex')<>'efd67cdcbe37f576756f0baefcd7b633790e1600d9c16a7997dbb006054deffc'
 OR NOT has_function_privilege(app_oid,fn.oid,'EXECUTE')
 OR (SELECT count(*) FROM aclexplode(coalesce(fn.proacl,acldefault('f',fn.proowner))) x WHERE x.grantee<>v23_oid)<>1
 OR EXISTS(SELECT 1 FROM aclexplode(coalesce(fn.proacl,acldefault('f',fn.proowner))) x
   WHERE x.grantee<>v23_oid AND (x.grantee<>app_oid OR x.grantor<>v23_oid OR x.privilege_type<>'EXECUTE' OR x.is_grantable))
 THEN RAISE EXCEPTION 'R105C244_FUNCTION_ATTESTATION'; END IF;
END $post$;
COMMIT;
