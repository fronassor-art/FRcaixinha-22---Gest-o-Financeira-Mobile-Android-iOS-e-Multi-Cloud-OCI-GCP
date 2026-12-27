-- R105C258 consultation-only ACL cut; operational candidate, DO_NOT_APPLY without separate authorization.
-- No role creation, no application INSERT/UPDATE/DELETE grants, no financial DML.
-- R105C175 admission execution remains disabled. Roll back the four read successors first.
BEGIN;
SET LOCAL search_path=pg_catalog,pg_temp;
SET LOCAL lock_timeout='5s';
SET LOCAL statement_timeout='60s';
DO $pilot$
DECLARE
 undo constant boolean := true;
 v23 oid; app oid; legacy oid; rel record; target record; col text; actual text[];
 expected text[]; policy_name constant text := 'r105c258_pilot_owner_read';
 cols text[]; fn record;
BEGIN
 IF current_database()<>'frcaixinha_aistudio_dev' OR session_user<>'frc_ai_owner'
 OR current_user<>'frc_ai_owner' OR current_setting('port')<>'5433'
 OR inet_server_addr() IS NOT NULL OR current_setting('frfinance.m41320_ci',true) IS NOT NULL
 OR current_setting('server_version_num')::int NOT BETWEEN 180000 AND 189999
 THEN RAISE EXCEPTION 'R105C258_IDENTITY'; END IF;
 SELECT oid INTO STRICT v23 FROM pg_roles WHERE rolname='frc_ai_v23_owner'
  AND NOT rolcanlogin AND NOT rolsuper AND NOT rolbypassrls AND NOT rolcreaterole
  AND NOT rolcreatedb AND NOT rolreplication;
 SELECT oid INTO STRICT app FROM pg_roles WHERE rolname='frc_ai_app' AND rolcanlogin
  AND NOT rolsuper AND NOT rolbypassrls AND NOT rolcreaterole AND NOT rolcreatedb AND NOT rolreplication;
 SELECT oid INTO STRICT legacy FROM pg_roles WHERE rolname='frcaixinha_app_role' AND NOT rolcanlogin;
 IF NOT pg_has_role(app,legacy,'USAGE') OR EXISTS(SELECT 1 FROM pg_auth_members WHERE roleid=v23 OR member=v23)
 THEN RAISE EXCEPTION 'R105C258_ROLE_CUSTODY'; END IF;
 FOR target IN SELECT * FROM (VALUES
  ('public.fr_v23_dashboard(text,uuid)','311ac8cd7aa719376cf71fe69070311461f0697a811fd9efd99552625a8926b5'),
  ('public.fr_v23_quota_directory(text,uuid)','3b9c214333e7e0a17ff11bf099265703b1330c1367c246f003a6da1bbee18805'),
  ('public.fr_v23_own_contracts(text,uuid)','25c9248c38c2f142e9338dce820c52c9e05bb4853704adb739e6c4fa2b91d4bd')
 ) x(sig,digest) LOOP
  SELECT p.* INTO STRICT fn FROM pg_proc p WHERE p.oid=to_regprocedure(target.sig);
  IF fn.proowner<>v23 OR NOT fn.prosecdef
   OR encode(sha256(convert_to(pg_get_functiondef(fn.oid),'UTF8')),'hex')<>target.digest
  THEN RAISE EXCEPTION 'R105C258_PREDECESSOR:%',target.sig; END IF;
 END LOOP;
 IF has_function_privilege(app,'public.fr_v23_admit(text,uuid,uuid,uuid,date,integer)','EXECUTE')
 OR EXISTS(SELECT 1 FROM pg_proc p WHERE p.pronamespace='public'::regnamespace AND p.proname IN
 ('fr_v23_member_obligations','fr_v23_member_cycle_preview','fr_v23_financial_integrity_preview',
  'fr_v23_member_loan_simulation_inputs','fr_v23_loan_directory'))
 THEN RAISE EXCEPTION 'R105C258_SUCCESSORS_PRESENT'; END IF;
 -- Exact table-level legacy ACLs observed in R105C240, quota post-R105C173.
 FOR target IN SELECT * FROM (VALUES
 ('contract_acceptances',ARRAY['SELECT']::text[]),('contract_documents',ARRAY['SELECT']),
 ('contributions',ARRAY['SELECT']),('cycles',ARRAY['DELETE','INSERT','SELECT','UPDATE']),
 ('ledger_accounts',ARRAY['INSERT','SELECT']),('ledger_entries',ARRAY['INSERT','SELECT']),
 ('ledger_transactions',ARRAY['INSERT','SELECT']),('loan_installments',ARRAY['SELECT']),
 ('loans',ARRAY['DELETE','INSERT','SELECT','UPDATE']),('member_lifecycle_requests',ARRAY['SELECT']),
 ('memberships',ARRAY['DELETE','INSERT','SELECT','UPDATE']),('policies',ARRAY['DELETE','INSERT','SELECT','UPDATE']),
 ('quotas',ARRAY['SELECT']),('tenants',ARRAY['DELETE','INSERT','SELECT','UPDATE'])
 ) x(name,privs) LOOP
  SELECT c.* INTO STRICT rel FROM pg_class c WHERE c.oid=to_regclass('public.'||target.name);
  IF rel.relkind<>'r' OR pg_get_userbyid(rel.relowner)<>'frc_ai_owner' OR NOT rel.relrowsecurity OR NOT rel.relforcerowsecurity
  THEN RAISE EXCEPTION 'R105C258_RELATION:%',target.name; END IF;
  expected:=CASE WHEN undo THEN ARRAY[]::text[] ELSE target.privs END;
  SELECT coalesce(array_agg(a.privilege_type ORDER BY a.privilege_type),ARRAY[]::text[]) INTO actual
   FROM aclexplode(rel.relacl) a WHERE a.grantee=legacy;
  IF actual IS DISTINCT FROM expected OR EXISTS(SELECT 1 FROM aclexplode(rel.relacl) a
    WHERE a.grantee=legacy AND (a.grantor<>rel.relowner OR a.is_grantable))
  OR EXISTS(SELECT 1 FROM pg_attribute p CROSS JOIN LATERAL aclexplode(p.attacl) a
    WHERE p.attrelid=rel.oid AND p.attnum>0 AND NOT p.attisdropped AND a.grantee IN (0,app,legacy))
  OR EXISTS(SELECT 1 FROM aclexplode(rel.relacl) a WHERE a.grantee IN (0,app))
  THEN RAISE EXCEPTION 'R105C258_LEGACY_ACL:%',target.name; END IF;
  SELECT coalesce(array_agg(p ORDER BY p),ARRAY[]::text[]) INTO actual
   FROM unnest(ARRAY['SELECT','INSERT','UPDATE','DELETE','TRUNCATE','REFERENCES','TRIGGER']) p
   WHERE has_table_privilege(app,rel.oid,p);
  IF actual IS DISTINCT FROM expected THEN RAISE EXCEPTION 'R105C258_EFFECTIVE_ACL:%',target.name; END IF;
  IF undo THEN
   EXECUTE format('GRANT %s ON public.%I TO frcaixinha_app_role',array_to_string(target.privs,','),target.name);
  ELSE
   EXECUTE format('REVOKE %s ON public.%I FROM frcaixinha_app_role',array_to_string(target.privs,','),target.name);
  END IF;
  SELECT coalesce(array_agg(p ORDER BY p),ARRAY[]::text[]) INTO actual
   FROM unnest(ARRAY['SELECT','INSERT','UPDATE','DELETE','TRUNCATE','REFERENCES','TRIGGER']) p
   WHERE has_table_privilege(app,rel.oid,p);
  IF actual IS DISTINCT FROM (CASE WHEN undo THEN target.privs ELSE ARRAY[]::text[] END)
   OR (NOT undo AND has_any_column_privilege(app,rel.oid,'SELECT,INSERT,UPDATE,REFERENCES'))
  THEN RAISE EXCEPTION 'R105C258_EFFECTIVE_POSTSTATE:%',target.name; END IF;
 END LOOP;
 -- User identity: cut only the two legacy application grants, preserving auth/verifier roles.
 SELECT c.* INTO STRICT rel FROM pg_class c WHERE c.oid='public.users'::regclass;
 IF pg_get_userbyid(rel.relowner)<>'frc_ai_owner' OR NOT rel.relrowsecurity OR NOT rel.relforcerowsecurity
 OR EXISTS(SELECT 1 FROM aclexplode(rel.relacl) a WHERE a.grantee IN (0,app,legacy))
 OR EXISTS(SELECT 1 FROM unnest(ARRAY['SELECT','INSERT','UPDATE','DELETE','TRUNCATE','REFERENCES','TRIGGER']) p WHERE has_table_privilege(app,rel.oid,p))
 OR has_any_column_privilege(app,rel.oid,'INSERT,UPDATE,REFERENCES')
 OR EXISTS(SELECT 1 FROM pg_attribute p CROSS JOIN LATERAL aclexplode(p.attacl) a
   WHERE p.attrelid=rel.oid AND p.attnum>0 AND NOT p.attisdropped AND a.grantee IN (0,app,legacy)
   AND (a.grantee<>legacy OR a.grantor<>rel.relowner OR a.is_grantable OR a.privilege_type<>'SELECT'
        OR p.attname NOT IN ('id','full_name')))
 THEN RAISE EXCEPTION 'R105C258_USERS_ACL'; END IF;
 SELECT coalesce(array_agg(p.attname::text ORDER BY p.attname),ARRAY[]::text[]) INTO cols
 FROM pg_attribute p WHERE p.attrelid=rel.oid AND p.attnum>0 AND NOT p.attisdropped
 AND has_column_privilege(app,rel.oid,p.attnum,'SELECT');
 IF cols IS DISTINCT FROM (CASE WHEN undo THEN ARRAY[]::text[] ELSE ARRAY['full_name','id']::text[] END)
 THEN RAISE EXCEPTION 'R105C258_USERS_PRESTATE'; END IF;
 IF undo THEN GRANT SELECT(id,full_name) ON public.users TO frcaixinha_app_role;
 ELSE REVOKE SELECT(id,full_name) ON public.users FROM frcaixinha_app_role; END IF;
 SELECT coalesce(array_agg(p.attname::text ORDER BY p.attname),ARRAY[]::text[]) INTO cols
 FROM pg_attribute p WHERE p.attrelid=rel.oid AND p.attnum>0 AND NOT p.attisdropped
 AND has_column_privilege(app,rel.oid,p.attnum,'SELECT');
 IF cols IS DISTINCT FROM (CASE WHEN undo THEN ARRAY['full_name','id']::text[] ELSE ARRAY[]::text[] END)
 THEN RAISE EXCEPTION 'R105C258_USERS_POSTSTATE'; END IF;
 -- Definer-only read prerequisites from the rehearsed chain. No new INSERT grants.
 FOREACH col IN ARRAY ARRAY['fr_v23_admission','contributions','policies'] LOOP
  SELECT c.* INTO STRICT rel FROM pg_class c WHERE c.oid=to_regclass('public.'||col);
  IF pg_get_userbyid(rel.relowner)<>'frc_ai_owner' OR NOT rel.relrowsecurity OR NOT rel.relforcerowsecurity
   OR has_table_privilege(v23,rel.oid,'SELECT') IS DISTINCT FROM undo
   OR (SELECT count(*) FROM aclexplode(rel.relacl) a WHERE a.grantee=v23 AND a.privilege_type='SELECT'
       AND a.grantor=rel.relowner AND NOT a.is_grantable) <> (CASE WHEN undo THEN 1 ELSE 0 END)
  THEN RAISE EXCEPTION 'R105C258_OWNER_TABLE:%',col; END IF;
  IF undo THEN
   EXECUTE format('REVOKE SELECT ON public.%I FROM frc_ai_v23_owner',col);
   IF col='contributions' THEN
    EXECUTE 'GRANT SELECT (id,tenant_id,cycle_id,membership_id,competence,due_date,amount_due,amount_paid,payment_status,paid_at) ON public.contributions TO frc_ai_v23_owner';
   ELSIF col='fr_v23_admission' THEN
    EXECUTE 'GRANT SELECT (membership_id,cycle_id,acceptance_id,joined) ON public.fr_v23_admission TO frc_ai_v23_owner';
   END IF;
  ELSE
   EXECUTE format('GRANT SELECT ON public.%I TO frc_ai_v23_owner',col);
  END IF;
  IF has_table_privilege(v23,rel.oid,'SELECT') IS DISTINCT FROM (NOT undo)
  THEN RAISE EXCEPTION 'R105C258_OWNER_TABLE_POST:%',col; END IF;
 END LOOP;
 FOR target IN SELECT * FROM (VALUES
 ('loans',ARRAY['is_admin_loan','principal','monthly_rate','term_months','monthly_payment','last_payment','total_interest','created_at']::text[]),
 ('users',ARRAY['full_name']::text[])
 ) x(name,columns) LOOP
  SELECT c.* INTO STRICT rel FROM pg_class c WHERE c.oid=to_regclass('public.'||target.name);
  FOREACH col IN ARRAY target.columns LOOP
   IF has_column_privilege(v23,rel.oid,col,'SELECT') IS DISTINCT FROM undo
   OR (SELECT count(*) FROM pg_attribute p CROSS JOIN LATERAL aclexplode(p.attacl) a
       WHERE p.attrelid=rel.oid AND p.attname=col AND a.grantee=v23
       AND a.privilege_type='SELECT' AND a.grantor=rel.relowner AND NOT a.is_grantable)
       <> (CASE WHEN undo THEN 1 ELSE 0 END)
   THEN RAISE EXCEPTION 'R105C258_OWNER_COLUMN:%.%',target.name,col; END IF;
   IF undo THEN EXECUTE format('REVOKE SELECT (%I) ON public.%I FROM frc_ai_v23_owner',col,target.name);
   ELSE EXECUTE format('GRANT SELECT (%I) ON public.%I TO frc_ai_v23_owner',col,target.name); END IF;
   IF has_column_privilege(v23,rel.oid,col,'SELECT') IS DISTINCT FROM (NOT undo)
   THEN RAISE EXCEPTION 'R105C258_OWNER_COLUMN_POST:%.%',target.name,col; END IF;
  END LOOP;
 END LOOP;
 FOREACH col IN ARRAY ARRAY['policies','users'] LOOP
  SELECT c.* INTO STRICT rel FROM pg_class c WHERE c.oid=to_regclass('public.'||col);
  IF EXISTS(SELECT 1 FROM pg_policy p WHERE p.polrelid=rel.oid AND p.polname=policy_name) IS DISTINCT FROM undo
  OR (undo AND NOT EXISTS(SELECT 1 FROM pg_policy p WHERE p.polrelid=rel.oid AND p.polname=policy_name
       AND p.polcmd='r' AND p.polpermissive AND p.polroles=ARRAY[v23]
       AND pg_get_expr(p.polqual,p.polrelid)='true' AND p.polwithcheck IS NULL))
  OR EXISTS(SELECT 1 FROM pg_policy p WHERE p.polrelid=rel.oid AND p.polcmd IN ('r','*')
       AND NOT p.polpermissive AND (0=ANY(p.polroles) OR v23=ANY(p.polroles))
       AND coalesce(pg_get_expr(p.polqual,p.polrelid),'true') NOT IN ('true','(true)'))
  THEN RAISE EXCEPTION 'R105C258_OWNER_POLICY:%',col; END IF;
  IF undo THEN EXECUTE format('DROP POLICY %I ON public.%I',policy_name,col);
  ELSE EXECUTE format('CREATE POLICY %I ON public.%I FOR SELECT TO frc_ai_v23_owner USING (true)',policy_name,col); END IF;
 END LOOP;
 IF NOT undo AND EXISTS(
   SELECT 1 FROM pg_class c WHERE c.relnamespace='public'::regnamespace
   AND c.relname IN ('contract_acceptances','contract_documents','contributions','cycles',
   'fr_v23_admission','fr_v23_cycle_invite_revocations','fr_v23_cycle_invites','fr_v23_events',
   'fr_v23_expense_events','fr_v23_member_consent','fr_v23_policy','fr_v23_receipts',
   'fr_v23_reservation_events','ledger_accounts','ledger_entries','ledger_transactions',
   'loans','loan_installments','member_lifecycle_requests','memberships','pix_payment_intents',
   'sessions','tenants','users','policies','quotas')
   AND (EXISTS (SELECT 1 FROM unnest(ARRAY['SELECT','INSERT','UPDATE','DELETE','TRUNCATE','REFERENCES','TRIGGER']) p
       WHERE has_table_privilege(app,c.oid,p))
     OR has_any_column_privilege(app,c.oid,'SELECT,INSERT,UPDATE,REFERENCES'))
 ) THEN RAISE EXCEPTION 'R105C258_REMAINING_APP_ACL'; END IF;
 IF has_table_privilege(v23,'public.fr_v23_admission','INSERT')
 OR has_table_privilege(v23,'public.contributions','INSERT')
 OR has_function_privilege(app,'public.fr_v23_admit(text,uuid,uuid,uuid,date,integer)','EXECUTE')
 THEN RAISE EXCEPTION 'R105C258_ADMISSION_MUST_REMAIN_DISABLED'; END IF;
END $pilot$;
COMMIT;
