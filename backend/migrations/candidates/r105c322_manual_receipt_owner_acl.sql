-- R105C322 CANDIDATE_ONLY: owner ACL/RLS, no application EXECUTE, no financial DML.
-- DO_NOT_APPLY without separately authorized cut, backup/restore proof and catalog review.
BEGIN;
SET LOCAL search_path=pg_catalog,pg_temp;
SET LOCAL lock_timeout='5s';
SET LOCAL statement_timeout='60s';
DO $guard$
DECLARE f record; r record; expected record; v23 oid; app oid;
BEGIN
 IF current_database()<>'frcaixinha_aistudio_dev' OR session_user<>'frc_ai_owner'
 OR current_user<>'frc_ai_owner' OR current_setting('port')<>'5433'
 OR inet_server_addr() IS NOT NULL OR current_setting('server_version_num')::int NOT BETWEEN 180000 AND 189999
 THEN RAISE EXCEPTION 'R105C319_IDENTITY'; END IF;
 SELECT oid INTO STRICT v23 FROM pg_roles WHERE rolname='frc_ai_v23_owner'
 AND NOT rolcanlogin AND NOT rolsuper AND NOT rolbypassrls AND NOT rolcreaterole
 AND NOT rolcreatedb AND NOT rolreplication;
 SELECT oid INTO STRICT app FROM pg_roles WHERE rolname='frc_ai_app'
 AND rolcanlogin AND NOT rolsuper AND NOT rolbypassrls AND NOT rolcreaterole
 AND NOT rolcreatedb AND NOT rolreplication;
 IF EXISTS(SELECT 1 FROM pg_auth_members WHERE roleid=v23 OR member=v23)
 THEN RAISE EXCEPTION 'R105C319_CUSTODY'; END IF;
 FOR expected IN SELECT * FROM (VALUES ('public.fr_v23_actor(text,uuid,boolean)','a2e1b0e63ede8d93c15df7be99d6af9de397e665cb41325891b94a24bc383d61'),
('public.fr_v23_record(text,uuid,uuid,uuid,bigint,text,date,text,text)','16a535cd8758ed86a6fec502c085b55ac853527e49274e014d73f69363de52ac'),
('public.fr_v23_review(text,uuid,uuid,text,uuid,date,text)','a901383ca29dc09077b717dffa1c21494d8f818c7988c14936ea31f59ce23b69'),
('public.fr_v23_receipt(text,uuid,uuid)','3ef421b0a5da348805400a83d6fb8bf50c585fc5773d91644a7477987c55f386'),
('public.fr_v23_state(uuid)','77d8797cab4318078d7c2f5781274e0e13420080b4e279d85403aebf253e74d8')) x(sig,digest) LOOP
  SELECT p.* INTO STRICT f FROM pg_proc p WHERE p.oid=to_regprocedure(expected.sig);
  IF f.proowner<>v23 OR NOT f.prosecdef
  OR encode(sha256(convert_to(pg_get_functiondef(f.oid),'UTF8')),'hex')<>expected.digest
  OR has_function_privilege(app,f.oid,'EXECUTE') IS DISTINCT FROM (f.proname='fr_v23_receipt')
  OR EXISTS (SELECT 1 FROM aclexplode(coalesce(f.proacl,acldefault('f',f.proowner))) a WHERE a.grantee=0)
  THEN RAISE EXCEPTION 'R105C319_FUNCTION:%',expected.sig; END IF;
 END LOOP;
 FOR expected IN SELECT unnest(ARRAY['sessions','users','tenants','memberships','cycles','contributions','fr_v23_policy','fr_v23_admission','fr_v23_receipts','fr_v23_events','pix_payment_intents','ledger_accounts','ledger_transactions','ledger_entries']) AS name LOOP
  SELECT c.* INTO STRICT r FROM pg_class c WHERE c.oid=to_regclass('public.'||expected.name);
  IF r.relkind<>'r' OR pg_get_userbyid(r.relowner)<>'frc_ai_owner'
  OR NOT r.relrowsecurity OR NOT r.relforcerowsecurity
  OR has_table_privilege(app,r.oid,'INSERT,UPDATE,DELETE,TRUNCATE,TRIGGER')
  OR has_any_column_privilege(app,r.oid,'INSERT,UPDATE,REFERENCES')
  OR has_table_privilege(v23,r.oid,'DELETE,TRUNCATE,TRIGGER')
  OR (expected.name NOT IN ('fr_v23_receipts','fr_v23_events','ledger_accounts','ledger_transactions','ledger_entries')
      AND has_any_column_privilege(v23,r.oid,'INSERT'))
  OR (expected.name NOT IN ('sessions','users','tenants','memberships','contributions','ledger_accounts')
      AND has_any_column_privilege(v23,r.oid,'UPDATE'))
  THEN RAISE EXCEPTION 'R105C319_RELATION:%',expected.name; END IF;
 END LOOP;
END $guard$;
DO $read_fence$
DECLARE actual text[];
BEGIN
 SELECT coalesce(array_agg(sig ORDER BY sig),ARRAY[]::text[]) INTO actual
 FROM (SELECT p.proname||'('||replace(oidvectortypes(p.proargtypes),' ','')||')' AS sig
 FROM pg_proc p WHERE p.pronamespace='public'::regnamespace AND left(p.proname,7)='fr_v23_'
 AND has_function_privilege('frc_ai_app',p.oid,'EXECUTE')) s;
 IF actual IS DISTINCT FROM ARRAY(SELECT name FROM unnest(ARRAY['fr_v23_capital_days_scenario(text,uuid,uuid,uuid,date)','fr_v23_closing_basis(text,uuid,uuid,date)','fr_v23_contribution_position(text,uuid,uuid,uuid,date)','fr_v23_cycle_directory(text,uuid,integer)','fr_v23_cycle_summary(text,uuid,uuid)','fr_v23_dashboard(text,uuid)','fr_v23_exit_position(text,uuid,uuid,uuid)','fr_v23_expense_summary(text,uuid,uuid)','fr_v23_financial_integrity_preview(text,uuid,integer)','fr_v23_form_options(text,uuid,uuid,text,integer)','fr_v23_loan_directory(text,uuid)','fr_v23_member_cycle_preview(text,uuid,integer,uuid)','fr_v23_member_loan_simulation_inputs(text,uuid,uuid)','fr_v23_member_obligations(text,uuid,integer,uuid,uuid)','fr_v23_member_summary(text,uuid,uuid)','fr_v23_own_contracts(text,uuid)','fr_v23_quota_directory(text,uuid)','fr_v23_read_policy(text,uuid,uuid)','fr_v23_receipt(text,uuid,uuid)','fr_v23_reconciliation_position(text,uuid,uuid,uuid)','fr_v23_reserves(text,uuid,uuid)','fr_v23_workspace(text,uuid,uuid,integer)']::text[]) name ORDER BY name)
 THEN RAISE EXCEPTION 'R105C322_READ_EXECUTE_DRIFT'; END IF;
 IF NOT EXISTS(SELECT 1 FROM pg_proc p WHERE p.pronamespace='public'::regnamespace
 AND p.proname='rls_user_active_tenants')
 OR EXISTS(SELECT 1 FROM pg_proc p WHERE p.pronamespace='public'::regnamespace
 AND p.proname='rls_user_active_tenants' AND has_function_privilege('frc_ai_v23_owner',p.oid,'EXECUTE'))
 THEN RAISE EXCEPTION 'R105C322_LEGACY_HELPER'; END IF;
