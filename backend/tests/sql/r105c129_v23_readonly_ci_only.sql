-- R105C129 candidate fixture; historical fixture remains unchanged.
-- M41320 candidate: existing canonical schema, disposable PG18 CI ONLY.
BEGIN;
DO $$ BEGIN
 IF current_database()<>'frcaixinha_ci' OR session_user<>'postgres' OR current_user<>'postgres'
 OR inet_server_port()<>5432 OR current_setting('server_version_num')::int NOT BETWEEN 180000 AND 189999
 OR current_setting('frfinance.m41320_ci',true) IS DISTINCT FROM 'DISPOSABLE_ONLY'
 THEN RAISE EXCEPTION 'M41320_DISPOSABLE_ONLY'; END IF;
END $$;
-- M41480: preserve the initial preparation uniqueness; a renewal has its own
-- affirmative offer receipt and payment, not a fabricated second contract A.
DO $$ DECLARE k text; BEGIN
 SELECT conname INTO STRICT k FROM pg_constraint
 WHERE conrelid='public.saas_subscription_preparations'::regclass
 AND contype='u' AND pg_get_constraintdef(oid)='UNIQUE (tenant_id, admin_user_id, contract_acceptance_id)';
 EXECUTE format('ALTER TABLE public.saas_subscription_preparations DROP CONSTRAINT %I',k);
END $$;
ALTER TABLE public.saas_subscription_preparations ADD COLUMN renewal_request_id uuid UNIQUE;
CREATE UNIQUE INDEX fr_v23_initial_preparation_unique ON public.saas_subscription_preparations
 (tenant_id,admin_user_id,contract_acceptance_id) WHERE renewal_request_id IS NULL;
CREATE TABLE public.fr_v23_renewals (
 request_id uuid PRIMARY KEY, tenant_id uuid NOT NULL REFERENCES public.tenants(id),
 actor uuid NOT NULL REFERENCES public.users(id), predecessor uuid NOT NULL REFERENCES public.saas_license_entitlements(id),
 preparation_id uuid NOT NULL UNIQUE REFERENCES public.saas_subscription_preparations(id),
 intent_id uuid NOT NULL UNIQUE REFERENCES public.saas_payment_intents(id),
 price_version uuid NOT NULL REFERENCES public.platform_license_price_versions(id),
 period text NOT NULL CHECK(period IN ('MONTHLY','ANNUAL')), cents bigint NOT NULL CHECK(cents>0),
 document_id uuid NOT NULL REFERENCES public.contract_documents(id),
 document_hash text NOT NULL CHECK(document_hash ~ '^[0-9a-f]{64}$'),
 accepted_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 expires_at timestamptz NOT NULL,
 canceled_at timestamptz,
 CHECK(expires_at>accepted_at),
 -- M41580: early termination only for a separately proven reviewed refund.
 review_refunded boolean NOT NULL DEFAULT false,
 CHECK(canceled_at IS NULL OR (canceled_at>=accepted_at AND (canceled_at>=expires_at OR review_refunded))),
 CHECK(NOT review_refunded OR canceled_at IS NOT NULL),
 anchor_day int CHECK(anchor_day BETWEEN 1 AND 31),
 entitlement_id uuid UNIQUE REFERENCES public.saas_license_entitlements(id),
 CHECK((anchor_day IS NULL)=(entitlement_id IS NULL)),
 CHECK(canceled_at IS NULL OR entitlement_id IS NULL)
);
-- M41500: one non-canceled successor; canceled history remains immutable in service.
CREATE UNIQUE INDEX fr_v23_renewal_open_predecessor ON public.fr_v23_renewals(predecessor) WHERE canceled_at IS NULL;
REVOKE ALL ON public.fr_v23_renewals FROM PUBLIC,frcaixinha_app_role,frcaixinha_auth_role,frcaixinha_verifier_role,frcaixinha_pg18_app;
-- M41520: immutable synthetic offer snapshot; acceptance is review only.
CREATE TABLE public.fr_v23_plan_change_quotes(
 request_id uuid PRIMARY KEY,tenant_id uuid NOT NULL REFERENCES public.tenants(id),
 actor uuid NOT NULL REFERENCES public.users(id),snapshot jsonb NOT NULL CHECK(jsonb_typeof(snapshot)='object'),
 snapshot_hash text NOT NULL CHECK(snapshot_hash ~ '^[0-9a-f]{64}$'),
 calculated_at timestamptz NOT NULL,expires_at timestamptz NOT NULL,accepted_at timestamptz,
 CHECK(expires_at=calculated_at+interval '15 minutes'),
 CHECK(accepted_at IS NULL OR (accepted_at>=calculated_at AND accepted_at<expires_at))
);
ALTER TABLE public.fr_v23_plan_change_quotes ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.fr_v23_plan_change_quotes FORCE ROW LEVEL SECURITY;
REVOKE ALL ON public.fr_v23_plan_change_quotes FROM PUBLIC,frcaixinha_app_role,frcaixinha_auth_role,frcaixinha_verifier_role,frcaixinha_pg18_app;
CREATE FUNCTION public.fr_v23_plan_change_immutable() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 IF TG_OP='UPDATE' THEN
  IF OLD.accepted_at IS NULL AND NEW.accepted_at IS NOT NULL
   AND (to_jsonb(OLD)-'accepted_at')=(to_jsonb(NEW)-'accepted_at') THEN RETURN NEW; END IF;
 END IF;
 RAISE EXCEPTION 'immutable plan change quote' USING ERRCODE='23514';
