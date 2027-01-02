-- R105C102 revision of the R105C100 candidate. Source-only; never run on Oracle
-- until every legacy consumer has moved to an authenticated read/write boundary.
-- The CI branch executes this identical artifact on the disposable PostgreSQL 18
-- service. The Oracle branch intentionally fails closed at the cutover gate.
BEGIN;
SET LOCAL search_path = pg_catalog, pg_temp;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

CREATE TEMP TABLE r105c102_context (
  mode text NOT NULL, app_role text NOT NULL, relation_owner text NOT NULL,
  v23_owner text NOT NULL
) ON COMMIT DROP;
CREATE TEMP TABLE r105c102_relations (name text PRIMARY KEY) ON COMMIT DROP;
INSERT INTO r105c102_relations(name) VALUES
 ('contract_acceptances'),('contract_documents'),('contributions'),('cycles'),
 ('fr_v23_admission'),('fr_v23_cycle_invite_revocations'),('fr_v23_cycle_invites'),
 ('fr_v23_events'),('fr_v23_expense_events'),('fr_v23_member_consent'),
 ('fr_v23_policy'),('fr_v23_receipts'),('fr_v23_reservation_events'),
 ('ledger_accounts'),('ledger_entries'),('ledger_transactions'),('loans'),
 ('member_lifecycle_requests'),('memberships'),('pix_payment_intents'),
 ('sessions'),('tenants'),('users');

DO $preflight$
DECLARE r record; actual text[]; group_oid oid; app_oid oid; owner_oid oid;
        v23_oid oid; n integer; app_role_name text; owner_name text; v23_name text;
