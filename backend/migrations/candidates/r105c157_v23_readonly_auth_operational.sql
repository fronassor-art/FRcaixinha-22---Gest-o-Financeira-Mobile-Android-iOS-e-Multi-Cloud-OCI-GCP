-- R105C157
-- CANDIDATE_ONLY
-- DO_NOT_APPLY
-- OPERATIONAL_AUTHORIZATION_REQUIRED
BEGIN;
DO $r105c157$
DECLARE
 f oid := pg_catalog.to_regprocedure('public.fr_v23_actor(text,uuid,boolean)');
 old_owner oid; old_acl aclitem[]; old_config text[]; old_definer boolean;
 body text; got_owner oid; got_acl aclitem[]; got_config text[]; got_definer boolean;
 actor_owner text; expected_actor_owner text; app_role name; approved_ci boolean; approved_operational boolean;
BEGIN
 approved_ci := current_database()='frcaixinha_ci'
  AND session_user='postgres' AND current_user='frcaixinha_pg18_v23_owner_ci'
  AND current_setting('server_version_num')::integer BETWEEN 180000 AND 189999
  AND current_setting('port')='5432'
  AND current_setting('frfinance.m41320_ci',true)='DISPOSABLE_ONLY'
  AND pg_catalog.inet_server_addr()=inet '172.18.0.2';
 approved_operational := current_database()='frcaixinha_aistudio_dev'
  AND session_user='frc_ai_owner' AND current_user='frc_ai_v23_owner'
  AND current_setting('server_version_num')::integer BETWEEN 180000 AND 189999
  AND current_setting('port')='5433'
  AND current_setting('frfinance.m41320_ci',true) IS NULL
  AND (pg_catalog.inet_server_addr() IS NULL
       OR pg_catalog.inet_server_addr() <<= inet '127.0.0.0/8'
       OR pg_catalog.inet_server_addr() <<= inet '::1/128')
  AND pg_catalog.pg_has_role(session_user,current_user,'MEMBER');
 IF NOT (approved_ci OR approved_operational) THEN RAISE EXCEPTION 'R105C157_IDENTITY_PREFLIGHT'; END IF;
 expected_actor_owner := CASE WHEN approved_ci THEN 'frcaixinha_pg18_v23_owner_ci' ELSE 'frc_ai_v23_owner' END;
 app_role := CASE WHEN approved_ci THEN 'frcaixinha_pg18_app'::name ELSE 'frc_ai_app'::name END;
 IF f IS NULL THEN RAISE EXCEPTION 'R105C157_FUNCTION_MISSING'; END IF;
 IF NOT pg_catalog.has_schema_privilege(current_user,'public','CREATE') THEN RAISE EXCEPTION 'R105C157_SCHEMA_CREATE_REQUIRED'; END IF;
 SELECT p.proowner,p.proacl,p.proconfig,p.prosecdef,pg_catalog.pg_get_userbyid(p.proowner),pg_catalog.pg_get_functiondef(p.oid)
 INTO old_owner,old_acl,old_config,old_definer,actor_owner,body FROM pg_catalog.pg_proc p WHERE p.oid=f;
 IF pg_catalog.has_function_privilege(app_role,f,'EXECUTE')
    OR EXISTS(SELECT 1 FROM pg_catalog.aclexplode(
       CASE WHEN old_acl IS NULL THEN pg_catalog.acldefault('f',old_owner) ELSE old_acl END) a
       WHERE a.grantee=0 AND a.privilege_type='EXECUTE')
    OR NOT pg_catalog.has_function_privilege(current_user,f,'EXECUTE')
 THEN RAISE EXCEPTION 'R105C157_ACL_PREFLIGHT'; END IF;
 IF actor_owner<>expected_actor_owner OR NOT old_definer
    OR old_config IS DISTINCT FROM ARRAY['search_path=pg_catalog, pg_temp']::text[]
    OR encode(public.digest(convert_to(body,'UTF8'),'sha256'),'hex')<>'f714bbf0a96e356162c49d11c35da847ed62015c402263548b0724160d60fc8c'
 THEN RAISE EXCEPTION 'R105C157_PREDECESSOR_DRIFT'; END IF;
 IF NOT EXISTS(SELECT 1 FROM pg_catalog.pg_roles r WHERE r.oid=old_owner AND NOT r.rolcanlogin AND NOT r.rolsuper AND NOT r.rolbypassrls)
 THEN RAISE EXCEPTION 'R105C157_OWNER_UNSAFE'; END IF;
 EXECUTE $ddl$
CREATE OR REPLACE FUNCTION public.fr_v23_actor(p_token text,p_tenant uuid,p_admin boolean)
RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $function$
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
END
$function$;
$ddl$;
 SELECT p.proowner,p.proacl,p.proconfig,p.prosecdef,pg_catalog.pg_get_functiondef(p.oid)
 INTO got_owner,got_acl,got_config,got_definer,body FROM pg_catalog.pg_proc p WHERE p.oid=f;
 IF pg_catalog.has_function_privilege(app_role,f,'EXECUTE')
    OR EXISTS(SELECT 1 FROM pg_catalog.aclexplode(
       CASE WHEN got_acl IS NULL THEN pg_catalog.acldefault('f',got_owner) ELSE got_acl END) a
       WHERE a.grantee=0 AND a.privilege_type='EXECUTE')
    OR NOT pg_catalog.has_function_privilege(current_user,f,'EXECUTE')
 THEN RAISE EXCEPTION 'R105C157_ACL_POSTCONDITION'; END IF;
 IF got_owner IS DISTINCT FROM old_owner THEN RAISE EXCEPTION 'R105C157_POSTCONDITION_OWNER_DRIFT'; END IF;
 IF got_acl IS DISTINCT FROM old_acl THEN RAISE EXCEPTION 'R105C157_POSTCONDITION_ACL_DRIFT'; END IF;
 IF got_config IS DISTINCT FROM old_config THEN RAISE EXCEPTION 'R105C157_POSTCONDITION_CONFIG_DRIFT'; END IF;
 IF got_definer IS DISTINCT FROM old_definer THEN RAISE EXCEPTION 'R105C157_POSTCONDITION_SECURITY_DEFINER_DRIFT'; END IF;
 IF encode(public.digest(convert_to(body,'UTF8'),'sha256'),'hex')<>'a2e1b0e63ede8d93c15df7be99d6af9de397e665cb41325891b94a24bc383d61'
 THEN RAISE EXCEPTION 'R105C157_POSTCONDITION_BODY_DRIFT:%',encode(public.digest(convert_to(body,'UTF8'),'sha256'),'hex'); END IF;
END
$r105c157$;
COMMIT;