END $$;
CREATE TRIGGER fr_v23_plan_change_immutable_row BEFORE UPDATE OR DELETE ON public.fr_v23_plan_change_quotes FOR EACH ROW EXECUTE FUNCTION public.fr_v23_plan_change_immutable();
CREATE TRIGGER fr_v23_plan_change_immutable_truncate BEFORE TRUNCATE ON public.fr_v23_plan_change_quotes FOR EACH STATEMENT EXECUTE FUNCTION public.fr_v23_plan_change_immutable();
-- M41530: evidence quarantine only; no entitlement or payable is created.
CREATE TABLE public.fr_v23_upgrade_settlement_reviews(
 request_id uuid PRIMARY KEY REFERENCES public.fr_v23_plan_change_quotes(request_id),
 tenant_id uuid NOT NULL UNIQUE REFERENCES public.tenants(id),
 actor uuid NOT NULL REFERENCES public.users(id),reviewer uuid NOT NULL REFERENCES public.users(id),
 provider_payment_id text NOT NULL UNIQUE CHECK(provider_payment_id ~ '^[0-9]{1,40}$'),
 evidence jsonb NOT NULL CHECK(jsonb_typeof(evidence)='object'),
 evidence_hash text NOT NULL CHECK(evidence_hash ~ '^[0-9a-f]{64}$'),
 gross_cents bigint NOT NULL CHECK(gross_cents BETWEEN 1 AND 100000000),
 fee_cents bigint NOT NULL CHECK(fee_cents>=0 AND fee_cents<gross_cents),
 net_cents bigint NOT NULL CHECK(net_cents=gross_cents-fee_cents),
 recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),CHECK(actor<>reviewer)
);
ALTER TABLE public.fr_v23_upgrade_settlement_reviews ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.fr_v23_upgrade_settlement_reviews FORCE ROW LEVEL SECURITY;
REVOKE ALL ON public.fr_v23_upgrade_settlement_reviews FROM PUBLIC,frcaixinha_app_role,frcaixinha_auth_role,frcaixinha_verifier_role,frcaixinha_pg18_app;
CREATE FUNCTION public.fr_v23_upgrade_review_immutable() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
BEGIN RAISE EXCEPTION 'immutable upgrade settlement review' USING ERRCODE='23514'; END $$;
CREATE TRIGGER fr_v23_upgrade_review_row BEFORE UPDATE OR DELETE ON public.fr_v23_upgrade_settlement_reviews FOR EACH ROW EXECUTE FUNCTION public.fr_v23_upgrade_review_immutable();
CREATE TRIGGER fr_v23_upgrade_review_truncate BEFORE TRUNCATE ON public.fr_v23_upgrade_settlement_reviews FOR EACH STATEMENT EXECUTE FUNCTION public.fr_v23_upgrade_review_immutable();
-- M41570: cancellation is a separate, immutable stop on future renewal.
CREATE TABLE public.fr_v23_subscription_cancellations(
 request_id uuid PRIMARY KEY,tenant_id uuid NOT NULL UNIQUE REFERENCES public.tenants(id),
 actor uuid NOT NULL REFERENCES public.users(id),predecessor uuid NOT NULL REFERENCES public.saas_license_entitlements(id),
 document_id uuid NOT NULL REFERENCES public.contract_documents(id),
 document_hash text NOT NULL CHECK(document_hash ~ '^[0-9a-f]{64}$'),
 accepted_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
ALTER TABLE public.fr_v23_subscription_cancellations ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.fr_v23_subscription_cancellations FORCE ROW LEVEL SECURITY;
REVOKE ALL ON public.fr_v23_subscription_cancellations FROM PUBLIC,frcaixinha_app_role,frcaixinha_auth_role,frcaixinha_verifier_role,frcaixinha_pg18_app;
CREATE TRIGGER fr_v23_subscription_cancel_row BEFORE UPDATE OR DELETE ON public.fr_v23_subscription_cancellations FOR EACH ROW EXECUTE FUNCTION public.fr_v23_upgrade_review_immutable();
CREATE TRIGGER fr_v23_subscription_cancel_truncate BEFORE TRUNCATE ON public.fr_v23_subscription_cancellations FOR EACH STATEMENT EXECUTE FUNCTION public.fr_v23_upgrade_review_immutable();
-- M41540: append-only capacity overlay, never rewrite the original paid entitlement.
CREATE TABLE public.fr_v23_upgrade_applications(
 request_id uuid PRIMARY KEY REFERENCES public.fr_v23_upgrade_settlement_reviews(request_id),
 tenant_id uuid NOT NULL UNIQUE REFERENCES public.tenants(id),
 actor uuid NOT NULL REFERENCES public.users(id),reviewer uuid NOT NULL REFERENCES public.users(id),
 offer_hash text NOT NULL CHECK(offer_hash ~ '^[0-9a-f]{64}$'),
 settlement_hash text NOT NULL CHECK(settlement_hash ~ '^[0-9a-f]{64}$'),
 target_price_version uuid NOT NULL REFERENCES public.platform_license_price_versions(id),
 members_limit int NOT NULL CHECK(members_limit BETWEEN 1 AND 200),
 quotas_limit int NOT NULL CHECK(quotas_limit BETWEEN 1 AND 400),
 applied_at timestamptz NOT NULL DEFAULT clock_timestamp(),CHECK(actor<>reviewer)
);
CREATE TABLE public.fr_v23_upgrade_segments(
 request_id uuid NOT NULL REFERENCES public.fr_v23_upgrade_applications(request_id),
 entitlement_id uuid PRIMARY KEY REFERENCES public.saas_license_entitlements(id),
 period text NOT NULL CHECK(period IN ('MONTHLY','ANNUAL')),
 period_start timestamptz NOT NULL,period_end timestamptz NOT NULL CHECK(period_end>period_start),
 base_price_version uuid NOT NULL REFERENCES public.platform_license_price_versions(id),
 paid_cents bigint NOT NULL CHECK(paid_cents BETWEEN 1 AND 100000000),
 target_cents bigint NOT NULL CHECK(target_cents BETWEEN 1 AND 100000000),
 difference_cents bigint NOT NULL CHECK(difference_cents BETWEEN 0 AND 100000000)
);
ALTER TABLE public.fr_v23_upgrade_applications ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.fr_v23_upgrade_applications FORCE ROW LEVEL SECURITY;
ALTER TABLE public.fr_v23_upgrade_segments ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.fr_v23_upgrade_segments FORCE ROW LEVEL SECURITY;
REVOKE ALL ON public.fr_v23_upgrade_applications,public.fr_v23_upgrade_segments FROM PUBLIC,frcaixinha_app_role,frcaixinha_auth_role,frcaixinha_verifier_role,frcaixinha_pg18_app;
CREATE TRIGGER fr_v23_upgrade_application_immutable BEFORE UPDATE OR DELETE ON public.fr_v23_upgrade_applications FOR EACH ROW EXECUTE FUNCTION public.fr_v23_upgrade_review_immutable();
CREATE TRIGGER fr_v23_upgrade_application_truncate BEFORE TRUNCATE ON public.fr_v23_upgrade_applications FOR EACH STATEMENT EXECUTE FUNCTION public.fr_v23_upgrade_review_immutable();
CREATE TRIGGER fr_v23_upgrade_segment_immutable BEFORE UPDATE OR DELETE ON public.fr_v23_upgrade_segments FOR EACH ROW EXECUTE FUNCTION public.fr_v23_upgrade_review_immutable();
CREATE TRIGGER fr_v23_upgrade_segment_truncate BEFORE TRUNCATE ON public.fr_v23_upgrade_segments FOR EACH STATEMENT EXECUTE FUNCTION public.fr_v23_upgrade_review_immutable();
-- M41550: immutable refund evidence; never revoke the original paid term.
CREATE TABLE public.fr_v23_upgrade_refunds(
 request_id uuid PRIMARY KEY REFERENCES public.fr_v23_upgrade_settlement_reviews(request_id),
 tenant_id uuid NOT NULL UNIQUE REFERENCES public.tenants(id),
 reviewer uuid NOT NULL REFERENCES public.users(id),
 settlement_hash text NOT NULL CHECK(settlement_hash ~ '^[0-9a-f]{64}$'),
 refunded_cents bigint NOT NULL CHECK(refunded_cents BETWEEN 1 AND 100000000),
 evidence jsonb NOT NULL CHECK(jsonb_typeof(evidence)='object'),
 evidence_hash text NOT NULL CHECK(evidence_hash ~ '^[0-9a-f]{64}$'),
 recorded_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
ALTER TABLE public.fr_v23_upgrade_refunds ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.fr_v23_upgrade_refunds FORCE ROW LEVEL SECURITY;
REVOKE ALL ON public.fr_v23_upgrade_refunds FROM PUBLIC,frcaixinha_app_role,frcaixinha_auth_role,frcaixinha_verifier_role,frcaixinha_pg18_app;
CREATE TRIGGER fr_v23_upgrade_refund_immutable BEFORE UPDATE OR DELETE ON public.fr_v23_upgrade_refunds FOR EACH ROW EXECUTE FUNCTION public.fr_v23_upgrade_review_immutable();
CREATE TRIGGER fr_v23_upgrade_refund_truncate BEFORE TRUNCATE ON public.fr_v23_upgrade_refunds FOR EACH STATEMENT EXECUTE FUNCTION public.fr_v23_upgrade_review_immutable();
-- Unique claim across generic SaaS and upgrade review. Unique index serializes
-- competing inserts even when separate transactions cannot see each other's rows.
CREATE TABLE public.fr_v23_saas_provider_claims(
 provider_payment_id text PRIMARY KEY,
 source_kind text NOT NULL CHECK(source_kind IN ('INTENT','UPGRADE')),
 object_id uuid NOT NULL,tenant_id uuid NOT NULL
);
ALTER TABLE public.fr_v23_saas_provider_claims ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.fr_v23_saas_provider_claims FORCE ROW LEVEL SECURITY;
REVOKE ALL ON public.fr_v23_saas_provider_claims FROM PUBLIC,frcaixinha_app_role,frcaixinha_auth_role,frcaixinha_verifier_role,frcaixinha_pg18_app;
INSERT INTO public.fr_v23_saas_provider_claims(provider_payment_id,source_kind,object_id,tenant_id)
 SELECT CASE WHEN provider_payment_id ~ '^[0-9]+$' THEN coalesce(nullif(ltrim(provider_payment_id,'0'),''),'0') ELSE provider_payment_id END,
 'INTENT',id,tenant_id FROM public.saas_payment_intents WHERE provider_payment_id IS NOT NULL;
CREATE FUNCTION public.fr_v23_claim_saas_provider(p_provider text,p_kind text,p_object uuid,p_tenant uuid)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE canonical_id text;
BEGIN
 IF p_provider IS NULL OR p_provider='' OR p_kind IS NULL OR p_kind NOT IN ('INTENT','UPGRADE') OR p_object IS NULL OR p_tenant IS NULL
 THEN RAISE EXCEPTION 'invalid provider claim' USING ERRCODE='23514'; END IF;
 canonical_id:=CASE WHEN p_provider ~ '^[0-9]+$' THEN coalesce(nullif(ltrim(p_provider,'0'),''),'0') ELSE p_provider END;
 INSERT INTO public.fr_v23_saas_provider_claims VALUES(canonical_id,p_kind,p_object,p_tenant) ON CONFLICT(provider_payment_id) DO NOTHING;
 IF NOT EXISTS(SELECT 1 FROM public.fr_v23_saas_provider_claims WHERE provider_payment_id=canonical_id
               AND source_kind=p_kind AND object_id=p_object AND tenant_id=p_tenant)
 THEN RAISE EXCEPTION 'provider payment already claimed' USING ERRCODE='23505'; END IF;
END $$;
CREATE FUNCTION public.fr_v23_saas_provider_claim_trigger() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 IF NEW.provider_payment_id IS NOT NULL THEN
  IF TG_TABLE_NAME='saas_payment_intents' THEN
   PERFORM public.fr_v23_claim_saas_provider(NEW.provider_payment_id,'INTENT',NEW.id,NEW.tenant_id);
  ELSE
   PERFORM public.fr_v23_claim_saas_provider(NEW.provider_payment_id,'UPGRADE',NEW.request_id,NEW.tenant_id);
  END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER fr_v23_claim_generic_saas BEFORE INSERT OR UPDATE OF provider_payment_id,tenant_id,id ON public.saas_payment_intents
 FOR EACH ROW EXECUTE FUNCTION public.fr_v23_saas_provider_claim_trigger();
CREATE TRIGGER fr_v23_claim_upgrade_saas BEFORE INSERT ON public.fr_v23_upgrade_settlement_reviews
 FOR EACH ROW EXECUTE FUNCTION public.fr_v23_saas_provider_claim_trigger();
CREATE TRIGGER fr_v23_provider_claim_immutable BEFORE UPDATE OR DELETE ON public.fr_v23_saas_provider_claims FOR EACH ROW EXECUTE FUNCTION public.fr_v23_upgrade_review_immutable();
CREATE TRIGGER fr_v23_provider_claim_truncate BEFORE TRUNCATE ON public.fr_v23_saas_provider_claims FOR EACH STATEMENT EXECUTE FUNCTION public.fr_v23_upgrade_review_immutable();
REVOKE ALL ON FUNCTION public.fr_v23_claim_saas_provider(text,text,uuid,uuid),public.fr_v23_saas_provider_claim_trigger()
 FROM PUBLIC,frcaixinha_app_role,frcaixinha_auth_role,frcaixinha_verifier_role,frcaixinha_pg18_app;
ALTER TABLE public.cycles DROP CONSTRAINT uq_tenant_cycle_year;
ALTER TABLE public.contributions DROP CONSTRAINT uq_membership_competence;
ALTER TABLE public.contributions ADD UNIQUE(tenant_id,cycle_id,membership_id,competence);
ALTER TABLE public.cycles ADD UNIQUE(id,tenant_id);
ALTER TABLE public.contributions ADD UNIQUE(id,tenant_id,cycle_id);
-- M41330: canonical ledger, explicit cycle scope; legacy rows remain unscoped.
ALTER TABLE public.ledger_accounts ADD COLUMN cycle_id uuid, ADD COLUMN cycle_account_kind text;
ALTER TABLE public.ledger_accounts ADD FOREIGN KEY(cycle_id,tenant_id) REFERENCES public.cycles(id,tenant_id);
ALTER TABLE public.ledger_accounts ADD UNIQUE(tenant_id,cycle_id,cycle_account_kind);
ALTER TABLE public.ledger_accounts ADD CHECK(
 (cycle_id IS NULL AND cycle_account_kind IS NULL) OR
 (cycle_id IS NOT NULL AND cycle_account_kind IS NOT NULL AND
  ((cycle_account_kind='MANUAL_DOCUMENTED' AND account_type='ASSET') OR
   (cycle_account_kind='MEMBER_CAPITAL' AND account_type='EQUITY') OR
   (cycle_account_kind='DOCUMENTED_EXPENSE' AND account_type='EXPENSE'))));
ALTER TABLE public.ledger_transactions ADD COLUMN cycle_id uuid;
ALTER TABLE public.ledger_transactions ADD FOREIGN KEY(cycle_id,tenant_id) REFERENCES public.cycles(id,tenant_id);
CREATE FUNCTION public.fr_v23_ledger_scope_immutable() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 IF (OLD.tenant_id,OLD.cycle_id) IS DISTINCT FROM (NEW.tenant_id,NEW.cycle_id)
 THEN RAISE EXCEPTION 'ledger scope immutable' USING ERRCODE='23514'; END IF;
 IF TG_TABLE_NAME='ledger_accounts' THEN
  IF OLD.cycle_account_kind IS DISTINCT FROM NEW.cycle_account_kind THEN RAISE EXCEPTION 'ledger kind immutable' USING ERRCODE='23514'; END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER fr_v23_account_scope BEFORE UPDATE ON public.ledger_accounts FOR EACH ROW EXECUTE FUNCTION public.fr_v23_ledger_scope_immutable();
CREATE TRIGGER fr_v23_transaction_scope BEFORE UPDATE ON public.ledger_transactions FOR EACH ROW EXECUTE FUNCTION public.fr_v23_ledger_scope_immutable();
CREATE FUNCTION public.fr_v23_entry_scope() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE ta uuid;tc uuid;aa uuid;ac uuid;
BEGIN
 SELECT tenant_id,cycle_id INTO ta,tc FROM public.ledger_transactions WHERE id=NEW.transaction_id;
 SELECT tenant_id,cycle_id INTO aa,ac FROM public.ledger_accounts WHERE id=NEW.account_id;
 IF ta IS NULL OR aa IS NULL OR ta<>NEW.tenant_id OR aa<>NEW.tenant_id OR tc IS DISTINCT FROM ac
 THEN RAISE EXCEPTION 'cross-cycle ledger entry' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER fr_v23_entry_scope BEFORE INSERT OR UPDATE ON public.ledger_entries FOR EACH ROW EXECUTE FUNCTION public.fr_v23_entry_scope();
-- M41340: independent prospective prices in this guarded CI fixture only.
ALTER TABLE public.platform_license_price_versions ALTER COLUMN annual_price DROP EXPRESSION IF EXISTS;
ALTER TABLE public.platform_license_price_versions ALTER COLUMN annual_price SET NOT NULL;
ALTER TABLE public.platform_license_price_versions ADD CHECK(annual_price>0);
UPDATE public.platform_license_plans SET members_limit=200,quotas_limit=400
 WHERE tier='AMPLIADO' AND status='BLOCKED_PENDING_CEILING';
CREATE TABLE public.fr_v23_policy(
 cycle_id uuid PRIMARY KEY,tenant_id uuid NOT NULL,request_id uuid NOT NULL,
 actor uuid NOT NULL REFERENCES public.users(id),document_id uuid NOT NULL REFERENCES public.contract_documents(id),
 admin_acceptance_id uuid NOT NULL REFERENCES public.contract_acceptances(id),
 policy_hash text NOT NULL CHECK(policy_hash ~ '^[0-9a-f]{64}$'),
 accepted_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 first_due date NOT NULL,last_due date NOT NULL,quota_cents bigint NOT NULL CHECK(quota_cents BETWEEN 1 AND 100000000),
 admin_bps int NOT NULL CHECK(admin_bps BETWEEN 0 AND 10000),late_days int NOT NULL CHECK(late_days BETWEEN 1 AND 3650),
 late_competences int NOT NULL CHECK(late_competences BETWEEN 1 AND 120),
 mode text NOT NULL CHECK(mode IN ('MANUAL','MERCADO_PAGO','HYBRID')),
 UNIQUE(tenant_id,request_id),FOREIGN KEY(cycle_id,tenant_id) REFERENCES public.cycles(id,tenant_id)
);
-- Dates covered by the accepted hash cannot be edited in place.
CREATE FUNCTION public.fr_v23_cycle_dates_immutable() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 IF (OLD.tenant_id,OLD.year,OLD.start_date,OLD.end_date,OLD.settlement_date) IS DISTINCT FROM
 (NEW.tenant_id,NEW.year,NEW.start_date,NEW.end_date,NEW.settlement_date)
 AND EXISTS(SELECT 1 FROM public.fr_v23_policy p WHERE p.cycle_id=OLD.id)
 THEN RAISE EXCEPTION 'accepted dates immutable' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER fr_v23_cycle_dates BEFORE UPDATE ON public.cycles FOR EACH ROW EXECUTE FUNCTION public.fr_v23_cycle_dates_immutable();
-- M41390: invitation for a previously registered, verified identity. No communication or role grant.
CREATE TABLE public.fr_v23_cycle_invites(
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(), tenant_id uuid NOT NULL, cycle_id uuid NOT NULL,
 membership_id uuid NOT NULL REFERENCES public.memberships(id), actor uuid NOT NULL REFERENCES public.users(id),
 policy_hash text NOT NULL CHECK(policy_hash ~ '^[0-9a-f]{64}$'),
 joined date NOT NULL, quotas int NOT NULL CHECK(quotas BETWEEN 1 AND 400),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(), expires_at timestamptz NOT NULL,
 UNIQUE(cycle_id,membership_id), FOREIGN KEY(cycle_id,tenant_id) REFERENCES public.cycles(id,tenant_id),
 CHECK(expires_at>created_at)
);
CREATE TABLE public.fr_v23_cycle_invite_revocations(
 invite_id uuid PRIMARY KEY REFERENCES public.fr_v23_cycle_invites(id),
 actor uuid NOT NULL REFERENCES public.users(id), revoked_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
-- M41400: immutable binding of a canonical identity invitation to one cycle and exact policy.
CREATE TABLE public.fr_v23_identity_invite_bindings(
 invitation_id uuid PRIMARY KEY REFERENCES public.invitations(id),
 tenant_id uuid NOT NULL, cycle_id uuid NOT NULL,
 document_id uuid NOT NULL REFERENCES public.contract_documents(id),
 policy_hash text NOT NULL CHECK(policy_hash ~ '^[0-9a-f]{64}$'),
 joined date NOT NULL, quotas int NOT NULL CHECK(quotas BETWEEN 1 AND 400),
 previous_id uuid UNIQUE REFERENCES public.fr_v23_identity_invite_bindings(invitation_id),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 FOREIGN KEY(cycle_id,tenant_id) REFERENCES public.cycles(id,tenant_id)
);
-- M42529: fresh version on every source-row write; no cross-row update in the
-- trigger, no clock-derived revision, and no restoration of an old version.
CREATE FUNCTION public.fr_v23_approval_source_version() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 NEW.fr_v23_approval_version:=gen_random_uuid();
 RETURN NEW;
END $$;
DO $$ DECLARE t regclass; BEGIN
 FOREACH t IN ARRAY ARRAY['public.sessions'::regclass,'public.users'::regclass,
 'public.tenants'::regclass,'public.memberships'::regclass,
 'public.saas_license_entitlements'::regclass,'public.saas_subscription_preparations'::regclass,
 'public.saas_payment_intents'::regclass] LOOP
 EXECUTE format('ALTER TABLE %s ADD COLUMN fr_v23_approval_version uuid NOT NULL DEFAULT gen_random_uuid()',t);
 EXECUTE format('CREATE TRIGGER fr_v23_approval_source_version BEFORE INSERT OR UPDATE ON %s FOR EACH ROW EXECUTE FUNCTION public.fr_v23_approval_source_version()',t);
 END LOOP;
END $$;
-- Private snapshot of the actual current source rows; current license validity
-- is checked separately by the existing canonical license algorithm.
CREATE FUNCTION public.fr_v23_approval_authority_hash(p_session uuid,p_tenant uuid,p_actor uuid)
RETURNS text LANGUAGE sql VOLATILE SECURITY INVOKER SET search_path=pg_catalog,pg_temp AS $$
 SELECT CASE WHEN count(*)=1 THEN min(h) END FROM (
 SELECT encode(public.digest(jsonb_build_array('FR_FINANCE_M42529_V1',
 s.id,s.fr_v23_approval_version,u.id,u.fr_v23_approval_version,
 t.id,t.fr_v23_approval_version,m.id,m.fr_v23_approval_version,
 e.id,e.fr_v23_approval_version,sp.id,sp.fr_v23_approval_version,
 pi.id,pi.fr_v23_approval_version)::text,'sha256'),'hex') h
 FROM public.sessions s JOIN public.users u ON u.id=s.user_id
 JOIN public.tenants t ON t.id=s.active_tenant_id AND t.admin_user_id=u.id
 JOIN public.memberships m ON m.tenant_id=t.id AND m.user_id=u.id
 JOIN public.saas_license_entitlements e ON e.tenant_id=t.id
 JOIN public.saas_subscription_preparations sp ON sp.id=e.preparation_id AND sp.tenant_id=t.id AND sp.admin_user_id=u.id
 JOIN public.saas_payment_intents pi ON pi.id=e.payment_intent_id AND pi.preparation_id=sp.id AND pi.tenant_id=t.id AND pi.admin_user_id=u.id
 WHERE s.id=p_session AND t.id=p_tenant AND u.id=p_actor AND s.active_role='TENANT_ADMIN'
 AND s.revoked_at IS NULL AND s.expires_at>clock_timestamp() AND u.status='ACTIVE' AND NOT u.is_master
 AND t.status='ATIVO' AND m.role='TENANT_ADMIN' AND m.status='ATIVA'
 AND e.status='ACTIVE' AND e.valid_from<=clock_timestamp() AND e.valid_until>clock_timestamp()
 FOR SHARE OF s,u,t,m,e,sp,pi
 ) q;
$$;
-- M42528: private single-use approval snapshot, disposable CI only.
CREATE TABLE public.fr_v23_identity_admission_approvals(
 invitation_id uuid PRIMARY KEY REFERENCES public.fr_v23_identity_invite_bindings(invitation_id),
 session_id uuid NOT NULL REFERENCES public.sessions(id),
 actor uuid NOT NULL REFERENCES public.users(id),
 token_hash text NOT NULL UNIQUE CHECK(token_hash ~ '^[0-9a-f]{64}$'),
 cycle_id uuid NOT NULL, document_id uuid NOT NULL,
 policy_hash text NOT NULL CHECK(policy_hash ~ '^[0-9a-f]{64}$'),
 document_hash text NOT NULL CHECK(document_hash ~ '^[0-9a-f]{64}$'),
 authority_hash text NOT NULL CHECK(authority_hash ~ '^[0-9a-f]{64}$'),
 joined date NOT NULL, quotas int NOT NULL CHECK(quotas BETWEEN 1 AND 400),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 expires_at timestamptz NOT NULL,
 consumed_at timestamptz,
 CHECK(expires_at>created_at AND (consumed_at IS NULL OR consumed_at BETWEEN created_at AND expires_at))
);
ALTER TABLE public.fr_v23_identity_admission_approvals ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.fr_v23_identity_admission_approvals FORCE ROW LEVEL SECURITY;
REVOKE ALL ON public.fr_v23_identity_admission_approvals FROM PUBLIC,
 frcaixinha_app_role,frcaixinha_auth_role,frcaixinha_verifier_role,
 frcaixinha_pg18_app,frcaixinha_pg18_auth,frcaixinha_pg18_verifier;
CREATE TABLE public.fr_v23_admin_invite_bindings(
 invitation_id uuid PRIMARY KEY REFERENCES public.invitations(id),
 master_id uuid NOT NULL REFERENCES public.users(id),
 reviewer_id uuid NOT NULL REFERENCES public.users(id),
 document_id uuid NOT NULL REFERENCES public.contract_documents(id),
 document_hash text NOT NULL CHECK(document_hash ~ '^[0-9a-f]{64}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 CHECK(master_id<>reviewer_id)
);
CREATE TABLE public.fr_v23_member_consent(
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),cycle_id uuid NOT NULL REFERENCES public.fr_v23_policy(cycle_id),
 membership_id uuid NOT NULL REFERENCES public.memberships(id),acceptance_id uuid NOT NULL REFERENCES public.contract_acceptances(id),
 actor uuid NOT NULL REFERENCES public.users(id),policy_hash text NOT NULL CHECK(policy_hash ~ '^[0-9a-f]{64}$'),
 joined date NOT NULL,quotas int NOT NULL CHECK(quotas BETWEEN 1 AND 400),accepted_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(cycle_id,membership_id),UNIQUE(id,cycle_id,membership_id)
);
CREATE TABLE public.fr_v23_admission(
 cycle_id uuid NOT NULL REFERENCES public.fr_v23_policy(cycle_id),membership_id uuid NOT NULL REFERENCES public.memberships(id),
 acceptance_id uuid NOT NULL REFERENCES public.contract_acceptances(id),consent_id uuid NOT NULL,
 FOREIGN KEY(consent_id,cycle_id,membership_id) REFERENCES public.fr_v23_member_consent(id,cycle_id,membership_id),
 joined date NOT NULL,
 quotas int NOT NULL CHECK(quotas BETWEEN 1 AND 400),PRIMARY KEY(cycle_id,membership_id)
);
CREATE TABLE public.fr_v23_receipts(
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),tenant_id uuid NOT NULL,cycle_id uuid NOT NULL,contribution_id uuid NOT NULL,
 request_id uuid NOT NULL,actor uuid NOT NULL REFERENCES public.users(id),cents bigint NOT NULL CHECK(cents BETWEEN 1 AND 100000000),
 method text NOT NULL CHECK(method IN ('DINHEIRO','PIX_EXTERNO','TRANSFERENCIA','DEPOSITO')),
 occurred date NOT NULL,reference text NOT NULL CHECK(length(reference) BETWEEN 3 AND 100),
 evidence text NOT NULL CHECK(length(evidence) BETWEEN 3 AND 160),recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(tenant_id,request_id),UNIQUE(tenant_id,reference),UNIQUE(id,tenant_id),
 FOREIGN KEY(contribution_id,tenant_id,cycle_id) REFERENCES public.contributions(id,tenant_id,cycle_id)
);
CREATE TABLE public.fr_v23_events(
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),receipt_id uuid NOT NULL,tenant_id uuid NOT NULL,request_id uuid NOT NULL,
 actor uuid NOT NULL REFERENCES public.users(id),action text NOT NULL CHECK(action IN ('CONFIRM','CONTEST','REVERSE')),
 occurred date NOT NULL,evidence text NOT NULL CHECK(length(evidence) BETWEEN 3 AND 160),
 ledger_id uuid REFERENCES public.ledger_transactions(id),recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(tenant_id,request_id),UNIQUE(receipt_id,action),
 FOREIGN KEY(receipt_id,tenant_id) REFERENCES public.fr_v23_receipts(id,tenant_id),
 CHECK((action='CONTEST')=(ledger_id IS NULL))
);
-- M41350: append-only managerial reservation; never a payout authorization.
CREATE TABLE public.fr_v23_reservation_events(
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),tenant_id uuid NOT NULL,cycle_id uuid NOT NULL,
 request_id uuid NOT NULL,actor uuid NOT NULL REFERENCES public.users(id),
 action text NOT NULL CHECK(action IN ('HOLD','RELEASE')),cents bigint NOT NULL CHECK(cents>0),
 related_hold uuid,reason text NOT NULL CHECK(length(btrim(reason)) BETWEEN 8 AND 160 AND reason=btrim(reason)),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(tenant_id,request_id),UNIQUE(id,tenant_id,cycle_id),UNIQUE(related_hold),
 FOREIGN KEY(cycle_id,tenant_id) REFERENCES public.cycles(id,tenant_id),
 FOREIGN KEY(related_hold,tenant_id,cycle_id) REFERENCES public.fr_v23_reservation_events(id,tenant_id,cycle_id),
 CHECK((action='HOLD')=(related_hold IS NULL))
);
-- M41810: immutable expense evidence metadata; the only journal is ledger_*.
CREATE TABLE public.fr_v23_expense_events(
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),tenant_id uuid NOT NULL,cycle_id uuid NOT NULL,
 request_id uuid NOT NULL,actor uuid NOT NULL REFERENCES public.users(id),
 action text NOT NULL CHECK(action IN ('RECORD','CONFIRM','REVERSE')),
 original_id uuid,cents bigint NOT NULL CHECK(cents BETWEEN 1 AND 100000000),
 occurred date NOT NULL,reference text NOT NULL CHECK(length(reference) BETWEEN 3 AND 100),
 evidence text NOT NULL CHECK(length(evidence) BETWEEN 3 AND 160),
 ledger_id uuid UNIQUE, recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(tenant_id,request_id),UNIQUE(id,tenant_id,cycle_id),UNIQUE(original_id,action),
 FOREIGN KEY(cycle_id,tenant_id) REFERENCES public.cycles(id,tenant_id),
 FOREIGN KEY(original_id,tenant_id,cycle_id) REFERENCES public.fr_v23_expense_events(id,tenant_id,cycle_id),
 FOREIGN KEY(ledger_id,tenant_id) REFERENCES public.ledger_transactions(id,tenant_id),
 CHECK((action='RECORD')=(original_id IS NULL)),
 CHECK((action='RECORD')=(ledger_id IS NULL))
);
CREATE UNIQUE INDEX fr_v23_expense_reference ON public.fr_v23_expense_events(tenant_id,reference) WHERE action='RECORD';
CREATE FUNCTION public.fr_v23_immutable() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
BEGIN RAISE EXCEPTION 'immutable V23'; END $$;
DO $$ DECLARE t regclass; BEGIN
 FOR t IN SELECT unnest(ARRAY['public.fr_v23_policy'::regclass,'public.fr_v23_member_consent'::regclass,'public.fr_v23_admission'::regclass,'public.fr_v23_receipts'::regclass,'public.fr_v23_events'::regclass,'public.fr_v23_reservation_events'::regclass,'public.fr_v23_expense_events'::regclass,'public.fr_v23_cycle_invites'::regclass,'public.fr_v23_cycle_invite_revocations'::regclass,'public.fr_v23_identity_invite_bindings'::regclass,'public.fr_v23_admin_invite_bindings'::regclass]) LOOP
 EXECUTE format('ALTER TABLE %s ENABLE ROW LEVEL SECURITY',t);
 EXECUTE format('ALTER TABLE %s FORCE ROW LEVEL SECURITY',t);
 EXECUTE format('REVOKE ALL ON %s FROM PUBLIC,frcaixinha_app_role,frcaixinha_auth_role,frcaixinha_verifier_role',t);
 EXECUTE format('CREATE TRIGGER immutable_row BEFORE UPDATE OR DELETE ON %s FOR EACH ROW EXECUTE FUNCTION public.fr_v23_immutable()',t);
 EXECUTE format('CREATE TRIGGER immutable_truncate BEFORE TRUNCATE ON %s FOR EACH STATEMENT EXECUTE FUNCTION public.fr_v23_immutable()',t);
 END LOOP;
