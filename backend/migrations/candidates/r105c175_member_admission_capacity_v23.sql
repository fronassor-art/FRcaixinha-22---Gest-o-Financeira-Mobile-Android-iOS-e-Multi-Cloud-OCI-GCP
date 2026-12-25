-- R105C175 — authenticated admission/capacity write boundary.
-- Source-only candidate. Never apply to Oracle from this file directly.
BEGIN;
SET LOCAL search_path = pg_catalog, pg_temp;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $boundary$
DECLARE
  v23_name text;
  app_name text;
  relation_owner text;
  v23_oid oid;
  app_oid oid;
  legacy_oid oid;
  rel record;
  fn record;
  sig text;
  table_name text;
  policy_name text;
  expected_digest text;
  expected_grantee oid;
  expected_grant_count integer;
  is_rollback constant boolean := false;
BEGIN
  IF current_setting('server_version_num')::integer NOT BETWEEN 180000 AND 189999 THEN
    RAISE EXCEPTION 'R105C175_PG18_REQUIRED';
  END IF;
  IF current_database()='frcaixinha_ci' AND session_user='postgres'
     AND current_user='postgres' AND inet_server_port()=5432
     AND current_setting('frfinance.m41320_ci',true)='DISPOSABLE_ONLY' THEN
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
  SELECT oid INTO STRICT v23_oid FROM pg_roles WHERE rolname=v23_name
    AND NOT rolcanlogin AND NOT rolsuper AND NOT rolbypassrls
    AND NOT rolcreaterole AND NOT rolcreatedb;
  SELECT oid INTO STRICT app_oid FROM pg_roles WHERE rolname=app_name
    AND rolcanlogin AND NOT rolsuper AND NOT rolbypassrls;
  SELECT oid INTO STRICT legacy_oid FROM pg_roles WHERE rolname='frcaixinha_app_role';
  IF EXISTS (SELECT 1 FROM pg_auth_members WHERE roleid=v23_oid OR member=v23_oid)
     OR NOT pg_has_role(app_oid,legacy_oid,'USAGE') THEN
    RAISE EXCEPTION 'R105C175_ROLE_DRIFT';
  END IF;
  IF to_regprocedure('public.fr_v23_dashboard(text,uuid)') IS NULL
     OR to_regprocedure('public.fr_v23_quota_directory(text,uuid)') IS NULL
     OR to_regprocedure('public.fr_v23_own_contracts(text,uuid)') IS NULL THEN
    RAISE EXCEPTION 'R105C175_PREDECESSORS_MISSING';
  END IF;
  expected_grant_count := CASE WHEN is_rollback THEN 1 ELSE 0 END;
  -- Preserve the existing SECURITY DEFINER owner and the two private invoker
  -- owners. An invoker uses the outer definer's privileges, not its own owner's.
  FOREACH sig IN ARRAY ARRAY[
    'public.fr_v23_admit(text,uuid,uuid,uuid,date,integer)',
    'public.fr_v23_admit_internal(uuid,uuid,uuid,uuid,date,integer)',
    'public.fr_v23_capacity_usage(uuid)'
  ] LOOP
    SELECT p.* INTO STRICT fn FROM pg_proc p WHERE p.oid=to_regprocedure(sig);
    expected_digest := CASE WHEN sig LIKE 'public.fr_v23_admit(%' THEN '0ca4be4867e6c41918a7ef79f497b6cda1eb032ea8d41562fa8ad55be62f6353'
              WHEN sig LIKE 'public.fr_v23_admit_internal(%' THEN '44ce14c45585cf6a502573a282e4d3786514844380357de66f8f0af93648b4f4'
              ELSE '68744cfb5ccb3a9f893d2eaf1765e387c62685456c80c2cb565a7792c57a0e55' END;
    expected_grantee := CASE WHEN sig LIKE 'public.fr_v23_admit(%' THEN app_oid ELSE v23_oid END;
    IF encode(sha256(convert_to(pg_get_functiondef(fn.oid),'UTF8')),'hex') <> expected_digest
       OR fn.proconfig IS DISTINCT FROM ARRAY['search_path=pg_catalog, pg_temp']
       OR EXISTS (SELECT 1 FROM aclexplode(coalesce(fn.proacl,acldefault('f',fn.proowner))) x
                  WHERE x.grantee=0)
       OR (sig LIKE 'public.fr_v23_admit(%' AND
           (fn.proowner<>v23_oid OR NOT fn.prosecdef
            OR has_function_privilege(app_oid,fn.oid,'EXECUTE') IS DISTINCT FROM is_rollback))
       OR (sig NOT LIKE 'public.fr_v23_admit(%' AND
           (pg_get_userbyid(fn.proowner)<>'frc_ai_owner' OR fn.prosecdef
            OR has_function_privilege(app_oid,fn.oid,'EXECUTE')
            OR has_function_privilege(v23_oid,fn.oid,'EXECUTE') IS DISTINCT FROM is_rollback))
       OR (SELECT count(*) FROM aclexplode(coalesce(fn.proacl,acldefault('f',fn.proowner))) x
           WHERE x.grantee<>fn.proowner) <> expected_grant_count
       OR EXISTS (SELECT 1 FROM aclexplode(coalesce(fn.proacl,acldefault('f',fn.proowner))) x
                  WHERE x.grantee<>fn.proowner AND
                  (x.grantee<>expected_grantee
                   OR x.grantor<>fn.proowner OR x.privilege_type<>'EXECUTE' OR x.is_grantable))
    THEN RAISE EXCEPTION 'R105C175_FUNCTION_ACL_DRIFT:%',sig; END IF;
  END LOOP;
  FOREACH table_name IN ARRAY ARRAY['quotas','fr_v23_admission','contributions'] LOOP
    SELECT c.* INTO STRICT rel FROM pg_class c WHERE c.oid=to_regclass('public.'||table_name);
    IF pg_get_userbyid(rel.relowner)<>relation_owner OR NOT rel.relrowsecurity
       OR NOT rel.relforcerowsecurity OR NOT has_table_privilege(v23_oid,rel.oid,'SELECT')
       OR EXISTS (SELECT 1 FROM unnest(ARRAY['INSERT','UPDATE','DELETE','TRUNCATE','REFERENCES','TRIGGER']) AS p(priv)
                  WHERE has_table_privilege(app_oid,rel.oid,p.priv))
       OR has_any_column_privilege(app_oid,rel.oid,'INSERT,UPDATE,REFERENCES')
    THEN RAISE EXCEPTION 'R105C175_RELATION_DRIFT:%',table_name; END IF;
    IF table_name='quotas' THEN
      IF NOT EXISTS (SELECT 1 FROM pg_policy p WHERE p.polrelid=rel.oid
          AND p.polname='fr_v23_dashboard_quota_read' AND p.polcmd='r' AND p.polpermissive
          AND p.polroles=ARRAY[v23_oid] AND pg_get_expr(p.polqual,p.polrelid)='true')
         OR has_table_privilege(app_oid,rel.oid,'SELECT') IS DISTINCT FROM (NOT is_rollback)
         OR (SELECT count(*) FROM aclexplode(rel.relacl) x WHERE x.grantee=legacy_oid)
            <> (1 - expected_grant_count)
         OR EXISTS (SELECT 1 FROM aclexplode(rel.relacl) x WHERE x.grantee=legacy_oid
             AND (x.privilege_type<>'SELECT' OR x.grantor<>rel.relowner OR x.is_grantable))
      THEN RAISE EXCEPTION 'R105C175_QUOTA_ACL_DRIFT'; END IF;
    ELSE
      policy_name := CASE table_name WHEN 'fr_v23_admission' THEN 'fr_v23_admit_admission_insert'
                         ELSE 'fr_v23_admit_contribution_insert' END;
      IF has_any_column_privilege(app_oid,rel.oid,'SELECT')
         OR has_table_privilege(v23_oid,rel.oid,'INSERT') IS DISTINCT FROM is_rollback
         OR (SELECT count(*) FROM aclexplode(rel.relacl) x
             WHERE x.grantee=v23_oid AND x.privilege_type='INSERT') <> expected_grant_count
         OR EXISTS (SELECT 1 FROM aclexplode(rel.relacl) x
             WHERE x.grantee=v23_oid AND x.privilege_type='INSERT'
               AND (x.grantor<>rel.relowner OR x.is_grantable))
         OR EXISTS (SELECT 1 FROM pg_policy p WHERE p.polrelid=rel.oid AND p.polname=policy_name)
            IS DISTINCT FROM is_rollback
         OR (is_rollback AND NOT EXISTS (SELECT 1 FROM pg_policy p WHERE p.polrelid=rel.oid
             AND p.polname=policy_name AND p.polcmd='a' AND p.polpermissive
             AND p.polroles=ARRAY[v23_oid] AND pg_get_expr(p.polwithcheck,p.polrelid)='true'))
      THEN RAISE EXCEPTION 'R105C175_ADMISSION_ACL_DRIFT:%',table_name; END IF;
    END IF;
  END LOOP;

  REVOKE SELECT ON public.quotas FROM frcaixinha_app_role;
  EXECUTE format('GRANT EXECUTE ON FUNCTION public.fr_v23_admit_internal(uuid,uuid,uuid,uuid,date,integer), public.fr_v23_capacity_usage(uuid) TO %I',v23_name);
  EXECUTE format('GRANT INSERT ON public.fr_v23_admission, public.contributions TO %I',v23_name);
  EXECUTE format('CREATE POLICY fr_v23_admit_admission_insert ON public.fr_v23_admission FOR INSERT TO %I WITH CHECK (true)',v23_name);
  EXECUTE format('CREATE POLICY fr_v23_admit_contribution_insert ON public.contributions FOR INSERT TO %I WITH CHECK (true)',v23_name);
  EXECUTE format('GRANT EXECUTE ON FUNCTION public.fr_v23_admit(text,uuid,uuid,uuid,date,integer) TO %I',app_name);
  IF has_any_column_privilege(app_oid,'public.quotas','SELECT')
     OR NOT has_function_privilege(app_oid,'public.fr_v23_admit(text,uuid,uuid,uuid,date,integer)','EXECUTE')
     OR has_function_privilege(app_oid,'public.fr_v23_admit_internal(uuid,uuid,uuid,uuid,date,integer)','EXECUTE')
     OR has_function_privilege(app_oid,'public.fr_v23_capacity_usage(uuid)','EXECUTE')
     OR NOT has_table_privilege(v23_oid,'public.fr_v23_admission','INSERT')
     OR NOT has_table_privilege(v23_oid,'public.contributions','INSERT')
  THEN RAISE EXCEPTION 'R105C175_POSTSTATE'; END IF;
END $boundary$;
COMMIT;
