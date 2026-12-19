-- Exact inverse for the R105C97 catalog baseline. Candidate only.
-- Execute only under the same administrative identity and compare the
-- restricted pre-migration ACL receipt before and after rollback.
BEGIN;
SET LOCAL search_path=pg_catalog,pg_temp;
SET LOCAL lock_timeout='5s';
SET LOCAL statement_timeout='60s';

DO $preflight$
DECLARE app_name text; owner_name text; group_oid oid; app_oid oid;
        rel text; priv text; n integer;
BEGIN
 IF current_setting('server_version_num')::integer NOT BETWEEN 180000 AND 189999
 THEN RAISE EXCEPTION 'R105C102_ROLLBACK_PG18_REQUIRED'; END IF;
 IF current_database()='frcaixinha_aistudio_dev'
   AND session_user='frc_ai_owner' AND current_user='frc_ai_owner'
   AND current_setting('port')::integer=5433
 THEN app_name:='frc_ai_app'; owner_name:='frc_ai_owner';
 ELSIF current_database()='frcaixinha_ci'
   AND session_user='postgres' AND current_user='postgres'
   AND pg_catalog.inet_server_port()=5432
   AND current_setting('frfinance.m41320_ci',true)='DISPOSABLE_ONLY'
 THEN app_name:='frcaixinha_pg18_app'; owner_name:='postgres';
 ELSE RAISE EXCEPTION 'R105C102_ROLLBACK_IDENTITY'; END IF;
 SELECT oid INTO STRICT group_oid FROM pg_catalog.pg_roles
   WHERE rolname='frcaixinha_app_role';
 SELECT oid INTO STRICT app_oid FROM pg_catalog.pg_roles
   WHERE rolname=app_name;
 FOR rel IN SELECT unnest(ARRAY[
   'contract_acceptances','contract_documents','contributions','cycles',
   'ledger_accounts','ledger_entries','ledger_transactions','loans',
   'member_lifecycle_requests','memberships','tenants','users'])
 LOOP
   IF NOT EXISTS(SELECT 1 FROM pg_catalog.pg_class c
     JOIN pg_catalog.pg_namespace s ON s.oid=c.relnamespace
     WHERE s.nspname='public' AND c.relname=rel AND c.relkind IN ('r','p')
       AND pg_catalog.pg_get_userbyid(c.relowner)=owner_name
       AND c.relrowsecurity AND c.relforcerowsecurity)
   THEN RAISE EXCEPTION 'R105C102_ROLLBACK_RELATION_DRIFT'; END IF;
   IF EXISTS(SELECT 1 FROM pg_catalog.pg_class c
     JOIN pg_catalog.pg_namespace s ON s.oid=c.relnamespace
     CROSS JOIN LATERAL pg_catalog.aclexplode(
       CASE WHEN c.relacl IS NULL THEN pg_catalog.acldefault('r',c.relowner) WHEN pg_catalog.cardinality(c.relacl)>0 THEN c.relacl END) a
     WHERE s.nspname='public' AND c.relname=rel
       AND a.grantee IN (group_oid,app_oid))
     OR EXISTS(SELECT 1 FROM pg_catalog.pg_attribute t
       JOIN pg_catalog.pg_class c ON c.oid=t.attrelid
       JOIN pg_catalog.pg_namespace s ON s.oid=c.relnamespace
       CROSS JOIN LATERAL pg_catalog.aclexplode(
         CASE WHEN pg_catalog.cardinality(t.attacl)>0 THEN t.attacl END) a
       WHERE s.nspname='public' AND c.relname=rel
         AND t.attnum>0 AND NOT t.attisdropped
         AND a.grantee IN (group_oid,app_oid))
   THEN RAISE EXCEPTION 'R105C102_ROLLBACK_ACL_DRIFT'; END IF;
 END LOOP;
END $preflight$;

GRANT SELECT ON public.contract_acceptances,public.contract_documents,
 public.contributions,public.member_lifecycle_requests TO frcaixinha_app_role;
GRANT SELECT,INSERT,UPDATE,DELETE ON public.cycles,public.loans,
 public.memberships,public.tenants TO frcaixinha_app_role;
GRANT SELECT,INSERT ON public.ledger_accounts,public.ledger_entries,
 public.ledger_transactions TO frcaixinha_app_role;
GRANT SELECT(id,full_name) ON public.users TO frcaixinha_app_role;

DO $postflight$
DECLARE r record; actual text[]; group_oid oid; owner_oid oid;
BEGIN
 SELECT oid INTO STRICT group_oid FROM pg_catalog.pg_roles
  WHERE rolname='frcaixinha_app_role';
 SELECT oid INTO STRICT owner_oid FROM pg_catalog.pg_roles
  WHERE rolname=session_user;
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
   THEN RAISE EXCEPTION 'R105C102_ROLLBACK_TABLE_READBACK'; END IF;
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
 THEN RAISE EXCEPTION 'R105C102_ROLLBACK_COLUMN_READBACK'; END IF;
END $postflight$;
COMMIT;