END $$;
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
-- Canonical license: a reconciled, in-term synthetic entitlement linked to its exact
-- preparation, price version, Contract A and payer. Never treats a pending payment as a license.
CREATE FUNCTION public.fr_v23_license(p_tenant uuid,p_admin uuid)
RETURNS TABLE(members_limit int,quotas_limit int) LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE row_data record;upgrade_row record;refund_row record;n int:=0;
BEGIN
 FOR row_data IN SELECT pl.members_limit ml,pl.quotas_limit ql,e.valid_from vf,e.valid_until vu,
 e.id eid,e.plan_tier tier,sp.billing_period period,sp.price_version_id price_version,pi.expected_amount_cents paid
 FROM public.saas_license_entitlements e
 JOIN public.saas_subscription_preparations sp ON sp.id=e.preparation_id
 JOIN public.saas_payment_intents pi ON pi.id=e.payment_intent_id AND pi.preparation_id=sp.id
 JOIN public.platform_license_plans pl ON pl.tier=e.plan_tier
 JOIN public.platform_license_price_versions pv ON pv.id=sp.price_version_id AND pv.plan_tier=pl.tier
 JOIN public.contract_acceptances ca ON ca.id=sp.contract_acceptance_id
 JOIN public.contract_documents d ON d.id=ca.document_id
 WHERE e.tenant_id=p_tenant AND sp.tenant_id=p_tenant AND pi.tenant_id=p_tenant
 AND sp.admin_user_id=p_admin AND pi.admin_user_id=p_admin AND ca.user_id=p_admin
 AND ca.document_kind='PLATFORM_LICENSE' AND ca.tenant_id IS NULL AND d.document_kind='PLATFORM_LICENSE'
 AND d.published_at IS NOT NULL AND ca.accepted_at>=d.published_at
 AND e.plan_tier=sp.plan_tier AND pi.price_version_id=pv.id
 AND e.status='ACTIVE' AND e.valid_from<=clock_timestamp() AND e.valid_until>clock_timestamp()
 AND sp.status NOT IN ('CANCELED','PAUSED_NO_PAYMENT') AND pi.status='APPROVED'
 AND pi.provider='MERCADO_PAGO' AND pi.currency='BRL' AND pi.live_mode=false
 AND pi.provider_payment_id IS NOT NULL AND pi.paid_at IS NOT NULL AND pi.reconciled_at>=pi.paid_at
 AND pi.reconciled_at<=now() AND ca.accepted_at<=pi.paid_at
 AND pi.expected_amount_cents=(CASE sp.billing_period WHEN 'MONTHLY' THEN pv.monthly_price ELSE pv.annual_price END)*100
 AND pl.status='ACTIVE' AND pl.tier<>'AMPLIADO' AND pl.members_limit IS NOT NULL AND pl.quotas_limit IS NOT NULL
 FOR SHARE OF e,sp,pi,pl,pv,ca,d
 LOOP
 IF row_data.vf<=clock_timestamp() AND row_data.vu>clock_timestamp() THEN
 n:=n+1;members_limit:=row_data.ml;quotas_limit:=row_data.ql;
 -- A capacity overlay can only extend a currently verified original paid term.
 IF EXISTS(SELECT 1 FROM public.fr_v23_upgrade_segments u WHERE u.entitlement_id=row_data.eid) THEN
  SELECT a.members_limit ml,a.quotas_limit ql INTO upgrade_row
  FROM public.fr_v23_upgrade_segments u JOIN public.fr_v23_upgrade_applications a ON a.request_id=u.request_id
  JOIN public.fr_v23_upgrade_settlement_reviews r ON r.request_id=a.request_id
  JOIN public.fr_v23_plan_change_quotes q ON q.request_id=r.request_id
  JOIN public.platform_license_price_versions v ON v.id=a.target_price_version
  WHERE u.entitlement_id=row_data.eid AND a.tenant_id=p_tenant AND r.tenant_id=p_tenant AND q.tenant_id=p_tenant
   AND a.actor=p_admin AND r.actor=p_admin AND q.actor=p_admin AND a.reviewer=r.reviewer
   AND a.offer_hash=q.snapshot_hash AND a.settlement_hash=r.evidence_hash AND q.accepted_at IS NOT NULL
   AND q.accepted_at<=r.recorded_at AND r.recorded_at<=a.applied_at AND a.applied_at<q.expires_at
   AND a.applied_at<=clock_timestamp() AND row_data.tier='ESSENCIAL' AND v.plan_tier='INTERMEDIARIO'
   AND q.snapshot->>'target_price_version'=v.id::text AND q.snapshot->>'target_tier'='INTERMEDIARIO'
   AND q.snapshot->>'current_tier'='ESSENCIAL' AND q.snapshot->>'decision'='UPGRADE_REVIEW'
   AND (q.snapshot->>'members_limit')::int=a.members_limit AND (q.snapshot->>'quotas_limit')::int=a.quotas_limit
   AND u.period=row_data.period AND u.period_start=row_data.vf AND u.period_end=row_data.vu
   AND u.base_price_version=row_data.price_version AND u.paid_cents=row_data.paid
   AND a.members_limit>=row_data.ml AND a.quotas_limit>=row_data.ql
   AND EXISTS(SELECT 1 FROM public.audit_events au WHERE au.tenant_id=p_tenant AND au.actor_id=a.reviewer
    AND au.action='CI_UPGRADE_APPLIED' AND au.object_id=a.request_id::text AND au.evidence_ref=a.settlement_hash)
   AND EXISTS(SELECT 1 FROM public.audit_events au WHERE au.tenant_id=p_tenant AND au.actor_id=r.reviewer
    AND au.action='CI_UPGRADE_SETTLEMENT_REVIEW' AND au.object_id=r.request_id::text AND au.evidence_ref=r.evidence_hash)
   AND EXISTS(SELECT 1 FROM jsonb_array_elements(q.snapshot->'segments') x
    WHERE x->>'entitlement_id'=u.entitlement_id::text AND x->>'price_version'=u.base_price_version::text
    AND x->>'period'=u.period AND (x->>'period_start')::timestamptz=u.period_start AND (x->>'period_end')::timestamptz=u.period_end
    AND (x->>'paid_cents')::bigint=u.paid_cents AND (x->>'target_cents')::bigint=u.target_cents
    AND (x->>'difference_cents')::bigint=u.difference_cents)
   AND r.gross_cents=(SELECT sum(z.difference_cents) FROM public.fr_v23_upgrade_segments z WHERE z.request_id=a.request_id)
   AND jsonb_array_length(q.snapshot->'segments')=(SELECT count(*) FROM public.fr_v23_upgrade_segments z WHERE z.request_id=a.request_id);
  IF NOT FOUND THEN RAISE EXCEPTION 'upgrade evidence incompatible' USING ERRCODE='42501'; END IF;
  -- The immutable full-refund proof disables only the additional capacity.
  SELECT f.* INTO refund_row FROM public.fr_v23_upgrade_refunds f JOIN public.fr_v23_upgrade_segments u ON u.request_id=f.request_id
   WHERE u.entitlement_id=row_data.eid;
  IF FOUND THEN
   IF NOT EXISTS(SELECT 1 FROM public.fr_v23_upgrade_settlement_reviews r WHERE r.request_id=refund_row.request_id
      AND r.tenant_id=p_tenant AND refund_row.tenant_id=p_tenant AND r.reviewer=refund_row.reviewer
      AND r.evidence_hash=refund_row.settlement_hash AND r.gross_cents=refund_row.refunded_cents
      AND refund_row.recorded_at>=r.recorded_at AND refund_row.recorded_at<=clock_timestamp()
      AND refund_row.evidence->>'settlement_hash'=r.evidence_hash
      AND refund_row.evidence->>'provider_id'=r.provider_payment_id
      AND (refund_row.evidence->>'refunded_cents')::bigint=r.gross_cents
      AND refund_row.evidence->>'had_application'='true'
      AND EXISTS(SELECT 1 FROM public.audit_events au WHERE au.tenant_id=p_tenant AND au.actor_id=refund_row.reviewer
        AND au.action='CI_UPGRADE_REFUNDED' AND au.object_id=refund_row.request_id::text AND au.evidence_ref=refund_row.evidence_hash))
   THEN RAISE EXCEPTION 'upgrade refund evidence incompatible' USING ERRCODE='42501'; END IF;
  ELSE
   members_limit:=upgrade_row.ml;quotas_limit:=upgrade_row.ql;
  END IF;
 END IF;
 END IF;
 END LOOP;
 IF n<>1 THEN RAISE EXCEPTION 'license missing or ambiguous' USING ERRCODE='42501'; END IF;
 RETURN NEXT;
END $$;
CREATE FUNCTION public.fr_v23_preview(p_token text,p_tenant uuid,p_request uuid,p_start date,p_first date,p_last date,p_close date,p_quota bigint,p_bps int,p_late int,p_comp int,p_mode text,p_doc uuid)
RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE a uuid;doc_hash text;acc uuid;
BEGIN
 a:=public.fr_v23_actor(p_token,p_tenant,true);
 SELECT d.sha256,x.id INTO doc_hash,acc FROM public.contract_documents d JOIN public.contract_acceptances x ON x.document_id=d.id
 WHERE d.id=p_doc AND d.document_kind='TENANT_MEMBERSHIP' AND d.published_at IS NOT NULL
 AND x.user_id=a AND x.tenant_id=p_tenant AND x.accepted_at>=d.published_at;
 IF acc IS NULL THEN RAISE EXCEPTION 'contract missing' USING ERRCODE='42501'; END IF;
 RETURN encode(public.digest(jsonb_build_array('FR_V23_POLICY_V1',p_tenant,a,p_request,p_doc,doc_hash,acc,
 to_char(p_start,'YYYY-MM-DD'),to_char(p_first,'YYYY-MM-DD'),to_char(p_last,'YYYY-MM-DD'),to_char(p_close,'YYYY-MM-DD'),
 p_quota,p_bps,p_late,p_comp,p_mode)::text,'sha256'),'hex');
END $$;
CREATE FUNCTION public.fr_v23_cycle(p_token text,p_tenant uuid,p_request uuid,p_start date,p_first date,p_last date,p_close date,p_quota bigint,p_bps int,p_late int,p_comp int,p_mode text,p_doc uuid,p_hash text)
RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE a uuid;c uuid;prior record;n int;acc uuid;expected_hash text;
BEGIN
 a:=public.fr_v23_actor(p_token,p_tenant,true);
 PERFORM pg_advisory_xact_lock(hashtextextended(p_tenant::text,41320));
 IF p_request IS NULL OR p_start IS NULL OR p_first IS NULL OR p_last IS NULL OR p_close IS NULL
 OR NOT(p_start<=p_first AND p_first<=p_last AND p_last<=p_close)
 OR p_quota IS NULL OR p_quota NOT BETWEEN 1 AND 100000000 OR p_bps IS NULL OR p_bps NOT BETWEEN 0 AND 10000
 OR p_late IS NULL OR p_late NOT BETWEEN 1 AND 3650 OR p_comp IS NULL OR p_comp NOT BETWEEN 1 AND 120
 OR p_mode IS NULL OR p_mode NOT IN ('MANUAL','MERCADO_PAGO','HYBRID') THEN RAISE EXCEPTION 'invalid policy' USING ERRCODE='22023'; END IF;
 n:=(extract(year FROM p_last)::int-extract(year FROM p_first)::int)*12+extract(month FROM p_last)::int-extract(month FROM p_first)::int;
 IF n NOT BETWEEN 0 AND 119 OR (p_first+make_interval(months=>n))::date<>p_last THEN RAISE EXCEPTION 'anchor' USING ERRCODE='22023'; END IF;
 expected_hash:=public.fr_v23_preview(p_token,p_tenant,p_request,p_start,p_first,p_last,p_close,p_quota,p_bps,p_late,p_comp,p_mode,p_doc);
 IF p_hash IS DISTINCT FROM expected_hash THEN RAISE EXCEPTION 'policy hash mismatch' USING ERRCODE='23514'; END IF;
 SELECT p.*,cy.start_date,cy.settlement_date INTO prior FROM public.fr_v23_policy p JOIN public.cycles cy ON cy.id=p.cycle_id WHERE p.tenant_id=p_tenant AND p.request_id=p_request;
 IF FOUND THEN
 IF (prior.actor,prior.start_date,prior.first_due,prior.last_due,prior.settlement_date,prior.quota_cents,prior.admin_bps,prior.late_days,prior.late_competences,prior.mode,prior.document_id)
 IS DISTINCT FROM (a,p_start,p_first,p_last,p_close,p_quota,p_bps,p_late,p_comp,p_mode,p_doc)
 THEN RAISE EXCEPTION 'idempotency conflict' USING ERRCODE='23505'; END IF; RETURN prior.cycle_id; END IF;
 PERFORM * FROM public.fr_v23_license(p_tenant,a);
 SELECT x.id INTO acc FROM public.contract_acceptances x WHERE x.user_id=a AND x.tenant_id=p_tenant AND x.document_id=p_doc;
 IF acc IS NULL THEN RAISE EXCEPTION 'contract missing' USING ERRCODE='42501'; END IF;
 INSERT INTO public.cycles(tenant_id,year,start_date,end_date,settlement_date,status) VALUES(p_tenant,extract(year FROM p_start)::int,p_start,p_close,p_close,'ABERTO') RETURNING id INTO c;
 INSERT INTO public.fr_v23_policy(cycle_id,tenant_id,request_id,actor,document_id,admin_acceptance_id,policy_hash,
 first_due,last_due,quota_cents,admin_bps,late_days,late_competences,mode)
 VALUES(c,p_tenant,p_request,a,p_doc,acc,p_hash,p_first,p_last,p_quota,p_bps,p_late,p_comp,p_mode);
 RETURN c;
END $$;
CREATE FUNCTION public.fr_v23_live_invite(p_tenant uuid,p_cycle uuid,p_member uuid)
RETURNS uuid LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 SELECT i.id FROM public.fr_v23_cycle_invites i
 JOIN public.fr_v23_policy p ON p.cycle_id=i.cycle_id AND p.tenant_id=i.tenant_id AND p.policy_hash=i.policy_hash
 JOIN public.cycles c ON c.id=i.cycle_id AND c.tenant_id=i.tenant_id
 JOIN public.tenants t ON t.id=i.tenant_id AND t.admin_user_id=i.actor AND t.status='ATIVO'
 JOIN public.memberships me ON me.id=i.membership_id AND me.tenant_id=i.tenant_id AND me.role='TENANT_MEMBER' AND me.status='ATIVA'
 JOIN public.users u ON u.id=me.user_id AND u.status='ACTIVE' AND u.email_verified_at IS NOT NULL
 JOIN public.memberships adm ON adm.tenant_id=t.id AND adm.user_id=i.actor AND adm.role='TENANT_ADMIN' AND adm.status='ATIVA'
 JOIN public.users au ON au.id=i.actor AND au.status='ACTIVE'
 WHERE i.tenant_id=p_tenant AND i.cycle_id=p_cycle AND i.membership_id=p_member
 AND c.status='ABERTO' AND i.expires_at>clock_timestamp()
 AND NOT EXISTS(SELECT 1 FROM public.fr_v23_cycle_invite_revocations r WHERE r.invite_id=i.id)
$$;
CREATE FUNCTION public.fr_v23_invite(p_token text,p_tenant uuid,p_cycle uuid,p_member uuid,p_joined date,p_quotas int,p_expires timestamptz)
RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE a uuid;p record;i record;m record;result_id uuid;
BEGIN
 a:=public.fr_v23_actor(p_token,p_tenant,true);
 PERFORM pg_advisory_xact_lock(hashtextextended(p_tenant::text,41320));
 SELECT pol.*,c.start_date INTO p FROM public.fr_v23_policy pol JOIN public.cycles c ON c.id=pol.cycle_id
 WHERE pol.tenant_id=p_tenant AND pol.cycle_id=p_cycle AND c.status='ABERTO';
 IF NOT FOUND THEN RAISE EXCEPTION 'scope' USING ERRCODE='42501'; END IF;
 SELECT me.id,me.joined_at INTO m FROM public.memberships me JOIN public.users u ON u.id=me.user_id
 WHERE me.id=p_member AND me.tenant_id=p_tenant AND me.role='TENANT_MEMBER' AND me.status='ATIVA'
 AND u.status='ACTIVE' AND u.email_verified_at IS NOT NULL FOR SHARE OF me,u;
 IF NOT FOUND THEN RAISE EXCEPTION 'identity not verified or outside scope' USING ERRCODE='42501'; END IF;
 IF p_joined IS NULL OR p_joined<p.start_date OR p_joined>p.last_due OR p_joined<m.joined_at
 OR p_quotas IS NULL OR p_quotas NOT BETWEEN 1 AND 400 OR p.quota_cents*p_quotas>100000000
 OR p_expires IS NULL OR NOT isfinite(p_expires) THEN RAISE EXCEPTION 'invalid invitation' USING ERRCODE='22023'; END IF;
 SELECT * INTO i FROM public.fr_v23_cycle_invites WHERE cycle_id=p_cycle AND membership_id=p_member;
 IF FOUND THEN
 IF (i.actor,i.policy_hash,i.joined,i.quotas,i.expires_at) IS DISTINCT FROM (a,p.policy_hash,p_joined,p_quotas,p_expires)
 THEN RAISE EXCEPTION 'invitation conflict' USING ERRCODE='23505'; END IF;
 RETURN i.id; END IF;
 IF p_expires<=clock_timestamp() THEN RAISE EXCEPTION 'expired invitation' USING ERRCODE='22023'; END IF;
 PERFORM * FROM public.fr_v23_license(p_tenant,a);
 INSERT INTO public.fr_v23_cycle_invites(tenant_id,cycle_id,membership_id,actor,policy_hash,joined,quotas,expires_at)
 VALUES(p_tenant,p_cycle,p_member,a,p.policy_hash,p_joined,p_quotas,p_expires) RETURNING id INTO result_id;
 RETURN result_id;
END $$;
CREATE FUNCTION public.fr_v23_revoke_invite(p_token text,p_tenant uuid,p_cycle uuid,p_invite uuid)
RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE a uuid;i record;
BEGIN
 a:=public.fr_v23_actor(p_token,p_tenant,true);
 PERFORM pg_advisory_xact_lock(hashtextextended(p_tenant::text,41320));
 SELECT * INTO i FROM public.fr_v23_cycle_invites WHERE id=p_invite AND tenant_id=p_tenant AND cycle_id=p_cycle;
 IF NOT FOUND THEN RAISE EXCEPTION 'scope' USING ERRCODE='42501'; END IF;
 IF EXISTS(SELECT 1 FROM public.fr_v23_member_consent c WHERE c.cycle_id=p_cycle AND c.membership_id=i.membership_id)
 THEN RAISE EXCEPTION 'consent already registered' USING ERRCODE='23514'; END IF;
 INSERT INTO public.fr_v23_cycle_invite_revocations(invite_id,actor) VALUES(p_invite,a) ON CONFLICT(invite_id) DO NOTHING;
 RETURN 'REVOKED';
END $$;
CREATE FUNCTION public.fr_v23_member_policy_allowed(p_actor uuid,p_tenant uuid,p_cycle uuid)
RETURNS boolean LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 SELECT EXISTS(SELECT 1 FROM public.memberships m WHERE m.tenant_id=p_tenant AND m.user_id=p_actor
 AND m.role='TENANT_MEMBER' AND m.status='ATIVA' AND
 (EXISTS(SELECT 1 FROM public.fr_v23_member_consent co WHERE co.cycle_id=p_cycle AND co.membership_id=m.id)
 OR public.fr_v23_live_invite(p_tenant,p_cycle,m.id) IS NOT NULL))
$$;
CREATE FUNCTION public.fr_v23_read_policy(p_token text,p_tenant uuid,p_cycle uuid)
RETURNS TABLE(policy_hash text,document_id uuid,document_hash text,start_date date,first_due date,last_due date,closing date,
 quota_cents bigint,admin_bps int,late_days int,late_competences int,mode text)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE a uuid;
BEGIN
 a:=public.fr_v23_actor(p_token,p_tenant,false);
 IF EXISTS(SELECT 1 FROM public.sessions s WHERE s.token_hash=encode(public.digest(p_token,'sha256'),'hex') AND s.active_role='TENANT_MEMBER')
 AND NOT public.fr_v23_member_policy_allowed(a,p_tenant,p_cycle)
 THEN RAISE EXCEPTION 'scope' USING ERRCODE='42501'; END IF;
 RETURN QUERY SELECT p.policy_hash,p.document_id,d.sha256::text,c.start_date,p.first_due,p.last_due,c.settlement_date,
 p.quota_cents,p.admin_bps,p.late_days,p.late_competences,p.mode
 FROM public.fr_v23_policy p JOIN public.cycles c ON c.id=p.cycle_id JOIN public.contract_documents d ON d.id=p.document_id
 WHERE p.tenant_id=p_tenant AND p.cycle_id=p_cycle;
 IF NOT FOUND THEN RAISE EXCEPTION 'scope' USING ERRCODE='42501'; END IF;
