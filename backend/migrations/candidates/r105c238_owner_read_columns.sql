-- R105C238: exact missing definer column privileges from R105C234.
-- Candidate only; never grants/revokes direct application privileges.
-- Does not replace the consumer cutover or R105C138 policies migration.
BEGIN;
SET LOCAL search_path=pg_catalog,pg_temp;
SET LOCAL lock_timeout='5s';
SET LOCAL statement_timeout='60s';
DO $boundary$
DECLARE
  target record; rel record; col text; v23_oid oid; policy_name constant text := 'fr_v23_r105c238_owner_read';
  is_rollback constant boolean := false;
BEGIN
  IF current_database()<>'frcaixinha_aistudio_dev'
     OR session_user<>'frc_ai_owner' OR current_user<>'frc_ai_owner'
     OR current_setting('port')::integer<>5433
     OR current_setting('frfinance.m41320_ci',true) IS NOT NULL
     OR inet_server_addr() IS NOT NULL
     OR current_setting('server_version_num')::integer NOT BETWEEN 180000 AND 189999
  THEN RAISE EXCEPTION 'R105C238_IDENTITY_BOUNDARY'; END IF;
  SELECT oid INTO STRICT v23_oid FROM pg_roles
    WHERE rolname='frc_ai_v23_owner' AND NOT rolcanlogin AND NOT rolsuper
      AND NOT rolbypassrls AND NOT rolcreaterole AND NOT rolcreatedb
      AND NOT rolreplication;
  IF EXISTS (SELECT 1 FROM pg_auth_members WHERE roleid=v23_oid OR member=v23_oid)
     OR NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='frc_ai_app'
        AND rolcanlogin AND NOT rolsuper AND NOT rolbypassrls)
  THEN RAISE EXCEPTION 'R105C238_ROLE_CUSTODY'; END IF;
  -- Dependent projections must be installed after this candidate and removed
  -- before its inverse. No finance function is changed here.
  IF to_regprocedure('public.fr_v23_member_obligations(text,uuid,integer,uuid,uuid)') IS NOT NULL
     OR to_regprocedure('public.fr_v23_member_cycle_preview(text,uuid,integer,uuid)') IS NOT NULL
     OR to_regprocedure('public.fr_v23_financial_integrity_preview(text,uuid,integer)') IS NOT NULL
  THEN RAISE EXCEPTION 'R105C238_DEPENDENT_PROJECTION_PRESENT'; END IF;
  FOR target IN SELECT * FROM (VALUES
    ('cycles',ARRAY['created_at','end_date','year']::text[]),
    ('memberships',ARRAY['consecutive_unpaid_months','created_at','fr_v23_approval_version','is_profit_eligible']::text[]),
    ('contributions',ARRAY['paid_at']::text[]),
    ('loans',ARRAY['id','disbursed_at']::text[]),
    ('loan_installments',ARRAY['id','tenant_id','loan_id','installment_number','due_date','principal_due','interest_due','total_due','paid_principal','paid_interest','paid_mora','paid_fine','status']::text[]),
    ('tenants',ARRAY['is_owner_box']::text[]),
    ('ledger_accounts',ARRAY['account_code']::text[]),
    ('ledger_entries',ARRAY['id']::text[])
  ) AS matrix(relation_name,column_names) ORDER BY relation_name LOOP
    SELECT c.* INTO STRICT rel FROM pg_class c
      WHERE c.oid=to_regclass('public.'||target.relation_name);
    IF rel.relkind<>'r' OR pg_get_userbyid(rel.relowner)<>'frc_ai_owner'
       OR NOT rel.relrowsecurity OR NOT rel.relforcerowsecurity
       OR has_table_privilege(v23_oid,rel.oid,'SELECT')
    THEN RAISE EXCEPTION 'R105C238_RELATION_CUSTODY:%',target.relation_name; END IF;
    IF EXISTS (SELECT 1 FROM pg_policy p WHERE p.polrelid=rel.oid
      AND p.polcmd IN ('r','*') AND NOT p.polpermissive
      AND (0=ANY(p.polroles) OR v23_oid=ANY(p.polroles))
      AND coalesce(pg_get_expr(p.polqual,p.polrelid),'true') NOT IN ('true','(true)'))
    THEN RAISE EXCEPTION 'R105C238_RESTRICTIVE_POLICY:%',target.relation_name; END IF;
    IF EXISTS (SELECT 1 FROM pg_policy p WHERE p.polrelid=rel.oid
      AND p.polname=policy_name AND (NOT is_rollback OR p.polcmd<>'r'
      OR NOT p.polpermissive OR p.polroles<>ARRAY[v23_oid]
      OR pg_get_expr(p.polqual,p.polrelid) IS DISTINCT FROM 'true'
      OR p.polwithcheck IS NOT NULL))
    THEN RAISE EXCEPTION 'R105C238_POLICY_DRIFT:%',target.relation_name; END IF;
    FOREACH col IN ARRAY target.column_names LOOP
      IF NOT EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid=rel.oid
        AND a.attname=col AND a.attnum>0 AND NOT a.attisdropped)
      THEN RAISE EXCEPTION 'R105C238_COLUMN_MISSING:%.%',target.relation_name,col; END IF;
      IF has_column_privilege(v23_oid,rel.oid,col,'SELECT') IS DISTINCT FROM is_rollback
      THEN RAISE EXCEPTION 'R105C238_COLUMN_PRESTATE:%.%',target.relation_name,col; END IF;
      IF is_rollback AND NOT EXISTS (SELECT 1 FROM pg_attribute a
        CROSS JOIN LATERAL aclexplode(a.attacl) x
        WHERE a.attrelid=rel.oid AND a.attname=col AND x.grantee=v23_oid
          AND x.grantor=rel.relowner AND x.privilege_type='SELECT' AND NOT x.is_grantable)
      THEN RAISE EXCEPTION 'R105C238_COLUMN_GRANTOR:%.%',target.relation_name,col; END IF;
      EXECUTE format('GRANT SELECT (%I) ON public.%I TO frc_ai_v23_owner',col,target.relation_name);
      IF has_column_privilege(v23_oid,rel.oid,col,'SELECT') IS DISTINCT FROM (NOT is_rollback)
      THEN RAISE EXCEPTION 'R105C238_COLUMN_POSTSTATE:%.%',target.relation_name,col; END IF;
    END LOOP;
    IF NOT EXISTS (SELECT 1 FROM pg_policy p WHERE p.polrelid=rel.oid
      AND p.polcmd IN ('r','*') AND p.polpermissive AND v23_oid=ANY(p.polroles)
      AND coalesce(pg_get_expr(p.polqual,p.polrelid),'true') IN ('true','(true)')) THEN
      EXECUTE format('CREATE POLICY %I ON public.%I FOR SELECT TO frc_ai_v23_owner USING (true)',policy_name,target.relation_name);
    END IF;
  END LOOP;
END $boundary$;
COMMIT;