END $read_fence$;
LOCK TABLE public.contributions, public.fr_v23_events, public.fr_v23_receipts, public.ledger_accounts, public.ledger_entries, public.ledger_transactions IN ACCESS EXCLUSIVE MODE;
DO $guard$
DECLARE f record; r record; expected record; v23 oid; app oid;
BEGIN
 IF current_database()<>'frcaixinha_aistudio_dev' OR session_user<>'frc_ai_owner'
 OR current_user<>'frc_ai_owner' OR current_setting('port')<>'5433'
 OR inet_server_addr() IS NOT NULL OR current_setting('server_version_num')::int NOT BETWEEN 180000 AND 189999
 THEN RAISE EXCEPTION 'R105C319_IDENTITY'; END IF;
 SELECT oid INTO STRICT v23 FROM pg_roles WHERE rolname='frc_ai_v23_owner'
 AND NOT rolcanlogin AND NOT rolsuper AND NOT rolbypassrls AND NOT rolcreaterole
 AND NOT rolcreatedb AND NOT rolreplication;
 SELECT oid INTO STRICT app FROM pg_roles WHERE rolname='frc_ai_app'
 AND rolcanlogin AND NOT rolsuper AND NOT rolbypassrls AND NOT rolcreaterole
 AND NOT rolcreatedb AND NOT rolreplication;
 IF EXISTS(SELECT 1 FROM pg_auth_members WHERE roleid=v23 OR member=v23)
 THEN RAISE EXCEPTION 'R105C319_CUSTODY'; END IF;
 FOR expected IN SELECT * FROM (VALUES ('public.fr_v23_actor(text,uuid,boolean)','a2e1b0e63ede8d93c15df7be99d6af9de397e665cb41325891b94a24bc383d61'),
('public.fr_v23_record(text,uuid,uuid,uuid,bigint,text,date,text,text)','16a535cd8758ed86a6fec502c085b55ac853527e49274e014d73f69363de52ac'),
('public.fr_v23_review(text,uuid,uuid,text,uuid,date,text)','a901383ca29dc09077b717dffa1c21494d8f818c7988c14936ea31f59ce23b69'),
('public.fr_v23_receipt(text,uuid,uuid)','3ef421b0a5da348805400a83d6fb8bf50c585fc5773d91644a7477987c55f386'),
('public.fr_v23_state(uuid)','77d8797cab4318078d7c2f5781274e0e13420080b4e279d85403aebf253e74d8')) x(sig,digest) LOOP
  SELECT p.* INTO STRICT f FROM pg_proc p WHERE p.oid=to_regprocedure(expected.sig);
  IF f.proowner<>v23 OR NOT f.prosecdef
  OR encode(sha256(convert_to(pg_get_functiondef(f.oid),'UTF8')),'hex')<>expected.digest
  OR has_function_privilege(app,f.oid,'EXECUTE') IS DISTINCT FROM (f.proname='fr_v23_receipt')
  OR EXISTS (SELECT 1 FROM aclexplode(coalesce(f.proacl,acldefault('f',f.proowner))) a WHERE a.grantee=0)
  THEN RAISE EXCEPTION 'R105C319_FUNCTION:%',expected.sig; END IF;
 END LOOP;
 FOR expected IN SELECT unnest(ARRAY['sessions','users','tenants','memberships','cycles','contributions','fr_v23_policy','fr_v23_admission','fr_v23_receipts','fr_v23_events','pix_payment_intents','ledger_accounts','ledger_transactions','ledger_entries']) AS name LOOP
  SELECT c.* INTO STRICT r FROM pg_class c WHERE c.oid=to_regclass('public.'||expected.name);
  IF r.relkind<>'r' OR pg_get_userbyid(r.relowner)<>'frc_ai_owner'
  OR NOT r.relrowsecurity OR NOT r.relforcerowsecurity
  OR has_table_privilege(app,r.oid,'INSERT,UPDATE,DELETE,TRUNCATE,TRIGGER')
  OR has_any_column_privilege(app,r.oid,'INSERT,UPDATE,REFERENCES')
  OR has_table_privilege(v23,r.oid,'DELETE,TRUNCATE,TRIGGER')
  OR (expected.name NOT IN ('fr_v23_receipts','fr_v23_events','ledger_accounts','ledger_transactions','ledger_entries')
      AND has_any_column_privilege(v23,r.oid,'INSERT'))
  OR (expected.name NOT IN ('sessions','users','tenants','memberships','contributions','ledger_accounts')
      AND has_any_column_privilege(v23,r.oid,'UPDATE'))
  THEN RAISE EXCEPTION 'R105C319_RELATION:%',expected.name; END IF;
 END LOOP;
