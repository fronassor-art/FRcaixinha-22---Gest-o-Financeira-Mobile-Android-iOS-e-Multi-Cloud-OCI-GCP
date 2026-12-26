-- R105C174 authenticated quota directory; PG18 disposable/homologation only.
BEGIN;
SET LOCAL search_path=pg_catalog,pg_temp;
DO $guard$
DECLARE v23_name text; app_name text;
BEGIN
 IF current_setting('server_version_num')::integer NOT BETWEEN 180000 AND 189999 THEN RAISE EXCEPTION 'R105C174_PG18_REQUIRED'; END IF;
 IF current_database()='frcaixinha_ci' AND session_user='postgres' AND current_user='postgres'
   AND current_setting('frfinance.m41320_ci',true)='DISPOSABLE_ONLY' THEN v23_name:='frcaixinha_pg18_v23_owner_ci'; app_name:='frcaixinha_pg18_app';
 ELSIF current_database()='frcaixinha_aistudio_dev' AND session_user='frc_ai_owner' AND current_user='frc_ai_owner' AND current_setting('port')::integer=5433 THEN v23_name:='frc_ai_v23_owner'; app_name:='frc_ai_app';
 ELSE RAISE EXCEPTION 'R105C174_IDENTITY_BOUNDARY'; END IF;
 IF pg_catalog.to_regprocedure('public.fr_v23_dashboard(text,uuid)') IS NULL THEN RAISE EXCEPTION 'R105C174_C173_REQUIRED'; END IF;
 IF pg_catalog.to_regprocedure('public.fr_v23_quota_directory(text,uuid)') IS NOT NULL THEN RAISE EXCEPTION 'R105C174_ALREADY_INSTALLED'; END IF;

 IF current_database()='frcaixinha_aistudio_dev' THEN
  IF has_column_privilege(v23_name,'public.contract_acceptances','document_kind','SELECT')
     OR has_column_privilege(v23_name,'public.contract_documents','version_label','SELECT')
     OR has_column_privilege(v23_name,'public.contract_documents','source_reference','SELECT')
  THEN RAISE EXCEPTION 'R105C205_CONTRACT_ACL_PRESTATE'; END IF;
  EXECUTE format('GRANT SELECT (document_kind) ON public.contract_acceptances TO %I',v23_name);
  EXECUTE format('GRANT SELECT (version_label) ON public.contract_documents TO %I',v23_name);
  EXECUTE format('GRANT SELECT (source_reference) ON public.contract_documents TO %I',v23_name);
 END IF;
END $guard$;
CREATE FUNCTION public.fr_v23_quota_directory(p_token text,p_tenant uuid)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$DECLARE a uuid; r text; result jsonb; item_count bigint;
BEGIN
 a:=public.fr_v23_actor(p_token,p_tenant,false);
 SELECT s.active_role INTO r FROM public.sessions s
 WHERE s.token_hash=encode(public.digest(p_token,'sha256'),'hex')
   AND s.active_tenant_id=p_tenant AND s.user_id=a AND s.revoked_at IS NULL
   AND s.expires_at>clock_timestamp();
 IF r IS NULL OR r NOT IN ('TENANT_ADMIN','TENANT_MEMBER') THEN
  RAISE EXCEPTION 'denied' USING ERRCODE='42501';
 END IF;
 SELECT count(*) INTO item_count FROM public.quotas q
 JOIN public.memberships m ON m.id=q.membership_id AND m.tenant_id=q.tenant_id
 WHERE q.tenant_id=p_tenant AND (r='TENANT_ADMIN' OR
  (m.user_id=a AND m.role='TENANT_MEMBER' AND m.status='ATIVA'));
 IF item_count>400 THEN RAISE EXCEPTION 'quota ceiling' USING ERRCODE='22023'; END IF;
 SELECT coalesce(jsonb_agg(jsonb_build_object(
  'id',q.id,'tenant_id',q.tenant_id,'membership_id',q.membership_id,
  'quota_number',q.quota_number,'value_brl',q.value_brl,'status',q.status,
  'created_at',q.created_at) ORDER BY q.quota_number),'[]'::jsonb)
 INTO result FROM public.quotas q
 JOIN public.memberships m ON m.id=q.membership_id AND m.tenant_id=q.tenant_id
 WHERE q.tenant_id=p_tenant AND (r='TENANT_ADMIN' OR
  (m.user_id=a AND m.role='TENANT_MEMBER' AND m.status='ATIVA'));
 RETURN jsonb_build_object('source','POSTGRESQL_RLS','tenant_id',p_tenant,
  'role',r,'items',result);
