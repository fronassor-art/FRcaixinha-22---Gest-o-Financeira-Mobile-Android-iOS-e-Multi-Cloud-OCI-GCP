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

DO $rollback$
BEGIN
 IF pg_catalog.to_regprocedure(
 'public.fr_v23_member_obligations(text,uuid,integer,uuid,uuid)'
 ) IS NULL THEN
  RAISE EXCEPTION 'R105C208_ROLLBACK_PRESTATE';
 END IF;
END $rollback$;

DROP FUNCTION public.fr_v23_member_obligations(
 text,uuid,integer,uuid,uuid
);

COMMIT;
