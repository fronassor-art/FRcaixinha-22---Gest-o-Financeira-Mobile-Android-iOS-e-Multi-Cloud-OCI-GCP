-- M18-A4/A5: candidate rehearsal ONLY in the existing disposable PG18 CI.
-- NOT a migration, NOT an OCI/Termux apply file. No real users or payments.
\set ON_ERROR_STOP on
SELECT CASE WHEN current_database()='frcaixinha_ci'
 AND inet_server_port()=5432 AND inet_server_addr() IS NOT NULL
 AND session_user='postgres' AND current_user='postgres'
 AND current_setting('server_version_num')::int BETWEEN 180000 AND 189999
 AND current_setting('frfinance.m18_a45_ci',true)='DISPOSABLE_ONLY'
 THEN 'true' ELSE 'false' END AS disposable
\gset
\if :disposable
\else
\echo 'M18_A45_BLOCKED_NOT_DISPOSABLE'
\quit 2
\endif
BEGIN;
-- Existing owners and grants only: no new login or grant.
DO $guard$
DECLARE own name; issuer name;
BEGIN
 SELECT pg_get_userbyid(relowner) INTO STRICT own
 FROM pg_class WHERE oid='public.credentials'::regclass;
 SELECT pg_get_userbyid(proowner) INTO STRICT issuer
 FROM pg_proc WHERE oid='public.auth_issue_pending_session(uuid,text,text)'::regprocedure;
 IF own<>issuer OR EXISTS (SELECT 1 FROM pg_policy WHERE polrelid='public.credentials'::regclass)
 OR EXISTS (SELECT 1 FROM pg_class WHERE oid='public.credentials'::regclass AND (relrowsecurity OR relforcerowsecurity))
 OR EXISTS (SELECT 1 FROM unnest(ARRAY['frcaixinha_app_role','frcaixinha_auth_role','frcaixinha_verifier_role',
 'frc_ai_app','frc_ai_auth','frcaixinha_pg18_app','frcaixinha_pg18_auth','frcaixinha_pg18_verifier']) r
 WHERE pg_has_role(r,own,'MEMBER'))
 THEN RAISE EXCEPTION 'M18_A5 unexpected owner or existing policy'; END IF;
END $guard$;

-- Trigger invokes the canonical initializer under its existing definer.
-- Runtime logins do not need direct access to either ledger function.
REVOKE EXECUTE ON FUNCTION public.ensure_tenant_canonical_ledger_accounts(uuid),
 public.trg_tenant_create_default_ledger_accounts()
 FROM PUBLIC,frcaixinha_app_role,frcaixinha_auth_role,frcaixinha_verifier_role,
 frc_ai_app,frc_ai_auth,frcaixinha_pg18_app,frcaixinha_pg18_auth,frcaixinha_pg18_verifier;
-- Helpers remain executable by the existing app group for legacy RLS policies.
-- This is ACL narrowing only; it is NOT a fix for GUC spoofing/direct app calls.
REVOKE EXECUTE ON FUNCTION public.rls_is_master(uuid),public.rls_is_tenant_admin(uuid,uuid),
 public.rls_user_active_tenants(uuid),public.rls_user_membership_ids(uuid,uuid)
 FROM PUBLIC,frcaixinha_auth_role,frcaixinha_verifier_role,frc_ai_auth,
 frcaixinha_pg18_auth,frcaixinha_pg18_verifier;
ALTER TABLE public.credentials ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.credentials FORCE ROW LEVEL SECURITY;
CREATE POLICY m18_credentials_verifier_select ON public.credentials
 FOR SELECT TO frcaixinha_verifier_role USING (true);
-- The pre-existing owner/definer already has owner privileges. Preserve
-- SELECT FOR SHARE in SQL026 and operator provisioning/rotation, without
-- granting any ACL to an application login. In CI owner is postgres;
-- actual OCI owner attributes and the non-bypass path require separate proof.
DO $owner_policy$
DECLARE own name;
BEGIN
 SELECT pg_get_userbyid(relowner) INTO STRICT own FROM pg_class
 WHERE oid='public.credentials'::regclass;
 EXECUTE format('CREATE POLICY m18_credentials_existing_owner ON public.credentials FOR ALL TO %I USING (true) WITH CHECK (true)',own);
