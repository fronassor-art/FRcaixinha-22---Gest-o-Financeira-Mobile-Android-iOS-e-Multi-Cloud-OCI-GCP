-- R105C175 exact rollback. Source-only candidate; never apply to Oracle directly.
BEGIN;
SET LOCAL search_path = pg_catalog, pg_temp;
DO $guard$
DECLARE v23_name text; relation_owner text;
BEGIN
  IF current_database()='frcaixinha_ci' AND session_user='postgres' AND current_user='postgres'
     AND current_setting('frfinance.m41320_ci',true)='DISPOSABLE_ONLY' THEN
    v23_name:='frcaixinha_pg18_v23_owner_ci'; relation_owner:='postgres';
  ELSIF current_database()='frcaixinha_aistudio_dev' AND session_user='frc_ai_owner'
     AND current_user='frc_ai_owner' AND current_setting('port')::integer=5433
     AND current_setting('frfinance.m41320_ci',true) IS NULL THEN
    v23_name:='frc_ai_v23_owner'; relation_owner:='frc_ai_owner';
  ELSE RAISE EXCEPTION 'R105C175_ROLLBACK_IDENTITY_BOUNDARY'; END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname=v23_name AND NOT rolcanlogin) THEN
    RAISE EXCEPTION 'R105C175_ROLLBACK_OWNER_MISSING';
  END IF;
  EXECUTE format('REVOKE INSERT ON public.fr_v23_admission, public.contributions FROM %I',v23_name);
  EXECUTE format('REVOKE EXECUTE ON FUNCTION public.fr_v23_capacity_usage(uuid) FROM %I',v23_name);
  -- Existing V2.3 read ACLs are predecessor state and remain intact.
  IF EXISTS (SELECT 1 FROM pg_policy p JOIN pg_class c ON c.oid=p.polrelid JOIN pg_namespace n ON n.oid=c.relnamespace
             WHERE n.nspname='public' AND c.relname='fr_v23_admission' AND p.polname='fr_v23_admit_admission_insert') THEN
    EXECUTE 'DROP POLICY fr_v23_admit_admission_insert ON public.fr_v23_admission';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_policy p JOIN pg_class c ON c.oid=p.polrelid JOIN pg_namespace n ON n.oid=c.relnamespace
             WHERE n.nspname='public' AND c.relname='contributions' AND p.polname='fr_v23_admit_contribution_insert') THEN
    EXECUTE 'DROP POLICY fr_v23_admit_contribution_insert ON public.contributions';
  END IF;
  EXECUTE format('ALTER FUNCTION public.fr_v23_admit(text,uuid,uuid,uuid,date,integer) OWNER TO %I',relation_owner);
  EXECUTE format('ALTER FUNCTION public.fr_v23_admit_internal(uuid,uuid,uuid,uuid,date,integer) OWNER TO %I',relation_owner);
  EXECUTE format('ALTER FUNCTION public.fr_v23_capacity_usage(uuid) OWNER TO %I',relation_owner);
END $guard$;
COMMIT;
