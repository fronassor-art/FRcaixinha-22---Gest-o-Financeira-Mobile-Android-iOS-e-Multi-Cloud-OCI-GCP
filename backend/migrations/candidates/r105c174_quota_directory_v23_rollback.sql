-- Exact inverse: removes only C174 function ACL/object; table ACL untouched.
BEGIN;
SET LOCAL search_path=pg_catalog,pg_temp;
DO $guard$
DECLARE app_name text; v23_name text;
BEGIN
 IF current_setting('server_version_num')::integer NOT BETWEEN 180000 AND 189999 THEN RAISE EXCEPTION 'R105C174_ROLLBACK_PG18_REQUIRED'; END IF;
 IF current_database()='frcaixinha_ci' AND session_user='postgres' AND current_user='postgres' AND current_setting('frfinance.m41320_ci',true)='DISPOSABLE_ONLY' THEN app_name:='frcaixinha_pg18_app'; v23_name:='frcaixinha_pg18_v23_owner_ci';
 ELSIF current_database()='frcaixinha_aistudio_dev' AND session_user='frc_ai_owner' AND current_user='frc_ai_owner' AND current_setting('port')::integer=5433 THEN app_name:='frc_ai_app'; v23_name:='frc_ai_v23_owner';
 ELSE RAISE EXCEPTION 'R105C174_ROLLBACK_IDENTITY'; END IF;
 IF pg_catalog.to_regprocedure('public.fr_v23_quota_directory(text,uuid)') IS NULL OR NOT pg_catalog.has_function_privilege(app_name,'public.fr_v23_quota_directory(text,uuid)','EXECUTE') OR pg_catalog.to_regprocedure('public.fr_v23_own_contracts(text,uuid)') IS NULL OR NOT pg_catalog.has_function_privilege(app_name,'public.fr_v23_own_contracts(text,uuid)','EXECUTE') THEN RAISE EXCEPTION 'R105C174_ROLLBACK_POSTSTATE'; END IF;
 EXECUTE format('REVOKE EXECUTE ON FUNCTION public.fr_v23_quota_directory(text,uuid) FROM %I',app_name);
 EXECUTE format('REVOKE EXECUTE ON FUNCTION public.fr_v23_own_contracts(text,uuid) FROM %I',app_name);
 EXECUTE 'DROP FUNCTION public.fr_v23_own_contracts(text,uuid)';
 EXECUTE 'DROP FUNCTION public.fr_v23_quota_directory(text,uuid)';
END $guard$;
COMMIT;
