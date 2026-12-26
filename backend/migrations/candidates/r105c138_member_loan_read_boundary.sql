-- R105C138: successor to R105C123. CANDIDATE_ONLY / DO_NOT_APPLY.
-- OPERATIONAL_AUTHORIZATION_REQUIRED. Never apply separately from the
-- consumer cutover and the V2.3 catalog attestation update.
BEGIN;
SET LOCAL search_path = pg_catalog, pg_temp;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $preflight$
DECLARE owner_name text; v23_name text; app_name text;
BEGIN
  IF current_setting('server_version_num')::integer NOT BETWEEN 180000 AND 189999
  THEN RAISE EXCEPTION 'R105C138_PG18_REQUIRED'; END IF;
  IF current_database()='frcaixinha_aistudio_dev'
     AND session_user='frc_ai_owner' AND current_user='frc_ai_owner'
     AND current_setting('port')::integer=5433
  THEN
    -- The active legacy consumers of policies have not been migrated yet.
    RAISE EXCEPTION 'R105C138_POLICY_CONSUMER_CUTOVER_PENDING';
  ELSIF current_database()='frcaixinha_ci'
     AND session_user='postgres' AND current_user='postgres'
     AND pg_catalog.inet_server_port()=5432
     AND current_setting('frfinance.m41320_ci',true)='DISPOSABLE_ONLY'
  THEN owner_name:='postgres'; v23_name:='frcaixinha_pg18_v23_owner_ci';
       app_name:='frcaixinha_pg18_app';
  ELSE RAISE EXCEPTION 'R105C138_IDENTITY_BOUNDARY'; END IF;
  IF NOT EXISTS (
    SELECT 1 FROM pg_catalog.pg_class c
    JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
    WHERE n.nspname='public' AND c.relname='policies' AND c.relkind='r'
      AND pg_catalog.pg_get_userbyid(c.relowner)=owner_name
      AND c.relrowsecurity AND c.relforcerowsecurity
  ) OR NOT EXISTS (
    SELECT 1 FROM pg_catalog.pg_roles r WHERE r.rolname=v23_name
      AND NOT r.rolcanlogin AND NOT r.rolsuper AND NOT r.rolbypassrls
  ) OR NOT EXISTS (
    SELECT 1 FROM pg_catalog.pg_roles r WHERE r.rolname=app_name
      AND r.rolcanlogin AND NOT r.rolsuper AND NOT r.rolbypassrls
  ) THEN RAISE EXCEPTION 'R105C138_CUSTODY_DRIFT'; END IF;
  IF EXISTS (
    SELECT 1 FROM pg_catalog.pg_policy p
    JOIN pg_catalog.pg_class c ON c.oid=p.polrelid
    JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
    WHERE n.nspname='public' AND c.relname='policies'
      AND p.polname='fr_v23_owner_read_policies'
  ) OR EXISTS (
    SELECT 1 FROM pg_catalog.pg_proc p
    JOIN pg_catalog.pg_namespace n ON n.oid=p.pronamespace
    WHERE n.nspname='public' AND p.proname='fr_v23_member_loan_simulation_inputs'
  ) THEN RAISE EXCEPTION 'R105C138_ALREADY_INSTALLED'; END IF;
END $preflight$;

-- The definer, not the app login, receives policy-table access. Existing
-- custom-GUC policies never authorize this function or its caller.
GRANT SELECT ON public.policies TO frcaixinha_pg18_v23_owner_ci;
CREATE POLICY fr_v23_owner_read_policies ON public.policies
  AS PERMISSIVE FOR SELECT TO frcaixinha_pg18_v23_owner_ci USING (true);
REVOKE SELECT,INSERT,UPDATE,DELETE ON public.policies
  FROM frcaixinha_app_role, frcaixinha_pg18_app;

CREATE FUNCTION public.fr_v23_member_loan_simulation_inputs(
  p_token text, p_tenant uuid, p_cycle uuid
)
RETURNS TABLE(cycle_id uuid,start_date date,end_date date,
              monthly_interest_rate numeric,max_installments integer)
-- VOLATILE preserves the shared actor row locks in WRITE transactions;
-- READ ONLY transactions use its separately attested lock-free branch.
LANGUAGE plpgsql VOLATILE SECURITY DEFINER
SET search_path=pg_catalog,pg_temp AS $function$
DECLARE actor uuid;
BEGIN
  actor:=public.fr_v23_actor(p_token,p_tenant,false);
  IF actor IS NULL THEN RAISE EXCEPTION 'denied' USING ERRCODE='42501'; END IF;
  RETURN QUERY
    SELECT c.id,c.start_date,c.end_date,p.monthly_interest_rate,p.max_installments
    FROM public.cycles c JOIN public.policies p
      ON p.tenant_id=c.tenant_id AND p.cycle_id=c.id AND p.status='ACTIVE'
    WHERE c.tenant_id=p_tenant AND c.status='ABERTO'
      AND ((p_cycle IS NOT NULL AND c.id=p_cycle)
        OR (p_cycle IS NULL AND (SELECT count(*) FROM public.cycles x
             WHERE x.tenant_id=p_tenant AND x.status='ABERTO')=1))
    ORDER BY p.version DESC,p.id DESC LIMIT 1;
  IF NOT FOUND THEN RAISE EXCEPTION 'denied' USING ERRCODE='42501'; END IF;
END $function$;
REVOKE ALL ON FUNCTION public.fr_v23_member_loan_simulation_inputs(text,uuid,uuid)
  FROM PUBLIC;
ALTER FUNCTION public.fr_v23_member_loan_simulation_inputs(text,uuid,uuid)
  OWNER TO frcaixinha_pg18_v23_owner_ci;
GRANT EXECUTE ON FUNCTION public.fr_v23_member_loan_simulation_inputs(text,uuid,uuid)
  TO frcaixinha_pg18_app;

DO $postflight$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_catalog.unnest(ARRAY['SELECT','INSERT','UPDATE','DELETE','TRUNCATE','REFERENCES','TRIGGER']) privilege
     WHERE pg_catalog.has_table_privilege('frcaixinha_pg18_app','public.policies',privilege))
     OR EXISTS (SELECT 1 FROM pg_catalog.unnest(ARRAY['SELECT','INSERT','UPDATE','REFERENCES']) privilege
     WHERE pg_catalog.has_any_column_privilege('frcaixinha_pg18_app','public.policies',privilege))
     OR NOT pg_catalog.has_table_privilege('frcaixinha_pg18_v23_owner_ci',
                                          'public.policies','SELECT')
     OR NOT pg_catalog.has_function_privilege('frcaixinha_pg18_app',
       'public.fr_v23_member_loan_simulation_inputs(text,uuid,uuid)','EXECUTE')
  THEN RAISE EXCEPTION 'R105C138_POSTFLIGHT_FAILED'; END IF;
END $postflight$;
COMMIT;
