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
 SELECT p.* INTO STRICT fn FROM pg_proc p WHERE p.oid=to_regprocedure('public.fr_v23_loan_directory(text,uuid)');
 IF fn.proowner<>v23_oid OR NOT fn.prosecdef
 OR fn.proconfig IS DISTINCT FROM ARRAY['search_path=pg_catalog, pg_temp']
 OR encode(sha256(convert_to(pg_get_functiondef(fn.oid),'UTF8')),'hex')<>'efd67cdcbe37f576756f0baefcd7b633790e1600d9c16a7997dbb006054deffc'
 OR NOT has_function_privilege(app_oid,fn.oid,'EXECUTE')
 OR (SELECT count(*) FROM aclexplode(coalesce(fn.proacl,acldefault('f',fn.proowner))) x WHERE x.grantee<>v23_oid)<>1
 OR EXISTS(SELECT 1 FROM aclexplode(coalesce(fn.proacl,acldefault('f',fn.proowner))) x
   WHERE x.grantee<>v23_oid AND (x.grantee<>app_oid OR x.grantor<>v23_oid OR x.privilege_type<>'EXECUTE' OR x.is_grantable))
 THEN RAISE EXCEPTION 'R105C244_FUNCTION_ATTESTATION'; END IF;
 DROP FUNCTION public.fr_v23_loan_directory(text,uuid);
END $guard$;
COMMIT;
