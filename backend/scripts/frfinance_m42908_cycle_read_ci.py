"""M42908: least-privilege cycle discovery/policy read in existing CI.
No original database runner, release override, new functions or roles.
"""
from pathlib import Path
import hashlib

BLOB = "243d7fd1ae841f85f9531118855741956151ad75"
OWNER = "frcaixinha_pg18_v23_private_ci"
APP = "frcaixinha_pg18_app"
# Explicit columns used by the two endpoints and their three private helpers.
READ = {
    "sessions": "id,user_id,token_hash,active_tenant_id,active_role,revoked_at,expires_at",
    "users": "id,status,email_verified_at",
    "tenants": "id,status,admin_user_id",
    "memberships": "id,user_id,tenant_id,role,status",
    "cycles": "id,tenant_id,start_date,settlement_date,status",
    "contract_documents": "id,sha256",
    "fr_v23_policy": "cycle_id,tenant_id,policy_hash,document_id,first_due,last_due,quota_cents,admin_bps,late_days,late_competences,mode",
    "fr_v23_admission": "cycle_id,membership_id",
    "fr_v23_member_consent": "cycle_id,membership_id",
    "fr_v23_cycle_invites": "id,tenant_id,cycle_id,membership_id,actor,policy_hash,expires_at",
    "fr_v23_cycle_invite_revocations": "invite_id",
}
ENTRY = ("fr_v23_cycle_directory(text,uuid,integer)", "fr_v23_read_policy(text,uuid,uuid)")
LOCK = ("sessions", "users", "tenants", "memberships")


def build(raw):
    if hashlib.sha1(b"blob "+str(len(raw)).encode()+b"\0"+raw).hexdigest()!=BLOB:
        raise ValueError("M42908_SOURCE")
    parts = []
    for table, cols in READ.items():
        parts.append(f"GRANT SELECT ({cols}) ON public.{table} TO {OWNER};")
        parts.append(f"""DO $read$ BEGIN
 IF (SELECT relrowsecurity FROM pg_class WHERE oid='public.{table}'::regclass) THEN
  CREATE POLICY m42908_owner_select ON public.{table} FOR SELECT TO {OWNER} USING (true);
 END IF;
END $read$;""")
    for table in LOCK:
        parts.append(f"GRANT UPDATE (id) ON public.{table} TO {OWNER};")
        parts.append(f"""DO $lock$ BEGIN
 IF (SELECT relrowsecurity FROM pg_class WHERE oid='public.{table}'::regclass) THEN
  CREATE POLICY m42908_owner_lock ON public.{table} FOR UPDATE TO {OWNER} USING (true) WITH CHECK (false);
  CREATE POLICY m42908_owner_no_write ON public.{table} AS RESTRICTIVE FOR UPDATE TO {OWNER} USING (true) WITH CHECK (false);
 END IF;
END $lock$;""")
    for sig in ENTRY:
        parts.append(f"GRANT EXECUTE ON FUNCTION public.{sig} TO {APP};")
    parts.append(f"""DO $boundary$ DECLARE o oid; BEGIN
 SELECT oid INTO STRICT o FROM pg_roles WHERE rolname='{OWNER}' AND NOT rolcanlogin AND NOT rolsuper AND NOT rolbypassrls;
 IF EXISTS(SELECT 1 FROM pg_auth_members WHERE roleid=o OR member=o)
 OR has_schema_privilege(o,'public','CREATE')
 OR has_table_privilege(o,'public.credentials','SELECT,INSERT,UPDATE,DELETE')
 OR has_any_column_privilege(o,'public.credentials','SELECT,INSERT,UPDATE,REFERENCES')
 OR has_column_privilege(o,'public.sessions','token_hash','UPDATE')
 OR has_column_privilege(o,'public.users','email','SELECT')
 OR has_table_privilege(o,'public.fr_v23_policy','INSERT,UPDATE,DELETE')
 OR has_table_privilege(o,'public.ledger_accounts','SELECT,INSERT,UPDATE,DELETE')
 OR has_any_column_privilege(o,'public.ledger_accounts','SELECT,INSERT,UPDATE,REFERENCES')
 OR (SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
     WHERE n.nspname='public' AND left(p.proname,7)='fr_v23_' AND has_function_privilege('{APP}',p.oid,'EXECUTE'))<>2
 THEN RAISE EXCEPTION 'M42908_PRIVILEGE_BOUNDARY'; END IF;
END $boundary$;""")
    return "\n".join(parts)+"\n"
