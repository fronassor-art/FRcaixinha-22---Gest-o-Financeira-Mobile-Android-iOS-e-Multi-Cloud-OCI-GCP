-- R105C208 operational rollback.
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
 THEN RAISE EXCEPTION 'R105C208_OPERATIONAL_IDENTITY_BOUNDARY'; END IF;
END $guard$;
DO $rollback$
BEGIN
 IF pg_catalog.to_regprocedure('public.fr_v23_member_obligations(text,uuid,integer,uuid,uuid)') IS NULL
 THEN RAISE EXCEPTION 'R105C208_OPERATIONAL_ROLLBACK_PRESTATE'; END IF;
END $rollback$;
REVOKE ALL ON FUNCTION public.fr_v23_member_obligations(text,uuid,integer,uuid,uuid) FROM frc_ai_app;
DROP FUNCTION public.fr_v23_member_obligations(text,uuid,integer,uuid,uuid);
COMMIT;