END $guard$;
DO $read_fence$
DECLARE actual text[];
BEGIN
 SELECT coalesce(array_agg(sig ORDER BY sig),ARRAY[]::text[]) INTO actual
 FROM (SELECT p.proname||'('||replace(oidvectortypes(p.proargtypes),' ','')||')' AS sig
 FROM pg_proc p WHERE p.pronamespace='public'::regnamespace AND left(p.proname,7)='fr_v23_'
 AND has_function_privilege('frc_ai_app',p.oid,'EXECUTE')) s;
 IF actual IS DISTINCT FROM ARRAY(SELECT name FROM unnest(ARRAY['fr_v23_capital_days_scenario(text,uuid,uuid,uuid,date)','fr_v23_closing_basis(text,uuid,uuid,date)','fr_v23_contribution_position(text,uuid,uuid,uuid,date)','fr_v23_cycle_directory(text,uuid,integer)','fr_v23_cycle_summary(text,uuid,uuid)','fr_v23_dashboard(text,uuid)','fr_v23_exit_position(text,uuid,uuid,uuid)','fr_v23_expense_summary(text,uuid,uuid)','fr_v23_financial_integrity_preview(text,uuid,integer)','fr_v23_form_options(text,uuid,uuid,text,integer)','fr_v23_loan_directory(text,uuid)','fr_v23_member_cycle_preview(text,uuid,integer,uuid)','fr_v23_member_loan_simulation_inputs(text,uuid,uuid)','fr_v23_member_obligations(text,uuid,integer,uuid,uuid)','fr_v23_member_summary(text,uuid,uuid)','fr_v23_own_contracts(text,uuid)','fr_v23_quota_directory(text,uuid)','fr_v23_read_policy(text,uuid,uuid)','fr_v23_receipt(text,uuid,uuid)','fr_v23_reconciliation_position(text,uuid,uuid,uuid)','fr_v23_reserves(text,uuid,uuid)','fr_v23_workspace(text,uuid,uuid,integer)']::text[]) name ORDER BY name)
 THEN RAISE EXCEPTION 'R105C322_READ_EXECUTE_DRIFT'; END IF;
 IF NOT EXISTS(SELECT 1 FROM pg_proc p WHERE p.pronamespace='public'::regnamespace
 AND p.proname='rls_user_active_tenants')
 OR EXISTS(SELECT 1 FROM pg_proc p WHERE p.pronamespace='public'::regnamespace
 AND p.proname='rls_user_active_tenants' AND has_function_privilege('frc_ai_v23_owner',p.oid,'EXECUTE'))
 THEN RAISE EXCEPTION 'R105C322_LEGACY_HELPER'; END IF;
END $read_fence$;
DO $profile$
DECLARE target record; rel oid; actual text[]; n integer;
BEGIN
 FOR target IN SELECT * FROM (VALUES ('fr_v23_receipts','INSERT',ARRAY['tenant_id','cycle_id','contribution_id','request_id','actor','cents','method','occurred','reference','evidence']::text[]),
('fr_v23_events','INSERT',ARRAY['receipt_id','tenant_id','request_id','actor','action','occurred','evidence','ledger_id']::text[]),
('ledger_accounts','INSERT',ARRAY['tenant_id','cycle_id','cycle_account_kind','account_code','account_name','account_type','balance_cents']::text[]),
('ledger_transactions','INSERT',ARRAY['tenant_id','cycle_id','transaction_date','description','reference_id']::text[]),
('ledger_entries','INSERT',ARRAY['tenant_id','transaction_id','account_id','entry_type','amount_cents']::text[]),
('contributions','UPDATE',ARRAY['amount_paid','payment_status','due_status','paid_at']::text[]),
('ledger_accounts','UPDATE',ARRAY['balance_cents']::text[])) x(tbl,cmd,cols) LOOP
  rel := to_regclass('public.'||target.tbl);
  IF has_table_privilege('frc_ai_v23_owner',rel,target.cmd)
  THEN RAISE EXCEPTION 'R105C319_TABLE_GRANT:%:%',target.tbl,target.cmd; END IF;
  SELECT coalesce(array_agg(a.attname::text ORDER BY a.attname),ARRAY[]::text[]) INTO actual
  FROM pg_attribute a WHERE a.attrelid=rel AND a.attnum>0 AND NOT a.attisdropped
    AND has_column_privilege('frc_ai_v23_owner',rel,a.attnum,target.cmd);
  IF actual IS DISTINCT FROM ARRAY(SELECT c FROM unnest(CASE WHEN false THEN target.cols ELSE ARRAY[]::text[] END) c ORDER BY c)
  THEN RAISE EXCEPTION 'R105C319_COLUMN_GRANT:%:%',target.tbl,target.cmd; END IF;
 END LOOP;
 FOR target IN SELECT * FROM (VALUES ('fr_v23_receipts','r105c319_manual_insert_allow','INSERT',true),
('fr_v23_receipts','r105c319_manual_insert_limit','INSERT',false),
('fr_v23_events','r105c319_manual_insert_allow','INSERT',true),
('fr_v23_events','r105c319_manual_insert_limit','INSERT',false),
('ledger_accounts','r105c319_manual_insert_allow','INSERT',true),
('ledger_accounts','r105c319_manual_insert_limit','INSERT',false),
('ledger_transactions','r105c319_manual_insert_allow','INSERT',true),
('ledger_transactions','r105c319_manual_insert_limit','INSERT',false),
('ledger_entries','r105c319_manual_insert_allow','INSERT',true),
('ledger_entries','r105c319_manual_insert_limit','INSERT',false),
('contributions','r105c319_manual_update_allow','UPDATE',true),
('contributions','r105c319_manual_update_limit','UPDATE',false),
('ledger_accounts','r105c319_manual_update_allow','UPDATE',true),
('ledger_accounts','r105c319_manual_update_limit','UPDATE',false)) x(tbl,policy,cmd,permissive) LOOP
  SELECT count(*) INTO n FROM pg_policies WHERE schemaname='public' AND tablename=target.tbl
    AND policyname=target.policy;
  IF n <> (CASE WHEN false THEN 1 ELSE 0 END)
  THEN RAISE EXCEPTION 'R105C319_POLICY_STATE:%:%',target.tbl,target.policy; END IF;
  IF false AND NOT EXISTS(SELECT 1 FROM pg_policies WHERE schemaname='public'
    AND tablename=target.tbl AND policyname=target.policy AND cmd=target.cmd
    AND roles=ARRAY['frc_ai_v23_owner']::name[] AND permissive=CASE WHEN target.permissive THEN 'PERMISSIVE' ELSE 'RESTRICTIVE' END)
  THEN RAISE EXCEPTION 'R105C319_POLICY_PROFILE:%:%',target.tbl,target.policy; END IF;
 END LOOP;
