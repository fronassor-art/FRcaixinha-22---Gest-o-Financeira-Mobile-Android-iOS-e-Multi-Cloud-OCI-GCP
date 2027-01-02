-- Exact inverse of R105C231 authenticated preview function installation.
BEGIN;
SET LOCAL search_path=pg_catalog,pg_temp;
DO $guard$
DECLARE app_name text;
BEGIN
 IF current_setting('server_version_num')::integer NOT BETWEEN 180000 AND 189999
 THEN RAISE EXCEPTION 'R105C231_ROLLBACK_PG18_REQUIRED'; END IF;
 IF current_database()='frcaixinha_ci' AND session_user='postgres' AND current_user='postgres'
   AND current_setting('frfinance.m41320_ci',true)='DISPOSABLE_ONLY'
 THEN app_name:='frcaixinha_pg18_app';
 ELSIF current_database()='frcaixinha_aistudio_dev' AND session_user='frc_ai_owner'
   AND current_user='frc_ai_owner' AND current_setting('port')::integer=5433
   AND current_setting('frfinance.m41320_ci',true) IS NULL
   AND pg_catalog.inet_server_addr() IS NULL
 THEN app_name:='frc_ai_app';
 ELSE RAISE EXCEPTION 'R105C231_ROLLBACK_IDENTITY'; END IF;
 IF pg_catalog.to_regprocedure('public.fr_v23_member_cycle_preview(text,uuid,integer,uuid)') IS NULL
 OR pg_catalog.to_regprocedure('public.fr_v23_financial_integrity_preview(text,uuid,integer)') IS NULL
 OR NOT pg_catalog.has_function_privilege(app_name,'public.fr_v23_member_cycle_preview(text,uuid,integer,uuid)','EXECUTE')
 OR NOT pg_catalog.has_function_privilege(app_name,'public.fr_v23_financial_integrity_preview(text,uuid,integer)','EXECUTE')
 THEN RAISE EXCEPTION 'R105C231_ROLLBACK_POSTSTATE'; END IF;
END $guard$;
REVOKE ALL ON FUNCTION public.fr_v23_member_cycle_preview(text,uuid,integer,uuid),
 public.fr_v23_financial_integrity_preview(text,uuid,integer) FROM PUBLIC;
DO $revoke$ DECLARE r text;
BEGIN
 IF current_database()='frcaixinha_ci' THEN r:='frcaixinha_pg18_app'; ELSE r:='frc_ai_app'; END IF;
 EXECUTE format('REVOKE ALL ON FUNCTION public.fr_v23_member_cycle_preview(text,uuid,integer,uuid), public.fr_v23_financial_integrity_preview(text,uuid,integer) FROM %I',r);
END $revoke$;
DROP FUNCTION public.fr_v23_member_cycle_preview(text,uuid,integer,uuid);
DROP FUNCTION public.fr_v23_financial_integrity_preview(text,uuid,integer);
COMMIT;
