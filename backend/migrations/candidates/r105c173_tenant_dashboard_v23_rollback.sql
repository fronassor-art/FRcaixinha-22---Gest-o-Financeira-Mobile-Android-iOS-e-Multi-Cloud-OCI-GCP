-- Exact inverse for the R105C173 PG18 and homologation profiles.
BEGIN;
SET LOCAL search_path=pg_catalog,pg_temp;
DO $guard$
DECLARE app_name text; v23_name text;
BEGIN
 IF current_setting('server_version_num')::integer NOT BETWEEN 180000 AND 189999
 THEN RAISE EXCEPTION 'R105C173_ROLLBACK_PG18_REQUIRED'; END IF;
 IF current_database()='frcaixinha_ci' AND session_user='postgres' AND current_user='postgres'
   AND current_setting('frfinance.m41320_ci',true)='DISPOSABLE_ONLY'
 THEN app_name:='frcaixinha_pg18_app'; v23_name:='frcaixinha_pg18_v23_owner_ci';
 ELSIF current_database()='frcaixinha_aistudio_dev' AND session_user='frc_ai_owner'
   AND current_user='frc_ai_owner' AND current_setting('port')::integer=5433
   AND current_setting('frfinance.m41320_ci',true) IS NULL
 THEN app_name:='frc_ai_app'; v23_name:='frc_ai_v23_owner';
 ELSE RAISE EXCEPTION 'R105C173_ROLLBACK_IDENTITY'; END IF;
 IF pg_catalog.to_regprocedure('public.fr_v23_dashboard(text,uuid)') IS NULL
 OR NOT EXISTS(SELECT 1 FROM pg_catalog.pg_policy p JOIN pg_catalog.pg_class c ON c.oid=p.polrelid
   JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
   WHERE n.nspname='public' AND c.relname='quotas' AND p.polname='fr_v23_dashboard_quota_read'
   AND (SELECT oid FROM pg_catalog.pg_roles WHERE rolname=v23_name)=ANY(p.polroles))
 OR NOT EXISTS(SELECT 1 FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
   CROSS JOIN LATERAL pg_catalog.aclexplode(CASE WHEN c.relacl IS NULL THEN pg_catalog.acldefault('r',c.relowner) ELSE c.relacl END) acl
   WHERE n.nspname='public' AND c.relname='quotas'
   AND acl.grantee=(SELECT oid FROM pg_catalog.pg_roles WHERE rolname=v23_name)
   AND acl.privilege_type='SELECT' AND acl.grantor=c.relowner AND NOT acl.is_grantable)
 OR (SELECT array_agg(acl.privilege_type::text ORDER BY acl.privilege_type)
     FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
     CROSS JOIN LATERAL pg_catalog.aclexplode(c.relacl) acl
     WHERE n.nspname='public' AND c.relname='quotas'
       AND acl.grantee=(SELECT oid FROM pg_catalog.pg_roles WHERE rolname='frcaixinha_app_role'))
      IS DISTINCT FROM ARRAY['SELECT']::text[]
 THEN RAISE EXCEPTION 'R105C173_ROLLBACK_POSTSTATE'; END IF;
 EXECUTE format('REVOKE EXECUTE ON FUNCTION public.fr_v23_dashboard(text,uuid) FROM %I',app_name);
 EXECUTE 'DROP FUNCTION public.fr_v23_dashboard(text,uuid)';
 EXECUTE 'DROP POLICY fr_v23_dashboard_quota_read ON public.quotas';
 EXECUTE format('REVOKE SELECT ON public.quotas FROM %I',v23_name);
 EXECUTE 'GRANT INSERT,UPDATE,DELETE ON public.quotas TO frcaixinha_app_role';
 IF (SELECT array_agg(acl.privilege_type::text ORDER BY acl.privilege_type)
     FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
     CROSS JOIN LATERAL pg_catalog.aclexplode(c.relacl) acl
     WHERE n.nspname='public' AND c.relname='quotas'
       AND acl.grantee=(SELECT oid FROM pg_catalog.pg_roles WHERE rolname='frcaixinha_app_role'))
      IS DISTINCT FROM ARRAY['DELETE','INSERT','SELECT','UPDATE']::text[]
    OR EXISTS(SELECT 1 FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
       CROSS JOIN LATERAL pg_catalog.aclexplode(c.relacl) acl
       WHERE n.nspname='public' AND c.relname='quotas'
         AND acl.grantee=(SELECT oid FROM pg_catalog.pg_roles WHERE rolname='frcaixinha_app_role')
         AND (acl.grantor<>c.relowner OR acl.is_grantable))
 THEN RAISE EXCEPTION 'R105C173_ROLLBACK_ACL_RESTORE_FAILED'; END IF;
 IF pg_catalog.has_table_privilege(app_name,'public.quotas','INSERT')
    OR pg_catalog.has_table_privilege(app_name,'public.quotas','UPDATE')
    OR pg_catalog.has_table_privilege(app_name,'public.quotas','DELETE')
    OR pg_catalog.has_table_privilege(app_name,'public.quotas','TRUNCATE')
    OR pg_catalog.has_table_privilege(app_name,'public.quotas','REFERENCES')
    OR pg_catalog.has_table_privilege(app_name,'public.quotas','TRIGGER')
    OR pg_catalog.has_any_column_privilege(app_name,'public.quotas','INSERT')
    OR pg_catalog.has_any_column_privilege(app_name,'public.quotas','UPDATE')
    OR pg_catalog.has_any_column_privilege(app_name,'public.quotas','REFERENCES')
 THEN RAISE EXCEPTION 'R105C173_ROLLBACK_ACL_DRIFT'; END IF;
END $guard$;
COMMIT;
