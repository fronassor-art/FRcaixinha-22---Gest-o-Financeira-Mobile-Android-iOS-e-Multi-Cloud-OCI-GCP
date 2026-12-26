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


# All fourteen distinct read signatures of the existing product router.
FULL_READ = {
    **READ,
    "memberships": READ["memberships"] + ",joined_at",
    "contract_documents": READ["contract_documents"] + ",document_kind,published_at",
    "contract_acceptances": "id,document_id,user_id,tenant_id,accepted_at",
    "fr_v23_admission": READ["fr_v23_admission"] + ",joined,acceptance_id",
    "fr_v23_member_consent": READ["fr_v23_member_consent"] + ",joined,quotas,actor,acceptance_id,policy_hash",
    "fr_v23_cycle_invites": READ["fr_v23_cycle_invites"] + ",joined,quotas",
    "contributions": "id,tenant_id,cycle_id,membership_id,competence,due_date,amount_due,amount_paid,payment_status",
    "fr_v23_receipts": "id,tenant_id,cycle_id,contribution_id,cents,method,occurred",
    "fr_v23_events": "receipt_id,tenant_id,action,occurred,ledger_id",
    "fr_v23_reservation_events": "id,tenant_id,cycle_id,cents,action,related_hold",
    "fr_v23_expense_events": "id,tenant_id,cycle_id,cents,action,original_id,ledger_id,occurred",
    "ledger_accounts": "id,tenant_id,cycle_id,cycle_account_kind,balance_cents,account_type",
    "ledger_transactions": "id,tenant_id,cycle_id,reference_id,transaction_date",
    "ledger_entries": "transaction_id,account_id,tenant_id,amount_cents,entry_type",
    "member_lifecycle_requests": "id,tenant_id,cycle_id,membership_id,request_kind,policy_reference,requested_at",
    "loans": "tenant_id,cycle_id,borrower_membership_id,status",
    "pix_payment_intents": "id,tenant_id,contribution_id,payer_user_id,loan_installment_id,amount_cents,status,reconciled_at,reconciliation_proof",
}
FULL_ENTRY = ENTRY + (
    "fr_v23_receipt(text,uuid,uuid)",
    "fr_v23_cycle_summary(text,uuid,uuid)",
    "fr_v23_member_summary(text,uuid,uuid)",
    "fr_v23_contribution_position(text,uuid,uuid,uuid,date)",
    "fr_v23_capital_days_scenario(text,uuid,uuid,uuid,date)",
    "fr_v23_reconciliation_position(text,uuid,uuid,uuid)",
    "fr_v23_exit_position(text,uuid,uuid,uuid)",
    "fr_v23_closing_basis(text,uuid,uuid,date)",
    "fr_v23_expense_summary(text,uuid,uuid)",
    "fr_v23_reserves(text,uuid,uuid)",
    "fr_v23_workspace(text,uuid,uuid,integer)",
    "fr_v23_form_options(text,uuid,uuid,text,integer)",
)
assert len(FULL_ENTRY) == len(set(FULL_ENTRY)) == 14

def build(raw, *, all_reads=False):
    if hashlib.sha1(b"blob "+str(len(raw)).encode()+b"\0"+raw).hexdigest()!=BLOB:
        raise ValueError("M42908_SOURCE")
    read, entry = (FULL_READ, FULL_ENTRY) if all_reads else (READ, ENTRY)
    parts = []
    for table, cols in read.items():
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
    for sig in entry:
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
 OR has_any_column_privilege(o,'public.ledger_accounts','INSERT,UPDATE,REFERENCES')
 OR (NOT {str(all_reads).lower()} AND has_any_column_privilege(o,'public.ledger_accounts','SELECT'))
 OR (SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
     WHERE n.nspname='public' AND left(p.proname,7)='fr_v23_' AND has_function_privilege('{APP}',p.oid,'EXECUTE'))<>{len(entry)}
 THEN RAISE EXCEPTION 'M42908_PRIVILEGE_BOUNDARY'; END IF;
END $boundary$;""")
    if all_reads:
        allowed = ",".join("'public."+sig+"'::regprocedure" for sig in entry)
        parts.append(f"""DO $full$ DECLARE o oid; BEGIN
 SELECT oid INTO STRICT o FROM pg_roles WHERE rolname='{OWNER}';
 IF EXISTS(SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
     WHERE n.nspname='public' AND left(p.proname,7)='fr_v23_'
     AND has_function_privilege('{APP}',p.oid,'EXECUTE') IS DISTINCT FROM (p.oid IN ({allowed})))
 OR EXISTS(SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
     WHERE n.nspname='public' AND c.relkind='r'
     AND (has_table_privilege(o,c.oid,'INSERT,UPDATE,DELETE,TRUNCATE,TRIGGER,REFERENCES,MAINTAIN')
       OR has_any_column_privilege(o,c.oid,'INSERT,REFERENCES')))
 OR EXISTS(SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
     JOIN pg_attribute a ON a.attrelid=c.oid AND a.attnum>0 AND NOT a.attisdropped
     WHERE n.nspname='public' AND c.relkind='r' AND has_column_privilege(o,c.oid,a.attnum,'UPDATE')
       AND NOT (c.relname IN ('sessions','users','tenants','memberships') AND a.attname='id'))
 THEN RAISE EXCEPTION 'M42909_FULL_READ_BOUNDARY'; END IF;
END $full$;""")
    return "\n".join(parts)+"\n"