END $$;
CREATE FUNCTION public.fr_v23_accept_policy(p_token text,p_tenant uuid,p_cycle uuid,p_hash text,p_joined date,p_quotas int)
RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE a uuid;m uuid;acc uuid;p record;prior record;cid uuid;i record;
BEGIN
 a:=public.fr_v23_actor(p_token,p_tenant,false);
 PERFORM pg_advisory_xact_lock(hashtextextended(p_tenant::text,41320));
 SELECT pol.*,c.start_date INTO p FROM public.fr_v23_policy pol JOIN public.cycles c ON c.id=pol.cycle_id
 WHERE pol.tenant_id=p_tenant AND pol.cycle_id=p_cycle AND c.status='ABERTO';
 IF NOT FOUND THEN RAISE EXCEPTION 'scope' USING ERRCODE='42501'; END IF;
 IF p_hash IS DISTINCT FROM p.policy_hash THEN RAISE EXCEPTION 'policy hash mismatch' USING ERRCODE='23514'; END IF;
 IF p_joined IS NULL OR p_joined<p.start_date OR p_joined>p.last_due OR p_quotas IS NULL OR p_quotas NOT BETWEEN 1 AND 400
 OR p.quota_cents*p_quotas>100000000 THEN RAISE EXCEPTION 'invalid admission' USING ERRCODE='22023'; END IF;
 SELECT me.id,x.id INTO m,acc FROM public.memberships me JOIN public.contract_acceptances x ON x.user_id=me.user_id AND x.tenant_id=me.tenant_id
 JOIN public.contract_documents d ON d.id=x.document_id
 JOIN public.sessions se ON se.user_id=me.user_id AND se.active_tenant_id=me.tenant_id
 WHERE me.tenant_id=p_tenant AND me.user_id=a AND me.role='TENANT_MEMBER' AND me.status='ATIVA' AND me.joined_at<=p_joined
 AND se.token_hash=encode(public.digest(p_token,'sha256'),'hex') AND se.active_role='TENANT_MEMBER'
 AND x.document_id=p.document_id AND x.accepted_at>=d.published_at;
 IF m IS NULL OR acc IS NULL THEN RAISE EXCEPTION 'member acceptance missing' USING ERRCODE='42501'; END IF;
 SELECT * INTO prior FROM public.fr_v23_member_consent WHERE cycle_id=p_cycle AND membership_id=m;
 IF FOUND THEN
 IF (prior.actor,prior.acceptance_id,prior.policy_hash,prior.joined,prior.quotas) IS DISTINCT FROM (a,acc,p_hash,p_joined,p_quotas)
 THEN RAISE EXCEPTION 'consent conflict' USING ERRCODE='23505'; END IF; RETURN prior.id; END IF;
 SELECT * INTO i FROM public.fr_v23_cycle_invites WHERE id=public.fr_v23_live_invite(p_tenant,p_cycle,m);
 IF NOT FOUND THEN RAISE EXCEPTION 'cycle invitation missing' USING ERRCODE='42501'; END IF;
 IF (i.joined,i.quotas) IS DISTINCT FROM (p_joined,p_quotas)
 THEN RAISE EXCEPTION 'invitation terms mismatch' USING ERRCODE='23514'; END IF;
 PERFORM * FROM public.fr_v23_license(p_tenant,i.actor);
 INSERT INTO public.fr_v23_member_consent(cycle_id,membership_id,acceptance_id,actor,policy_hash,joined,quotas)
 VALUES(p_cycle,m,acc,a,p_hash,p_joined,p_quotas) RETURNING id INTO cid;RETURN cid;
END $$;
-- M42525: internal canonical capacity calculation, shared by admission and
-- synthetic commercial plan review. Suspension alone is not proof of a freed
-- seat. Historical admissions in unsettled cycles remain occupied.
CREATE FUNCTION public.fr_v23_capacity_usage(p_tenant uuid)
RETURNS TABLE(members_used bigint,quotas_used bigint)
LANGUAGE sql STABLE SECURITY INVOKER SET search_path=pg_catalog,pg_temp AS $$
 SELECT
 (SELECT count(*) FROM (
  SELECT m.id FROM public.memberships m
  WHERE m.tenant_id=p_tenant AND m.role='TENANT_MEMBER' AND m.status IN ('ATIVA','SUSPENSA')
  UNION SELECT ad.membership_id FROM public.fr_v23_admission ad
  JOIN public.cycles c ON c.id=ad.cycle_id WHERE c.tenant_id=p_tenant AND c.status<>'LIQUIDADO'
 ) used),
 (SELECT count(*) FROM public.quotas q WHERE q.tenant_id=p_tenant AND q.status='ATIVA')
 + (SELECT coalesce(sum(ad.quotas),0) FROM public.fr_v23_admission ad
 JOIN public.cycles c ON c.id=ad.cycle_id WHERE c.tenant_id=p_tenant AND c.status<>'LIQUIDADO');
$$;
CREATE FUNCTION public.fr_v23_admit_internal(p_actor uuid,p_tenant uuid,p_cycle uuid,p_member uuid,p_joined date,p_quotas int)
RETURNS int LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,pg_temp AS $$
DECLARE a uuid:=p_actor;p record;acc uuid;consent uuid;prior record;n int;lim record;used record;
BEGIN
 -- Shared owner-only algorithm; callers must authenticate the actor.
 PERFORM pg_advisory_xact_lock(hashtextextended(p_tenant::text,41320));
 IF NOT EXISTS(SELECT 1 FROM public.tenants t JOIN public.users u ON u.id=t.admin_user_id
 JOIN public.memberships m ON m.tenant_id=t.id AND m.user_id=u.id
 WHERE t.id=p_tenant AND t.admin_user_id=a AND t.status='ATIVO' AND u.status='ACTIVE'
 AND NOT u.is_master AND m.role='TENANT_ADMIN' AND m.status='ATIVA' FOR SHARE OF t,u,m)
 THEN RAISE EXCEPTION 'denied' USING ERRCODE='42501'; END IF;
 SELECT pol.*,c.start_date INTO p FROM public.fr_v23_policy pol JOIN public.cycles c ON c.id=pol.cycle_id WHERE pol.tenant_id=p_tenant AND pol.cycle_id=p_cycle AND c.status='ABERTO';
 IF NOT FOUND THEN RAISE EXCEPTION 'scope' USING ERRCODE='42501'; END IF;
 IF p_joined IS NULL OR p_joined<p.start_date OR p_joined>p.last_due OR p_quotas IS NULL OR p_quotas NOT BETWEEN 1 AND 400 OR p.quota_cents*p_quotas>100000000
 THEN RAISE EXCEPTION 'invalid admission' USING ERRCODE='22023'; END IF;
 SELECT x.id INTO acc FROM public.memberships m JOIN public.contract_acceptances x ON x.user_id=m.user_id AND x.tenant_id=m.tenant_id
 WHERE m.id=p_member AND m.tenant_id=p_tenant AND m.role='TENANT_MEMBER' AND m.status='ATIVA' AND x.document_id=p.document_id AND m.joined_at<=p_joined
 FOR SHARE OF m,x;
 IF acc IS NULL THEN RAISE EXCEPTION 'member acceptance missing' USING ERRCODE='42501'; END IF;
 SELECT c.id INTO consent FROM public.fr_v23_member_consent c JOIN public.memberships m ON m.id=c.membership_id
 WHERE c.cycle_id=p_cycle AND c.membership_id=p_member AND c.actor=m.user_id AND c.acceptance_id=acc
 AND c.policy_hash=p.policy_hash AND c.joined=p_joined AND c.quotas=p_quotas;
 SELECT * INTO prior FROM public.fr_v23_admission WHERE cycle_id=p_cycle AND membership_id=p_member;
 IF FOUND THEN IF (prior.joined,prior.quotas,prior.acceptance_id,prior.consent_id) IS DISTINCT FROM (p_joined,p_quotas,acc,consent) THEN RAISE EXCEPTION 'admission conflict' USING ERRCODE='23505'; END IF;
 RETURN (SELECT count(*)::int FROM public.contributions WHERE cycle_id=p_cycle AND membership_id=p_member); END IF;
 IF consent IS NULL THEN RAISE EXCEPTION 'specific cycle consent missing' USING ERRCODE='42501'; END IF;
 SELECT * INTO lim FROM public.fr_v23_license(p_tenant,a);
 -- Conservative CI fence, not a new commercial entitlement or release rule.
 SELECT * INTO STRICT used FROM public.fr_v23_capacity_usage(p_tenant);
 IF used.members_used>lim.members_limit OR used.quotas_used+p_quotas>lim.quotas_limit
 THEN RAISE EXCEPTION 'capacity' USING ERRCODE='23514'; END IF;
 INSERT INTO public.fr_v23_admission(cycle_id,membership_id,acceptance_id,consent_id,joined,quotas) VALUES(p_cycle,p_member,acc,consent,p_joined,p_quotas);
 INSERT INTO public.contributions(tenant_id,cycle_id,membership_id,competence,due_date,amount_due)
 SELECT p_tenant,p_cycle,p_member,to_char(d,'YYYY-MM'),d,p.quota_cents*p_quotas::numeric/100
 FROM (SELECT (p.first_due+make_interval(months=>i))::date d FROM generate_series(0,119) i) q WHERE d>=p_joined AND d<=p.last_due;
 GET DIAGNOSTICS n=ROW_COUNT; RETURN n;
END $$;
CREATE FUNCTION public.fr_v23_admit(p_token text,p_tenant uuid,p_cycle uuid,p_member uuid,p_joined date,p_quotas int)
RETURNS int LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE a uuid;
BEGIN
 a:=public.fr_v23_actor(p_token,p_tenant,true);
 PERFORM pg_advisory_xact_lock(hashtextextended(p_tenant::text,41320));
 a:=public.fr_v23_actor(p_token,p_tenant,true);
 RETURN public.fr_v23_admit_internal(a,p_tenant,p_cycle,p_member,p_joined,p_quotas);
END $$;
CREATE FUNCTION public.fr_v23_state(p_id uuid) RETURNS text LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 SELECT CASE WHEN EXISTS(SELECT 1 FROM public.fr_v23_events WHERE receipt_id=p_id AND action='REVERSE') THEN 'REVERSED'
 WHEN EXISTS(SELECT 1 FROM public.fr_v23_events WHERE receipt_id=p_id AND action='CONTEST') THEN 'CONTESTED'
 WHEN EXISTS(SELECT 1 FROM public.fr_v23_events WHERE receipt_id=p_id AND action='CONFIRM') THEN 'CONFIRMED' ELSE 'PENDING' END
$$;
-- Both channels acquire the same tenant lock. Canonical Pix intent only;
-- no PSP settlement is accepted for V2.3 until a trusted worker is reviewed.
CREATE FUNCTION public.fr_v23_pix_exclusion() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE c record;
BEGIN
 IF TG_OP='UPDATE' THEN
 IF EXISTS(SELECT 1 FROM public.contributions co JOIN public.fr_v23_policy p ON p.cycle_id=co.cycle_id WHERE co.id=OLD.contribution_id)
 AND (OLD.tenant_id,OLD.contribution_id,OLD.loan_installment_id,OLD.payer_user_id,OLD.amount_cents,OLD.idempotency_key)
 IS DISTINCT FROM (NEW.tenant_id,NEW.contribution_id,NEW.loan_installment_id,NEW.payer_user_id,NEW.amount_cents,NEW.idempotency_key)
 THEN RAISE EXCEPTION 'intent scope immutable' USING ERRCODE='23514'; END IF;
 IF OLD.status IN ('EXPIRADO','REJEITADO') AND NEW.status IS DISTINCT FROM OLD.status
 AND EXISTS(SELECT 1 FROM public.contributions co JOIN public.fr_v23_policy p ON p.cycle_id=co.cycle_id WHERE co.id=OLD.contribution_id)
 THEN RAISE EXCEPTION 'terminal intent' USING ERRCODE='23514'; END IF;
 END IF;
 SELECT co.tenant_id,co.id,co.cycle_id,p.mode,cy.status,m.user_id INTO c
 FROM public.contributions co JOIN public.fr_v23_policy p ON p.cycle_id=co.cycle_id
 JOIN public.cycles cy ON cy.id=co.cycle_id JOIN public.memberships m ON m.id=co.membership_id
 WHERE co.id=NEW.contribution_id;
 IF NOT FOUND THEN RETURN NEW; END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended(c.tenant_id::text,41320));
 IF NEW.tenant_id IS DISTINCT FROM c.tenant_id OR NEW.payer_user_id IS DISTINCT FROM c.user_id
 OR NEW.loan_installment_id IS NOT NULL OR c.mode='MANUAL' OR c.status<>'ABERTO'
 THEN RAISE EXCEPTION 'intent scope/mode' USING ERRCODE='23514'; END IF;
 -- M41920: no terminal label, clock expiry or client-supplied proof releases a claim.
 IF NEW.status='LIQUIDADO_CONFIRMADO' OR NEW.reconciled_at IS NOT NULL OR NEW.reconciliation_proof IS NOT NULL
 THEN RAISE EXCEPTION 'trusted PSP settlement unavailable' USING ERRCODE='23514'; END IF;
 IF TG_OP='INSERT' THEN
 IF NEW.status<>'PENDENTE' OR EXISTS(SELECT 1 FROM public.pix_payment_intents i WHERE i.contribution_id=c.id)
 THEN RAISE EXCEPTION 'new attempt requires independent terminal evidence' USING ERRCODE='23514'; END IF;
 END IF;
 IF NEW.status NOT IN ('EXPIRADO','REJEITADO') THEN
 IF EXISTS(SELECT 1 FROM public.fr_v23_receipts r WHERE r.contribution_id=c.id AND public.fr_v23_state(r.id)<>'REVERSED')
 OR EXISTS(SELECT 1 FROM public.pix_payment_intents i WHERE i.contribution_id=c.id AND i.id<>NEW.id AND i.status NOT IN ('EXPIRADO','REJEITADO'))
 OR NEW.amount_cents>(SELECT (co.amount_due-co.amount_paid)*100 FROM public.contributions co WHERE co.id=c.id)
 THEN RAISE EXCEPTION 'exclusive channel or amount' USING ERRCODE='23514'; END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER fr_v23_pix_channel BEFORE INSERT OR UPDATE ON public.pix_payment_intents
 FOR EACH ROW EXECUTE FUNCTION public.fr_v23_pix_exclusion();
CREATE FUNCTION public.fr_v23_pix_no_delete() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 IF EXISTS(SELECT 1 FROM public.contributions co JOIN public.fr_v23_policy p ON p.cycle_id=co.cycle_id WHERE co.id=OLD.contribution_id)
 THEN RAISE EXCEPTION 'intent history immutable' USING ERRCODE='23514'; END IF;
 RETURN OLD;
END $$;
CREATE TRIGGER fr_v23_pix_history BEFORE DELETE ON public.pix_payment_intents FOR EACH ROW EXECUTE FUNCTION public.fr_v23_pix_no_delete();
CREATE FUNCTION public.fr_v23_record(p_token text,p_tenant uuid,p_request uuid,p_contribution uuid,p_cents bigint,p_method text,p_date date,p_ref text,p_evidence text)
RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE a uuid;c record;prior record;rid uuid;pending bigint;
BEGIN
 a:=public.fr_v23_actor(p_token,p_tenant,true);PERFORM pg_advisory_xact_lock(hashtextextended(p_tenant::text,41320));
 SELECT * INTO prior FROM public.fr_v23_receipts WHERE tenant_id=p_tenant AND request_id=p_request;
 IF FOUND THEN IF (prior.actor,prior.contribution_id,prior.cents,prior.method,prior.occurred,prior.reference,prior.evidence) IS DISTINCT FROM (a,p_contribution,p_cents,p_method,p_date,p_ref,p_evidence)
 THEN RAISE EXCEPTION 'idempotency conflict' USING ERRCODE='23505'; END IF; RETURN prior.id; END IF;
 SELECT co.*,cy.settlement_date,p.mode,ad.joined INTO c FROM public.contributions co JOIN public.cycles cy ON cy.id=co.cycle_id
 JOIN public.fr_v23_policy p ON p.cycle_id=co.cycle_id JOIN public.fr_v23_admission ad ON ad.cycle_id=co.cycle_id AND ad.membership_id=co.membership_id
 WHERE co.id=p_contribution AND co.tenant_id=p_tenant AND cy.tenant_id=p_tenant AND cy.status='ABERTO' FOR UPDATE OF co;
 IF NOT FOUND OR c.mode='MERCADO_PAGO' THEN RAISE EXCEPTION 'scope/mode' USING ERRCODE='42501'; END IF;
 IF p_request IS NULL OR p_cents IS NULL OR p_cents NOT BETWEEN 1 AND 100000000 OR p_date IS NULL OR p_date<c.joined OR p_date>c.settlement_date
 OR p_method IS NULL OR p_method NOT IN ('DINHEIRO','PIX_EXTERNO','TRANSFERENCIA','DEPOSITO')
 OR p_ref IS NULL OR btrim(p_ref)<>p_ref OR length(p_ref) NOT BETWEEN 3 AND 100 OR p_evidence IS NULL OR btrim(p_evidence)<>p_evidence OR length(p_evidence) NOT BETWEEN 3 AND 160
 THEN RAISE EXCEPTION 'invalid receipt' USING ERRCODE='22023'; END IF;
 IF EXISTS(SELECT 1 FROM public.pix_payment_intents WHERE contribution_id=c.id)
 THEN RAISE EXCEPTION 'PSP history requires independent reconciliation' USING ERRCODE='23514'; END IF;
 SELECT coalesce(sum(cents),0) INTO pending FROM public.fr_v23_receipts WHERE contribution_id=c.id AND public.fr_v23_state(id)='PENDING';
 IF p_cents+pending>(c.amount_due-c.amount_paid)*100 THEN RAISE EXCEPTION 'overpayment' USING ERRCODE='23514'; END IF;
 INSERT INTO public.fr_v23_receipts(tenant_id,cycle_id,contribution_id,request_id,actor,cents,method,occurred,reference,evidence)
 VALUES(p_tenant,c.cycle_id,c.id,p_request,a,p_cents,p_method,p_date,p_ref,p_evidence) RETURNING id INTO rid;RETURN rid;