END $profile$;
DO $explicit_acl$
DECLARE t record; r record; actual text[];
BEGIN
 FOR t IN SELECT * FROM (VALUES ('fr_v23_receipts','INSERT',ARRAY['tenant_id','cycle_id','contribution_id','request_id','actor','cents','method','occurred','reference','evidence']::text[]),
('fr_v23_events','INSERT',ARRAY['receipt_id','tenant_id','request_id','actor','action','occurred','evidence','ledger_id']::text[]),
('ledger_accounts','INSERT',ARRAY['tenant_id','cycle_id','cycle_account_kind','account_code','account_name','account_type','balance_cents']::text[]),
('ledger_transactions','INSERT',ARRAY['tenant_id','cycle_id','transaction_date','description','reference_id']::text[]),
('ledger_entries','INSERT',ARRAY['tenant_id','transaction_id','account_id','entry_type','amount_cents']::text[]),
('contributions','UPDATE',ARRAY['amount_paid','payment_status','due_status','paid_at']::text[]),
('ledger_accounts','UPDATE',ARRAY['balance_cents']::text[])) x(tbl,cmd,cols) LOOP
  SELECT oid,relowner INTO STRICT r FROM pg_class WHERE oid=to_regclass('public.'||t.tbl);
  IF EXISTS(SELECT 1 FROM pg_attribute a CROSS JOIN LATERAL aclexplode(a.attacl) acl
    WHERE a.attrelid=r.oid AND acl.grantee='frc_ai_v23_owner'::regrole AND acl.privilege_type=t.cmd
    AND (acl.grantor<>r.relowner OR acl.is_grantable))
  THEN RAISE EXCEPTION 'R105C322_GRANTOR_OR_OPTION:%:%',t.tbl,t.cmd; END IF;
  SELECT coalesce(array_agg(a.attname::text ORDER BY a.attname),ARRAY[]::text[]) INTO actual
    FROM pg_attribute a CROSS JOIN LATERAL aclexplode(a.attacl) acl
    WHERE a.attrelid=r.oid AND a.attnum>0 AND NOT a.attisdropped
    AND acl.grantee='frc_ai_v23_owner'::regrole AND acl.privilege_type=t.cmd;
  IF actual IS DISTINCT FROM ARRAY(SELECT c FROM unnest(
    CASE WHEN false THEN t.cols ELSE ARRAY[]::text[] END) c ORDER BY c)
  THEN RAISE EXCEPTION 'R105C322_EXPLICIT_ACL:%:%',t.tbl,t.cmd; END IF;
 END LOOP;
