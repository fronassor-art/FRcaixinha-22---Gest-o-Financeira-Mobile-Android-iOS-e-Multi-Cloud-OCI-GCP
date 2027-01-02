-- R105C231: authenticated projections for the two existing read previews.
-- New operational candidate; does not alter legacy ACLs or existing CI-only guards.
BEGIN;
SET LOCAL search_path=pg_catalog,pg_temp;
SET LOCAL lock_timeout='5s';
SET LOCAL statement_timeout='60s';
DO $guard$
DECLARE v23_name text; app_name text;
BEGIN
 IF current_setting('server_version_num')::integer NOT BETWEEN 180000 AND 189999
 THEN RAISE EXCEPTION 'R105C231_PG18_REQUIRED'; END IF;
 IF current_database()='frcaixinha_ci' AND session_user='postgres' AND current_user='postgres'
   AND current_setting('frfinance.m41320_ci',true)='DISPOSABLE_ONLY'
 THEN v23_name:='frcaixinha_pg18_v23_owner_ci'; app_name:='frcaixinha_pg18_app';
 ELSIF current_database()='frcaixinha_aistudio_dev' AND session_user='frc_ai_owner'
   AND current_user='frc_ai_owner' AND current_setting('port')::integer=5433
   AND current_setting('frfinance.m41320_ci',true) IS NULL
   AND pg_catalog.inet_server_addr() IS NULL
 THEN v23_name:='frc_ai_v23_owner'; app_name:='frc_ai_app';
 ELSE RAISE EXCEPTION 'R105C231_IDENTITY_BOUNDARY'; END IF;
 IF pg_catalog.to_regprocedure('public.fr_v23_member_cycle_preview(text,uuid,integer,uuid)') IS NOT NULL
 OR pg_catalog.to_regprocedure('public.fr_v23_financial_integrity_preview(text,uuid,integer)') IS NOT NULL
 THEN RAISE EXCEPTION 'R105C231_ALREADY_INSTALLED'; END IF;
 IF EXISTS (SELECT 1 FROM (VALUES
   ('sessions'),('tenants'),('cycles'),('memberships'),('contributions'),('policies'),
   ('ledger_accounts'),('ledger_transactions'),('ledger_entries')) q(rel)
   LEFT JOIN pg_catalog.pg_class c ON c.oid=pg_catalog.to_regclass('public.'||q.rel)
   WHERE c.oid IS NULL OR NOT c.relrowsecurity OR NOT c.relforcerowsecurity
      OR pg_catalog.pg_get_userbyid(c.relowner)<>CASE WHEN current_database()='frcaixinha_ci' THEN 'postgres' ELSE 'frc_ai_owner' END)
 THEN RAISE EXCEPTION 'R105C231_RELATION_RLS_CUSTODY'; END IF;
 IF NOT EXISTS(SELECT 1 FROM pg_catalog.pg_roles WHERE rolname=v23_name AND NOT rolsuper AND NOT rolbypassrls)
 OR NOT EXISTS(SELECT 1 FROM pg_catalog.pg_roles WHERE rolname=app_name AND rolcanlogin AND NOT rolsuper AND NOT rolbypassrls)
 THEN RAISE EXCEPTION 'R105C231_ROLE_CUSTODY'; END IF;
 -- Require the attested definer column reads and the already-reconciled API cut
 -- for precisely these consumers. This candidate never changes table ACLs.
 IF EXISTS (SELECT 1 FROM (VALUES
   ('sessions','active_role'),('sessions','token_hash'),('sessions','active_tenant_id'),('sessions','user_id'),('sessions','revoked_at'),('sessions','expires_at'),
   ('tenants','id'),('tenants','is_owner_box'),
   ('cycles','id'),('cycles','tenant_id'),('cycles','year'),('cycles','start_date'),('cycles','end_date'),('cycles','status'),
   ('memberships','id'),('memberships','tenant_id'),('memberships','user_id'),('memberships','role'),('memberships','status'),
   ('contributions','id'),('contributions','tenant_id'),('contributions','cycle_id'),('contributions','membership_id'),('contributions','competence'),('contributions','due_date'),('contributions','amount_due'),('contributions','amount_paid'),('contributions','payment_status'),('contributions','paid_at'),
   ('policies','id'),('policies','tenant_id'),('policies','cycle_id'),('policies','version'),('policies','admin_pct'),('policies','member_pct'),('policies','contribution_per_quota'),('policies','status'),
   ('ledger_accounts','id'),('ledger_accounts','tenant_id'),('ledger_accounts','account_code'),
   ('ledger_transactions','id'),('ledger_transactions','tenant_id'),('ledger_transactions','reference_id'),('ledger_transactions','transaction_date'),
   ('ledger_entries','id'),('ledger_entries','tenant_id'),('ledger_entries','transaction_id'),('ledger_entries','account_id'),('ledger_entries','entry_type'),('ledger_entries','amount_cents')
 ) q(rel,col)
 LEFT JOIN pg_catalog.pg_class c ON c.oid=pg_catalog.to_regclass('public.'||q.rel)
 LEFT JOIN pg_catalog.pg_attribute a ON a.attrelid=c.oid AND a.attname=q.col AND a.attnum>0 AND NOT a.attisdropped
 WHERE c.oid IS NULL OR a.attnum IS NULL
    OR NOT pg_catalog.has_column_privilege(v23_name,c.oid,a.attnum,'SELECT')
    OR pg_catalog.has_table_privilege(app_name,c.oid,'SELECT')
    OR pg_catalog.has_any_column_privilege(app_name,c.oid,'SELECT')
    OR NOT EXISTS(SELECT 1 FROM pg_catalog.pg_policy p
       WHERE p.polrelid=c.oid AND p.polcmd IN ('r','*') AND p.polpermissive
         AND (SELECT oid FROM pg_catalog.pg_roles WHERE rolname=v23_name)=ANY(p.polroles)
         AND coalesce(pg_catalog.pg_get_expr(p.polqual,p.polrelid),'true') IN ('true','(true)'))
    OR EXISTS(SELECT 1 FROM pg_catalog.pg_policy p
       WHERE p.polrelid=c.oid AND p.polcmd IN ('r','*') AND NOT p.polpermissive
         AND (0=ANY(p.polroles) OR (SELECT oid FROM pg_catalog.pg_roles WHERE rolname=v23_name)=ANY(p.polroles))
         AND coalesce(pg_catalog.pg_get_expr(p.polqual,p.polrelid),'true') NOT IN ('true','(true)'))
 ) THEN RAISE EXCEPTION 'R105C231_COLUMN_ACL_OR_RLS_PRESTATE'; END IF;