END$$;
REVOKE ALL ON FUNCTION public.fr_v23_quota_directory(text,uuid) FROM PUBLIC;
DO $post$
DECLARE v23_name text; app_name text;
BEGIN
 IF current_database()='frcaixinha_ci' THEN v23_name:='frcaixinha_pg18_v23_owner_ci'; app_name:='frcaixinha_pg18_app'; ELSE v23_name:='frc_ai_v23_owner'; app_name:='frc_ai_app'; END IF;
 EXECUTE format('ALTER FUNCTION public.fr_v23_quota_directory(text,uuid) OWNER TO %I',v23_name);
 EXECUTE format('GRANT EXECUTE ON FUNCTION public.fr_v23_quota_directory(text,uuid) TO %I',app_name);
END $post$;

CREATE FUNCTION public.fr_v23_own_contracts(p_token text,p_tenant uuid)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$DECLARE a uuid; r text; result jsonb;
BEGIN
 a:=public.fr_v23_actor(p_token,p_tenant,false);
 SELECT s.active_role INTO r FROM public.sessions s
 WHERE s.token_hash=encode(public.digest(p_token,'sha256'),'hex')
   AND s.active_tenant_id=p_tenant AND s.user_id=a AND s.revoked_at IS NULL
   AND s.expires_at>clock_timestamp();
 IF r IS NULL OR r NOT IN ('TENANT_ADMIN','TENANT_MEMBER') THEN
  RAISE EXCEPTION 'denied' USING ERRCODE='42501';
 END IF;
 SELECT coalesce(jsonb_agg(jsonb_build_object(
   'id',x.id,'document_id',x.document_id,'kind',x.document_kind,
   'version',x.version_label,'sha256',x.sha256,'source_reference',x.source_reference,
   'accepted_at',x.accepted_at) ORDER BY x.accepted_at DESC,x.id DESC),'[]'::jsonb)
 INTO result
 FROM (
  SELECT a1.id,a1.document_id,a1.document_kind,d.version_label,d.sha256,d.source_reference,a1.accepted_at
  FROM public.contract_acceptances a1
  JOIN public.contract_documents d ON d.id=a1.document_id AND d.document_kind=a1.document_kind
  WHERE a1.user_id=a AND d.published_at IS NOT NULL AND a1.accepted_at>=d.published_at
   AND ((a1.tenant_id=p_tenant AND a1.document_kind='TENANT_MEMBERSHIP')
    OR (r='TENANT_ADMIN' AND a1.tenant_id IS NULL AND a1.document_kind='PLATFORM_LICENSE'))
  ORDER BY a1.accepted_at DESC,a1.id DESC LIMIT 100
 ) x;
 RETURN jsonb_build_object('source','POSTGRESQL_RLS','tenant_id',p_tenant,'contracts',result);
END$$;
REVOKE ALL ON FUNCTION public.fr_v23_own_contracts(text,uuid) FROM PUBLIC;
DO $contracts_owner$
DECLARE v23_name text; app_name text;
BEGIN
 IF current_database()='frcaixinha_ci' THEN v23_name:='frcaixinha_pg18_v23_owner_ci'; app_name:='frcaixinha_pg18_app'; ELSE v23_name:='frc_ai_v23_owner'; app_name:='frc_ai_app'; END IF;
 EXECUTE format('ALTER FUNCTION public.fr_v23_own_contracts(text,uuid) OWNER TO %I',v23_name);
 EXECUTE format('GRANT EXECUTE ON FUNCTION public.fr_v23_own_contracts(text,uuid) TO %I',app_name);
END $contracts_owner$;
COMMIT;