END $$;
CREATE FUNCTION public.fr_v23_review(p_token text,p_tenant uuid,p_receipt uuid,p_action text,p_request uuid,p_date date,p_evidence text)
RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE a uuid;r record;c record;prior record;st text;tx uuid;cash uuid;capital uuid;delta bigint;
BEGIN
 IF p_action IS NULL OR p_action NOT IN ('CONFIRM','CONTEST','REVERSE') THEN RAISE EXCEPTION 'invalid action' USING ERRCODE='22023'; END IF;
 a:=public.fr_v23_actor(p_token,p_tenant,p_action<>'CONTEST');PERFORM pg_advisory_xact_lock(hashtextextended(p_tenant::text,41320));
 SELECT * INTO r FROM public.fr_v23_receipts WHERE id=p_receipt AND tenant_id=p_tenant;
 IF NOT FOUND THEN RAISE EXCEPTION 'scope' USING ERRCODE='42501'; END IF;
 SELECT co.*,cy.settlement_date,p.mode,m.user_id INTO c FROM public.contributions co JOIN public.cycles cy ON cy.id=co.cycle_id
 JOIN public.fr_v23_policy p ON p.cycle_id=co.cycle_id JOIN public.memberships m ON m.id=co.membership_id
 WHERE co.id=r.contribution_id AND co.tenant_id=p_tenant AND cy.status='ABERTO' FOR UPDATE OF co;
 IF NOT FOUND OR (p_action='CONTEST' AND (c.user_id<>a OR NOT EXISTS(SELECT 1 FROM public.sessions s WHERE s.token_hash=encode(public.digest(p_token,'sha256'),'hex') AND s.active_role='TENANT_MEMBER')))
 THEN RAISE EXCEPTION 'scope' USING ERRCODE='42501'; END IF;
 SELECT * INTO prior FROM public.fr_v23_events WHERE tenant_id=p_tenant AND request_id=p_request;
 IF FOUND THEN IF (prior.actor,prior.receipt_id,prior.action,prior.occurred,prior.evidence) IS DISTINCT FROM (a,p_receipt,p_action,p_date,p_evidence)
 THEN RAISE EXCEPTION 'idempotency conflict' USING ERRCODE='23505'; END IF; RETURN public.fr_v23_state(p_receipt); END IF;
 st:=public.fr_v23_state(p_receipt);
 IF p_request IS NULL OR p_date IS NULL OR p_date<r.occurred OR p_date>c.settlement_date OR p_evidence IS NULL OR btrim(p_evidence)<>p_evidence OR length(p_evidence) NOT BETWEEN 3 AND 160
 OR EXISTS(SELECT 1 FROM public.fr_v23_events WHERE receipt_id=p_receipt AND occurred>p_date)
 THEN RAISE EXCEPTION 'invalid review' USING ERRCODE='22023'; END IF;
 IF (p_action='CONFIRM' AND st<>'PENDING') OR (p_action='CONTEST' AND st<>'CONFIRMED') OR (p_action='REVERSE' AND st NOT IN ('CONFIRMED','CONTESTED'))
 THEN RAISE EXCEPTION 'transition' USING ERRCODE='23514'; END IF;
 IF p_action<>'CONTEST' THEN
 IF c.mode='MERCADO_PAGO' OR EXISTS(SELECT 1 FROM public.pix_payment_intents WHERE contribution_id=c.id
 AND (p_action='CONFIRM' OR status NOT IN ('EXPIRADO','REJEITADO')))
 THEN RAISE EXCEPTION 'PSP review' USING ERRCODE='23514'; END IF;
 delta:=CASE WHEN p_action='CONFIRM' THEN r.cents ELSE -r.cents END;
 IF c.amount_paid*100+delta NOT BETWEEN 0 AND c.amount_due*100 THEN RAISE EXCEPTION 'balance' USING ERRCODE='23514'; END IF;
 -- Preserve the legacy 20-character account code. A truncated UUID collision
 -- raises a unique violation; it never selects or credits a different cycle.
 INSERT INTO public.ledger_accounts(tenant_id,cycle_id,cycle_account_kind,account_code,account_name,account_type,balance_cents)
 VALUES(p_tenant,r.cycle_id,'MANUAL_DOCUMENTED','V23M'||left(replace(r.cycle_id::text,'-',''),16),'Recebimentos manuais documentados (não bancário)','ASSET',0),
       (p_tenant,r.cycle_id,'MEMBER_CAPITAL','V23C'||left(replace(r.cycle_id::text,'-',''),16),'Capital de membros documentado','EQUITY',0)
 ON CONFLICT(tenant_id,cycle_id,cycle_account_kind) DO NOTHING;
 SELECT id INTO cash FROM public.ledger_accounts WHERE tenant_id=p_tenant AND cycle_id=r.cycle_id AND cycle_account_kind='MANUAL_DOCUMENTED' AND account_type='ASSET' FOR UPDATE;
 SELECT id INTO capital FROM public.ledger_accounts WHERE tenant_id=p_tenant AND cycle_id=r.cycle_id AND cycle_account_kind='MEMBER_CAPITAL' AND account_type='EQUITY' FOR UPDATE;
 IF cash IS NULL OR capital IS NULL THEN RAISE EXCEPTION 'canonical accounts absent'; END IF;
 IF delta<0 AND EXISTS(SELECT 1 FROM public.ledger_accounts WHERE id=cash AND balance_cents< -delta) THEN RAISE EXCEPTION 'cash' USING ERRCODE='23514'; END IF;
 INSERT INTO public.ledger_transactions(tenant_id,cycle_id,transaction_date,description,reference_id)
 VALUES(p_tenant,r.cycle_id,(CASE WHEN delta>0 THEN r.occurred ELSE p_date END)::timestamp AT TIME ZONE 'America/Belem','V2.3 manual documentado sem prova bancária','V23:'||p_receipt||':'||p_action) RETURNING id INTO tx;
 INSERT INTO public.ledger_entries(tenant_id,transaction_id,account_id,entry_type,amount_cents) VALUES
 (p_tenant,tx,cash,CASE WHEN delta>0 THEN 'DR' ELSE 'CR' END,abs(delta)),(p_tenant,tx,capital,CASE WHEN delta>0 THEN 'CR' ELSE 'DR' END,abs(delta));
 UPDATE public.ledger_accounts SET balance_cents=balance_cents+delta WHERE id IN (cash,capital);
 UPDATE public.contributions SET amount_paid=amount_paid+delta::numeric/100,
 payment_status=CASE WHEN amount_paid+delta::numeric/100=amount_due THEN 'QUITADA' WHEN amount_paid+delta::numeric/100=0 THEN 'PENDENTE' ELSE 'PARCIAL' END,
 due_status=CASE WHEN amount_paid+delta::numeric/100=amount_due AND due_date<p_date THEN 'REGULARIZADA' WHEN amount_paid+delta::numeric/100<amount_due AND due_date<p_date THEN 'VENCIDA' ELSE 'NO_PRAZO' END,
 paid_at=CASE WHEN amount_paid+delta::numeric/100=amount_due THEN p_date::timestamp AT TIME ZONE 'America/Belem' ELSE NULL END WHERE id=c.id;
 END IF;
 INSERT INTO public.fr_v23_events(receipt_id,tenant_id,request_id,actor,action,occurred,evidence,ledger_id) VALUES(p_receipt,p_tenant,p_request,a,p_action,p_date,p_evidence,tx);
 RETURN public.fr_v23_state(p_receipt);
END $$;
CREATE FUNCTION public.fr_v23_receipt(p_token text,p_tenant uuid,p_id uuid)
RETURNS TABLE(receipt_id uuid,contribution_id uuid,cycle_id uuid,amount_cents bigint,method text,occurred date,state text,origin text,bank_reconciled boolean)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE a uuid;
BEGIN
 a:=public.fr_v23_actor(p_token,p_tenant,false);
 RETURN QUERY SELECT r.id,r.contribution_id,r.cycle_id,r.cents,r.method,r.occurred,public.fr_v23_state(r.id),'MANUAL'::text,false
 FROM public.fr_v23_receipts r JOIN public.contributions c ON c.id=r.contribution_id JOIN public.memberships m ON m.id=c.membership_id
 WHERE r.id=p_id AND r.tenant_id=p_tenant AND (m.user_id=a OR EXISTS(SELECT 1 FROM public.sessions s WHERE s.token_hash=encode(public.digest(p_token,'sha256'),'hex') AND s.active_role='TENANT_ADMIN'));
 IF NOT FOUND THEN RAISE EXCEPTION 'scope' USING ERRCODE='42501'; END IF;
END $$;
-- M41330: summaries deliberately distinguish accounting from bank proof.
CREATE FUNCTION public.fr_v23_cycle_summary(p_token text,p_tenant uuid,p_cycle uuid)
RETURNS TABLE(cycle_id uuid,obligation_cents bigint,paid_cents bigint,manual_documented_cents bigint,
 member_capital_documented_cents bigint,manual_pending_cents bigint,contested_receipts bigint,bank_reconciled boolean)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 PERFORM public.fr_v23_actor(p_token,p_tenant,true);
 IF NOT EXISTS(SELECT 1 FROM public.fr_v23_policy p WHERE p.tenant_id=p_tenant AND p.cycle_id=p_cycle)
 THEN RAISE EXCEPTION 'scope' USING ERRCODE='42501'; END IF;
 RETURN QUERY SELECT p_cycle,
 (SELECT coalesce(sum(c.amount_due)*100,0)::bigint FROM public.contributions c WHERE c.tenant_id=p_tenant AND c.cycle_id=p_cycle),
 (SELECT coalesce(sum(c.amount_paid)*100,0)::bigint FROM public.contributions c WHERE c.tenant_id=p_tenant AND c.cycle_id=p_cycle),
 (SELECT coalesce(sum(a.balance_cents),0)::bigint FROM public.ledger_accounts a WHERE a.tenant_id=p_tenant AND a.cycle_id=p_cycle AND a.cycle_account_kind='MANUAL_DOCUMENTED'),
 (SELECT coalesce(sum(a.balance_cents),0)::bigint FROM public.ledger_accounts a WHERE a.tenant_id=p_tenant AND a.cycle_id=p_cycle AND a.cycle_account_kind='MEMBER_CAPITAL'),
 (SELECT coalesce(sum(r.cents),0)::bigint FROM public.fr_v23_receipts r WHERE r.tenant_id=p_tenant AND r.cycle_id=p_cycle AND public.fr_v23_state(r.id)='PENDING'),
 (SELECT count(*) FROM public.fr_v23_receipts r WHERE r.tenant_id=p_tenant AND r.cycle_id=p_cycle AND public.fr_v23_state(r.id)='CONTESTED'),
 false;
END $$;
-- No extra ledger. Read managerial reserves and documented cash from the same cycle.
CREATE FUNCTION public.fr_v23_reserve_snapshot(p_tenant uuid,p_cycle uuid)
RETURNS TABLE(documented_cents bigint,contested_cents bigint,reserved_cents bigint,unreserved_documented_cents bigint,
 reserve_deficit_cents bigint,bank_available_cents bigint,bank_reconciled boolean,payout_authorized boolean)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 WITH amounts AS (
 SELECT
 (SELECT coalesce(sum(a.balance_cents),0)::bigint FROM public.ledger_accounts a WHERE a.tenant_id=p_tenant AND a.cycle_id=p_cycle AND a.cycle_account_kind='MANUAL_DOCUMENTED') d,
 (SELECT coalesce(sum(r.cents),0)::bigint FROM public.fr_v23_receipts r WHERE r.tenant_id=p_tenant AND r.cycle_id=p_cycle AND public.fr_v23_state(r.id)='CONTESTED') c,
 (SELECT coalesce(sum(h.cents),0)::bigint FROM public.fr_v23_reservation_events h WHERE h.tenant_id=p_tenant AND h.cycle_id=p_cycle AND h.action='HOLD'
 AND NOT EXISTS(SELECT 1 FROM public.fr_v23_reservation_events e WHERE e.related_hold=h.id AND e.action='RELEASE')) r
 )
 SELECT d,c,r,greatest(d-c-r,0),greatest(r-(d-c),0),0::bigint,false,false FROM amounts
$$;
-- M41810: only synthetic documented expenses, never a transfer or eligible-profit decision.
CREATE FUNCTION public.fr_v23_expense_event(p_token text,p_tenant uuid,p_cycle uuid,p_request uuid,
 p_action text,p_original uuid,p_cents bigint,p_date date,p_reference text,p_evidence text)
RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE a uuid;pol record;prior record;o record;s record;eid uuid;tx uuid;cash uuid;expense uuid;delta bigint;
BEGIN
 a:=public.fr_v23_actor(p_token,p_tenant,true);
 PERFORM pg_advisory_xact_lock(hashtextextended(p_tenant::text,41320));
 SELECT p.mode,c.status,c.start_date,c.settlement_date INTO pol FROM public.fr_v23_policy p
 JOIN public.cycles c ON c.id=p.cycle_id AND c.tenant_id=p.tenant_id
 WHERE p.tenant_id=p_tenant AND p.cycle_id=p_cycle FOR SHARE OF c,p;
 IF NOT FOUND THEN RAISE EXCEPTION 'scope' USING ERRCODE='42501'; END IF;
 IF p_request IS NULL OR p_action IS NULL OR p_action NOT IN ('RECORD','CONFIRM','REVERSE')
 OR (p_action='RECORD')<>(p_original IS NULL) OR p_cents IS NULL OR p_cents NOT BETWEEN 1 AND 100000000
 OR p_date IS NULL OR p_date NOT BETWEEN pol.start_date AND pol.settlement_date
 OR p_reference IS NULL OR btrim(p_reference)<>p_reference OR length(p_reference) NOT BETWEEN 3 AND 100
 OR p_evidence IS NULL OR btrim(p_evidence)<>p_evidence OR length(p_evidence) NOT BETWEEN 3 AND 160
 THEN RAISE EXCEPTION 'invalid expense' USING ERRCODE='22023'; END IF;
 SELECT * INTO prior FROM public.fr_v23_expense_events WHERE tenant_id=p_tenant AND request_id=p_request;
 IF FOUND THEN
 IF (prior.actor,prior.cycle_id,prior.action,prior.original_id,prior.cents,prior.occurred,prior.reference,prior.evidence)
 IS DISTINCT FROM (a,p_cycle,p_action,p_original,p_cents,p_date,p_reference,p_evidence)
 THEN RAISE EXCEPTION 'expense replay conflict' USING ERRCODE='23505'; END IF;
 RETURN prior.id; END IF;
 IF pol.status<>'ABERTO' OR pol.mode='MERCADO_PAGO'
 THEN RAISE EXCEPTION 'expense mode or cycle' USING ERRCODE='23514'; END IF;
 IF p_action IN ('RECORD','CONFIRM') THEN PERFORM * FROM public.fr_v23_license(p_tenant,a); END IF;
 IF p_action<>'RECORD' THEN
 SELECT * INTO o FROM public.fr_v23_expense_events WHERE id=p_original AND tenant_id=p_tenant AND cycle_id=p_cycle AND action='RECORD';
 IF NOT FOUND THEN RAISE EXCEPTION 'scope' USING ERRCODE='42501'; END IF;
 IF p_cents<>o.cents OR p_reference<>o.reference OR p_date<o.occurred OR p_evidence=o.evidence
 OR EXISTS(SELECT 1 FROM public.fr_v23_expense_events WHERE original_id=o.id AND action=p_action)
 OR (p_action='REVERSE' AND NOT EXISTS(SELECT 1 FROM public.fr_v23_expense_events WHERE original_id=o.id AND action='CONFIRM' AND occurred<=p_date AND evidence<>p_evidence))
 THEN RAISE EXCEPTION 'expense transition' USING ERRCODE='23514'; END IF;
 IF p_action='CONFIRM' THEN
 SELECT * INTO s FROM public.fr_v23_reserve_snapshot(p_tenant,p_cycle);
 IF p_cents>s.unreserved_documented_cents THEN RAISE EXCEPTION 'insufficient documented cash' USING ERRCODE='23514'; END IF;
 END IF;
 INSERT INTO public.ledger_accounts(tenant_id,cycle_id,cycle_account_kind,account_code,account_name,account_type,balance_cents)
 VALUES(p_tenant,p_cycle,'DOCUMENTED_EXPENSE','V23E'||left(replace(p_cycle::text,'-',''),16),'Despesas documentadas (não conciliadas)','EXPENSE',0)
 ON CONFLICT(tenant_id,cycle_id,cycle_account_kind) DO NOTHING;
 SELECT id INTO cash FROM public.ledger_accounts WHERE tenant_id=p_tenant AND cycle_id=p_cycle AND cycle_account_kind='MANUAL_DOCUMENTED' AND account_type='ASSET' FOR UPDATE;
 SELECT id INTO expense FROM public.ledger_accounts WHERE tenant_id=p_tenant AND cycle_id=p_cycle AND cycle_account_kind='DOCUMENTED_EXPENSE' AND account_type='EXPENSE' FOR UPDATE;
 delta:=CASE WHEN p_action='CONFIRM' THEN p_cents ELSE -p_cents END;
 IF cash IS NULL OR expense IS NULL OR EXISTS(SELECT 1 FROM public.ledger_accounts WHERE (id=cash AND balance_cents<delta) OR (id=expense AND balance_cents< -delta))
 THEN RAISE EXCEPTION 'expense balance' USING ERRCODE='23514'; END IF;
 INSERT INTO public.ledger_transactions(tenant_id,cycle_id,transaction_date,description,reference_id)
 VALUES(p_tenant,p_cycle,p_date::timestamp AT TIME ZONE 'America/Belem','V2.3 despesa documentada CI sem conciliação','V23E:'||p_original||':'||p_action) RETURNING id INTO tx;
 INSERT INTO public.ledger_entries(tenant_id,transaction_id,account_id,entry_type,amount_cents) VALUES
 (p_tenant,tx,expense,CASE WHEN delta>0 THEN 'DR' ELSE 'CR' END,p_cents),
 (p_tenant,tx,cash,CASE WHEN delta>0 THEN 'CR' ELSE 'DR' END,p_cents);
 UPDATE public.ledger_accounts SET balance_cents=balance_cents-delta WHERE id=cash;
 UPDATE public.ledger_accounts SET balance_cents=balance_cents+delta WHERE id=expense;
 END IF;
 INSERT INTO public.fr_v23_expense_events(tenant_id,cycle_id,request_id,actor,action,original_id,cents,occurred,reference,evidence,ledger_id)
 VALUES(p_tenant,p_cycle,p_request,a,p_action,p_original,p_cents,p_date,p_reference,p_evidence,tx) RETURNING id INTO eid;
 RETURN eid;
END $$;
CREATE FUNCTION public.fr_v23_expense_summary(p_token text,p_tenant uuid,p_cycle uuid)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE a uuid;pending bigint;documented bigint;reversed bigint;accounted bigint;
BEGIN
 a:=public.fr_v23_actor(p_token,p_tenant,true);
 PERFORM pg_advisory_xact_lock(hashtextextended(p_tenant::text,41320));
 IF NOT EXISTS(SELECT 1 FROM public.fr_v23_policy WHERE tenant_id=p_tenant AND cycle_id=p_cycle)
 THEN RAISE EXCEPTION 'scope' USING ERRCODE='42501'; END IF;
 SELECT coalesce(sum(o.cents) FILTER(WHERE c.id IS NULL),0),coalesce(sum(o.cents) FILTER(WHERE c.id IS NOT NULL AND r.id IS NULL),0),
 coalesce(sum(o.cents) FILTER(WHERE r.id IS NOT NULL),0) INTO pending,documented,reversed
 FROM public.fr_v23_expense_events o
 LEFT JOIN public.fr_v23_expense_events c ON c.original_id=o.id AND c.action='CONFIRM'
 LEFT JOIN public.fr_v23_expense_events r ON r.original_id=o.id AND r.action='REVERSE'
 WHERE o.tenant_id=p_tenant AND o.cycle_id=p_cycle AND o.action='RECORD';
 SELECT coalesce(sum(balance_cents),0) INTO accounted FROM public.ledger_accounts WHERE tenant_id=p_tenant AND cycle_id=p_cycle AND cycle_account_kind='DOCUMENTED_EXPENSE';
 IF accounted<>documented THEN RAISE EXCEPTION 'expense ledger mismatch' USING ERRCODE='23514'; END IF;
 RETURN jsonb_build_object('tenant_id',p_tenant,'user_id',a,'role','TENANT_ADMIN','cycle_id',p_cycle,
 'pending_cents',pending,'documented_cents',documented,'reversed_cents',reversed,'bank_reconciled',false,'profit_eligible',false,'production_authorized',false);
END $$;

CREATE FUNCTION public.fr_v23_reserves(p_token text,p_tenant uuid,p_cycle uuid)
RETURNS TABLE(documented_cents bigint,contested_cents bigint,reserved_cents bigint,unreserved_documented_cents bigint,
 reserve_deficit_cents bigint,bank_available_cents bigint,bank_reconciled boolean,payout_authorized boolean)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 PERFORM public.fr_v23_actor(p_token,p_tenant,true);
 IF NOT EXISTS(SELECT 1 FROM public.fr_v23_policy p WHERE p.tenant_id=p_tenant AND p.cycle_id=p_cycle)
 THEN RAISE EXCEPTION 'scope' USING ERRCODE='42501'; END IF;
 RETURN QUERY SELECT * FROM public.fr_v23_reserve_snapshot(p_tenant,p_cycle);
