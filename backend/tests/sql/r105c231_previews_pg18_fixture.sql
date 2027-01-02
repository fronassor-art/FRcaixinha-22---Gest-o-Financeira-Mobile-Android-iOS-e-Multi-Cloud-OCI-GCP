CREATE ROLE frcaixinha_pg18_v23_owner_ci NOLOGIN NOSUPERUSER NOBYPASSRLS;
CREATE ROLE frcaixinha_pg18_app LOGIN NOSUPERUSER NOBYPASSRLS;
CREATE EXTENSION pgcrypto;
CREATE TABLE public.sessions(token_hash text,user_id uuid,active_role text,active_tenant_id uuid,revoked_at timestamptz,expires_at timestamptz);
CREATE TABLE public.tenants(id uuid PRIMARY KEY,is_owner_box boolean);
CREATE TABLE public.cycles(id uuid PRIMARY KEY,tenant_id uuid,year integer,start_date date,end_date date,status text);
CREATE TABLE public.memberships(id uuid PRIMARY KEY,tenant_id uuid,user_id uuid,role text,status text);
CREATE TABLE public.contributions(id uuid PRIMARY KEY,tenant_id uuid,cycle_id uuid,membership_id uuid,competence text,due_date date,amount_due numeric(14,2),amount_paid numeric(14,2),payment_status text,paid_at timestamptz);
CREATE TABLE public.policies(id uuid PRIMARY KEY,tenant_id uuid,cycle_id uuid,version integer,admin_pct numeric(5,2),member_pct numeric(5,2),contribution_per_quota numeric(14,2),status text);
CREATE TABLE public.ledger_accounts(id uuid PRIMARY KEY,tenant_id uuid,account_code text);
CREATE TABLE public.ledger_transactions(id uuid PRIMARY KEY,tenant_id uuid,reference_id text,transaction_date timestamptz);
CREATE TABLE public.ledger_entries(id uuid PRIMARY KEY,tenant_id uuid,transaction_id uuid,account_id uuid,entry_type text,amount_cents bigint);
DO $$ DECLARE t text; BEGIN
 FOREACH t IN ARRAY ARRAY['sessions','tenants','cycles','memberships','contributions','policies','ledger_accounts','ledger_transactions','ledger_entries'] LOOP
  EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY',t);
  EXECUTE format('ALTER TABLE public.%I FORCE ROW LEVEL SECURITY',t);
  EXECUTE format('CREATE POLICY ci_v23_owner_read ON public.%I FOR SELECT TO frcaixinha_pg18_v23_owner_ci USING (true)',t);
 END LOOP;
END $$;
GRANT USAGE ON SCHEMA public TO frcaixinha_pg18_v23_owner_ci,frcaixinha_pg18_app;
GRANT SELECT ON public.sessions,public.tenants,public.cycles,public.memberships,public.contributions,public.policies,public.ledger_accounts,public.ledger_transactions,public.ledger_entries TO frcaixinha_pg18_v23_owner_ci;
CREATE FUNCTION public.fr_v23_actor(p_token text,p_tenant uuid,p_write boolean) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$DECLARE a uuid; BEGIN
 SELECT s.user_id INTO a FROM public.sessions s
 WHERE s.token_hash=encode(public.digest(p_token,'sha256'),'hex') AND s.active_tenant_id=p_tenant
 AND s.revoked_at IS NULL AND s.expires_at>clock_timestamp();
 IF a IS NULL THEN RAISE EXCEPTION 'denied' USING ERRCODE='42501'; END IF;
 RETURN a;
END $$;
ALTER FUNCTION public.fr_v23_actor(text,uuid,boolean) OWNER TO frcaixinha_pg18_v23_owner_ci;
GRANT EXECUTE ON FUNCTION public.fr_v23_actor(text,uuid,boolean) TO frcaixinha_pg18_v23_owner_ci;
INSERT INTO public.tenants VALUES('00000000-0000-4000-8000-000000000001',true);
INSERT INTO public.cycles VALUES('00000000-0000-4000-8000-000000000002','00000000-0000-4000-8000-000000000001',2026,'2026-12-01','2027-12-31','ABERTO');
INSERT INTO public.memberships VALUES
 ('00000000-0000-4000-8000-000000000003','00000000-0000-4000-8000-000000000001','00000000-0000-4000-8000-000000000004','TENANT_ADMIN','ATIVA'),
 ('00000000-0000-4000-8000-000000000005','00000000-0000-4000-8000-000000000001','00000000-0000-4000-8000-000000000006','TENANT_MEMBER','ATIVA');
INSERT INTO public.sessions(token_hash,user_id,active_role,active_tenant_id,expires_at) VALUES
 (encode(public.digest('aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa','sha256'),'hex'),'00000000-0000-4000-8000-000000000004','TENANT_ADMIN','00000000-0000-4000-8000-000000000001',now()+interval '1 hour'),
 (encode(public.digest('bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb','sha256'),'hex'),'00000000-0000-4000-8000-000000000006','TENANT_MEMBER','00000000-0000-4000-8000-000000000001',now()+interval '1 hour');
INSERT INTO public.contributions VALUES
 ('00000000-0000-4000-8000-000000000007','00000000-0000-4000-8000-000000000001','00000000-0000-4000-8000-000000000002','00000000-0000-4000-8000-000000000005','2026-12','2026-12-10',150,150,'QUITADA','2026-12-10 12:00:00+00'),
 ('00000000-0000-4000-8000-000000000008','00000000-0000-4000-8000-000000000001','00000000-0000-4000-8000-000000000002','00000000-0000-4000-8000-000000000005','2027-12','2027-12-10',150,0,'PENDENTE',NULL);
INSERT INTO public.policies VALUES('00000000-0000-4000-8000-000000000009','00000000-0000-4000-8000-000000000001','00000000-0000-4000-8000-000000000002',1,15,85,150,'ACTIVE');
INSERT INTO public.ledger_accounts VALUES
 ('00000000-0000-4000-8000-000000000010','00000000-0000-4000-8000-000000000001','1.1.1'),
 ('00000000-0000-4000-8000-000000000011','00000000-0000-4000-8000-000000000001','2.1.1');
INSERT INTO public.ledger_transactions VALUES('00000000-0000-4000-8000-000000000012','00000000-0000-4000-8000-000000000001','00000000-0000-4000-8000-000000000007','2026-12-10 15:00:00+00');
INSERT INTO public.ledger_entries VALUES
 ('00000000-0000-4000-8000-000000000013','00000000-0000-4000-8000-000000000001','00000000-0000-4000-8000-000000000012','00000000-0000-4000-8000-000000000010','DR',15000),
 ('00000000-0000-4000-8000-000000000014','00000000-0000-4000-8000-000000000001','00000000-0000-4000-8000-000000000012','00000000-0000-4000-8000-000000000011','CR',15000);
