-- Read-only ACL receipt for the R105C102 cutover and exact reversal review.
-- Redirect output to a private 0600 file outside Git before any migration.
BEGIN READ ONLY;
SET LOCAL search_path=pg_catalog,pg_temp;
SELECT current_database() AS database_name,session_user,current_user,
       current_setting('port') AS port,
       current_setting('server_version_num') AS server_version_num;
WITH target(name) AS (VALUES
 ('contract_acceptances'),('contract_documents'),('contributions'),('cycles'),
 ('ledger_accounts'),('ledger_entries'),('ledger_transactions'),('loans'),
 ('member_lifecycle_requests'),('memberships'),('tenants'),('users'))
SELECT c.relname::text AS relation_name,''::text AS column_name,
       pg_catalog.pg_get_userbyid(c.relowner) AS owner_name,
       pg_catalog.pg_get_userbyid(x.grantee) AS grantee_name,
       pg_catalog.pg_get_userbyid(x.grantor) AS grantor_name,
       x.privilege_type,x.is_grantable
FROM target t JOIN pg_catalog.pg_class c ON c.relname=t.name
JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace AND n.nspname='public'
CROSS JOIN LATERAL pg_catalog.aclexplode(
 COALESCE(c.relacl,pg_catalog.acldefault('r',c.relowner))) x
UNION ALL
SELECT c.relname::text,a.attname::text,
       pg_catalog.pg_get_userbyid(c.relowner),
       pg_catalog.pg_get_userbyid(x.grantee),
       pg_catalog.pg_get_userbyid(x.grantor),
       x.privilege_type,x.is_grantable
FROM target t JOIN pg_catalog.pg_class c ON c.relname=t.name
JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace AND n.nspname='public'
JOIN pg_catalog.pg_attribute a ON a.attrelid=c.oid
CROSS JOIN LATERAL pg_catalog.aclexplode(
 COALESCE(a.attacl,ARRAY[]::pg_catalog.aclitem[])) x
WHERE a.attnum>0 AND NOT a.attisdropped
ORDER BY 1,2,4,5,6,7;
COMMIT;