END $$;
CREATE FUNCTION public.fr_v23_reserve_event(p_token text,p_tenant uuid,p_cycle uuid,p_request uuid,p_action text,p_cents bigint,p_hold uuid,p_reason text)
RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE a uuid;prior record;h record;s record;eid uuid;cycle_status text;
BEGIN
 a:=public.fr_v23_actor(p_token,p_tenant,true);
 PERFORM pg_advisory_xact_lock(hashtextextended(p_tenant::text,41320));
 SELECT c.status INTO cycle_status FROM public.cycles c JOIN public.fr_v23_policy p ON p.cycle_id=c.id WHERE c.tenant_id=p_tenant AND c.id=p_cycle;
 IF NOT FOUND THEN RAISE EXCEPTION 'scope' USING ERRCODE='42501'; END IF;
 IF p_request IS NULL OR p_action IS NULL OR p_action NOT IN ('HOLD','RELEASE') OR p_cents IS NULL OR p_cents NOT BETWEEN 1 AND 100000000000
 OR p_reason IS NULL OR btrim(p_reason)<>p_reason OR length(p_reason) NOT BETWEEN 8 AND 160
 OR (p_action='HOLD')<>(p_hold IS NULL) THEN RAISE EXCEPTION 'invalid reserve' USING ERRCODE='22023'; END IF;
 SELECT * INTO prior FROM public.fr_v23_reservation_events WHERE tenant_id=p_tenant AND request_id=p_request;
 IF FOUND THEN
 IF (prior.actor,prior.cycle_id,prior.action,prior.cents,prior.related_hold,prior.reason) IS DISTINCT FROM (a,p_cycle,p_action,p_cents,p_hold,p_reason)
 THEN RAISE EXCEPTION 'reservation conflict' USING ERRCODE='23505'; END IF; RETURN prior.id; END IF;
 IF p_action='HOLD' THEN
 PERFORM * FROM public.fr_v23_license(p_tenant,a);
 IF cycle_status<>'ABERTO' THEN RAISE EXCEPTION 'cycle not open' USING ERRCODE='23514'; END IF;
 SELECT * INTO s FROM public.fr_v23_reserve_snapshot(p_tenant,p_cycle);
 IF p_cents>s.unreserved_documented_cents THEN RAISE EXCEPTION 'insufficient documented capacity' USING ERRCODE='23514'; END IF;
 ELSE
 SELECT * INTO h FROM public.fr_v23_reservation_events WHERE id=p_hold AND tenant_id=p_tenant AND cycle_id=p_cycle AND action='HOLD';
 IF NOT FOUND THEN RAISE EXCEPTION 'scope' USING ERRCODE='42501'; END IF;
 IF h.cents<>p_cents OR EXISTS(SELECT 1 FROM public.fr_v23_reservation_events WHERE related_hold=p_hold)
 THEN RAISE EXCEPTION 'release conflict' USING ERRCODE='23514'; END IF;
 END IF;
 INSERT INTO public.fr_v23_reservation_events(tenant_id,cycle_id,request_id,actor,action,cents,related_hold,reason)
 VALUES(p_tenant,p_cycle,p_request,a,p_action,p_cents,p_hold,p_reason) RETURNING id INTO eid; RETURN eid;
END $$;
CREATE FUNCTION public.fr_v23_member_summary(p_token text,p_tenant uuid,p_cycle uuid)
RETURNS TABLE(cycle_id uuid,membership_id uuid,obligation_cents bigint,paid_cents bigint,
 manual_pending_cents bigint,contested_receipts bigint,bank_reconciled boolean)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE a uuid;m uuid;
BEGIN
 a:=public.fr_v23_actor(p_token,p_tenant,false);
 SELECT me.id INTO m FROM public.memberships me JOIN public.fr_v23_admission ad ON ad.membership_id=me.id
 JOIN public.fr_v23_policy p ON p.cycle_id=ad.cycle_id
 JOIN public.sessions s ON s.user_id=me.user_id AND s.active_tenant_id=me.tenant_id
 WHERE me.user_id=a AND me.tenant_id=p_tenant AND me.role='TENANT_MEMBER' AND me.status='ATIVA'
 AND s.token_hash=encode(public.digest(p_token,'sha256'),'hex') AND s.active_role='TENANT_MEMBER'
 AND p.tenant_id=p_tenant AND p.cycle_id=p_cycle;
 IF m IS NULL THEN RAISE EXCEPTION 'scope' USING ERRCODE='42501'; END IF;
 RETURN QUERY SELECT p_cycle,m,
 (SELECT coalesce(sum(c.amount_due)*100,0)::bigint FROM public.contributions c WHERE c.tenant_id=p_tenant AND c.cycle_id=p_cycle AND c.membership_id=m),
 (SELECT coalesce(sum(c.amount_paid)*100,0)::bigint FROM public.contributions c WHERE c.tenant_id=p_tenant AND c.cycle_id=p_cycle AND c.membership_id=m),
 (SELECT coalesce(sum(r.cents),0)::bigint FROM public.fr_v23_receipts r JOIN public.contributions c ON c.id=r.contribution_id WHERE r.tenant_id=p_tenant AND r.cycle_id=p_cycle AND c.membership_id=m AND public.fr_v23_state(r.id)='PENDING'),
 (SELECT count(*) FROM public.fr_v23_receipts r JOIN public.contributions c ON c.id=r.contribution_id WHERE r.tenant_id=p_tenant AND r.cycle_id=p_cycle AND c.membership_id=m AND public.fr_v23_state(r.id)='CONTESTED'),
 false;
END $$;
-- M41360: scoped readback for the existing Android contributions screen.
-- Offset is bounded; no fake rows and no fallback to historical contribution rules.
CREATE FUNCTION public.fr_v23_cycle_directory(p_token text,p_tenant uuid,p_offset int)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE a uuid;r text;m uuid;items jsonb;
BEGIN
 a:=public.fr_v23_actor(p_token,p_tenant,false);
 SELECT s.active_role INTO r FROM public.sessions s WHERE s.token_hash=encode(public.digest(p_token,'sha256'),'hex');
 IF p_offset IS NULL OR p_offset NOT BETWEEN 0 AND 10000 THEN RAISE EXCEPTION 'page' USING ERRCODE='22023'; END IF;
 IF r='TENANT_MEMBER' THEN
 SELECT me.id INTO m FROM public.memberships me WHERE me.user_id=a AND me.tenant_id=p_tenant AND me.role=r AND me.status='ATIVA';
 END IF;
 SELECT coalesce(jsonb_agg(to_jsonb(q) ORDER BY q.start_date DESC,q.cycle_id),'[]'::jsonb) INTO items
 FROM (SELECT p.cycle_id,c.start_date,p.first_due,p.last_due,c.settlement_date AS closing,p.quota_cents,p.mode,c.status,
 CASE WHEN r='TENANT_ADMIN' THEN NULL WHEN EXISTS(SELECT 1 FROM public.fr_v23_admission ad WHERE ad.cycle_id=p.cycle_id AND ad.membership_id=m) THEN 'ADMITTED' WHEN EXISTS(SELECT 1 FROM public.fr_v23_member_consent co WHERE co.cycle_id=p.cycle_id AND co.membership_id=m) THEN 'CONSENTED' ELSE 'INVITED' END AS membership_state
 FROM public.fr_v23_policy p JOIN public.cycles c ON c.id=p.cycle_id AND c.tenant_id=p.tenant_id
 WHERE p.tenant_id=p_tenant AND (r='TENANT_ADMIN'
 OR EXISTS(SELECT 1 FROM public.fr_v23_admission ad WHERE ad.cycle_id=p.cycle_id AND ad.membership_id=m)
 OR EXISTS(SELECT 1 FROM public.fr_v23_member_consent co WHERE co.cycle_id=p.cycle_id AND co.membership_id=m)
 OR public.fr_v23_live_invite(p_tenant,p.cycle_id,m) IS NOT NULL)
 ORDER BY c.start_date DESC,p.cycle_id OFFSET p_offset LIMIT 51) q;
 RETURN jsonb_build_object('tenant_id',p_tenant,'user_id',a,'role',r,'offset',p_offset,
 'has_more',jsonb_array_length(items)>50,'items',CASE WHEN jsonb_array_length(items)>50 THEN items-50 ELSE items END);
END $$;
CREATE FUNCTION public.fr_v23_workspace(p_token text,p_tenant uuid,p_cycle uuid,p_offset int)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE a uuid;r text;m uuid;admitted boolean;pol jsonb;summary jsonb;reserves jsonb;items jsonb;inv jsonb;
BEGIN
 a:=public.fr_v23_actor(p_token,p_tenant,false);
 PERFORM pg_advisory_xact_lock(hashtextextended(p_tenant::text,41320));
 SELECT s.active_role INTO r FROM public.sessions s WHERE s.token_hash=encode(public.digest(p_token,'sha256'),'hex');
 IF p_offset IS NULL OR p_offset NOT BETWEEN 0 AND 10000 THEN RAISE EXCEPTION 'page' USING ERRCODE='22023'; END IF;
 IF r='TENANT_MEMBER' THEN
 SELECT me.id INTO m FROM public.memberships me WHERE me.user_id=a AND me.tenant_id=p_tenant AND me.role=r AND me.status='ATIVA';
 admitted:=EXISTS(SELECT 1 FROM public.fr_v23_admission ad WHERE ad.cycle_id=p_cycle AND ad.membership_id=m);
 IF NOT admitted AND NOT EXISTS(SELECT 1 FROM public.fr_v23_member_consent co WHERE co.cycle_id=p_cycle AND co.membership_id=m) THEN
 SELECT jsonb_build_object('id',i.id,'joined',i.joined,'quotas',i.quotas,'policy_hash',i.policy_hash) INTO inv
 FROM public.fr_v23_cycle_invites i WHERE i.id=public.fr_v23_live_invite(p_tenant,p_cycle,m);
 IF inv IS NULL THEN RAISE EXCEPTION 'scope' USING ERRCODE='42501'; END IF;
 END IF;
 END IF;
 SELECT to_jsonb(q) INTO pol FROM public.fr_v23_read_policy(p_token,p_tenant,p_cycle) q;
 IF r='TENANT_ADMIN' THEN
 SELECT to_jsonb(q) INTO summary FROM public.fr_v23_cycle_summary(p_token,p_tenant,p_cycle) q;
 SELECT to_jsonb(q) INTO reserves FROM public.fr_v23_reserves(p_token,p_tenant,p_cycle) q;
 ELSIF admitted THEN SELECT to_jsonb(q) INTO summary FROM public.fr_v23_member_summary(p_token,p_tenant,p_cycle) q;
 END IF;
 SELECT coalesce(jsonb_agg(to_jsonb(q) ORDER BY q.due_date,q.contribution_id),'[]'::jsonb) INTO items FROM (
 SELECT co.id AS contribution_id,co.membership_id,co.competence,co.due_date,
 (co.amount_due*100)::bigint AS due_cents,(co.amount_paid*100)::bigint AS paid_cents,co.payment_status,
 (SELECT coalesce(sum(re.cents),0)::bigint FROM public.fr_v23_receipts re WHERE re.contribution_id=co.id AND public.fr_v23_state(re.id)='PENDING') AS pending_manual_cents
 FROM public.contributions co JOIN public.fr_v23_admission ad ON ad.cycle_id=co.cycle_id AND ad.membership_id=co.membership_id
 WHERE co.tenant_id=p_tenant AND co.cycle_id=p_cycle AND (r='TENANT_ADMIN' OR (admitted AND co.membership_id=m))
 ORDER BY co.due_date,co.id OFFSET p_offset LIMIT 51) q;
 RETURN jsonb_build_object('tenant_id',p_tenant,'user_id',a,'role',r,'cycle_id',p_cycle,'membership_id',m,
 'policy',pol,'summary',summary,'reserves',reserves,'offset',p_offset,
 'has_more',jsonb_array_length(items)>50,'items',CASE WHEN jsonb_array_length(items)>50 THEN items-50 ELSE items END)
 || CASE WHEN inv IS NULL THEN '{}'::jsonb ELSE jsonb_build_object('invitation',inv) END;
END $$;

-- M41800: current balances compared with a scenario date, not historical reconstruction.
CREATE FUNCTION public.fr_v23_contribution_position(p_token text,p_tenant uuid,p_cycle uuid,p_member uuid,p_reference date)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE a uuid;r text;pol record;oldest date;n int;streak int;days int;outstanding bigint;pending bigint;
BEGIN
 a:=public.fr_v23_actor(p_token,p_tenant,false);
 PERFORM pg_advisory_xact_lock(hashtextextended(p_tenant::text,41320));
 SELECT s.active_role INTO r FROM public.sessions s WHERE s.token_hash=encode(public.digest(p_token,'sha256'),'hex');
 SELECT p.policy_hash,p.late_days,p.late_competences,c.start_date,c.settlement_date INTO pol
 FROM public.fr_v23_policy p JOIN public.cycles c ON c.id=p.cycle_id AND c.tenant_id=p.tenant_id
 WHERE p.tenant_id=p_tenant AND p.cycle_id=p_cycle;
 IF NOT FOUND OR NOT EXISTS(
 SELECT 1 FROM public.fr_v23_admission ad JOIN public.memberships m ON m.id=ad.membership_id
 WHERE ad.cycle_id=p_cycle AND m.id=p_member AND m.tenant_id=p_tenant AND m.role='TENANT_MEMBER'
 AND (r='TENANT_ADMIN' OR (r='TENANT_MEMBER' AND m.user_id=a AND m.status='ATIVA')))
 THEN RAISE EXCEPTION 'scope' USING ERRCODE='42501'; END IF;
 IF p_reference IS NULL OR p_reference NOT BETWEEN pol.start_date AND pol.settlement_date
 THEN RAISE EXCEPTION 'scenario date' USING ERRCODE='22023'; END IF;
 WITH overdue AS (
 SELECT co.due_date,((co.amount_due-co.amount_paid)*100)::bigint AS remaining,
 (SELECT coalesce(sum(re.cents),0)::bigint FROM public.fr_v23_receipts re
 WHERE re.tenant_id=p_tenant AND re.cycle_id=p_cycle AND re.contribution_id=co.id AND public.fr_v23_state(re.id)='PENDING') AS awaiting
 FROM public.contributions co
 WHERE co.tenant_id=p_tenant AND co.cycle_id=p_cycle AND co.membership_id=p_member
 AND co.due_date<p_reference AND co.amount_paid<co.amount_due
 ), months AS (
 SELECT DISTINCT extract(year FROM due_date)::int*12+extract(month FROM due_date)::int AS month_key FROM overdue
 ), runs AS (
 SELECT count(*)::int AS run_length FROM (
 SELECT month_key-row_number() OVER(ORDER BY month_key) AS grp FROM months
 ) q GROUP BY grp
 )
 SELECT min(due_date),coalesce(sum(remaining),0)::bigint,coalesce(sum(awaiting),0)::bigint,
 (SELECT count(*)::int FROM months),(SELECT coalesce(max(run_length),0) FROM runs)
 INTO oldest,outstanding,pending,n,streak FROM overdue;
 days:=coalesce(p_reference-oldest,0);
 IF pending>outstanding THEN RAISE EXCEPTION 'inconsistent balance' USING ERRCODE='23514'; END IF;
 RETURN jsonb_build_object('tenant_id',p_tenant,'user_id',a,'role',r,'cycle_id',p_cycle,'membership_id',p_member,
 'policy_hash',pol.policy_hash,'reference_date',p_reference,'basis','CURRENT_DOCUMENTED_BALANCES_SCENARIO',
 'oldest_overdue',oldest,'overdue_cents',outstanding,'pending_overdue_cents',pending,
 'overdue_days',days,'unpaid_competences',n,'consecutive_competences',streak,
 'late_days',pol.late_days,'late_competences',pol.late_competences,
 'days_threshold_reached',days>=pol.late_days,'competences_threshold_reached',streak>=pol.late_competences,
 'eligibility_decided',false,'bank_reconciled',false,'production_authorized',false);
END $$;

-- M41820: documented capital-day scenario, never contractual eligibility.
-- Effective civil dates follow the canonical journal, using evidence known NOW.
CREATE FUNCTION public.fr_v23_capital_days_scenario(p_token text,p_tenant uuid,p_cycle uuid,p_member uuid,p_cutoff date)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE a uuid;r text;pol record;joined_date date;capital bigint;weight numeric;current_capital bigint;contested bigint;pending bigint;min_balance numeric;
BEGIN
 a:=public.fr_v23_actor(p_token,p_tenant,false);
 PERFORM pg_advisory_xact_lock(hashtextextended(p_tenant::text,41320));
 SELECT s.active_role INTO r FROM public.sessions s WHERE s.token_hash=encode(public.digest(p_token,'sha256'),'hex');
 SELECT p.policy_hash,c.start_date,c.settlement_date INTO pol FROM public.fr_v23_policy p
 JOIN public.cycles c ON c.id=p.cycle_id AND c.tenant_id=p.tenant_id
 WHERE p.tenant_id=p_tenant AND p.cycle_id=p_cycle;
 IF NOT FOUND THEN RAISE EXCEPTION 'scope' USING ERRCODE='42501'; END IF;
 SELECT ad.joined INTO joined_date FROM public.fr_v23_admission ad JOIN public.memberships m ON m.id=ad.membership_id
 WHERE ad.cycle_id=p_cycle AND m.id=p_member AND m.tenant_id=p_tenant AND m.role='TENANT_MEMBER'
 AND (r='TENANT_ADMIN' OR (r='TENANT_MEMBER' AND m.user_id=a AND m.status='ATIVA'));
 IF NOT FOUND THEN RAISE EXCEPTION 'scope' USING ERRCODE='42501'; END IF;
 IF p_cutoff IS NULL OR p_cutoff<=pol.start_date OR p_cutoff>pol.settlement_date+1
 THEN RAISE EXCEPTION 'explicit scenario cutoff' USING ERRCODE='22023'; END IF;
 -- Verify each monetary event against its two scoped journal entries and effective date.
 IF EXISTS(
 SELECT 1 FROM public.fr_v23_receipts re JOIN public.contributions co ON co.id=re.contribution_id
 JOIN public.fr_v23_events ev ON ev.receipt_id=re.id AND ev.tenant_id=re.tenant_id
 LEFT JOIN public.ledger_transactions tx ON tx.id=ev.ledger_id AND tx.tenant_id=p_tenant AND tx.cycle_id=p_cycle
 WHERE re.tenant_id=p_tenant AND re.cycle_id=p_cycle AND co.membership_id=p_member AND ev.action IN ('CONFIRM','REVERSE')
 AND (tx.id IS NULL OR tx.reference_id IS DISTINCT FROM ('V23:'||re.id||':'||ev.action)
 OR re.occurred<joined_date OR ev.occurred<re.occurred
 OR (tx.transaction_date AT TIME ZONE 'America/Belem')::date IS DISTINCT FROM
 CASE WHEN ev.action='CONFIRM' THEN re.occurred ELSE ev.occurred END
 OR (SELECT count(*) FROM public.ledger_entries le WHERE le.transaction_id=tx.id)<>2
 OR (SELECT count(DISTINCT la.cycle_account_kind) FROM public.ledger_entries le JOIN public.ledger_accounts la ON la.id=le.account_id
 WHERE le.transaction_id=tx.id AND le.tenant_id=p_tenant AND la.tenant_id=p_tenant AND la.cycle_id=p_cycle
 AND le.amount_cents=re.cents AND
 ((la.cycle_account_kind='MEMBER_CAPITAL' AND la.account_type='EQUITY' AND le.entry_type=CASE WHEN ev.action='CONFIRM' THEN 'CR' ELSE 'DR' END)
 OR (la.cycle_account_kind='MANUAL_DOCUMENTED' AND la.account_type='ASSET' AND le.entry_type=CASE WHEN ev.action='CONFIRM' THEN 'DR' ELSE 'CR' END)))<>2))
 THEN RAISE EXCEPTION 'capital journal mismatch' USING ERRCODE='23514'; END IF;
 -- Unsupported historical or provider-paid balances cannot silently become manual capital.
 IF EXISTS(SELECT 1 FROM public.contributions co WHERE co.tenant_id=p_tenant AND co.cycle_id=p_cycle AND co.membership_id=p_member
 AND co.amount_paid*100 IS DISTINCT FROM (SELECT coalesce(sum(CASE ev.action WHEN 'CONFIRM' THEN re.cents ELSE -re.cents END),0)
 FROM public.fr_v23_receipts re JOIN public.fr_v23_events ev ON ev.receipt_id=re.id AND ev.tenant_id=re.tenant_id
 WHERE re.contribution_id=co.id AND re.tenant_id=p_tenant AND re.cycle_id=p_cycle AND ev.action IN ('CONFIRM','REVERSE')))
 THEN RAISE EXCEPTION 'unexplained contribution balance' USING ERRCODE='23514'; END IF;
 WITH deltas AS (
 SELECT CASE WHEN ev.action='CONFIRM' THEN re.occurred ELSE ev.occurred END AS day,
 CASE WHEN ev.action='CONFIRM' THEN re.cents ELSE -re.cents END AS delta
 FROM public.fr_v23_receipts re JOIN public.contributions co ON co.id=re.contribution_id
 JOIN public.fr_v23_events ev ON ev.receipt_id=re.id AND ev.tenant_id=re.tenant_id
 WHERE re.tenant_id=p_tenant AND re.cycle_id=p_cycle AND co.membership_id=p_member AND ev.action IN ('CONFIRM','REVERSE')
 ), daily AS (SELECT day,sum(delta) AS delta FROM deltas GROUP BY day),
 balances AS (SELECT day,delta,sum(delta) OVER(ORDER BY day) AS balance FROM daily)
 SELECT coalesce(sum(delta) FILTER(WHERE day<p_cutoff),0)::bigint,
 coalesce(sum(delta*(p_cutoff-day)) FILTER(WHERE day<p_cutoff),0),
 coalesce(sum(delta),0)::bigint,coalesce(min(balance),0)
 INTO capital,weight,current_capital,min_balance FROM balances;
 IF min_balance<0 OR capital<0 OR weight<0 THEN RAISE EXCEPTION 'negative capital' USING ERRCODE='23514'; END IF;
 SELECT coalesce(sum(re.cents) FILTER(WHERE public.fr_v23_state(re.id)='CONTESTED'),0),
 coalesce(sum(re.cents) FILTER(WHERE public.fr_v23_state(re.id)='PENDING'),0) INTO contested,pending
 FROM public.fr_v23_receipts re JOIN public.contributions co ON co.id=re.contribution_id
 WHERE re.tenant_id=p_tenant AND re.cycle_id=p_cycle AND co.membership_id=p_member;
 RETURN jsonb_build_object('tenant_id',p_tenant,'user_id',a,'role',r,'cycle_id',p_cycle,'membership_id',p_member,
 'policy_hash',pol.policy_hash,'cycle_start',pol.start_date,'joined',joined_date,'cutoff_exclusive',p_cutoff,
 'basis','DOCUMENTED_CAPITAL_SCENARIO_CURRENT_EVIDENCE','capital_at_cutoff_cents',capital,
 'current_capital_cents',current_capital,'capital_days_cents',weight::text,
 'current_contested_cents',contested,'current_pending_cents',pending,
 'cutoff_approved',false,'eligibility_decided',false,'bank_reconciled',false,'payout_authorized',false,'production_authorized',false);