END $explicit_acl$;
CREATE POLICY r105c319_manual_insert_allow ON public.fr_v23_receipts AS PERMISSIVE FOR INSERT TO frc_ai_v23_owner WITH CHECK (true);
CREATE POLICY r105c319_manual_insert_limit ON public.fr_v23_receipts AS RESTRICTIVE FOR INSERT TO frc_ai_v23_owner WITH CHECK (EXISTS (SELECT 1 FROM public.cycles cy JOIN public.fr_v23_policy p ON p.cycle_id=cy.id WHERE cy.id=fr_v23_receipts.cycle_id AND cy.tenant_id=fr_v23_receipts.tenant_id AND cy.status='ABERTO' AND p.mode IN ('MANUAL','HYBRID')) AND EXISTS (SELECT 1 FROM public.contributions co WHERE co.id=fr_v23_receipts.contribution_id AND co.tenant_id=fr_v23_receipts.tenant_id AND co.cycle_id=fr_v23_receipts.cycle_id));
GRANT INSERT (tenant_id,cycle_id,contribution_id,request_id,actor,cents,method,occurred,reference,evidence) ON public.fr_v23_receipts TO frc_ai_v23_owner;
CREATE POLICY r105c319_manual_insert_allow ON public.fr_v23_events AS PERMISSIVE FOR INSERT TO frc_ai_v23_owner WITH CHECK (true);
CREATE POLICY r105c319_manual_insert_limit ON public.fr_v23_events AS RESTRICTIVE FOR INSERT TO frc_ai_v23_owner WITH CHECK (EXISTS (SELECT 1 FROM public.fr_v23_receipts r WHERE r.id=fr_v23_events.receipt_id AND r.tenant_id=fr_v23_events.tenant_id));
GRANT INSERT (receipt_id,tenant_id,request_id,actor,action,occurred,evidence,ledger_id) ON public.fr_v23_events TO frc_ai_v23_owner;
CREATE POLICY r105c319_manual_insert_allow ON public.ledger_accounts AS PERMISSIVE FOR INSERT TO frc_ai_v23_owner WITH CHECK (true);
CREATE POLICY r105c319_manual_insert_limit ON public.ledger_accounts AS RESTRICTIVE FOR INSERT TO frc_ai_v23_owner WITH CHECK (EXISTS (SELECT 1 FROM public.cycles cy JOIN public.fr_v23_policy p ON p.cycle_id=cy.id WHERE cy.id=ledger_accounts.cycle_id AND cy.tenant_id=ledger_accounts.tenant_id AND cy.status='ABERTO' AND p.mode IN ('MANUAL','HYBRID')) AND ((ledger_accounts.cycle_account_kind='MANUAL_DOCUMENTED' AND ledger_accounts.account_type='ASSET') OR (ledger_accounts.cycle_account_kind='MEMBER_CAPITAL' AND ledger_accounts.account_type='EQUITY')));
GRANT INSERT (tenant_id,cycle_id,cycle_account_kind,account_code,account_name,account_type,balance_cents) ON public.ledger_accounts TO frc_ai_v23_owner;
CREATE POLICY r105c319_manual_insert_allow ON public.ledger_transactions AS PERMISSIVE FOR INSERT TO frc_ai_v23_owner WITH CHECK (true);
CREATE POLICY r105c319_manual_insert_limit ON public.ledger_transactions AS RESTRICTIVE FOR INSERT TO frc_ai_v23_owner WITH CHECK (EXISTS (SELECT 1 FROM public.cycles cy JOIN public.fr_v23_policy p ON p.cycle_id=cy.id WHERE cy.id=ledger_transactions.cycle_id AND cy.tenant_id=ledger_transactions.tenant_id AND cy.status='ABERTO' AND p.mode IN ('MANUAL','HYBRID')) AND ledger_transactions.reference_id LIKE 'V23:%');
GRANT INSERT (tenant_id,cycle_id,transaction_date,description,reference_id) ON public.ledger_transactions TO frc_ai_v23_owner;
CREATE POLICY r105c319_manual_insert_allow ON public.ledger_entries AS PERMISSIVE FOR INSERT TO frc_ai_v23_owner WITH CHECK (true);
CREATE POLICY r105c319_manual_insert_limit ON public.ledger_entries AS RESTRICTIVE FOR INSERT TO frc_ai_v23_owner WITH CHECK (EXISTS (SELECT 1 FROM public.ledger_transactions tx JOIN public.ledger_accounts a ON a.id=ledger_entries.account_id AND a.tenant_id=tx.tenant_id AND a.cycle_id=tx.cycle_id WHERE tx.id=ledger_entries.transaction_id AND tx.tenant_id=ledger_entries.tenant_id AND tx.reference_id LIKE 'V23:%' AND a.cycle_account_kind IN ('MANUAL_DOCUMENTED','MEMBER_CAPITAL')));
GRANT INSERT (tenant_id,transaction_id,account_id,entry_type,amount_cents) ON public.ledger_entries TO frc_ai_v23_owner;
CREATE POLICY r105c319_manual_update_allow ON public.contributions AS PERMISSIVE FOR UPDATE TO frc_ai_v23_owner USING (true) WITH CHECK (true);
CREATE POLICY r105c319_manual_update_limit ON public.contributions AS RESTRICTIVE FOR UPDATE TO frc_ai_v23_owner USING (EXISTS (SELECT 1 FROM public.cycles cy JOIN public.fr_v23_policy p ON p.cycle_id=cy.id WHERE cy.id=contributions.cycle_id AND cy.tenant_id=contributions.tenant_id AND cy.status='ABERTO' AND p.mode IN ('MANUAL','HYBRID'))) WITH CHECK (EXISTS (SELECT 1 FROM public.cycles cy JOIN public.fr_v23_policy p ON p.cycle_id=cy.id WHERE cy.id=contributions.cycle_id AND cy.tenant_id=contributions.tenant_id AND cy.status='ABERTO' AND p.mode IN ('MANUAL','HYBRID')));
GRANT UPDATE (amount_paid,payment_status,due_status,paid_at) ON public.contributions TO frc_ai_v23_owner;
CREATE POLICY r105c319_manual_update_allow ON public.ledger_accounts AS PERMISSIVE FOR UPDATE TO frc_ai_v23_owner USING (true) WITH CHECK (true);
CREATE POLICY r105c319_manual_update_limit ON public.ledger_accounts AS RESTRICTIVE FOR UPDATE TO frc_ai_v23_owner USING (EXISTS (SELECT 1 FROM public.cycles cy JOIN public.fr_v23_policy p ON p.cycle_id=cy.id WHERE cy.id=ledger_accounts.cycle_id AND cy.tenant_id=ledger_accounts.tenant_id AND cy.status='ABERTO' AND p.mode IN ('MANUAL','HYBRID')) AND ((ledger_accounts.cycle_account_kind='MANUAL_DOCUMENTED' AND ledger_accounts.account_type='ASSET') OR (ledger_accounts.cycle_account_kind='MEMBER_CAPITAL' AND ledger_accounts.account_type='EQUITY'))) WITH CHECK (EXISTS (SELECT 1 FROM public.cycles cy JOIN public.fr_v23_policy p ON p.cycle_id=cy.id WHERE cy.id=ledger_accounts.cycle_id AND cy.tenant_id=ledger_accounts.tenant_id AND cy.status='ABERTO' AND p.mode IN ('MANUAL','HYBRID')) AND ((ledger_accounts.cycle_account_kind='MANUAL_DOCUMENTED' AND ledger_accounts.account_type='ASSET') OR (ledger_accounts.cycle_account_kind='MEMBER_CAPITAL' AND ledger_accounts.account_type='EQUITY')));
GRANT UPDATE (balance_cents) ON public.ledger_accounts TO frc_ai_v23_owner;
DO $profile$
DECLARE target record; rel oid; actual text[]; n integer;
BEGIN
 FOR target IN SELECT * FROM (VALUES ('fr_v23_receipts','INSERT',ARRAY['tenant_id','cycle_id','contribution_id','request_id','actor','cents','method','occurred','reference','evidence']::text[]),
('fr_v23_events','INSERT',ARRAY['receipt_id','tenant_id','request_id','actor','action','occurred','evidence','ledger_id']::text[]),
('ledger_accounts','INSERT',ARRAY['tenant_id','cycle_id','cycle_account_kind','account_code','account_name','account_type','balance_cents']::text[]),
('ledger_transactions','INSERT',ARRAY['tenant_id','cycle_id','transaction_date','description','reference_id']::text[]),
('ledger_entries','INSERT',ARRAY['tenant_id','transaction_id','account_id','entry_type','amount_cents']::text[]),
('contributions','UPDATE',ARRAY['amount_paid','payment_status','due_status','paid_at']::text[]),
('ledger_accounts','UPDATE',ARRAY['balance_cents']::text[])) x(tbl,cmd,cols) LOOP
  rel := to_regclass('public.'||target.tbl);
  IF has_table_privilege('frc_ai_v23_owner',rel,target.cmd)
  THEN RAISE EXCEPTION 'R105C319_TABLE_GRANT:%:%',target.tbl,target.cmd; END IF;
  SELECT coalesce(array_agg(a.attname::text ORDER BY a.attname),ARRAY[]::text[]) INTO actual
  FROM pg_attribute a WHERE a.attrelid=rel AND a.attnum>0 AND NOT a.attisdropped
    AND has_column_privilege('frc_ai_v23_owner',rel,a.attnum,target.cmd);
  IF actual IS DISTINCT FROM ARRAY(SELECT c FROM unnest(CASE WHEN true THEN target.cols ELSE ARRAY[]::text[] END) c ORDER BY c)
  THEN RAISE EXCEPTION 'R105C319_COLUMN_GRANT:%:%',target.tbl,target.cmd; END IF;
 END LOOP;
 FOR target IN SELECT * FROM (VALUES ('fr_v23_receipts','r105c319_manual_insert_allow','INSERT',true),
('fr_v23_receipts','r105c319_manual_insert_limit','INSERT',false),
('fr_v23_events','r105c319_manual_insert_allow','INSERT',true),
('fr_v23_events','r105c319_manual_insert_limit','INSERT',false),
('ledger_accounts','r105c319_manual_insert_allow','INSERT',true),
('ledger_accounts','r105c319_manual_insert_limit','INSERT',false),
('ledger_transactions','r105c319_manual_insert_allow','INSERT',true),
('ledger_transactions','r105c319_manual_insert_limit','INSERT',false),
('ledger_entries','r105c319_manual_insert_allow','INSERT',true),
('ledger_entries','r105c319_manual_insert_limit','INSERT',false),
('contributions','r105c319_manual_update_allow','UPDATE',true),
('contributions','r105c319_manual_update_limit','UPDATE',false),
('ledger_accounts','r105c319_manual_update_allow','UPDATE',true),
('ledger_accounts','r105c319_manual_update_limit','UPDATE',false)) x(tbl,policy,cmd,permissive) LOOP
  SELECT count(*) INTO n FROM pg_policies WHERE schemaname='public' AND tablename=target.tbl
    AND policyname=target.policy;
  IF n <> (CASE WHEN true THEN 1 ELSE 0 END)
  THEN RAISE EXCEPTION 'R105C319_POLICY_STATE:%:%',target.tbl,target.policy; END IF;
  IF true AND NOT EXISTS(SELECT 1 FROM pg_policies WHERE schemaname='public'
    AND tablename=target.tbl AND policyname=target.policy AND cmd=target.cmd
    AND roles=ARRAY['frc_ai_v23_owner']::name[] AND permissive=CASE WHEN target.permissive THEN 'PERMISSIVE' ELSE 'RESTRICTIVE' END)
  THEN RAISE EXCEPTION 'R105C319_POLICY_PROFILE:%:%',target.tbl,target.policy; END IF;
 END LOOP;
