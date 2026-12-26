-- R105C173 dashboard projection; source-only candidate. Not an Oracle run.
BEGIN;
SET LOCAL search_path=pg_catalog,pg_temp;
SET LOCAL lock_timeout='5s';
SET LOCAL statement_timeout='60s';
DO $guard$
DECLARE v23_name text; app_name text;
BEGIN
 IF current_setting('server_version_num')::integer NOT BETWEEN 180000 AND 189999
 THEN RAISE EXCEPTION 'R105C173_PG18_REQUIRED'; END IF;
 IF current_database()='frcaixinha_ci' AND session_user='postgres' AND current_user='postgres'
   AND current_setting('frfinance.m41320_ci',true)='DISPOSABLE_ONLY'
 THEN v23_name:='frcaixinha_pg18_v23_owner_ci'; app_name:='frcaixinha_pg18_app';
 ELSIF current_database()='frcaixinha_aistudio_dev' AND session_user='frc_ai_owner'
   AND current_user='frc_ai_owner' AND current_setting('port')::integer=5433
   AND current_setting('frfinance.m41320_ci',true) IS NULL
 THEN v23_name:='frc_ai_v23_owner'; app_name:='frc_ai_app';
 ELSE RAISE EXCEPTION 'R105C173_IDENTITY_BOUNDARY'; END IF;
 IF NOT EXISTS(SELECT 1 FROM pg_catalog.pg_class c
   JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
   WHERE n.nspname='public' AND c.relname='quotas' AND c.relkind='r'
   AND c.relrowsecurity AND c.relforcerowsecurity
   AND pg_catalog.pg_get_userbyid(c.relowner)=CASE WHEN current_database()='frcaixinha_ci' THEN 'postgres' ELSE 'frc_ai_owner' END)
 THEN RAISE EXCEPTION 'R105C173_QUOTA_RLS_CUSTODY'; END IF;
 IF pg_catalog.to_regprocedure('public.fr_v23_dashboard(text,uuid)') IS NOT NULL
    OR EXISTS(SELECT 1 FROM pg_catalog.pg_policy p JOIN pg_catalog.pg_class c ON c.oid=p.polrelid
      JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
      WHERE n.nspname='public' AND c.relname='quotas' AND p.polname='fr_v23_dashboard_quota_read')
 THEN RAISE EXCEPTION 'R105C173_ALREADY_INSTALLED'; END IF;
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
    OR EXISTS(SELECT 1 FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
      JOIN pg_catalog.pg_attribute ca ON ca.attrelid=c.oid
      CROSS JOIN LATERAL pg_catalog.aclexplode(ca.attacl) acl
      WHERE n.nspname='public' AND c.relname='quotas' AND ca.attnum>0 AND NOT ca.attisdropped
       AND acl.grantee=(SELECT oid FROM pg_catalog.pg_roles WHERE rolname='frcaixinha_app_role')
       AND acl.privilege_type IN ('INSERT','UPDATE','REFERENCES'))
 THEN RAISE EXCEPTION 'R105C173_QUOTA_ACL_PRESTATE'; END IF;
 IF EXISTS(SELECT 1 FROM pg_catalog.pg_class c
   JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
   CROSS JOIN LATERAL pg_catalog.aclexplode(CASE WHEN c.relacl IS NULL THEN pg_catalog.acldefault('r',c.relowner) ELSE c.relacl END) acl
   WHERE n.nspname='public' AND c.relname='quotas'
   AND acl.grantee=(SELECT oid FROM pg_catalog.pg_roles WHERE rolname=v23_name)
   AND acl.privilege_type='SELECT')
 THEN RAISE EXCEPTION 'R105C173_V23_SELECT_ACL_PREEXISTS'; END IF;
 EXECUTE 'REVOKE INSERT,UPDATE,DELETE ON public.quotas FROM frcaixinha_app_role';
 IF pg_catalog.has_table_privilege(app_name,'public.quotas','INSERT')
    OR pg_catalog.has_table_privilege(app_name,'public.quotas','UPDATE')
    OR pg_catalog.has_table_privilege(app_name,'public.quotas','DELETE')
    OR pg_catalog.has_table_privilege(app_name,'public.quotas','TRUNCATE')
    OR pg_catalog.has_table_privilege(app_name,'public.quotas','REFERENCES')
    OR pg_catalog.has_table_privilege(app_name,'public.quotas','TRIGGER')
    OR pg_catalog.has_any_column_privilege(app_name,'public.quotas','INSERT')
    OR pg_catalog.has_any_column_privilege(app_name,'public.quotas','UPDATE')
    OR pg_catalog.has_any_column_privilege(app_name,'public.quotas','REFERENCES')
 THEN RAISE EXCEPTION 'R105C173_QUOTA_APP_WRITE_REMAINS'; END IF;
 EXECUTE format('GRANT SELECT ON public.quotas TO %I',v23_name);
 EXECUTE format('CREATE POLICY fr_v23_dashboard_quota_read ON public.quotas FOR SELECT TO %I USING (true)',v23_name);