END $$;

-- M41830: atomic documentary pre-closing basis. No recognized profit or distribution.
CREATE FUNCTION public.fr_v23_closing_basis(p_token text,p_tenant uuid,p_cycle uuid,p_cutoff date)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE a uuid;pol record;m record;v jsonb;expenses jsonb;s record;cs record;
 n int:=0;weight numeric:=0;cutoff_capital numeric:=0;capital numeric:=0;
 pending numeric:=0;contested numeric:=0;unknown_tx bigint;tx_count bigint;outside_count bigint;
BEGIN
 a:=public.fr_v23_actor(p_token,p_tenant,true);
 PERFORM pg_advisory_xact_lock(hashtextextended(p_tenant::text,41320));
 SELECT p.policy_hash,p.admin_bps,c.start_date,c.settlement_date INTO pol
 FROM public.fr_v23_policy p JOIN public.cycles c ON c.id=p.cycle_id AND c.tenant_id=p.tenant_id
 WHERE p.tenant_id=p_tenant AND p.cycle_id=p_cycle;
 IF NOT FOUND THEN RAISE EXCEPTION 'scope' USING ERRCODE='42501'; END IF;
 IF p_cutoff IS NULL OR p_cutoff<=pol.start_date OR p_cutoff>pol.settlement_date+1
 THEN RAISE EXCEPTION 'explicit scenario cutoff' USING ERRCODE='22023'; END IF;
 -- Do not ignore obligations outside the admitted roster.
 IF EXISTS(SELECT 1 FROM public.contributions co WHERE co.tenant_id=p_tenant AND co.cycle_id=p_cycle
 AND NOT EXISTS(SELECT 1 FROM public.fr_v23_admission ad WHERE ad.cycle_id=p_cycle AND ad.membership_id=co.membership_id))
 THEN RAISE EXCEPTION 'unexplained admission' USING ERRCODE='23514'; END IF;
 FOR m IN SELECT ad.membership_id FROM public.fr_v23_admission ad WHERE ad.cycle_id=p_cycle ORDER BY ad.membership_id LOOP
 v:=public.fr_v23_capital_days_scenario(p_token,p_tenant,p_cycle,m.membership_id,p_cutoff);
 n:=n+1;weight:=weight+(v->>'capital_days_cents')::numeric;
 cutoff_capital:=cutoff_capital+(v->>'capital_at_cutoff_cents')::numeric;
 capital:=capital+(v->>'current_capital_cents')::numeric;
 pending:=pending+(v->>'current_pending_cents')::numeric;
 contested:=contested+(v->>'current_contested_cents')::numeric;
 END LOOP;
 expenses:=public.fr_v23_expense_summary(p_token,p_tenant,p_cycle);
 SELECT * INTO s FROM public.fr_v23_reserve_snapshot(p_tenant,p_cycle);
 SELECT * INTO cs FROM public.fr_v23_cycle_summary(p_token,p_tenant,p_cycle);
 IF capital<>cs.member_capital_documented_cents OR capital<>cs.paid_cents OR pending<>cs.manual_pending_cents
 OR contested<>s.contested_cents OR s.documented_cents<>capital-(expenses->>'documented_cents')::numeric
 THEN RAISE EXCEPTION 'documentary closing mismatch' USING ERRCODE='23514'; END IF;
 -- Reconcile every cache against its actual scoped double entries.
 IF EXISTS(SELECT 1 FROM public.ledger_accounts la WHERE la.tenant_id=p_tenant AND la.cycle_id=p_cycle
 AND la.balance_cents IS DISTINCT FROM (SELECT coalesce(sum(CASE WHEN
 (la.account_type IN ('ASSET','EXPENSE') AND le.entry_type='DR') OR
 (la.account_type IN ('EQUITY','LIABILITY','REVENUE') AND le.entry_type='CR')
 THEN le.amount_cents ELSE -le.amount_cents END),0)
 FROM public.ledger_entries le JOIN public.ledger_transactions tx ON tx.id=le.transaction_id
 WHERE le.account_id=la.id AND le.tenant_id=p_tenant AND tx.tenant_id=p_tenant AND tx.cycle_id=p_cycle))
 THEN RAISE EXCEPTION 'account journal mismatch' USING ERRCODE='23514'; END IF;
 IF EXISTS(SELECT 1 FROM public.ledger_transactions tx WHERE tx.tenant_id=p_tenant AND tx.cycle_id=p_cycle
 AND ((SELECT count(*) FROM public.ledger_entries le WHERE le.transaction_id=tx.id)<2 OR
 (SELECT coalesce(sum(CASE WHEN le.entry_type='DR' THEN le.amount_cents ELSE -le.amount_cents END),0) FROM public.ledger_entries le WHERE le.transaction_id=tx.id)<>0))
 THEN RAISE EXCEPTION 'unbalanced journal' USING ERRCODE='23514'; END IF;
 -- A documented expense must match its own canonical journal, not merely the total.
 IF EXISTS(SELECT 1 FROM public.fr_v23_expense_events e
 LEFT JOIN public.ledger_transactions tx ON tx.id=e.ledger_id AND tx.tenant_id=p_tenant AND tx.cycle_id=p_cycle
 WHERE e.tenant_id=p_tenant AND e.cycle_id=p_cycle AND e.action IN ('CONFIRM','REVERSE')
 AND (tx.id IS NULL OR tx.reference_id IS DISTINCT FROM ('V23E:'||e.original_id||':'||e.action)
 OR (tx.transaction_date AT TIME ZONE 'America/Belem')::date<>e.occurred
 OR (SELECT count(*) FROM public.ledger_entries le WHERE le.transaction_id=tx.id)<>2
 OR (SELECT count(DISTINCT la.cycle_account_kind) FROM public.ledger_entries le JOIN public.ledger_accounts la ON la.id=le.account_id
 WHERE le.transaction_id=tx.id AND le.tenant_id=p_tenant AND la.tenant_id=p_tenant AND la.cycle_id=p_cycle AND le.amount_cents=e.cents
 AND ((la.cycle_account_kind='DOCUMENTED_EXPENSE' AND le.entry_type=CASE WHEN e.action='CONFIRM' THEN 'DR' ELSE 'CR' END)
 OR (la.cycle_account_kind='MANUAL_DOCUMENTED' AND le.entry_type=CASE WHEN e.action='CONFIRM' THEN 'CR' ELSE 'DR' END)))<>2))
 THEN RAISE EXCEPTION 'expense journal mismatch' USING ERRCODE='23514'; END IF;
 SELECT count(*),count(*) FILTER(WHERE (tx.transaction_date AT TIME ZONE 'America/Belem')::date>=p_cutoff),
 count(*) FILTER(WHERE NOT EXISTS(SELECT 1 FROM public.fr_v23_events e JOIN public.fr_v23_receipts re ON re.id=e.receipt_id
 WHERE e.ledger_id=tx.id AND e.tenant_id=p_tenant AND re.cycle_id=p_cycle)
 AND NOT EXISTS(SELECT 1 FROM public.fr_v23_expense_events e WHERE e.ledger_id=tx.id AND e.tenant_id=p_tenant AND e.cycle_id=p_cycle))
 INTO tx_count,outside_count,unknown_tx FROM public.ledger_transactions tx WHERE tx.tenant_id=p_tenant AND tx.cycle_id=p_cycle;
 IF unknown_tx<>0 THEN RAISE EXCEPTION 'unclassified journal' USING ERRCODE='23514'; END IF;
 RETURN jsonb_build_object('tenant_id',p_tenant,'user_id',a,'role','TENANT_ADMIN','cycle_id',p_cycle,
 'policy_hash',pol.policy_hash,'cycle_start',pol.start_date,'cutoff_exclusive',p_cutoff,
 'basis','DOCUMENTARY_CLOSING_REVIEW_CURRENT_EVIDENCE','admin_bps',pol.admin_bps,'member_bps',10000-pol.admin_bps,
 'admitted_members',n,'capital_days_cents',weight::text,'capital_at_cutoff_cents',cutoff_capital,
 'current_capital_cents',capital,'current_documented_cash_cents',s.documented_cents,
 'current_documented_expense_cents',(expenses->>'documented_cents')::bigint,
 'pending_expense_cents',(expenses->>'pending_cents')::bigint,'reversed_expense_cents',(expenses->>'reversed_cents')::bigint,
 'pending_receipt_cents',pending,'contested_receipt_cents',contested,'reserved_cents',s.reserved_cents,
 'reserve_deficit_cents',s.reserve_deficit_cents,'journal_transactions',tx_count,'journal_at_or_after_cutoff',outside_count,
 'realized_revenue_cents',NULL,'recognized_loss_cents',NULL,'eligible_net_profit_cents',NULL,
 'admin_distribution_cents',NULL,'member_distribution_cents',NULL,
 'cutoff_approved',false,'eligibility_decided',false,'bank_reconciled',false,'payout_authorized',false,'production_authorized',false);
END $$;

-- M41840: reuse the lifecycle queue, authenticate by token instead of legacy GUC.
CREATE FUNCTION public.fr_v23_exit_scope(p_token text,p_tenant uuid,p_cycle uuid,p_member uuid)
RETURNS TABLE(actor uuid,role_name text,policy_hash text,document_id uuid,closing date,cycle_status text)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE a uuid;r text;
BEGIN
 a:=public.fr_v23_actor(p_token,p_tenant,false);
 PERFORM pg_advisory_xact_lock(hashtextextended(p_tenant::text,41320));
 SELECT s.active_role INTO r FROM public.sessions s WHERE s.token_hash=encode(public.digest(p_token,'sha256'),'hex');
 RETURN QUERY SELECT a,r,p.policy_hash,p.document_id,c.settlement_date,c.status::text
 FROM public.fr_v23_policy p JOIN public.cycles c ON c.id=p.cycle_id AND c.tenant_id=p.tenant_id
 JOIN public.fr_v23_admission ad ON ad.cycle_id=p.cycle_id
 JOIN public.memberships m ON m.id=ad.membership_id AND m.tenant_id=p.tenant_id
 JOIN public.contract_acceptances ca ON ca.id=ad.acceptance_id AND ca.user_id=m.user_id AND ca.tenant_id=p.tenant_id AND ca.document_id=p.document_id
 WHERE p.tenant_id=p_tenant AND p.cycle_id=p_cycle AND m.id=p_member AND m.role='TENANT_MEMBER'
 AND (r='TENANT_ADMIN' OR (r='TENANT_MEMBER' AND m.user_id=a AND m.status='ATIVA'));
 IF NOT FOUND THEN RAISE EXCEPTION 'scope' USING ERRCODE='42501'; END IF;
END $$;
CREATE FUNCTION public.fr_v23_exit_request(p_token text,p_tenant uuid,p_cycle uuid,p_member uuid,p_request uuid,p_hash text)
RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE s record;prior record;rid uuid;tag text;
BEGIN
 SELECT * INTO STRICT s FROM public.fr_v23_exit_scope(p_token,p_tenant,p_cycle,p_member);
 IF s.role_name<>'TENANT_MEMBER' THEN RAISE EXCEPTION 'own request only' USING ERRCODE='42501'; END IF;
 IF p_request IS NULL OR p_hash IS DISTINCT FROM s.policy_hash THEN RAISE EXCEPTION 'policy mismatch' USING ERRCODE='22023'; END IF;
 tag:='V23:'||s.policy_hash;
 -- Serialize against the existing lifecycle writer too; do not set or trust app GUCs.
 PERFORM pg_advisory_xact_lock(hashtextextended('FRC-LIFECYCLE|'||p_tenant||'|'||p_cycle||'|'||p_member||'|VOLUNTARY_EXIT',0));
 SELECT * INTO prior FROM public.member_lifecycle_requests q WHERE q.tenant_id=p_tenant AND q.membership_id=p_member AND q.request_kind='VOLUNTARY_EXIT' AND q.idempotency_key=p_request;
 IF FOUND THEN
 IF prior.cycle_id<>p_cycle OR prior.requested_by_user_id<>s.actor OR prior.policy_reference<>tag THEN RAISE EXCEPTION 'request conflict' USING ERRCODE='23505'; END IF;
 RETURN prior.id; END IF;
 IF s.cycle_status NOT IN ('ABERTO','CONGELADO','EM_APURACAO') THEN RAISE EXCEPTION 'cycle status' USING ERRCODE='23514'; END IF;
 -- Any existing round remains unresolved for V2.3: a legacy sandbox review does not settle rights.
 IF EXISTS(SELECT 1 FROM public.member_lifecycle_requests q WHERE q.tenant_id=p_tenant AND q.cycle_id=p_cycle AND q.membership_id=p_member AND q.request_kind='VOLUNTARY_EXIT')
 THEN RAISE EXCEPTION 'existing exit case requires review' USING ERRCODE='23505'; END IF;
 INSERT INTO public.member_lifecycle_requests(tenant_id,cycle_id,membership_id,requested_by_user_id,request_kind,idempotency_key,policy_reference)
 VALUES(p_tenant,p_cycle,p_member,s.actor,'VOLUNTARY_EXIT',p_request,tag) RETURNING id INTO rid;
 RETURN rid;
END $$;
CREATE FUNCTION public.fr_v23_exit_position(p_token text,p_tenant uuid,p_cycle uuid,p_member uuid)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE s record;v jsonb;req uuid;legacy_count bigint;obligations bigint;paid bigint;loans_count bigint;pix_count bigint;
BEGIN
 SELECT * INTO STRICT s FROM public.fr_v23_exit_scope(p_token,p_tenant,p_cycle,p_member);
 v:=public.fr_v23_capital_days_scenario(p_token,p_tenant,p_cycle,p_member,s.closing+1);
 SELECT q.id INTO req FROM public.member_lifecycle_requests q WHERE q.tenant_id=p_tenant AND q.cycle_id=p_cycle AND q.membership_id=p_member AND q.request_kind='VOLUNTARY_EXIT' AND q.policy_reference='V23:'||s.policy_hash ORDER BY q.requested_at DESC,q.id DESC LIMIT 1;
 SELECT count(*) INTO legacy_count FROM public.member_lifecycle_requests q WHERE q.tenant_id=p_tenant AND q.cycle_id=p_cycle AND q.membership_id=p_member AND q.request_kind='VOLUNTARY_EXIT' AND q.policy_reference<>'V23:'||s.policy_hash;
 SELECT coalesce(sum(c.amount_due)*100,0)::bigint,coalesce(sum(c.amount_paid)*100,0)::bigint INTO obligations,paid FROM public.contributions c WHERE c.tenant_id=p_tenant AND c.cycle_id=p_cycle AND c.membership_id=p_member;
 IF paid<>(v->>'current_capital_cents')::bigint OR paid>obligations THEN RAISE EXCEPTION 'capital mismatch' USING ERRCODE='23514'; END IF;
 SELECT count(*) INTO loans_count FROM public.loans l WHERE l.tenant_id=p_tenant AND l.cycle_id=p_cycle AND l.borrower_membership_id=p_member AND l.status<>'QUITADO';
 SELECT count(*) INTO pix_count FROM public.pix_payment_intents pi JOIN public.contributions c ON c.id=pi.contribution_id AND c.tenant_id=pi.tenant_id WHERE c.tenant_id=p_tenant AND c.cycle_id=p_cycle AND c.membership_id=p_member AND pi.status<>'LIQUIDADO_CONFIRMADO';
 RETURN jsonb_build_object('tenant_id',p_tenant,'user_id',s.actor,'role',s.role_name,'cycle_id',p_cycle,'membership_id',p_member,
 'policy_hash',s.policy_hash,'document_id',s.document_id,'request_id',req,'legacy_cases',legacy_count,
 'basis','VOLUNTARY_EXIT_DOCUMENTARY_REVIEW','status',CASE WHEN req IS NOT NULL OR legacy_count>0 THEN 'PENDING_REVIEW' ELSE 'NOT_REQUESTED' END,
 'capital_documented_cents',paid,'scheduled_obligation_cents',obligations,'unpaid_scheduled_cents',obligations-paid,
 'pending_receipt_cents',(v->>'current_pending_cents')::bigint,'contested_receipt_cents',(v->>'current_contested_cents')::bigint,
 'open_loan_cases',loans_count,'pending_pix_cases',pix_count,
 'legitimate_deduction_cents',NULL,'restitution_due_cents',NULL,'member_profit_cents',NULL,
 'rights_preserved',true,'membership_changed',false,'financial_effect_applied',false,'bank_reconciled',false,'payout_authorized',false,'production_authorized',false);
END $$;