END $profile$;
DO $explicit_acl$
DECLARE t record; r record; actual text[];
BEGIN
 FOR t IN SELECT * FROM (VALUES ('fr_v23_receipts','INSERT',ARRAY['tenant_id','cycle_id','contribution_id','request_id','actor','cents','method','occurred','reference','evidence']::text[]),
('fr_v23_events','INSERT',ARRAY['receipt_id','tenant_id','request_id','actor','action','occurred','evidence','ledger_id']::text[]),
('ledger_accounts','INSERT',ARRAY['tenant_id','cycle_id','cycle_account_kind','account_code','account_name','account_type','balance_cents']::text[]),
('ledger_transactions','INSERT',ARRAY['tenant_id','cycle_id','transaction_date','description','reference_id']::text[]),
('ledger_entries','INSERT',ARRAY['tenant_id','transaction_id','account_id','entry_type','amount_cents']::text[]),
('contributions','UPDATE',ARRAY['amount_paid','payment_status','due_status','paid_at']::text[]),
('ledger_accounts','UPDATE',ARRAY['balance_cents']::text[])) x(tbl,cmd,cols) LOOP
  SELECT oid,relowner INTO STRICT r FROM pg_class WHERE oid=to_regclass('public.'||t.tbl);
  IF EXISTS(SELECT 1 FROM pg_attribute a CROSS JOIN LATERAL aclexplode(a.attacl) acl
    WHERE a.attrelid=r.oid AND acl.grantee='frc_ai_v23_owner'::regrole AND acl.privilege_type=t.cmd
    AND (acl.grantor<>r.relowner OR acl.is_grantable))
  THEN RAISE EXCEPTION 'R105C322_GRANTOR_OR_OPTION:%:%',t.tbl,t.cmd; END IF;
  SELECT coalesce(array_agg(a.attname::text ORDER BY a.attname),ARRAY[]::text[]) INTO actual
    FROM pg_attribute a CROSS JOIN LATERAL aclexplode(a.attacl) acl
    WHERE a.attrelid=r.oid AND a.attnum>0 AND NOT a.attisdropped
    AND acl.grantee='frc_ai_v23_owner'::regrole AND acl.privilege_type=t.cmd;
  IF actual IS DISTINCT FROM ARRAY(SELECT c FROM unnest(
    CASE WHEN true THEN t.cols ELSE ARRAY[]::text[] END) c ORDER BY c)
  THEN RAISE EXCEPTION 'R105C322_EXPLICIT_ACL:%:%',t.tbl,t.cmd; END IF;
 END LOOP;
