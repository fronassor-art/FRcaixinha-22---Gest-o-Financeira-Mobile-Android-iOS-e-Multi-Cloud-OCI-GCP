-- R105C129
-- CANDIDATE_ONLY
-- DO_NOT_APPLY
-- OPERATIONAL_AUTHORIZATION_REQUIRED
-- Shared actor preserves FOR SHARE for write transactions and uses a
-- non-locking snapshot only when the caller is already READ ONLY.

CREATE OR REPLACE FUNCTION public.fr_v23_actor(p_token text,p_tenant uuid,p_admin boolean)
RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE a uuid;
BEGIN
 IF p_token IS NULL OR length(p_token) NOT BETWEEN 32 AND 512 THEN RAISE EXCEPTION 'denied' USING ERRCODE='42501'; END IF;
 IF current_setting('transaction_read_only')='on' THEN
  SELECT s.user_id INTO a FROM public.sessions s JOIN public.users u ON u.id=s.user_id JOIN public.tenants t ON t.id=s.active_tenant_id
  JOIN public.memberships m ON m.tenant_id=t.id AND m.user_id=s.user_id AND m.role=s.active_role
  WHERE s.token_hash=encode(public.digest(p_token,'sha256'),'hex') AND s.active_tenant_id=p_tenant
  AND s.revoked_at IS NULL AND s.expires_at>clock_timestamp() AND u.status='ACTIVE' AND t.status='ATIVO' AND m.status='ATIVA'
  AND ((s.active_role='TENANT_ADMIN' AND t.admin_user_id=s.user_id) OR (NOT p_admin AND s.active_role='TENANT_MEMBER'));
 ELSE
  SELECT s.user_id INTO a FROM public.sessions s JOIN public.users u ON u.id=s.user_id JOIN public.tenants t ON t.id=s.active_tenant_id
  JOIN public.memberships m ON m.tenant_id=t.id AND m.user_id=s.user_id AND m.role=s.active_role
  WHERE s.token_hash=encode(public.digest(p_token,'sha256'),'hex') AND s.active_tenant_id=p_tenant
  AND s.revoked_at IS NULL AND s.expires_at>clock_timestamp() AND u.status='ACTIVE' AND t.status='ATIVO' AND m.status='ATIVA'
  AND ((s.active_role='TENANT_ADMIN' AND t.admin_user_id=s.user_id) OR (NOT p_admin AND s.active_role='TENANT_MEMBER'))
  FOR SHARE OF s,u,t,m;
 END IF;
 IF a IS NULL THEN RAISE EXCEPTION 'denied' USING ERRCODE='42501'; END IF; RETURN a;
END $$;