BEGIN
 IF current_setting('server_version_num')::integer NOT BETWEEN 180000 AND 189999
 THEN RAISE EXCEPTION 'R105C102_PG18_REQUIRED'; END IF;
 IF current_database()='frcaixinha_aistudio_dev'
    AND session_user='frc_ai_owner' AND current_user='frc_ai_owner'
    AND current_setting('port')::integer=5433
    AND current_setting('frfinance.m41320_ci',true) IS DISTINCT FROM 'DISPOSABLE_ONLY'
 THEN
   INSERT INTO r105c102_context VALUES
     ('oracle','frc_ai_app','frc_ai_owner','frc_ai_v23_owner');
 ELSIF current_database()='frcaixinha_ci'
    AND session_user='postgres' AND current_user='postgres'
    AND pg_catalog.inet_server_port()=5432
    AND current_setting('frfinance.m41320_ci',true)='DISPOSABLE_ONLY'
    AND EXISTS(SELECT 1 FROM pg_catalog.pg_roles
               WHERE rolname='frcaixinha_pg18_v23_owner_ci')
 THEN
   INSERT INTO r105c102_context VALUES
     ('ci','frcaixinha_pg18_app','postgres','frcaixinha_pg18_v23_owner_ci');
 ELSE RAISE EXCEPTION 'R105C102_IDENTITY_BOUNDARY'; END IF;

 SELECT app_role,relation_owner,v23_owner INTO STRICT app_role_name,owner_name,v23_name
 FROM r105c102_context;
 SELECT oid INTO STRICT group_oid FROM pg_catalog.pg_roles
  WHERE rolname='frcaixinha_app_role' AND NOT rolsuper AND NOT rolbypassrls;
 SELECT oid INTO STRICT app_oid FROM pg_catalog.pg_roles
  WHERE rolname=app_role_name AND NOT rolsuper AND NOT rolbypassrls AND rolcanlogin;
 SELECT oid INTO STRICT owner_oid FROM pg_catalog.pg_roles WHERE rolname=owner_name;
 SELECT oid INTO STRICT v23_oid FROM pg_catalog.pg_roles
  WHERE rolname=v23_name AND NOT rolcanlogin AND NOT rolsuper AND NOT rolbypassrls;
 IF NOT EXISTS(SELECT 1 FROM pg_catalog.pg_auth_members
   WHERE roleid=group_oid AND member=app_oid AND inherit_option)
 THEN RAISE EXCEPTION 'R105C102_APP_INHERITANCE_DRIFT'; END IF;

 SELECT count(*) INTO n FROM r105c102_relations l
 JOIN pg_catalog.pg_class c ON c.relname=l.name
 JOIN pg_catalog.pg_namespace s ON s.oid=c.relnamespace AND s.nspname='public'
 WHERE c.relkind IN ('r','p') AND c.relowner=owner_oid
   AND c.relrowsecurity AND c.relforcerowsecurity;
 IF n<>23 THEN RAISE EXCEPTION 'R105C102_RELATION_CUSTODY_DRIFT'; END IF;
 SELECT count(DISTINCT c.oid) INTO n FROM r105c102_relations l
 JOIN pg_catalog.pg_class c ON c.relname=l.name
 JOIN pg_catalog.pg_namespace s ON s.oid=c.relnamespace AND s.nspname='public'
 JOIN pg_catalog.pg_policy p ON p.polrelid=c.oid
 WHERE p.polcmd IN ('r','*') AND p.polpermissive
   AND v23_oid=ANY(p.polroles)
   AND COALESCE(pg_catalog.pg_get_expr(p.polqual,p.polrelid),'true') IN ('true','(true)');
 IF n<>23 THEN RAISE EXCEPTION 'R105C102_OWNER_POLICY_DRIFT'; END IF;
 IF EXISTS(
  SELECT 1 FROM r105c102_relations l
  JOIN pg_catalog.pg_class c ON c.relname=l.name
  JOIN pg_catalog.pg_namespace s ON s.oid=c.relnamespace AND s.nspname='public'
  WHERE NOT (pg_catalog.has_table_privilege(v23_oid,c.oid,'SELECT')
       OR pg_catalog.has_any_column_privilege(v23_oid,c.oid,'SELECT'))
     OR EXISTS(SELECT 1 FROM pg_catalog.pg_policy p WHERE p.polrelid=c.oid
       AND p.polcmd IN ('r','*') AND NOT p.polpermissive
       AND (0=ANY(p.polroles) OR v23_oid=ANY(p.polroles))
       AND COALESCE(pg_catalog.pg_get_expr(p.polqual,p.polrelid),'true')
           NOT IN ('true','(true)'))
 ) THEN RAISE EXCEPTION 'R105C102_OWNER_READ_DRIFT'; END IF;

 -- Exact R105C97 baseline: only grants by the relation owner, no grant option.
 FOR r IN SELECT * FROM (VALUES
   ('contract_acceptances',ARRAY['SELECT']::text[]),
   ('contract_documents',ARRAY['SELECT']::text[]),
   ('contributions',ARRAY['SELECT']::text[]),
   ('member_lifecycle_requests',ARRAY['SELECT']::text[]),
   ('cycles',ARRAY['DELETE','INSERT','SELECT','UPDATE']::text[]),
   ('loans',ARRAY['DELETE','INSERT','SELECT','UPDATE']::text[]),
   ('memberships',ARRAY['DELETE','INSERT','SELECT','UPDATE']::text[]),
   ('tenants',ARRAY['DELETE','INSERT','SELECT','UPDATE']::text[]),
   ('ledger_accounts',ARRAY['INSERT','SELECT']::text[]),
   ('ledger_entries',ARRAY['INSERT','SELECT']::text[]),
   ('ledger_transactions',ARRAY['INSERT','SELECT']::text[])
 ) e(name,expected) LOOP
   SELECT array_agg(a.privilege_type ORDER BY a.privilege_type) INTO actual
   FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace s ON s.oid=c.relnamespace
   CROSS JOIN LATERAL pg_catalog.aclexplode(
     CASE WHEN c.relacl IS NULL THEN pg_catalog.acldefault('r',c.relowner) WHEN pg_catalog.cardinality(c.relacl)>0 THEN c.relacl END) a
   WHERE s.nspname='public' AND c.relname=r.name AND a.grantee=group_oid
     AND a.grantor=owner_oid AND NOT a.is_grantable;
   IF actual IS DISTINCT FROM r.expected
      OR EXISTS(SELECT 1 FROM pg_catalog.pg_class c
        JOIN pg_catalog.pg_namespace s ON s.oid=c.relnamespace
        CROSS JOIN LATERAL pg_catalog.aclexplode(
          CASE WHEN c.relacl IS NULL THEN pg_catalog.acldefault('r',c.relowner) WHEN pg_catalog.cardinality(c.relacl)>0 THEN c.relacl END) a
        WHERE s.nspname='public' AND c.relname=r.name
          AND a.grantee=group_oid AND (a.grantor<>owner_oid OR a.is_grantable))
   THEN RAISE EXCEPTION 'R105C102_TABLE_ACL_DRIFT'; END IF;
 END LOOP;
 SELECT array_agg(a.attname||':'||x.privilege_type ORDER BY a.attname,x.privilege_type)
 INTO actual FROM pg_catalog.pg_attribute a
 JOIN pg_catalog.pg_class c ON c.oid=a.attrelid
 JOIN pg_catalog.pg_namespace s ON s.oid=c.relnamespace
 CROSS JOIN LATERAL pg_catalog.aclexplode(
   CASE WHEN pg_catalog.cardinality(a.attacl)>0 THEN a.attacl END) x
 WHERE s.nspname='public' AND c.relname='users'
   AND a.attnum>0 AND NOT a.attisdropped AND x.grantee=group_oid
   AND x.grantor=owner_oid AND NOT x.is_grantable;
 IF actual IS DISTINCT FROM ARRAY['full_name:SELECT','id:SELECT']::text[]
    OR EXISTS(SELECT 1 FROM pg_catalog.pg_attribute a
      JOIN pg_catalog.pg_class c ON c.oid=a.attrelid
      JOIN pg_catalog.pg_namespace s ON s.oid=c.relnamespace
      CROSS JOIN LATERAL pg_catalog.aclexplode(
        CASE WHEN pg_catalog.cardinality(a.attacl)>0 THEN a.attacl END) x
      WHERE s.nspname='public' AND c.relname='users'
        AND a.attnum>0 AND NOT a.attisdropped AND x.grantee=group_oid
        AND (x.grantor<>owner_oid OR x.is_grantable))
 THEN RAISE EXCEPTION 'R105C102_COLUMN_ACL_DRIFT'; END IF;
 IF EXISTS(
  SELECT 1 FROM r105c102_relations l
  JOIN pg_catalog.pg_class c ON c.relname=l.name
  JOIN pg_catalog.pg_namespace s ON s.oid=c.relnamespace AND s.nspname='public'
  WHERE EXISTS(SELECT 1 FROM pg_catalog.aclexplode(
      CASE WHEN c.relacl IS NULL THEN pg_catalog.acldefault('r',c.relowner) WHEN pg_catalog.cardinality(c.relacl)>0 THEN c.relacl END) a
      WHERE a.grantee IN (0,app_oid))
    OR EXISTS(SELECT 1 FROM pg_catalog.pg_attribute t
      CROSS JOIN LATERAL pg_catalog.aclexplode(
        CASE WHEN pg_catalog.cardinality(t.attacl)>0 THEN t.attacl END) a
      WHERE t.attrelid=c.oid AND t.attnum>0 AND NOT t.attisdropped
        AND a.grantee IN (0,app_oid))
 ) THEN RAISE EXCEPTION 'R105C102_PUBLIC_OR_DIRECT_APP_ACL'; END IF;

 -- Source-only candidate: do not detach existing Master/Admin/Member or
 -- financial consumers before their replacement has been proved and deployed.
 IF (SELECT mode FROM r105c102_context)='oracle'
 THEN RAISE EXCEPTION 'R105C102_CONSUMER_CUTOVER_PENDING'; END IF;
