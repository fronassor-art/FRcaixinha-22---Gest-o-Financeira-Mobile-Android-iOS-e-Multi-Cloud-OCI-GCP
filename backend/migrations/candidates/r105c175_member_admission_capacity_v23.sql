-- R105C175 — authenticated member admission/capacity write boundary.
-- Source-only candidate. Never apply to Oracle from this file directly.
BEGIN;
SET LOCAL search_path = pg_catalog, pg_temp;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $guard$
DECLARE
  v23_name text;
  app_name text;
  relation_owner text;
  admit_owner text;
  admit_definer boolean;
BEGIN
  IF current_setting('server_version_num')::integer NOT BETWEEN 180000 AND 189999 THEN
    RAISE EXCEPTION 'R105C175_PG18_REQUIRED';
  END IF;
  IF current_database()='frcaixinha_ci' AND session_user='postgres'
     AND current_user='postgres' AND current_setting('frfinance.m41320_ci',true)='DISPOSABLE_ONLY' THEN
    v23_name := 'frcaixinha_pg18_v23_owner_ci';
    app_name := 'frcaixinha_pg18_app';
    relation_owner := 'postgres';
  ELSIF current_database()='frcaixinha_aistudio_dev' AND session_user='frc_ai_owner'
     AND current_user='frc_ai_owner' AND current_setting('port')::integer=5433
     AND current_setting('frfinance.m41320_ci',true) IS NULL THEN
    v23_name := 'frc_ai_v23_owner';
    app_name := 'frc_ai_app';
    relation_owner := 'frc_ai_owner';
  ELSE
    RAISE EXCEPTION 'R105C175_IDENTITY_BOUNDARY';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname=v23_name AND NOT rolcanlogin AND NOT rolsuper AND NOT rolbypassrls) THEN
    RAISE EXCEPTION 'R105C175_V23_OWNER_UNSAFE';
  END IF;
  IF to_regprocedure('public.fr_v23_admit(text,uuid,uuid,uuid,date,integer)') IS NULL
     OR to_regprocedure('public.fr_v23_admit_internal(uuid,uuid,uuid,uuid,date,integer)') IS NULL
     OR to_regprocedure('public.fr_v23_capacity_usage(uuid)') IS NULL
     OR to_regprocedure('public.fr_v23_dashboard(text,uuid)') IS NULL
     OR to_regprocedure('public.fr_v23_quota_directory(text,uuid)') IS NULL
  THEN RAISE EXCEPTION 'R105C175_PREDECESSORS_MISSING'; END IF;

  SELECT pg_get_userbyid(p.proowner),p.prosecdef INTO admit_owner,admit_definer
  FROM pg_proc p WHERE p.oid=to_regprocedure('public.fr_v23_admit(text,uuid,uuid,uuid,date,integer)');
  IF NOT admit_definer THEN RAISE EXCEPTION 'R105C175_ADMIT_NOT_DEFINER'; END IF;
  IF admit_owner<>relation_owner AND admit_owner<>v23_name THEN
    RAISE EXCEPTION 'R105C175_ADMIT_OWNER_DRIFT:%',admit_owner;
  END IF;
  IF EXISTS (SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
             WHERE n.nspname='public' AND c.relname IN ('quotas','fr_v23_admission','contributions')
             AND pg_get_userbyid(c.relowner)<>relation_owner) THEN
    RAISE EXCEPTION 'R105C175_RELATION_OWNER_DRIFT';
  END IF;
  IF NOT has_function_privilege(app_name,'public.fr_v23_admit(text,uuid,uuid,uuid,date,integer)','EXECUTE') THEN
    RAISE EXCEPTION 'R105C175_APP_EXECUTE_MISSING';
  END IF;
END $guard$;

DO $install$
DECLARE v23_name text; app_name text;
BEGIN
  IF current_database()='frcaixinha_ci' THEN v23_name:='frcaixinha_pg18_v23_owner_ci'; app_name:='frcaixinha_pg18_app';
  ELSE v23_name:='frc_ai_v23_owner'; app_name:='frc_ai_app'; END IF;

  -- The outer authenticated entry point is the only callable writer. Its
  -- effective owner is the non-login V2.3 owner, never the application role.
  EXECUTE format('ALTER FUNCTION public.fr_v23_admit(text,uuid,uuid,uuid,date,integer) OWNER TO %I',v23_name);
  EXECUTE format('ALTER FUNCTION public.fr_v23_admit_internal(uuid,uuid,uuid,uuid,date,integer) OWNER TO %I',v23_name);
  EXECUTE format('ALTER FUNCTION public.fr_v23_capacity_usage(uuid) OWNER TO %I',v23_name);

  -- Read only the capacity source used by the canonical helper. C173 already
  -- owns the authenticated quota SELECT policy; this is idempotent proof of it.
  EXECUTE format('GRANT SELECT ON public.quotas TO %I',v23_name);
  IF NOT EXISTS (SELECT 1 FROM pg_policy p JOIN pg_class c ON c.oid=p.polrelid
                 JOIN pg_namespace n ON n.oid=c.relnamespace
                 WHERE n.nspname='public' AND c.relname='quotas' AND p.polname='fr_v23_dashboard_quota_read') THEN
    EXECUTE format('CREATE POLICY fr_v23_dashboard_quota_read ON public.quotas FOR SELECT TO %I USING (true)',v23_name);
  END IF;

  -- Only the two rows written by fr_v23_admit_internal receive INSERT. The
  -- owner is NOLOGIN and the function validates actor, consent, cycle and
  -- capacity before these statements execute. No application table grant is
  -- added and no RLS is disabled.
  EXECUTE format('GRANT SELECT, INSERT ON public.fr_v23_admission, public.contributions TO %I',v23_name);
  IF NOT EXISTS (SELECT 1 FROM pg_policy p JOIN pg_class c ON c.oid=p.polrelid
                 JOIN pg_namespace n ON n.oid=c.relnamespace
                 WHERE n.nspname='public' AND c.relname='fr_v23_admission' AND p.polname='fr_v23_admit_admission_insert') THEN
    EXECUTE format('CREATE POLICY fr_v23_admit_admission_insert ON public.fr_v23_admission FOR INSERT TO %I WITH CHECK (true)',v23_name);
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_policy p JOIN pg_class c ON c.oid=p.polrelid
                 JOIN pg_namespace n ON n.oid=c.relnamespace
                 WHERE n.nspname='public' AND c.relname='contributions' AND p.polname='fr_v23_admit_contribution_insert') THEN
    EXECUTE format('CREATE POLICY fr_v23_admit_contribution_insert ON public.contributions FOR INSERT TO %I WITH CHECK (true)',v23_name);
  END IF;
  EXECUTE format('GRANT EXECUTE ON FUNCTION public.fr_v23_admit(text,uuid,uuid,uuid,date,integer) TO %I',app_name);
END $install$;
COMMIT;