END $guard$;

CREATE FUNCTION public.fr_v23_member_cycle_preview(p_token text,p_tenant uuid,p_year integer,p_member uuid)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE a uuid; r text; c public.cycles%ROWTYPE; m public.memberships%ROWTYPE; n bigint; result jsonb;
BEGIN
 a:=public.fr_v23_actor(p_token,p_tenant,false);
 SELECT s.active_role INTO r FROM public.sessions s
 WHERE s.token_hash=encode(public.digest(p_token,'sha256'),'hex') AND s.active_tenant_id=p_tenant
   AND s.user_id=a AND s.revoked_at IS NULL AND s.expires_at>clock_timestamp();
 IF r NOT IN ('TENANT_ADMIN','TENANT_MEMBER') OR p_year IS NULL OR p_year NOT BETWEEN 2020 AND 2100
 THEN RAISE EXCEPTION 'denied' USING ERRCODE='42501'; END IF;
 SELECT count(*) INTO n FROM public.cycles x WHERE x.tenant_id=p_tenant AND x.year=p_year;
 IF n=0 THEN RETURN jsonb_build_object('error','CYCLE_NOT_FOUND'); END IF;
 IF n<>1 THEN RAISE EXCEPTION 'ambiguous cycle' USING ERRCODE='22023'; END IF;
 SELECT x.* INTO STRICT c FROM public.cycles x WHERE x.tenant_id=p_tenant AND x.year=p_year;
 IF c.start_date IS NULL OR c.end_date IS NULL OR extract(year FROM c.start_date)::integer<>p_year OR c.end_date<c.start_date
 THEN RAISE EXCEPTION 'invalid cycle window' USING ERRCODE='22023'; END IF;
 SELECT count(*) INTO n FROM public.memberships x WHERE x.tenant_id=p_tenant AND x.role='TENANT_MEMBER'
   AND ((r='TENANT_MEMBER' AND p_member IS NULL AND x.user_id=a AND x.status='ATIVA')
     OR (r='TENANT_ADMIN' AND p_member IS NOT NULL AND x.id=p_member));
 IF n=0 THEN RETURN jsonb_build_object('error','MEMBER_NOT_FOUND'); END IF;
 IF n<>1 THEN RAISE EXCEPTION 'ambiguous membership' USING ERRCODE='22023'; END IF;
 SELECT x.* INTO STRICT m FROM public.memberships x WHERE x.tenant_id=p_tenant AND x.role='TENANT_MEMBER'
   AND ((r='TENANT_MEMBER' AND p_member IS NULL AND x.user_id=a AND x.status='ATIVA')
     OR (r='TENANT_ADMIN' AND p_member IS NOT NULL AND x.id=p_member));
 SELECT coalesce(jsonb_agg(jsonb_build_object('id',x.id,'competence',x.competence,'due_date',x.due_date,
   'amount_due',x.amount_due::text,'amount_paid',x.amount_paid::text,'payment_status',x.payment_status,'paid_at',x.paid_at)
   ORDER BY x.competence,x.id),'[]'::jsonb),count(*) INTO result,n
 FROM (SELECT q.* FROM public.contributions q WHERE q.tenant_id=p_tenant AND q.cycle_id=c.id AND q.membership_id=m.id
       ORDER BY q.competence,q.id LIMIT 121) x;
 IF n>120 THEN RAISE EXCEPTION 'preview ceiling' USING ERRCODE='22023'; END IF;
 RETURN jsonb_build_object('source','POSTGRESQL_RLS','tenant_id',p_tenant,'user_id',a,'role',r,
  'cycle',jsonb_build_object('id',c.id,'year',c.year,'start_date',c.start_date,'end_date',c.end_date,
    'owner_box',(SELECT t.is_owner_box FROM public.tenants t WHERE t.id=p_tenant)),
  'membership',jsonb_build_object('id',m.id,'tenant_id',m.tenant_id,'user_id',m.user_id,'role',m.role,'status',m.status),
  'contributions',result);