END $owner_policy$;
DO $assert$
DECLARE f text; r text; expected boolean;
BEGIN
 FOREACH f IN ARRAY ARRAY['public.ensure_tenant_canonical_ledger_accounts(uuid)',
 'public.trg_tenant_create_default_ledger_accounts()','public.rls_is_master(uuid)',
 'public.rls_is_tenant_admin(uuid,uuid)','public.rls_user_active_tenants(uuid)',
 'public.rls_user_membership_ids(uuid,uuid)'] LOOP
  IF EXISTS (SELECT 1 FROM pg_proc p CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
  WHERE p.oid=f::regprocedure AND a.grantee=0 AND a.privilege_type='EXECUTE') THEN
   RAISE EXCEPTION 'M18_A4 PUBLIC EXECUTE remains';
  END IF;
  FOREACH r IN ARRAY ARRAY['frcaixinha_app_role','frcaixinha_auth_role','frcaixinha_verifier_role',
   'frc_ai_app','frc_ai_auth','frcaixinha_pg18_app','frcaixinha_pg18_auth','frcaixinha_pg18_verifier'] LOOP
   expected := f LIKE 'public.rls_%' AND r IN ('frcaixinha_app_role','frc_ai_app','frcaixinha_pg18_app');
   IF has_function_privilege(r,f,'EXECUTE') IS DISTINCT FROM expected THEN
    RAISE EXCEPTION 'M18_A4 effective ACL mismatch for % %',r,f;
   END IF;
  END LOOP;
 END LOOP;
 IF NOT EXISTS (SELECT 1 FROM pg_class WHERE oid='public.credentials'::regclass AND relrowsecurity AND relforcerowsecurity)
 OR (SELECT count(*) FROM pg_policy WHERE polrelid='public.credentials'::regclass)<>2
 THEN RAISE EXCEPTION 'M18_A5 missing FORCE RLS'; END IF;
 FOREACH r IN ARRAY ARRAY['frc_ai_app','frc_ai_auth','frcaixinha_pg18_app','frcaixinha_pg18_auth','frcaixinha_pg18_verifier'] LOOP
  IF has_any_column_privilege(r,'public.credentials','INSERT,UPDATE,REFERENCES')
  OR has_table_privilege(r,'public.credentials','DELETE,TRUNCATE,TRIGGER')
  OR has_table_privilege(r,'public.credentials','SELECT')
  OR (r<>'frcaixinha_pg18_verifier' AND has_any_column_privilege(r,'public.credentials','SELECT'))
  THEN RAISE EXCEPTION 'M18_A5 excessive credential ACL %',r; END IF;
 END LOOP;
 IF NOT has_column_privilege('frcaixinha_pg18_verifier','public.credentials','user_id','SELECT')
 OR NOT has_column_privilege('frcaixinha_pg18_verifier','public.credentials','password_hash','SELECT')
 OR EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid='public.credentials'::regclass AND a.attnum>0 AND NOT a.attisdropped
 AND a.attname NOT IN ('user_id','password_hash')
 AND has_column_privilege('frcaixinha_pg18_verifier',a.attrelid,a.attnum,'SELECT'))
 THEN RAISE EXCEPTION 'M18_A5 verifier projection mismatch'; END IF;
END $assert$;
-- Commit ONLY to disposable CI service so separate real CI connections
-- and existing concurrent proof/rotation tests exercise the narrowed ACL.
COMMIT;

BEGIN;
INSERT INTO public.users(id,email,full_name,cpf,phone) VALUES
 ('a1800000-0000-4000-8000-000000000001','m18-a@example.invalid','CI A','18000000000001','00000000000'),
 ('a1800000-0000-4000-8000-000000000002','m18-b@example.invalid','CI B','18000000000002','00000000000');
INSERT INTO public.credentials(user_id,password_hash) VALUES
 ('a1800000-0000-4000-8000-000000000001','synthetic-a'),
 ('a1800000-0000-4000-8000-000000000002','synthetic-b');
INSERT INTO public.tenants(id,display_name,contracting_party_id,admin_user_id) VALUES
 ('b1800000-0000-4000-8000-000000000001','CI A','m18-a','a1800000-0000-4000-8000-000000000001'),
 ('b1800000-0000-4000-8000-000000000002','CI B','m18-b','a1800000-0000-4000-8000-000000000002');