END $guard$;
CREATE FUNCTION public.fr_v23_dashboard(p_token text,p_tenant uuid)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$DECLARE a uuid; r text; quota_count bigint; contribution_count bigint; loan_count bigint; member_count bigint;
BEGIN
 a:=public.fr_v23_actor(p_token,p_tenant,false);
 SELECT s.active_role INTO r FROM public.sessions s
 WHERE s.token_hash=encode(public.digest(p_token,'sha256'),'hex')
   AND s.active_tenant_id=p_tenant AND s.user_id=a AND s.revoked_at IS NULL
   AND s.expires_at>clock_timestamp();
 IF r='TENANT_ADMIN' THEN
  SELECT count(*) INTO quota_count FROM public.quotas q WHERE q.tenant_id=p_tenant;
  SELECT count(*) INTO contribution_count FROM public.contributions c WHERE c.tenant_id=p_tenant;
  SELECT count(*) INTO loan_count FROM public.loans l WHERE l.tenant_id=p_tenant;
  SELECT count(*) INTO member_count FROM public.memberships m
   WHERE m.tenant_id=p_tenant AND m.status='ATIVA';
  RETURN jsonb_build_object('source','POSTGRESQL_RLS','tenant_id',p_tenant,
   'role',r,'quota_count_visible',quota_count,'contribution_count_visible',contribution_count,
   'loan_count_visible',loan_count,'member_count_visible',member_count,
   'financial_operations','PENDING_BANK_RECONCILIATION');
 ELSIF r='TENANT_MEMBER' THEN
  SELECT count(*) INTO quota_count FROM public.quotas q
   JOIN public.memberships m ON m.id=q.membership_id AND m.tenant_id=q.tenant_id
   WHERE q.tenant_id=p_tenant AND m.user_id=a AND m.role='TENANT_MEMBER' AND m.status='ATIVA';
  SELECT count(*) INTO contribution_count FROM public.contributions c
   JOIN public.memberships m ON m.id=c.membership_id AND m.tenant_id=c.tenant_id
   WHERE c.tenant_id=p_tenant AND m.user_id=a AND m.role='TENANT_MEMBER' AND m.status='ATIVA';
  SELECT count(*) INTO loan_count FROM public.loans l
   JOIN public.memberships m ON m.id=l.borrower_membership_id AND m.tenant_id=l.tenant_id
   WHERE l.tenant_id=p_tenant AND m.user_id=a AND m.role='TENANT_MEMBER' AND m.status='ATIVA';
  RETURN jsonb_build_object('source','POSTGRESQL_RLS','tenant_id',p_tenant,
   'role',r,'quota_count_visible',quota_count,'contribution_count_visible',contribution_count,
   'loan_count_visible',loan_count,'financial_operations','PENDING_BANK_RECONCILIATION');
 END IF;
 RAISE EXCEPTION 'denied' USING ERRCODE='42501';
END$$;
REVOKE ALL ON FUNCTION public.fr_v23_dashboard(text,uuid) FROM PUBLIC;
DO $post$
DECLARE v23_name text; app_name text;
BEGIN
 IF current_database()='frcaixinha_ci' THEN v23_name:='frcaixinha_pg18_v23_owner_ci'; app_name:='frcaixinha_pg18_app';
 ELSE v23_name:='frc_ai_v23_owner'; app_name:='frc_ai_app'; END IF;
 EXECUTE format('ALTER FUNCTION public.fr_v23_dashboard(text,uuid) OWNER TO %I',v23_name);
 EXECUTE format('GRANT EXECUTE ON FUNCTION public.fr_v23_dashboard(text,uuid) TO %I',app_name);
END $post$;
COMMIT;