END $$;

CREATE FUNCTION public.fr_v23_financial_integrity_preview(p_token text,p_tenant uuid,p_year integer)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE a uuid; r text; c public.cycles%ROWTYPE; n bigint; members_json jsonb; contrib_json jsonb;
 policy_json jsonb; accounts_json jsonb; ledger_json jsonb;
BEGIN
 a:=public.fr_v23_actor(p_token,p_tenant,false);
 SELECT s.active_role INTO r FROM public.sessions s WHERE s.token_hash=encode(public.digest(p_token,'sha256'),'hex')
  AND s.active_tenant_id=p_tenant AND s.user_id=a AND s.revoked_at IS NULL AND s.expires_at>clock_timestamp();
 IF r<>'TENANT_ADMIN' OR p_year IS NULL OR p_year NOT BETWEEN 2020 AND 2100
 THEN RAISE EXCEPTION 'denied' USING ERRCODE='42501'; END IF;
 SELECT count(*) INTO n FROM public.cycles x WHERE x.tenant_id=p_tenant AND x.year=p_year;
 IF n=0 THEN RETURN jsonb_build_object('error','CYCLE_NOT_FOUND'); END IF;
 IF n<>1 THEN RAISE EXCEPTION 'ambiguous cycle' USING ERRCODE='22023'; END IF;
 SELECT x.* INTO STRICT c FROM public.cycles x WHERE x.tenant_id=p_tenant AND x.year=p_year;
 IF c.start_date IS NULL OR c.end_date IS NULL OR extract(year FROM c.start_date)::integer<>p_year OR c.end_date<c.start_date
 THEN RAISE EXCEPTION 'invalid cycle window' USING ERRCODE='22023'; END IF;
 SELECT count(*) INTO n FROM public.memberships x WHERE x.tenant_id=p_tenant;
 IF n>500 THEN RAISE EXCEPTION 'preview ceiling' USING ERRCODE='22023'; END IF;
 SELECT coalesce(jsonb_agg(jsonb_build_object('id',x.id,'tenant_id',x.tenant_id,'user_id',x.user_id,'role',x.role,'status',x.status) ORDER BY x.id),'[]'::jsonb)
 INTO members_json FROM public.memberships x WHERE x.tenant_id=p_tenant;
 SELECT count(*) INTO n FROM public.contributions x WHERE x.tenant_id=p_tenant AND x.cycle_id=c.id;
 IF n>500 THEN RAISE EXCEPTION 'preview ceiling' USING ERRCODE='22023'; END IF;
 SELECT coalesce(jsonb_agg(jsonb_build_object('id',x.id,'tenant_id',x.tenant_id,'cycle_id',x.cycle_id,'membership_id',x.membership_id,
  'competence',x.competence,'amount_due',x.amount_due::text,'amount_paid',x.amount_paid::text,'payment_status',x.payment_status) ORDER BY x.id),'[]'::jsonb)
 INTO contrib_json FROM public.contributions x WHERE x.tenant_id=p_tenant AND x.cycle_id=c.id;
 SELECT count(*) INTO n FROM public.policies x WHERE x.tenant_id=p_tenant AND x.cycle_id=c.id;
 IF n>500 THEN RAISE EXCEPTION 'preview ceiling' USING ERRCODE='22023'; END IF;
 SELECT coalesce(jsonb_agg(jsonb_build_object('id',x.id,'tenant_id',x.tenant_id,'cycle_id',x.cycle_id,'version',x.version,
  'admin_pct',x.admin_pct::text,'member_pct',x.member_pct::text,'contribution_per_quota',x.contribution_per_quota::text,'status',x.status) ORDER BY x.version),'[]'::jsonb)
 INTO policy_json FROM public.policies x WHERE x.tenant_id=p_tenant AND x.cycle_id=c.id;
 SELECT coalesce(jsonb_agg(x.account_code ORDER BY x.account_code),'[]'::jsonb) INTO accounts_json
 FROM (SELECT account_code FROM public.ledger_accounts WHERE tenant_id=p_tenant ORDER BY account_code LIMIT 501) x;
 SELECT count(*) INTO n FROM public.ledger_transactions x WHERE x.tenant_id=p_tenant
  AND (x.transaction_date AT TIME ZONE 'America/Belem')::date BETWEEN c.start_date AND c.end_date;
 IF n>500 THEN RAISE EXCEPTION 'preview ceiling' USING ERRCODE='22023'; END IF;
 SELECT coalesce(jsonb_agg(jsonb_build_object('id',x.id,'tenant_id',x.tenant_id,'reference_id',x.reference_id,
  'entries',x.entries,'dr_entries',x.dr_entries,'cr_entries',x.cr_entries,'dr_cents',x.dr_cents,'cr_cents',x.cr_cents,
  'cash_dr_cents',x.cash_dr_cents,'capital_cr_cents',x.capital_cr_cents,'invalid_entries',x.invalid_entries) ORDER BY x.id),'[]'::jsonb)
 INTO ledger_json FROM (
  SELECT t.id,t.tenant_id,t.reference_id,count(e.id)::integer entries,
   count(e.id) FILTER(WHERE e.entry_type='DR')::integer dr_entries,
   count(e.id) FILTER(WHERE e.entry_type='CR')::integer cr_entries,
   coalesce(sum(e.amount_cents) FILTER(WHERE e.entry_type='DR'),0)::bigint dr_cents,
   coalesce(sum(e.amount_cents) FILTER(WHERE e.entry_type='CR'),0)::bigint cr_cents,
   coalesce(sum(e.amount_cents) FILTER(WHERE e.entry_type='DR' AND a.account_code='1.1.1'),0)::bigint cash_dr_cents,
   coalesce(sum(e.amount_cents) FILTER(WHERE e.entry_type='CR' AND a.account_code='2.1.1'),0)::bigint capital_cr_cents,
   count(e.id) FILTER(WHERE e.amount_cents IS NULL OR e.amount_cents<=0 OR a.id IS NULL OR e.entry_type NOT IN ('DR','CR'))::integer invalid_entries
  FROM public.ledger_transactions t LEFT JOIN public.ledger_entries e ON e.tenant_id=t.tenant_id AND e.transaction_id=t.id
  LEFT JOIN public.ledger_accounts a ON a.tenant_id=t.tenant_id AND a.id=e.account_id
  WHERE t.tenant_id=p_tenant AND (t.transaction_date AT TIME ZONE 'America/Belem')::date BETWEEN c.start_date AND c.end_date
  GROUP BY t.id,t.tenant_id,t.reference_id
 ) x;
 RETURN jsonb_build_object('source','POSTGRESQL_RLS','tenant_id',p_tenant,'user_id',a,'role',r,
  'cycle',jsonb_build_object('id',c.id,'year',c.year,'status',c.status,'start_date',c.start_date,'end_date',c.end_date),
  'members',members_json,'contributions',contrib_json,'policies',policy_json,'account_codes',accounts_json,'ledger',ledger_json);
END $$;

DO $post$
DECLARE v23_name text; app_name text;
BEGIN
 IF current_database()='frcaixinha_ci' THEN v23_name:='frcaixinha_pg18_v23_owner_ci'; app_name:='frcaixinha_pg18_app';
 ELSE v23_name:='frc_ai_v23_owner'; app_name:='frc_ai_app'; END IF;
 EXECUTE format('ALTER FUNCTION public.fr_v23_member_cycle_preview(text,uuid,integer,uuid) OWNER TO %I',v23_name);
 EXECUTE format('ALTER FUNCTION public.fr_v23_financial_integrity_preview(text,uuid,integer) OWNER TO %I',v23_name);
 EXECUTE 'REVOKE ALL ON FUNCTION public.fr_v23_member_cycle_preview(text,uuid,integer,uuid), public.fr_v23_financial_integrity_preview(text,uuid,integer) FROM PUBLIC';
 EXECUTE format('GRANT EXECUTE ON FUNCTION public.fr_v23_member_cycle_preview(text,uuid,integer,uuid), public.fr_v23_financial_integrity_preview(text,uuid,integer) TO %I',app_name);
END $post$;
COMMIT;