END $explicit_acl$;
CREATE POLICY r105c322_verify_insert_allow ON public.fr_v23_receipts AS PERMISSIVE FOR INSERT TO frc_ai_v23_owner WITH CHECK (true);
CREATE POLICY r105c322_verify_insert_limit ON public.fr_v23_receipts AS RESTRICTIVE FOR INSERT TO frc_ai_v23_owner WITH CHECK (EXISTS (SELECT 1 FROM public.cycles cy JOIN public.fr_v23_policy p ON p.cycle_id=cy.id WHERE cy.id=fr_v23_receipts.cycle_id AND cy.tenant_id=fr_v23_receipts.tenant_id AND cy.status='ABERTO' AND p.mode IN ('MANUAL','HYBRID')) AND EXISTS (SELECT 1 FROM public.contributions co WHERE co.id=fr_v23_receipts.contribution_id AND co.tenant_id=fr_v23_receipts.tenant_id AND co.cycle_id=fr_v23_receipts.cycle_id));
CREATE POLICY r105c322_verify_insert_allow ON public.fr_v23_events AS PERMISSIVE FOR INSERT TO frc_ai_v23_owner WITH CHECK (true);
CREATE POLICY r105c322_verify_insert_limit ON public.fr_v23_events AS RESTRICTIVE FOR INSERT TO frc_ai_v23_owner WITH CHECK (EXISTS (SELECT 1 FROM public.fr_v23_receipts r WHERE r.id=fr_v23_events.receipt_id AND r.tenant_id=fr_v23_events.tenant_id));
CREATE POLICY r105c322_verify_insert_allow ON public.ledger_accounts AS PERMISSIVE FOR INSERT TO frc_ai_v23_owner WITH CHECK (true);
CREATE POLICY r105c322_verify_insert_limit ON public.ledger_accounts AS RESTRICTIVE FOR INSERT TO frc_ai_v23_owner WITH CHECK (EXISTS (SELECT 1 FROM public.cycles cy JOIN public.fr_v23_policy p ON p.cycle_id=cy.id WHERE cy.id=ledger_accounts.cycle_id AND cy.tenant_id=ledger_accounts.tenant_id AND cy.status='ABERTO' AND p.mode IN ('MANUAL','HYBRID')) AND ((ledger_accounts.cycle_account_kind='MANUAL_DOCUMENTED' AND ledger_accounts.account_type='ASSET') OR (ledger_accounts.cycle_account_kind='MEMBER_CAPITAL' AND ledger_accounts.account_type='EQUITY')));
CREATE POLICY r105c322_verify_insert_allow ON public.ledger_transactions AS PERMISSIVE FOR INSERT TO frc_ai_v23_owner WITH CHECK (true);
CREATE POLICY r105c322_verify_insert_limit ON public.ledger_transactions AS RESTRICTIVE FOR INSERT TO frc_ai_v23_owner WITH CHECK (EXISTS (SELECT 1 FROM public.cycles cy JOIN public.fr_v23_policy p ON p.cycle_id=cy.id WHERE cy.id=ledger_transactions.cycle_id AND cy.tenant_id=ledger_transactions.tenant_id AND cy.status='ABERTO' AND p.mode IN ('MANUAL','HYBRID')) AND ledger_transactions.reference_id LIKE 'V23:%');
CREATE POLICY r105c322_verify_insert_allow ON public.ledger_entries AS PERMISSIVE FOR INSERT TO frc_ai_v23_owner WITH CHECK (true);
CREATE POLICY r105c322_verify_insert_limit ON public.ledger_entries AS RESTRICTIVE FOR INSERT TO frc_ai_v23_owner WITH CHECK (EXISTS (SELECT 1 FROM public.ledger_transactions tx JOIN public.ledger_accounts a ON a.id=ledger_entries.account_id AND a.tenant_id=tx.tenant_id AND a.cycle_id=tx.cycle_id WHERE tx.id=ledger_entries.transaction_id AND tx.tenant_id=ledger_entries.tenant_id AND tx.reference_id LIKE 'V23:%' AND a.cycle_account_kind IN ('MANUAL_DOCUMENTED','MEMBER_CAPITAL')));
CREATE POLICY r105c322_verify_update_allow ON public.contributions AS PERMISSIVE FOR UPDATE TO frc_ai_v23_owner USING (true) WITH CHECK (true);
CREATE POLICY r105c322_verify_update_limit ON public.contributions AS RESTRICTIVE FOR UPDATE TO frc_ai_v23_owner USING (EXISTS (SELECT 1 FROM public.cycles cy JOIN public.fr_v23_policy p ON p.cycle_id=cy.id WHERE cy.id=contributions.cycle_id AND cy.tenant_id=contributions.tenant_id AND cy.status='ABERTO' AND p.mode IN ('MANUAL','HYBRID'))) WITH CHECK (EXISTS (SELECT 1 FROM public.cycles cy JOIN public.fr_v23_policy p ON p.cycle_id=cy.id WHERE cy.id=contributions.cycle_id AND cy.tenant_id=contributions.tenant_id AND cy.status='ABERTO' AND p.mode IN ('MANUAL','HYBRID')));
CREATE POLICY r105c322_verify_update_allow ON public.ledger_accounts AS PERMISSIVE FOR UPDATE TO frc_ai_v23_owner USING (true) WITH CHECK (true);
CREATE POLICY r105c322_verify_update_limit ON public.ledger_accounts AS RESTRICTIVE FOR UPDATE TO frc_ai_v23_owner USING (EXISTS (SELECT 1 FROM public.cycles cy JOIN public.fr_v23_policy p ON p.cycle_id=cy.id WHERE cy.id=ledger_accounts.cycle_id AND cy.tenant_id=ledger_accounts.tenant_id AND cy.status='ABERTO' AND p.mode IN ('MANUAL','HYBRID')) AND ((ledger_accounts.cycle_account_kind='MANUAL_DOCUMENTED' AND ledger_accounts.account_type='ASSET') OR (ledger_accounts.cycle_account_kind='MEMBER_CAPITAL' AND ledger_accounts.account_type='EQUITY'))) WITH CHECK (EXISTS (SELECT 1 FROM public.cycles cy JOIN public.fr_v23_policy p ON p.cycle_id=cy.id WHERE cy.id=ledger_accounts.cycle_id AND cy.tenant_id=ledger_accounts.tenant_id AND cy.status='ABERTO' AND p.mode IN ('MANUAL','HYBRID')) AND ((ledger_accounts.cycle_account_kind='MANUAL_DOCUMENTED' AND ledger_accounts.account_type='ASSET') OR (ledger_accounts.cycle_account_kind='MEMBER_CAPITAL' AND ledger_accounts.account_type='EQUITY')));
DO $expressions$
DECLARE t record; actual record; expected record; rel oid;
BEGIN
 FOR t IN SELECT * FROM (VALUES ('fr_v23_receipts','r105c319_manual_insert_allow','r105c322_verify_insert_allow'),
('fr_v23_receipts','r105c319_manual_insert_limit','r105c322_verify_insert_limit'),
('fr_v23_events','r105c319_manual_insert_allow','r105c322_verify_insert_allow'),
('fr_v23_events','r105c319_manual_insert_limit','r105c322_verify_insert_limit'),
('ledger_accounts','r105c319_manual_insert_allow','r105c322_verify_insert_allow'),
('ledger_accounts','r105c319_manual_insert_limit','r105c322_verify_insert_limit'),
('ledger_transactions','r105c319_manual_insert_allow','r105c322_verify_insert_allow'),
('ledger_transactions','r105c319_manual_insert_limit','r105c322_verify_insert_limit'),
('ledger_entries','r105c319_manual_insert_allow','r105c322_verify_insert_allow'),
('ledger_entries','r105c319_manual_insert_limit','r105c322_verify_insert_limit'),
('contributions','r105c319_manual_update_allow','r105c322_verify_update_allow'),
('contributions','r105c319_manual_update_limit','r105c322_verify_update_limit'),
('ledger_accounts','r105c319_manual_update_allow','r105c322_verify_update_allow'),
('ledger_accounts','r105c319_manual_update_limit','r105c322_verify_update_limit')) x(tbl,actual_name,expected_name) LOOP
  rel := to_regclass('public.'||t.tbl);
  SELECT polcmd,polpermissive,polroles,pg_get_expr(polqual,polrelid) AS qual,
     pg_get_expr(polwithcheck,polrelid) AS chk INTO STRICT actual
     FROM pg_policy WHERE polrelid=rel AND polname=t.actual_name;
  SELECT polcmd,polpermissive,polroles,pg_get_expr(polqual,polrelid) AS qual,
     pg_get_expr(polwithcheck,polrelid) AS chk INTO STRICT expected
     FROM pg_policy WHERE polrelid=rel AND polname=t.expected_name;
  IF (actual.polcmd,actual.polpermissive,actual.polroles,actual.qual,actual.chk)
     IS DISTINCT FROM (expected.polcmd,expected.polpermissive,expected.polroles,expected.qual,expected.chk)
  THEN RAISE EXCEPTION 'R105C322_POLICY_EXPRESSION:%:%',t.tbl,t.actual_name; END IF;
 END LOOP;
