-- M42710: synthetic consent executor fixture, same disposable PG18 CI only.
BEGIN;
DO $$ BEGIN
 IF current_database()<>'frcaixinha_ci' OR session_user<>'postgres'
 OR current_user<>'postgres' OR inet_server_port() IS DISTINCT FROM 5432
 OR current_setting('server_version_num')::int NOT BETWEEN 180000 AND 189999
 OR current_setting('frfinance.m42710_ci',true) IS DISTINCT FROM 'DISPOSABLE_ONLY'
 THEN RAISE EXCEPTION 'M42710_DISPOSABLE_ONLY'; END IF;
END $$;
CREATE TABLE public.m42710_scope (
 tenant uuid NOT NULL, cycle uuid NOT NULL, admin_user uuid NOT NULL,
 admin_member uuid NOT NULL, terms text NOT NULL CHECK(terms ~ '^[0-9a-f]{64}$'),
 starts_at timestamptz NOT NULL, ends_before timestamptz NOT NULL,
 revision bigint NOT NULL DEFAULT 1 CHECK(revision>0),
 PRIMARY KEY(tenant,cycle), CHECK(starts_at<ends_before)
);
CREATE TABLE public.m42710_members (
 tenant uuid NOT NULL, cycle uuid NOT NULL, member uuid NOT NULL,
 actor uuid NOT NULL, generation bigint NOT NULL CHECK(generation>0),
 active_since timestamptz NOT NULL, active boolean NOT NULL,
 key_bytes bytea NOT NULL CHECK(octet_length(key_bytes)=32),
 PRIMARY KEY(tenant,cycle,member), UNIQUE(tenant,cycle,actor),
 UNIQUE(tenant,cycle,key_bytes),
 FOREIGN KEY(tenant,cycle) REFERENCES public.m42710_scope(tenant,cycle)
);
CREATE TABLE public.m42710_events (
 tenant uuid NOT NULL, cycle uuid NOT NULL, seq bigint NOT NULL CHECK(seq>0),
 request uuid NOT NULL UNIQUE, member uuid NOT NULL, actor uuid NOT NULL,
 generation bigint NOT NULL CHECK(generation>0), decision text NOT NULL CHECK(decision IN ('SIGNED','REVOKED')),
 occurred_at timestamptz NOT NULL, evidence text NOT NULL CHECK(evidence ~ '^[0-9a-f]{64}$'),
 intent_digest text NOT NULL CHECK(intent_digest ~ '^[0-9a-f]{64}$'),
 PRIMARY KEY(tenant,cycle,seq),
 FOREIGN KEY(tenant,cycle,member) REFERENCES public.m42710_members(tenant,cycle,member)
);
CREATE TABLE public.m42710_operations (
 tenant uuid NOT NULL, cycle uuid NOT NULL, loan uuid NOT NULL,
 member uuid NOT NULL, principal bigint NOT NULL CHECK(principal BETWEEN 1 AND 999999999999),
 PRIMARY KEY(tenant,cycle,loan),
 FOREIGN KEY(tenant,cycle,member) REFERENCES public.m42710_members(tenant,cycle,member)
);
CREATE TABLE public.m42710_receipts (
 tenant uuid NOT NULL, cycle uuid NOT NULL, loan uuid NOT NULL,
 stage text NOT NULL CHECK(stage IN ('APPROVAL','RESERVATION','PAYOUT')),
 snapshot text NOT NULL CHECK(snapshot ~ '^[0-9a-f]{64}$'),
 checked_at timestamptz NOT NULL,
 previous text NOT NULL CHECK(previous='' OR previous ~ '^[0-9a-f]{64}$'),
 digest text NOT NULL UNIQUE CHECK(digest ~ '^[0-9a-f]{64}$'),
 real_authorized boolean NOT NULL DEFAULT false CHECK(NOT real_authorized),
 PRIMARY KEY(tenant,cycle,loan,stage),
 FOREIGN KEY(tenant,cycle,loan) REFERENCES public.m42710_operations(tenant,cycle,loan)
);
CREATE TABLE public.m42710_suspensions (
 tenant uuid NOT NULL, cycle uuid NOT NULL, loan uuid NOT NULL,
 stage text NOT NULL CHECK(stage IN ('APPROVAL','RESERVATION','PAYOUT')),
 reason text NOT NULL, recorded_at timestamptz NOT NULL,
 PRIMARY KEY(tenant,cycle,loan),
 FOREIGN KEY(tenant,cycle,loan) REFERENCES public.m42710_operations(tenant,cycle,loan)
);
CREATE FUNCTION public.m42710_immutable() RETURNS trigger LANGUAGE plpgsql
 SET search_path=pg_catalog,public,pg_temp AS $$
BEGIN RAISE EXCEPTION 'M42710_APPEND_ONLY' USING ERRCODE='23514'; END $$;
REVOKE ALL ON FUNCTION public.m42710_immutable() FROM PUBLIC;
DO $$ DECLARE n text; BEGIN
 FOREACH n IN ARRAY ARRAY['m42710_scope','m42710_members','m42710_events','m42710_operations',
                            'm42710_receipts','m42710_suspensions'] LOOP
  EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY',n);
  EXECUTE format('ALTER TABLE public.%I FORCE ROW LEVEL SECURITY',n);
  EXECUTE format('REVOKE ALL ON public.%I FROM PUBLIC,frcaixinha_app_role,frcaixinha_auth_role,frcaixinha_verifier_role,frcaixinha_pg18_app',n);
 END LOOP;
 FOREACH n IN ARRAY ARRAY['m42710_events','m42710_operations','m42710_receipts','m42710_suspensions'] LOOP
  EXECUTE format('CREATE TRIGGER m42710_immutable_row BEFORE UPDATE OR DELETE ON public.%I FOR EACH ROW EXECUTE FUNCTION public.m42710_immutable()',n);
  EXECUTE format('CREATE TRIGGER m42710_immutable_truncate BEFORE TRUNCATE ON public.%I FOR EACH STATEMENT EXECUTE FUNCTION public.m42710_immutable()',n);
 END LOOP;
END $$;
COMMIT;
