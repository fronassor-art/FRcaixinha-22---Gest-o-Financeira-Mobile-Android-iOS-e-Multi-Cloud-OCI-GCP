-- Exact inverse: removes C174 functions and its operational column grants.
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

 IF current_database()='frcaixinha_aistudio_dev' THEN
  IF NOT has_column_privilege(v23_name,'public.contract_acceptances','document_kind','SELECT')
     OR NOT has_column_privilege(v23_name,'public.contract_documents','version_label','SELECT')
     OR NOT has_column_privilege(v23_name,'public.contract_documents','source_reference','SELECT')
  THEN RAISE EXCEPTION 'R105C205_CONTRACT_ACL_POSTSTATE'; END IF;
  EXECUTE format('REVOKE SELECT (document_kind) ON public.contract_acceptances FROM %I',v23_name);
  EXECUTE format('REVOKE SELECT (version_label) ON public.contract_documents FROM %I',v23_name);
  EXECUTE format('REVOKE SELECT (source_reference) ON public.contract_documents FROM %I',v23_name);
  IF has_column_privilege(v23_name,'public.contract_acceptances','document_kind','SELECT')
     OR has_column_privilege(v23_name,'public.contract_documents','version_label','SELECT')
     OR has_column_privilege(v23_name,'public.contract_documents','source_reference','SELECT')
  THEN RAISE EXCEPTION 'R105C205_CONTRACT_ACL_ROLLBACK'; END IF;
 END IF;
END $guard$;
COMMIT;
