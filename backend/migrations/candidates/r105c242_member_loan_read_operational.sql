-- R105C242: existing R105C138 read projection, operational candidate only.
-- CANDIDATE_ONLY / DO_NOT_APPLY / OPERATIONAL_AUTHORIZATION_REQUIRED.
-- Requires completed consumer cutover; does not revoke or grant table ACLs.
BEGIN;
SET LOCAL search_path=pg_catalog,pg_temp;
SET LOCAL lock_timeout='5s';
SET LOCAL statement_timeout='60s';
DO $guard$
DECLARE rel record; v23_oid oid; app_oid oid; actor record;
BEGIN
 IF current_database()<>'frcaixinha_aistudio_dev'
 OR session_user<>'frc_ai_owner' OR current_user<>'frc_ai_owner'
 OR current_setting('port')::integer<>5433
 OR current_setting('frfinance.m41320_ci',true) IS NOT NULL
 OR inet_server_addr() IS NOT NULL
 OR current_setting('server_version_num')::integer NOT BETWEEN 180000 AND 189999
 THEN RAISE EXCEPTION 'R105C242_IDENTITY_BOUNDARY'; END IF;
 SELECT oid INTO STRICT v23_oid FROM pg_roles WHERE rolname='frc_ai_v23_owner'
 AND NOT rolcanlogin AND NOT rolsuper AND NOT rolbypassrls
 AND NOT rolcreaterole AND NOT rolcreatedb AND NOT rolreplication;
 SELECT oid INTO STRICT app_oid FROM pg_roles WHERE rolname='frc_ai_app'
 AND rolcanlogin AND NOT rolsuper AND NOT rolbypassrls;
 IF EXISTS (SELECT 1 FROM pg_auth_members WHERE roleid=v23_oid OR member=v23_oid)
 THEN RAISE EXCEPTION 'R105C242_ROLE_CUSTODY'; END IF;
 SELECT p.* INTO STRICT actor FROM pg_proc p
 WHERE p.oid=to_regprocedure('public.fr_v23_actor(text,uuid,boolean)');
 IF actor.proowner<>v23_oid OR NOT actor.prosecdef
 OR actor.proconfig IS DISTINCT FROM ARRAY['search_path=pg_catalog, pg_temp']
 OR encode(sha256(convert_to(pg_get_functiondef(actor.oid),'UTF8')),'hex')
    <> 'a2e1b0e63ede8d93c15df7be99d6af9de397e665cb41325891b94a24bc383d61'
 THEN RAISE EXCEPTION 'R105C242_ACTOR_DRIFT'; END IF;
 FOR rel IN SELECT c.* FROM pg_class c
 WHERE c.oid IN (to_regclass('public.cycles'),to_regclass('public.policies'))
 LOOP
  IF rel.relkind<>'r' OR pg_get_userbyid(rel.relowner)<>'frc_ai_owner'
  OR NOT rel.relrowsecurity OR NOT rel.relforcerowsecurity
  OR NOT EXISTS(SELECT 1 FROM pg_policy p WHERE p.polrelid=rel.oid
      AND p.polcmd IN ('r','*') AND p.polpermissive AND v23_oid=ANY(p.polroles)
      AND coalesce(pg_get_expr(p.polqual,p.polrelid),'true') IN ('true','(true)'))
  OR EXISTS(SELECT 1 FROM pg_policy p WHERE p.polrelid=rel.oid
      AND p.polcmd IN ('r','*') AND NOT p.polpermissive
      AND (0=ANY(p.polroles) OR v23_oid=ANY(p.polroles))
      AND coalesce(pg_get_expr(p.polqual,p.polrelid),'true') NOT IN ('true','(true)'))
  THEN RAISE EXCEPTION 'R105C242_RELATION_CUSTODY:%',rel.relname; END IF;
  IF EXISTS(SELECT 1 FROM unnest(ARRAY['SELECT','INSERT','UPDATE','DELETE','TRUNCATE','REFERENCES','TRIGGER']) p
    WHERE has_table_privilege(app_oid,rel.oid,p))
  OR has_any_column_privilege(app_oid,rel.oid,'SELECT,INSERT,UPDATE,REFERENCES')
  OR EXISTS(SELECT 1 FROM aclexplode(rel.relacl) x WHERE x.grantee=0)
  OR EXISTS(SELECT 1 FROM pg_attribute a CROSS JOIN LATERAL aclexplode(a.attacl) x
      WHERE a.attrelid=rel.oid AND a.attnum>0 AND NOT a.attisdropped AND x.grantee=0)
  THEN RAISE EXCEPTION 'R105C242_CONSUMER_CUTOVER_PENDING:%',rel.relname; END IF;
 END LOOP;
 IF to_regclass('public.cycles') IS NULL OR to_regclass('public.policies') IS NULL
 OR NOT has_table_privilege(v23_oid,'public.policies','SELECT')
 OR EXISTS(SELECT 1 FROM unnest(ARRAY['id','tenant_id','start_date','end_date','status']) col
     WHERE NOT has_column_privilege(v23_oid,'public.cycles',col,'SELECT'))
 THEN RAISE EXCEPTION 'R105C242_OWNER_READ_PRESTATE'; END IF;
END $guard$;
DO $absence$
BEGIN
 IF to_regprocedure('public.fr_v23_member_loan_simulation_inputs(text,uuid,uuid)') IS NOT NULL
 THEN RAISE EXCEPTION 'R105C242_ALREADY_INSTALLED'; END IF;
END $absence$;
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
REVOKE ALL ON FUNCTION public.fr_v23_member_loan_simulation_inputs(text,uuid,uuid) FROM PUBLIC;
ALTER FUNCTION public.fr_v23_member_loan_simulation_inputs(text,uuid,uuid) OWNER TO frc_ai_v23_owner;
GRANT EXECUTE ON FUNCTION public.fr_v23_member_loan_simulation_inputs(text,uuid,uuid) TO frc_ai_app;
DO $attestation$
DECLARE fn record; app_oid oid; owner_oid oid;
BEGIN
 SELECT p.* INTO STRICT fn FROM pg_proc p
 WHERE p.oid=to_regprocedure('public.fr_v23_member_loan_simulation_inputs(text,uuid,uuid)');
 SELECT oid INTO STRICT app_oid FROM pg_roles WHERE rolname='frc_ai_app';
 SELECT oid INTO STRICT owner_oid FROM pg_roles WHERE rolname='frc_ai_v23_owner';
 IF fn.proowner<>owner_oid OR NOT fn.prosecdef
 OR fn.proconfig IS DISTINCT FROM ARRAY['search_path=pg_catalog, pg_temp']
 OR encode(sha256(convert_to(pg_get_functiondef(fn.oid),'UTF8')),'hex')
    <> '93f99c7130b8cd12596552718b70464cac9f7df222b428e824050087bc651f8a'
 OR NOT has_function_privilege(app_oid,fn.oid,'EXECUTE')
 OR (SELECT count(*) FROM aclexplode(coalesce(fn.proacl,acldefault('f',fn.proowner))) x
    WHERE x.grantee<>owner_oid)<>1
 OR EXISTS(SELECT 1 FROM aclexplode(coalesce(fn.proacl,acldefault('f',fn.proowner))) x
    WHERE x.grantee<>owner_oid AND (x.grantee<>app_oid OR x.grantor<>owner_oid
      OR x.privilege_type<>'EXECUTE' OR x.is_grantable))
 THEN RAISE EXCEPTION 'R105C242_FUNCTION_ATTESTATION'; END IF;
END $attestation$;
COMMIT;