END $expressions$;
DROP POLICY r105c322_verify_insert_allow ON public.fr_v23_receipts;
DROP POLICY r105c322_verify_insert_limit ON public.fr_v23_receipts;
DROP POLICY r105c322_verify_insert_allow ON public.fr_v23_events;
DROP POLICY r105c322_verify_insert_limit ON public.fr_v23_events;
DROP POLICY r105c322_verify_insert_allow ON public.ledger_accounts;
DROP POLICY r105c322_verify_insert_limit ON public.ledger_accounts;
DROP POLICY r105c322_verify_insert_allow ON public.ledger_transactions;
DROP POLICY r105c322_verify_insert_limit ON public.ledger_transactions;
DROP POLICY r105c322_verify_insert_allow ON public.ledger_entries;
DROP POLICY r105c322_verify_insert_limit ON public.ledger_entries;
DROP POLICY r105c322_verify_update_allow ON public.contributions;
DROP POLICY r105c322_verify_update_limit ON public.contributions;
DROP POLICY r105c322_verify_update_allow ON public.ledger_accounts;
DROP POLICY r105c322_verify_update_limit ON public.ledger_accounts;
DO $guard$
DECLARE f record; r record; expected record; v23 oid; app oid;
BEGIN
 IF current_database()<>'frcaixinha_aistudio_dev' OR session_user<>'frc_ai_owner'
 OR current_user<>'frc_ai_owner' OR current_setting('port')<>'5433'
 OR inet_server_addr() IS NOT NULL OR current_setting('server_version_num')::int NOT BETWEEN 180000 AND 189999
 THEN RAISE EXCEPTION 'R105C319_IDENTITY'; END IF;
 SELECT oid INTO STRICT v23 FROM pg_roles WHERE rolname='frc_ai_v23_owner'
 AND NOT rolcanlogin AND NOT rolsuper AND NOT rolbypassrls AND NOT rolcreaterole
 AND NOT rolcreatedb AND NOT rolreplication;
 SELECT oid INTO STRICT app FROM pg_roles WHERE rolname='frc_ai_app'
 AND rolcanlogin AND NOT rolsuper AND NOT rolbypassrls AND NOT rolcreaterole
 AND NOT rolcreatedb AND NOT rolreplication;
 IF EXISTS(SELECT 1 FROM pg_auth_members WHERE roleid=v23 OR member=v23)
 THEN RAISE EXCEPTION 'R105C319_CUSTODY'; END IF;
 FOR expected IN SELECT * FROM (VALUES ('public.fr_v23_actor(text,uuid,boolean)','a2e1b0e63ede8d93c15df7be99d6af9de397e665cb41325891b94a24bc383d61'),
('public.fr_v23_record(text,uuid,uuid,uuid,bigint,text,date,text,text)','16a535cd8758ed86a6fec502c085b55ac853527e49274e014d73f69363de52ac'),
('public.fr_v23_review(text,uuid,uuid,text,uuid,date,text)','a901383ca29dc09077b717dffa1c21494d8f818c7988c14936ea31f59ce23b69'),
('public.fr_v23_receipt(text,uuid,uuid)','3ef421b0a5da348805400a83d6fb8bf50c585fc5773d91644a7477987c55f386'),
('public.fr_v23_state(uuid)','77d8797cab4318078d7c2f5781274e0e13420080b4e279d85403aebf253e74d8')) x(sig,digest) LOOP
  SELECT p.* INTO STRICT f FROM pg_proc p WHERE p.oid=to_regprocedure(expected.sig);
  IF f.proowner<>v23 OR NOT f.prosecdef
  OR encode(sha256(convert_to(pg_get_functiondef(f.oid),'UTF8')),'hex')<>expected.digest
  OR has_function_privilege(app,f.oid,'EXECUTE') IS DISTINCT FROM (f.proname='fr_v23_receipt')
  OR EXISTS (SELECT 1 FROM aclexplode(coalesce(f.proacl,acldefault('f',f.proowner))) a WHERE a.grantee=0)
  THEN RAISE EXCEPTION 'R105C319_FUNCTION:%',expected.sig; END IF;
 END LOOP;
 FOR expected IN SELECT unnest(ARRAY['sessions','users','tenants','memberships','cycles','contributions','fr_v23_policy','fr_v23_admission','fr_v23_receipts','fr_v23_events','pix_payment_intents','ledger_accounts','ledger_transactions','ledger_entries']) AS name LOOP
  SELECT c.* INTO STRICT r FROM pg_class c WHERE c.oid=to_regclass('public.'||expected.name);
  IF r.relkind<>'r' OR pg_get_userbyid(r.relowner)<>'frc_ai_owner'
  OR NOT r.relrowsecurity OR NOT r.relforcerowsecurity
  OR has_table_privilege(app,r.oid,'INSERT,UPDATE,DELETE,TRUNCATE,TRIGGER')
  OR has_any_column_privilege(app,r.oid,'INSERT,UPDATE,REFERENCES')
  OR has_table_privilege(v23,r.oid,'DELETE,TRUNCATE,TRIGGER')
  OR (expected.name NOT IN ('fr_v23_receipts','fr_v23_events','ledger_accounts','ledger_transactions','ledger_entries')
      AND has_any_column_privilege(v23,r.oid,'INSERT'))
  OR (expected.name NOT IN ('sessions','users','tenants','memberships','contributions','ledger_accounts')
      AND has_any_column_privilege(v23,r.oid,'UPDATE'))
  THEN RAISE EXCEPTION 'R105C319_RELATION:%',expected.name; END IF;
 END LOOP;
END $guard$;
DO $read_fence$
DECLARE actual text[];
BEGIN
 SELECT coalesce(array_agg(sig ORDER BY sig),ARRAY[]::text[]) INTO actual
 FROM (SELECT p.proname||'('||replace(oidvectortypes(p.proargtypes),' ','')||')' AS sig
 FROM pg_proc p WHERE p.pronamespace='public'::regnamespace AND left(p.proname,7)='fr_v23_'
 AND has_function_privilege('frc_ai_app',p.oid,'EXECUTE')) s;
 IF actual IS DISTINCT FROM ARRAY(SELECT name FROM unnest(ARRAY['fr_v23_capital_days_scenario(text,uuid,uuid,uuid,date)','fr_v23_closing_basis(text,uuid,uuid,date)','fr_v23_contribution_position(text,uuid,uuid,uuid,date)','fr_v23_cycle_directory(text,uuid,integer)','fr_v23_cycle_summary(text,uuid,uuid)','fr_v23_dashboard(text,uuid)','fr_v23_exit_position(text,uuid,uuid,uuid)','fr_v23_expense_summary(text,uuid,uuid)','fr_v23_financial_integrity_preview(text,uuid,integer)','fr_v23_form_options(text,uuid,uuid,text,integer)','fr_v23_loan_directory(text,uuid)','fr_v23_member_cycle_preview(text,uuid,integer,uuid)','fr_v23_member_loan_simulation_inputs(text,uuid,uuid)','fr_v23_member_obligations(text,uuid,integer,uuid,uuid)','fr_v23_member_summary(text,uuid,uuid)','fr_v23_own_contracts(text,uuid)','fr_v23_quota_directory(text,uuid)','fr_v23_read_policy(text,uuid,uuid)','fr_v23_receipt(text,uuid,uuid)','fr_v23_reconciliation_position(text,uuid,uuid,uuid)','fr_v23_reserves(text,uuid,uuid)','fr_v23_workspace(text,uuid,uuid,integer)']::text[]) name ORDER BY name)
 THEN RAISE EXCEPTION 'R105C322_READ_EXECUTE_DRIFT'; END IF;
 IF NOT EXISTS(SELECT 1 FROM pg_proc p WHERE p.pronamespace='public'::regnamespace
 AND p.proname='rls_user_active_tenants')
 OR EXISTS(SELECT 1 FROM pg_proc p WHERE p.pronamespace='public'::regnamespace
 AND p.proname='rls_user_active_tenants' AND has_function_privilege('frc_ai_v23_owner',p.oid,'EXECUTE'))
 THEN RAISE EXCEPTION 'R105C322_LEGACY_HELPER'; END IF;
END $read_fence$;
COMMIT;