INSERT INTO public.memberships(tenant_id,user_id,role) VALUES
 ('b1800000-0000-4000-8000-000000000001','a1800000-0000-4000-8000-000000000001','TENANT_ADMIN'),
 ('b1800000-0000-4000-8000-000000000002','a1800000-0000-4000-8000-000000000002','TENANT_ADMIN');
-- Owner repair is idempotent; tenant trigger ran for both fixtures.
SELECT public.ensure_tenant_canonical_ledger_accounts('b1800000-0000-4000-8000-000000000001');
DO $ledger$
BEGIN
 IF (SELECT count(*) FROM public.ledger_accounts WHERE tenant_id='b1800000-0000-4000-8000-000000000001')<>5
 OR (SELECT count(*) FROM public.ledger_accounts WHERE tenant_id='b1800000-0000-4000-8000-000000000002')<>5
 THEN RAISE EXCEPTION 'M18_A4 canonical ledger trigger or replay failed'; END IF;
END $ledger$;
SET LOCAL ROLE frcaixinha_pg18_app;
SELECT set_config('app.current_user_id','a1800000-0000-4000-8000-000000000001',true);
SELECT set_config('app.current_tenant_id','b1800000-0000-4000-8000-000000000001',true);
SELECT set_config('app.current_role','TENANT_ADMIN',true);
DO $app$
BEGIN
 IF (SELECT count(*) FROM public.ledger_accounts WHERE tenant_id='b1800000-0000-4000-8000-000000000001')<>5
 OR EXISTS (SELECT 1 FROM public.ledger_accounts WHERE tenant_id='b1800000-0000-4000-8000-000000000002')
 THEN RAISE EXCEPTION 'M18_A4 ordinary RLS path broken'; END IF;
 BEGIN
  PERFORM public.ensure_tenant_canonical_ledger_accounts('b1800000-0000-4000-8000-000000000002');
  RAISE EXCEPTION 'M18_A4 direct ledger call allowed';
 EXCEPTION WHEN insufficient_privilege THEN NULL; END;
 BEGIN
  PERFORM password_hash FROM public.credentials;
  RAISE EXCEPTION 'M18_A5 app credential read allowed';
 EXCEPTION WHEN insufficient_privilege THEN NULL; END;
END $app$;
RESET ROLE;
SET LOCAL ROLE frcaixinha_pg18_auth;
DO $auth$
BEGIN
 BEGIN
  PERFORM password_hash FROM public.credentials;
  RAISE EXCEPTION 'M18_A5 auth credential read allowed';
 EXCEPTION WHEN insufficient_privilege THEN NULL; END;
 BEGIN
  PERFORM public.rls_is_master('a1800000-0000-4000-8000-000000000001');
  RAISE EXCEPTION 'M18_A4 auth helper call allowed';
 EXCEPTION WHEN insufficient_privilege THEN NULL; END;
END $auth$;
RESET ROLE;
SET LOCAL ROLE frcaixinha_pg18_verifier;
DO $verifier$
BEGIN
 IF (SELECT count(user_id) FROM public.credentials WHERE user_id IN
 ('a1800000-0000-4000-8000-000000000001','a1800000-0000-4000-8000-000000000002'))<>2
 THEN RAISE EXCEPTION 'M18_A5 verifier lookup broken'; END IF;
 IF NOT EXISTS (SELECT 1 FROM public.credentials WHERE user_id='a1800000-0000-4000-8000-000000000001' AND password_hash='synthetic-a')
 THEN RAISE EXCEPTION 'M18_A5 verifier hash lookup broken'; END IF;
 BEGIN
  UPDATE public.credentials SET password_hash='invalid' WHERE user_id='a1800000-0000-4000-8000-000000000001';
  RAISE EXCEPTION 'M18_A5 verifier write allowed';
 EXCEPTION WHEN insufficient_privilege THEN NULL; END;
END $verifier$;
RESET ROLE;
ROLLBACK;
\echo 'M18_A4_A5_DISPOSABLE_ACL_RLS_FIXTURES=PASS'