-- M41910: documentary cross-channel reconciliation, not settlement.
CREATE FUNCTION public.fr_v23_reconciliation_position(p_token text,p_tenant uuid,p_cycle uuid,p_member uuid)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE s record;v jsonb;mode_name text;due bigint;paid bigint;obligations bigint;
 active_count bigint;active_cents bigint;terminal_count bigint;intent_obligations bigint;
 historical_manual_overlap bigint;pending bigint;contested bigint;
BEGIN
 SELECT * INTO STRICT s FROM public.fr_v23_exit_scope(p_token,p_tenant,p_cycle,p_member);
 -- Same tenant lock as manual recording/review and canonical intent exclusion.
 v:=public.fr_v23_capital_days_scenario(p_token,p_tenant,p_cycle,p_member,s.closing+1);
 SELECT p.mode INTO STRICT mode_name FROM public.fr_v23_policy p WHERE p.tenant_id=p_tenant AND p.cycle_id=p_cycle;
 SELECT count(*),coalesce(sum(c.amount_due)*100,0)::bigint,coalesce(sum(c.amount_paid)*100,0)::bigint
 INTO obligations,due,paid FROM public.contributions c
 WHERE c.tenant_id=p_tenant AND c.cycle_id=p_cycle AND c.membership_id=p_member;
 IF paid<>(v->>'current_capital_cents')::bigint OR paid<0 OR paid>due THEN
 RAISE EXCEPTION 'unexplained balance' USING ERRCODE='23514'; END IF;
 pending:=(v->>'current_pending_cents')::bigint;
 contested:=(v->>'current_contested_cents')::bigint;
 -- Reject inconsistent canonical history, even if a privileged fixture writer bypassed checks.
 IF EXISTS(SELECT 1 FROM public.pix_payment_intents pi
 JOIN public.contributions c ON c.id=pi.contribution_id
 JOIN public.memberships m ON m.id=c.membership_id
 WHERE c.tenant_id=p_tenant AND c.cycle_id=p_cycle AND c.membership_id=p_member
 AND (pi.tenant_id IS DISTINCT FROM c.tenant_id OR pi.payer_user_id IS DISTINCT FROM m.user_id
 OR pi.loan_installment_id IS NOT NULL OR pi.amount_cents<=0 OR mode_name='MANUAL'
 OR pi.status NOT IN ('PENDENTE','PROCESSANDO','EXPIRADO','REJEITADO')
 OR pi.reconciled_at IS NOT NULL OR pi.reconciliation_proof IS NOT NULL))
 THEN RAISE EXCEPTION 'unsupported Pix evidence' USING ERRCODE='23514'; END IF;
 IF EXISTS(SELECT 1 FROM public.contributions c
 JOIN public.pix_payment_intents pi ON pi.contribution_id=c.id
 WHERE c.tenant_id=p_tenant AND c.cycle_id=p_cycle AND c.membership_id=p_member
 AND pi.status IN ('PENDENTE','PROCESSANDO')
 AND (pi.amount_cents>(c.amount_due-c.amount_paid)*100
 OR EXISTS(SELECT 1 FROM public.fr_v23_receipts re WHERE re.contribution_id=c.id AND public.fr_v23_state(re.id)<>'REVERSED')
 OR EXISTS(SELECT 1 FROM public.pix_payment_intents p2 WHERE p2.contribution_id=c.id AND p2.id<>pi.id AND p2.status IN ('PENDENTE','PROCESSANDO'))))
 THEN RAISE EXCEPTION 'overlapping unresolved payment channels' USING ERRCODE='23514'; END IF;
 SELECT count(*) FILTER(WHERE pi.status IN ('PENDENTE','PROCESSANDO')),
 coalesce(sum(pi.amount_cents) FILTER(WHERE pi.status IN ('PENDENTE','PROCESSANDO')),0),
 count(*) FILTER(WHERE pi.status IN ('EXPIRADO','REJEITADO')),count(DISTINCT pi.contribution_id)
 INTO active_count,active_cents,terminal_count,intent_obligations
 FROM public.pix_payment_intents pi JOIN public.contributions c ON c.id=pi.contribution_id
 WHERE c.tenant_id=p_tenant AND c.cycle_id=p_cycle AND c.membership_id=p_member;
 SELECT count(*) INTO historical_manual_overlap FROM public.contributions c
 WHERE c.tenant_id=p_tenant AND c.cycle_id=p_cycle AND c.membership_id=p_member
 AND EXISTS(SELECT 1 FROM public.pix_payment_intents pi WHERE pi.contribution_id=c.id AND pi.status IN ('EXPIRADO','REJEITADO'))
 AND EXISTS(SELECT 1 FROM public.fr_v23_receipts re WHERE re.contribution_id=c.id AND public.fr_v23_state(re.id)<>'REVERSED');
 -- Terminal intent amounts are deliberately NOT summed or treated as independent proof.
 RETURN jsonb_build_object('tenant_id',p_tenant,'user_id',s.actor,'role',s.role_name,'cycle_id',p_cycle,
 'membership_id',p_member,'policy_hash',s.policy_hash,'document_id',s.document_id,'mode',mode_name,
 'basis','DOCUMENTARY_CHANNEL_REVIEW','obligation_count',obligations,'obligation_cents',due,
 'manual_documented_cents',paid,'unpaid_cents',due-paid,'manual_pending_cents',pending,'manual_contested_cents',contested,
 'active_pix_count',active_count,'active_pix_cents',active_cents,'terminal_pix_attempts',terminal_count,
 'pix_obligation_count',intent_obligations,'historical_manual_overlap_count',historical_manual_overlap,
 'status',CASE WHEN active_count>0 OR terminal_count>0 OR pending>0 OR contested>0 THEN 'REVIEW_REQUIRED' ELSE 'DOCUMENTARY_ONLY' END,
 'provider_verified_cents',NULL,'independent_statement_cents',NULL,'bank_reconciled',false,
 'provider_get_verified',false,'manual_fallback_authorized',false,'ledger_written',false,'financial_effect_applied',false,
 'payment_marked_paid',false,'production_authorized',false);
END $$;

-- M41380: minimal, paginated selection references, candidate CI only.
CREATE FUNCTION public.fr_v23_form_options(p_token text,p_tenant uuid,p_cycle uuid,p_kind text,p_offset int)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE a uuid;r text;m uuid;items jsonb;
BEGIN
 IF p_kind IS NULL OR p_kind NOT IN ('DOCUMENT','ADMIT','CONFIRM','REVERSE','CONTEST','RELEASE')
 OR p_offset IS NULL OR p_offset NOT BETWEEN 0 AND 10000
 OR (p_kind='DOCUMENT')<>(p_cycle IS NULL)
 THEN RAISE EXCEPTION 'invalid options' USING ERRCODE='22023'; END IF;
 a:=public.fr_v23_actor(p_token,p_tenant,p_kind<>'CONTEST');
 SELECT s.active_role INTO r FROM public.sessions s WHERE s.token_hash=encode(public.digest(p_token,'sha256'),'hex');
 IF (p_kind='CONTEST' AND r<>'TENANT_MEMBER') OR (p_kind<>'CONTEST' AND r<>'TENANT_ADMIN')
 THEN RAISE EXCEPTION 'scope' USING ERRCODE='42501'; END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended(p_tenant::text,41320));
 IF p_cycle IS NOT NULL AND NOT EXISTS(
 SELECT 1 FROM public.fr_v23_policy p JOIN public.cycles c ON c.id=p.cycle_id AND c.tenant_id=p.tenant_id
 WHERE p.tenant_id=p_tenant AND p.cycle_id=p_cycle AND (p_kind='RELEASE' OR c.status='ABERTO'))
 THEN RAISE EXCEPTION 'scope' USING ERRCODE='42501'; END IF;
 IF r='TENANT_MEMBER' THEN
 SELECT me.id INTO m FROM public.memberships me JOIN public.fr_v23_admission ad ON ad.membership_id=me.id
 WHERE me.user_id=a AND me.tenant_id=p_tenant AND me.role=r AND me.status='ATIVA' AND ad.cycle_id=p_cycle;
 IF m IS NULL THEN RAISE EXCEPTION 'scope' USING ERRCODE='42501'; END IF;
 END IF;
 SELECT coalesce(jsonb_agg(to_jsonb(q) ORDER BY q.id),'[]'::jsonb) INTO items FROM (
 SELECT d.id,NULL::date AS date,NULL::bigint AS cents,NULL::int AS quotas,NULL::text AS state,d.sha256::text AS document_hash,NULL::uuid AS related_id
 FROM public.contract_documents d WHERE p_kind='DOCUMENT' AND d.document_kind='TENANT_MEMBERSHIP' AND d.published_at IS NOT NULL
 AND EXISTS(SELECT 1 FROM public.contract_acceptances x WHERE x.document_id=d.id AND x.user_id=a AND x.tenant_id=p_tenant AND x.accepted_at>=d.published_at)
 UNION ALL
 SELECT co.membership_id,co.joined,NULL::bigint,co.quotas,NULL::text,NULL::text,NULL::uuid
 FROM public.fr_v23_member_consent co JOIN public.fr_v23_policy p ON p.cycle_id=co.cycle_id
 JOIN public.memberships me ON me.id=co.membership_id AND me.tenant_id=p.tenant_id AND me.user_id=co.actor
 JOIN public.contract_acceptances ca ON ca.id=co.acceptance_id AND ca.user_id=me.user_id AND ca.tenant_id=p_tenant AND ca.document_id=p.document_id
 WHERE p_kind='ADMIT' AND p.tenant_id=p_tenant AND p.cycle_id=p_cycle AND co.policy_hash=p.policy_hash
 AND me.role='TENANT_MEMBER' AND me.status='ATIVA' AND me.joined_at<=co.joined
 AND NOT EXISTS(SELECT 1 FROM public.fr_v23_admission ad WHERE ad.cycle_id=p_cycle AND ad.membership_id=co.membership_id)
 UNION ALL
 SELECT re.id,re.occurred,re.cents,NULL::int,public.fr_v23_state(re.id),NULL::text,re.contribution_id
 FROM public.fr_v23_receipts re JOIN public.contributions c ON c.id=re.contribution_id AND c.tenant_id=re.tenant_id AND c.cycle_id=re.cycle_id
 WHERE re.tenant_id=p_tenant AND re.cycle_id=p_cycle AND
 ((p_kind='CONFIRM' AND public.fr_v23_state(re.id)='PENDING'
 AND NOT EXISTS(SELECT 1 FROM public.pix_payment_intents pi WHERE pi.contribution_id=re.contribution_id))
 OR (p_kind='REVERSE' AND public.fr_v23_state(re.id) IN ('CONFIRMED','CONTESTED'))
 OR (p_kind='CONTEST' AND c.membership_id=m AND public.fr_v23_state(re.id)='CONFIRMED'))
 UNION ALL
 SELECT h.id,NULL::date,h.cents,NULL::int,NULL::text,NULL::text,NULL::uuid
 FROM public.fr_v23_reservation_events h WHERE p_kind='RELEASE' AND h.tenant_id=p_tenant AND h.cycle_id=p_cycle AND h.action='HOLD'
 AND NOT EXISTS(SELECT 1 FROM public.fr_v23_reservation_events e WHERE e.related_hold=h.id AND e.action='RELEASE')
 ORDER BY id OFFSET p_offset LIMIT 51
 ) q;
 RETURN jsonb_build_object('tenant_id',p_tenant,'user_id',a,'role',r,'cycle_id',p_cycle,'kind',p_kind,
 'offset',p_offset,'has_more',jsonb_array_length(items)>50,
 'items',CASE WHEN jsonb_array_length(items)>50 THEN items-50 ELSE items END);
END $$;

-- Legacy invitation acceptance cannot commit without matching V2.3 consent for a bound invitation.
-- Deferred because the existing identity registrar consumes the invitation before returning.
CREATE FUNCTION public.fr_v23_identity_binding_check() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE b record;
BEGIN
 SELECT * INTO b FROM public.fr_v23_identity_invite_bindings WHERE invitation_id=NEW.id;
 IF NOT FOUND THEN RETURN NEW; END IF;
 IF (NEW.tenant_id,NEW.target_role,NEW.required_document_id) IS DISTINCT FROM
 (b.tenant_id,'TENANT_MEMBER'::varchar,b.document_id)
 OR NOT EXISTS(
 SELECT 1 FROM public.fr_v23_member_consent co
 JOIN public.memberships m ON m.id=co.membership_id AND m.tenant_id=b.tenant_id AND m.user_id=co.actor
 JOIN public.users u ON u.id=m.user_id
 JOIN public.contract_acceptances ca ON ca.id=co.acceptance_id AND ca.document_id=b.document_id
 AND ca.tenant_id=b.tenant_id AND ca.user_id=m.user_id
 JOIN public.fr_v23_cycle_invites ci ON ci.cycle_id=co.cycle_id AND ci.membership_id=co.membership_id
 AND ci.tenant_id=b.tenant_id AND ci.actor=NEW.inviter_user_id AND ci.policy_hash=b.policy_hash
 AND ci.joined=b.joined AND ci.quotas=b.quotas
 WHERE co.cycle_id=b.cycle_id AND co.membership_id=NEW.accepted_membership_id
 AND co.actor=NEW.accepted_user_id AND co.policy_hash=b.policy_hash AND co.joined=b.joined AND co.quotas=b.quotas
 AND m.role='TENANT_MEMBER' AND m.status='ATIVA' AND u.email_verified_at IS NOT NULL
 AND lower(u.email)=lower(NEW.target_email)
 ) OR NOT EXISTS(SELECT 1 FROM public.invite_email_verification v
 WHERE v.invitation_id=NEW.id AND v.consumed_at IS NOT NULL AND v.revoked_at IS NULL
 AND lower(v.recipient_email)=lower(NEW.target_email))
 THEN RAISE EXCEPTION 'bound identity requires exact cycle consent' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE CONSTRAINT TRIGGER fr_v23_identity_binding_acceptance AFTER UPDATE ON public.invitations
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
 WHEN (OLD.accepted_at IS NULL AND NEW.accepted_at IS NOT NULL)
 EXECUTE FUNCTION public.fr_v23_identity_binding_check();

CREATE FUNCTION public.fr_v23_admin_binding_check() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE b record;
BEGIN
 SELECT * INTO b FROM public.fr_v23_admin_invite_bindings WHERE invitation_id=NEW.id;
 IF NOT FOUND THEN RETURN NEW; END IF;
 IF NEW.target_role<>'TENANT_ADMIN' OR NEW.inviter_user_id<>b.master_id
 OR NEW.required_document_id IS DISTINCT FROM b.document_id OR NEW.tenant_id IS NULL
 OR NOT EXISTS(SELECT 1 FROM public.tenants t JOIN public.memberships m ON m.tenant_id=t.id
 JOIN public.users u ON u.id=m.user_id JOIN public.contract_acceptances a ON a.user_id=u.id
 JOIN public.contract_documents d ON d.id=a.document_id
 WHERE t.id=NEW.tenant_id AND t.admin_user_id=NEW.accepted_user_id AND t.status='RASCUNHO_INATIVO'
 AND m.id=NEW.accepted_membership_id AND m.user_id=t.admin_user_id AND m.role='TENANT_ADMIN' AND m.status='ATIVA'
 AND NOT u.is_master AND u.email_verified_at IS NOT NULL AND lower(u.email)=lower(NEW.target_email)
 AND a.document_id=b.document_id AND a.document_kind='PLATFORM_LICENSE' AND a.tenant_id IS NULL
 AND d.sha256=b.document_hash AND d.published_at IS NOT NULL AND a.accepted_at>=d.published_at)
 OR NOT EXISTS(SELECT 1 FROM public.invite_email_verification v WHERE v.invitation_id=NEW.id
 AND v.consumed_at IS NOT NULL AND v.revoked_at IS NULL AND lower(v.recipient_email)=lower(NEW.target_email))
 THEN RAISE EXCEPTION 'preliminary invitation requires exact A and draft' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE CONSTRAINT TRIGGER fr_v23_admin_binding_acceptance AFTER UPDATE ON public.invitations
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (OLD.accepted_at IS NULL AND NEW.accepted_at IS NOT NULL)
 EXECUTE FUNCTION public.fr_v23_admin_binding_check();
CREATE FUNCTION public.fr_v23_admin_draft_activation() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 IF OLD.status='RASCUNHO_INATIVO' AND NEW.status='ATIVO' AND EXISTS(
 SELECT 1 FROM public.invitations i JOIN public.fr_v23_admin_invite_bindings b ON b.invitation_id=i.id
 WHERE i.tenant_id=NEW.id AND i.accepted_at IS NOT NULL)
 THEN
 IF NEW.admin_user_id IS DISTINCT FROM OLD.admin_user_id THEN RAISE EXCEPTION 'admin changed' USING ERRCODE='42501'; END IF;
 PERFORM * FROM public.fr_v23_license(NEW.id,NEW.admin_user_id);
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER fr_v23_admin_draft_activation BEFORE UPDATE OF status ON public.tenants
 FOR EACH ROW EXECUTE FUNCTION public.fr_v23_admin_draft_activation();

DO $$ DECLARE f regprocedure; BEGIN
 FOR f IN SELECT p.oid::regprocedure FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='public' AND p.proname LIKE 'fr_v23_%' LOOP
 EXECUTE format('REVOKE ALL ON FUNCTION %s FROM PUBLIC,frcaixinha_app_role,frcaixinha_auth_role,frcaixinha_verifier_role',f);
 END LOOP;
END $$;
GRANT EXECUTE ON FUNCTION public.fr_v23_cycle(text,uuid,uuid,date,date,date,date,bigint,int,int,int,text,uuid,text),
 public.fr_v23_preview(text,uuid,uuid,date,date,date,date,bigint,int,int,int,text,uuid),
 public.fr_v23_read_policy(text,uuid,uuid),public.fr_v23_accept_policy(text,uuid,uuid,text,date,int),
 public.fr_v23_admit(text,uuid,uuid,uuid,date,int),public.fr_v23_record(text,uuid,uuid,uuid,bigint,text,date,text,text),
 public.fr_v23_review(text,uuid,uuid,text,uuid,date,text),public.fr_v23_receipt(text,uuid,uuid),
 public.fr_v23_cycle_summary(text,uuid,uuid),public.fr_v23_member_summary(text,uuid,uuid),
 public.fr_v23_reserves(text,uuid,uuid),public.fr_v23_reserve_event(text,uuid,uuid,uuid,text,bigint,uuid,text),
 public.fr_v23_cycle_directory(text,uuid,int),public.fr_v23_workspace(text,uuid,uuid,int),public.fr_v23_form_options(text,uuid,uuid,text,int),
 public.fr_v23_invite(text,uuid,uuid,uuid,date,int,timestamptz),public.fr_v23_revoke_invite(text,uuid,uuid,uuid),
 public.fr_v23_contribution_position(text,uuid,uuid,uuid,date),
 public.fr_v23_expense_event(text,uuid,uuid,uuid,text,uuid,bigint,date,text,text),public.fr_v23_expense_summary(text,uuid,uuid),
 public.fr_v23_capital_days_scenario(text,uuid,uuid,uuid,date),
 public.fr_v23_closing_basis(text,uuid,uuid,date),
 public.fr_v23_exit_request(text,uuid,uuid,uuid,uuid,text),public.fr_v23_exit_position(text,uuid,uuid,uuid),
 public.fr_v23_reconciliation_position(text,uuid,uuid,uuid) TO frcaixinha_pg18_app;
REVOKE ALL ON FUNCTION public.fr_v23_admit_internal(uuid,uuid,uuid,uuid,date,int)
 FROM PUBLIC,frcaixinha_app_role,frcaixinha_auth_role,frcaixinha_verifier_role,
 frcaixinha_pg18_app,frcaixinha_pg18_auth,frcaixinha_pg18_verifier;
REVOKE ALL ON FUNCTION public.fr_v23_approval_authority_hash(uuid,uuid,uuid),public.fr_v23_approval_source_version()
 FROM PUBLIC,frcaixinha_app_role,frcaixinha_auth_role,frcaixinha_verifier_role,
 frcaixinha_pg18_app,frcaixinha_pg18_auth,frcaixinha_pg18_verifier;
COMMIT;