END $preflight$;

-- Restricted, transaction-local capture. CI also saves an independent copy
-- before applying this artifact and verifies exact rollback against it.
CREATE TEMP TABLE r105c102_acl_before ON COMMIT DROP AS
 SELECT c.relname::text AS relation_name, ''::text AS column_name,
        c.relacl AS original_acl
 FROM r105c102_relations l JOIN pg_catalog.pg_class c ON c.relname=l.name
 JOIN pg_catalog.pg_namespace s ON s.oid=c.relnamespace AND s.nspname='public'
 UNION ALL
 SELECT c.relname::text,a.attname::text,a.attacl
 FROM r105c102_relations l JOIN pg_catalog.pg_class c ON c.relname=l.name
 JOIN pg_catalog.pg_namespace s ON s.oid=c.relnamespace AND s.nspname='public'
 JOIN pg_catalog.pg_attribute a ON a.attrelid=c.oid
 WHERE a.attnum>0 AND NOT a.attisdropped;

REVOKE SELECT ON public.contract_acceptances,public.contract_documents,
 public.contributions,public.member_lifecycle_requests FROM frcaixinha_app_role;
REVOKE SELECT,INSERT,UPDATE,DELETE ON public.cycles,public.loans,
 public.memberships,public.tenants FROM frcaixinha_app_role;
REVOKE SELECT,INSERT ON public.ledger_accounts,public.ledger_entries,
 public.ledger_transactions FROM frcaixinha_app_role;
REVOKE SELECT(id,full_name) ON public.users FROM frcaixinha_app_role;

DO $postflight$
DECLARE app_name text; v23_name text; n integer;
BEGIN
 SELECT app_role,v23_owner INTO STRICT app_name,v23_name FROM r105c102_context;
 IF EXISTS(
  SELECT 1 FROM r105c102_relations l
  JOIN pg_catalog.pg_class c ON c.relname=l.name
  JOIN pg_catalog.pg_namespace s ON s.oid=c.relnamespace AND s.nspname='public'
  WHERE EXISTS(SELECT 1 FROM unnest(ARRAY[
      'SELECT','INSERT','UPDATE','DELETE','TRUNCATE','REFERENCES','TRIGGER']) p
     WHERE pg_catalog.has_table_privilege(app_name,c.oid,p))
  OR EXISTS(SELECT 1 FROM pg_catalog.pg_attribute a
      CROSS JOIN LATERAL unnest(ARRAY[
        'SELECT','INSERT','UPDATE','REFERENCES']) p
      WHERE a.attrelid=c.oid AND a.attnum>0 AND NOT a.attisdropped
        AND pg_catalog.has_column_privilege(app_name,c.oid,a.attnum,p))
  OR NOT (pg_catalog.has_table_privilege(v23_name,c.oid,'SELECT')
       OR pg_catalog.has_any_column_privilege(v23_name,c.oid,'SELECT'))
 ) THEN RAISE EXCEPTION 'R105C102_POSTFLIGHT_FAILED'; END IF;
 SELECT count(*) INTO n FROM r105c102_acl_before;
 IF n<23 THEN RAISE EXCEPTION 'R105C102_ACL_CAPTURE_MISSING'; END IF;
END $postflight$;
COMMIT;
