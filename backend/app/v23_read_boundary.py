"""R105C98 attestation for the deployed, read-only V2.3 SQL contract.

The private catalog's SQL bodies are not published. Only their SHA-256
digests and security metadata are pinned here. Every request fails closed if
the installed function set, implementation, owner, ACL, or SECURITY DEFINER
search_path differs from the reviewed Oracle catalog.
"""
from __future__ import annotations

import hashlib
import re
from .v23_loan_directory_read import SIGNATURE as R105C244_SIGNATURE, DEFINITION_SHA256 as R105C244_DEFINITION_SHA256, SOURCE_SHA256 as R105C244_SOURCE_SHA256, REQUIRED_COLUMNS as R105C244_REQUIRED_COLUMNS
from collections.abc import Iterable, Mapping


# Exact SHA-256 of pg_get_functiondef() from the private R105C98 catalog.
# Function definitions themselves remain in the authoritative database.
EXPECTED_V23_DEFINITIONS = {
    "fr_v23_accept_policy(text,uuid,uuid,text,date,integer)": "360a564ead4a5cfe5d79a91e3da22be1e86b1b16c605a375adb1cd16a14f9dfb",
    "fr_v23_actor(text,uuid,boolean)": "f714bbf0a96e356162c49d11c35da847ed62015c402263548b0724160d60fc8c",

    "fr_v23_admin_binding_check()": "5c47e56f37083487abf89ee5b80547f42146740a7dd9862b4ed6a74b398bc6d1",
    "fr_v23_admin_draft_activation()": "c19cd738452190cd692a2ec13bb2cf3e87b92e4561a915e2cdc0707368c0ca37",
    "fr_v23_admit(text,uuid,uuid,uuid,date,integer)": "0ca4be4867e6c41918a7ef79f497b6cda1eb032ea8d41562fa8ad55be62f6353",
    "fr_v23_admit_internal(uuid,uuid,uuid,uuid,date,integer)": "44ce14c45585cf6a502573a282e4d3786514844380357de66f8f0af93648b4f4",
    "fr_v23_approval_authority_hash(uuid,uuid,uuid)": "090848bd9e475cab6fdd4b4eb574fe7a6a9058c9edf0d7c7ffbb486888f0821f",
    "fr_v23_approval_source_version()": "53f45f70759f031b550d59eef6db73129aaa46de93e37ee2fed7c4efb70c054c",
    "fr_v23_capacity_usage(uuid)": "68744cfb5ccb3a9f893d2eaf1765e387c62685456c80c2cb565a7792c57a0e55",
    "fr_v23_capital_days_scenario(text,uuid,uuid,uuid,date)": "e1a7ff1053198801a55a9c05079af34b1c5ee2e98e58f23558a24d7d759d7cf2",
    "fr_v23_claim_saas_provider(text,text,uuid,uuid)": "e052d03a36cf8f97b58fc525f2c2e39bd94925c9daff37aa08b9d6d756c9597b",
    "fr_v23_closing_basis(text,uuid,uuid,date)": "f4019309af464a5f0d1066e4d115b97d52796c29c5245b78a91c44bc2bd6a554",
    "fr_v23_contribution_position(text,uuid,uuid,uuid,date)": "638f8c6a01c97372da818110faab8f30e4995324bcaa0a81285d79d903bba7e0",
    "fr_v23_cycle(text,uuid,uuid,date,date,date,date,bigint,integer,integer,integer,text,uuid,text)": "bf7ff6994b053a17b05480a146234743351e62c181265d5ab3ba80b806c0aca3",
    "fr_v23_cycle_dates_immutable()": "8d85f1b33759e33696e01cefb0ca40d6d0437b895502f31dc7f806b0f55bd0be",
    "fr_v23_cycle_directory(text,uuid,integer)": "ebb63ee82c65dc2791629133d66ac93f577c475194167b97e000a4ab4595673e",
    "fr_v23_cycle_summary(text,uuid,uuid)": "a821d4b1c7a934a198eda7c6463cd012c7ba5299c2a0cd18935f63c6e334d1a7",
    "fr_v23_entry_scope()": "9144706850508e4a13df1041f90bf6e94056b545180a93087db05ecbcae26e27",
    "fr_v23_exit_position(text,uuid,uuid,uuid)": "62bca9c02e91176f76b2b804096bf882aaa93d82e19486a24476efa62b050d81",
    "fr_v23_exit_request(text,uuid,uuid,uuid,uuid,text)": "a1c435ae8107b9f4c2d7b97500a219fcc37101a96d7132cc8e790d7525c91fe1",
    "fr_v23_exit_scope(text,uuid,uuid,uuid)": "b9a1b335941ffb12313fa90080fbb3bc8286c5416f9fa3bbf1a0e66338730f37",
    "fr_v23_expense_event(text,uuid,uuid,uuid,text,uuid,bigint,date,text,text)": "29672c88babeb1458d7dd09cce47bbd412878152607ff3b7f07de8062654df8c",
    "fr_v23_expense_summary(text,uuid,uuid)": "14199130de123442ebdca2b75e3f040704c98b57d68d697cbe9c42cfbee2babd",
    "fr_v23_form_options(text,uuid,uuid,text,integer)": "215b945eeea66117a119819270c133bddd9c77ca0e5b94905d0323e0c9955ec8",
    "fr_v23_identity_binding_check()": "1ce80851dd8f0eb71b748039682e12f384b1783f8cd62b396ae1ff08c7832457",
    "fr_v23_immutable()": "b7a206718bf93de1690b4338e9819cf59a17f076706af96ffaeab70a2209509d",
    "fr_v23_invite(text,uuid,uuid,uuid,date,integer,timestamp with time zone)": "0e946cc8fc900d205a324f9188570ce891cbafcef53f0a1f87d82e23ed9cf1db",
    "fr_v23_ledger_scope_immutable()": "3983322a872ffaa8f3f9006d8a77c3878c955de6a383bb6eb064c72ad4743019",
    "fr_v23_license(uuid,uuid)": "5900920d154a803d21e9d6d10efc797c757af32dc366984339886969410220ea",
    "fr_v23_live_invite(uuid,uuid,uuid)": "c91c91b425e35f84c9435c6ce63547ed0ab5de16b6d4c0ee08f1f05fa35d74fb",
    "fr_v23_member_policy_allowed(uuid,uuid,uuid)": "6b62640319c3dbaf24761f4f416d816fddccb2cd7bd6fab08a6ec89c48dd0cb4",
    "fr_v23_member_summary(text,uuid,uuid)": "6341f6314acd32f6b8ee94db986bf9dd6e070d94de1d0fa5e5985c11772ecfc5",
    "fr_v23_pix_exclusion()": "86708a2ae9cbf26285c4f2dce10478127cae74e8b92d31b5debd733c651cec1e",
    "fr_v23_pix_no_delete()": "ac203fde480c1f1ba5e83e8250f9644e6ba387f75cd57d6857174cab37c46efb",
    "fr_v23_plan_change_immutable()": "98286ac951bfe6410b1cffe69c86cf0daaf25b6b6d19467c8445663b4be1c9c6",
    "fr_v23_preview(text,uuid,uuid,date,date,date,date,bigint,integer,integer,integer,text,uuid)": "cffa0f24e3deb07263ba326198a09374b4d819b7ebc90ac23d64ea1635c674cc",
    "fr_v23_read_policy(text,uuid,uuid)": "02e4f60df6d5605d716d8afef03be24d20889bddeb1f4f4a986fec14dc24b5e3",
    "fr_v23_receipt(text,uuid,uuid)": "3ef421b0a5da348805400a83d6fb8bf50c585fc5773d91644a7477987c55f386",
    "fr_v23_reconciliation_position(text,uuid,uuid,uuid)": "7ff221fe193ef62ab2ddc2dda153245868dd08fc8ec545aad0bec4415c710d58",
    "fr_v23_record(text,uuid,uuid,uuid,bigint,text,date,text,text)": "16a535cd8758ed86a6fec502c085b55ac853527e49274e014d73f69363de52ac",
    "fr_v23_reserve_event(text,uuid,uuid,uuid,text,bigint,uuid,text)": "1cd9ce697e74c2ba96bf45c54dd0d131cf33e8285e56c4868f16f351d2358f71",
    "fr_v23_reserve_snapshot(uuid,uuid)": "f8f253fae6cab269b29a4dcbb51ffcff23ba0bb8b7f0b438cad38e790ae6bdcd",
    "fr_v23_reserves(text,uuid,uuid)": "ff7708ecbe0133d6583f9a695214f6989a371e41afd2515b6fe678e12a742685",
    "fr_v23_review(text,uuid,uuid,text,uuid,date,text)": "a901383ca29dc09077b717dffa1c21494d8f818c7988c14936ea31f59ce23b69",
    "fr_v23_revoke_invite(text,uuid,uuid,uuid)": "e789a344216e9908293dc08fe349208f95c78de69c8bcc9c42d262914a29492e",
    "fr_v23_saas_provider_claim_trigger()": "c239c7fcf34ad1a8aceb139098a50447e1d46459e60c59e48f1611e11b1ff1bd",
    "fr_v23_state(uuid)": "77d8797cab4318078d7c2f5781274e0e13420080b4e279d85403aebf253e74d8",
    "fr_v23_upgrade_review_immutable()": "a7a04f8580bb16968c78bcbfd1293824355cc2308ce41f75a1dadab955bb2c87",
    "fr_v23_workspace(text,uuid,uuid,integer)": "b03162c0ce696a0ce5d27b04713aef049bb8909293268dbe201741091d991f69",
}
EXPECTED_R105C138_DEFINITIONS = {
    "fr_v23_member_loan_simulation_inputs(text,uuid,uuid)": "93f99c7130b8cd12596552718b70464cac9f7df222b428e824050087bc651f8a",
}
R105C138_READ_EXECUTE = "fr_v23_member_loan_simulation_inputs(text,uuid,uuid)"

DASHBOARD_SIGNATURE = "fr_v23_dashboard(text,uuid)"
DASHBOARD_PROSRC = """DECLARE a uuid; r text; quota_count bigint; contribution_count bigint; loan_count bigint; member_count bigint;
BEGIN
 a:=public.fr_v23_actor(p_token,p_tenant,false);
 SELECT s.active_role INTO r FROM public.sessions s
 WHERE s.token_hash=encode(public.digest(p_token,'sha256'),'hex')
   AND s.active_tenant_id=p_tenant AND s.user_id=a AND s.revoked_at IS NULL
   AND s.expires_at>clock_timestamp();
 IF r='TENANT_ADMIN' THEN
  SELECT count(*) INTO quota_count FROM public.quotas q WHERE q.tenant_id=p_tenant;
  SELECT count(*) INTO contribution_count FROM public.contributions c WHERE c.tenant_id=p_tenant;
  SELECT count(*) INTO loan_count FROM public.loans l WHERE l.tenant_id=p_tenant;
  SELECT count(*) INTO member_count FROM public.memberships m
   WHERE m.tenant_id=p_tenant AND m.status='ATIVA';
  RETURN jsonb_build_object('source','POSTGRESQL_RLS','tenant_id',p_tenant,
   'role',r,'quota_count_visible',quota_count,'contribution_count_visible',contribution_count,
   'loan_count_visible',loan_count,'member_count_visible',member_count,
   'financial_operations','PENDING_BANK_RECONCILIATION');
 ELSIF r='TENANT_MEMBER' THEN
  SELECT count(*) INTO quota_count FROM public.quotas q
   JOIN public.memberships m ON m.id=q.membership_id AND m.tenant_id=q.tenant_id
   WHERE q.tenant_id=p_tenant AND m.user_id=a AND m.role='TENANT_MEMBER' AND m.status='ATIVA';
  SELECT count(*) INTO contribution_count FROM public.contributions c
   JOIN public.memberships m ON m.id=c.membership_id AND m.tenant_id=c.tenant_id
   WHERE c.tenant_id=p_tenant AND m.user_id=a AND m.role='TENANT_MEMBER' AND m.status='ATIVA';
  SELECT count(*) INTO loan_count FROM public.loans l
   JOIN public.memberships m ON m.id=l.borrower_membership_id AND m.tenant_id=l.tenant_id
   WHERE l.tenant_id=p_tenant AND m.user_id=a AND m.role='TENANT_MEMBER' AND m.status='ATIVA';
  RETURN jsonb_build_object('source','POSTGRESQL_RLS','tenant_id',p_tenant,
   'role',r,'quota_count_visible',quota_count,'contribution_count_visible',contribution_count,
   'loan_count_visible',loan_count,'financial_operations','PENDING_BANK_RECONCILIATION');
 END IF;
 RAISE EXCEPTION 'denied' USING ERRCODE='42501';
END"""
EXPECTED_R105C173_DASHBOARD_SOURCE_SHA256 = hashlib.sha256(DASHBOARD_PROSRC.encode("utf-8")).hexdigest()
EXPECTED_R105C173_DASHBOARD_DEFINITION_SHA256 = "311ac8cd7aa719376cf71fe69070311461f0697a811fd9efd99552625a8926b5"
DASHBOARD_DEFINITIONS = frozenset({DASHBOARD_SIGNATURE})
QUOTA_DIRECTORY_SIGNATURE = "fr_v23_quota_directory(text,uuid)"
QUOTA_DIRECTORY_PROSRC = """DECLARE a uuid; r text; result jsonb; item_count bigint;
BEGIN
 a:=public.fr_v23_actor(p_token,p_tenant,false);
 SELECT s.active_role INTO r FROM public.sessions s
 WHERE s.token_hash=encode(public.digest(p_token,'sha256'),'hex')
   AND s.active_tenant_id=p_tenant AND s.user_id=a AND s.revoked_at IS NULL
   AND s.expires_at>clock_timestamp();
 IF r IS NULL OR r NOT IN ('TENANT_ADMIN','TENANT_MEMBER') THEN
  RAISE EXCEPTION 'denied' USING ERRCODE='42501';
 END IF;
 SELECT count(*) INTO item_count FROM public.quotas q
 JOIN public.memberships m ON m.id=q.membership_id AND m.tenant_id=q.tenant_id
 WHERE q.tenant_id=p_tenant AND (r='TENANT_ADMIN' OR
  (m.user_id=a AND m.role='TENANT_MEMBER' AND m.status='ATIVA'));
 IF item_count>400 THEN RAISE EXCEPTION 'quota ceiling' USING ERRCODE='22023'; END IF;
 SELECT coalesce(jsonb_agg(jsonb_build_object(
  'id',q.id,'tenant_id',q.tenant_id,'membership_id',q.membership_id,
  'quota_number',q.quota_number,'value_brl',q.value_brl,'status',q.status,
  'created_at',q.created_at) ORDER BY q.quota_number),'[]'::jsonb)
 INTO result FROM public.quotas q
 JOIN public.memberships m ON m.id=q.membership_id AND m.tenant_id=q.tenant_id
 WHERE q.tenant_id=p_tenant AND (r='TENANT_ADMIN' OR
  (m.user_id=a AND m.role='TENANT_MEMBER' AND m.status='ATIVA'));
 RETURN jsonb_build_object('source','POSTGRESQL_RLS','tenant_id',p_tenant,
  'role',r,'items',result);
END"""
EXPECTED_R105C174_QUOTA_SOURCE_SHA256 = hashlib.sha256(QUOTA_DIRECTORY_PROSRC.encode("utf-8")).hexdigest()
EXPECTED_R105C174_QUOTA_DEFINITION_SHA256 = "3b9c214333e7e0a17ff11bf099265703b1330c1367c246f003a6da1bbee18805"
OWN_CONTRACTS_SIGNATURE = "fr_v23_own_contracts(text,uuid)"
OWN_CONTRACTS_PROSRC = """DECLARE a uuid; r text; result jsonb;
BEGIN
 a:=public.fr_v23_actor(p_token,p_tenant,false);
 SELECT s.active_role INTO r FROM public.sessions s
 WHERE s.token_hash=encode(public.digest(p_token,'sha256'),'hex')
   AND s.active_tenant_id=p_tenant AND s.user_id=a AND s.revoked_at IS NULL
   AND s.expires_at>clock_timestamp();
 IF r IS NULL OR r NOT IN ('TENANT_ADMIN','TENANT_MEMBER') THEN
  RAISE EXCEPTION 'denied' USING ERRCODE='42501';
 END IF;
 SELECT coalesce(jsonb_agg(jsonb_build_object(
   'id',x.id,'document_id',x.document_id,'kind',x.document_kind,
   'version',x.version_label,'sha256',x.sha256,'source_reference',x.source_reference,
   'accepted_at',x.accepted_at) ORDER BY x.accepted_at DESC,x.id DESC),'[]'::jsonb)
 INTO result
 FROM (
  SELECT a1.id,a1.document_id,a1.document_kind,d.version_label,d.sha256,d.source_reference,a1.accepted_at
  FROM public.contract_acceptances a1
  JOIN public.contract_documents d ON d.id=a1.document_id AND d.document_kind=a1.document_kind
  WHERE a1.user_id=a AND d.published_at IS NOT NULL AND a1.accepted_at>=d.published_at
   AND ((a1.tenant_id=p_tenant AND a1.document_kind='TENANT_MEMBERSHIP')
    OR (r='TENANT_ADMIN' AND a1.tenant_id IS NULL AND a1.document_kind='PLATFORM_LICENSE'))
  ORDER BY a1.accepted_at DESC,a1.id DESC LIMIT 100
 ) x;
 RETURN jsonb_build_object('source','POSTGRESQL_RLS','tenant_id',p_tenant,'contracts',result);
END"""
EXPECTED_R105C174_CONTRACTS_SOURCE_SHA256 = hashlib.sha256(OWN_CONTRACTS_PROSRC.encode("utf-8")).hexdigest()
EXPECTED_R105C174_CONTRACTS_DEFINITION_SHA256 = "25c9248c38c2f142e9338dce820c52c9e05bb4853704adb739e6c4fa2b91d4bd"
R105C174_READ_EXECUTE = frozenset({QUOTA_DIRECTORY_SIGNATURE, OWN_CONTRACTS_SIGNATURE})

R105C215_SIGNATURE = "fr_v23_member_obligations(text,uuid,integer,uuid,uuid)"
R105C231_MEMBER_SIGNATURE = "fr_v23_member_cycle_preview(text,uuid,integer,uuid)"
R105C231_INTEGRITY_SIGNATURE = "fr_v23_financial_integrity_preview(text,uuid,integer)"
R105C231_READ_EXECUTE = frozenset({R105C231_MEMBER_SIGNATURE, R105C231_INTEGRITY_SIGNATURE})
R105C231_MEMBER_DEFINITION_SHA256 = "3ee0f4758e29ca7b7d78cb62e9c0c38b029eef537a54c23353cfbeeb87f826bb"
R105C231_INTEGRITY_DEFINITION_SHA256 = "11a866c53ca495f14efbbe2942e50ab224822e4bdc8fe3097c6f69897004a357"
R105C215_SOURCE_SHA256 = "d14b6237252f0831cebea473788fe8856b13a1a735d2cee9915b899bd1c0a268"
R105C215_DEFINITION_SHA256 = "e07fb51a8798a31fe3070e0227fb0bd53cc7ead83a7b34856022b89f76ad5301"

R105C215_REQUIRED_COLUMNS = {
    "sessions": frozenset(
        "active_role token_hash active_tenant_id user_id revoked_at expires_at".split()
    ),
    "cycles": frozenset("id tenant_id year start_date end_date".split()),
    "memberships": frozenset("id tenant_id role user_id status".split()),
    "fr_v23_admission": frozenset("cycle_id membership_id".split()),
    "contributions": frozenset(
        "id tenant_id cycle_id membership_id competence due_date "
        "amount_due amount_paid payment_status".split()
    ),
    "loans": frozenset(
        "id tenant_id cycle_id borrower_membership_id status disbursed_at".split()
    ),
    "loan_installments": frozenset(
        "id tenant_id loan_id installment_number due_date "
        "principal_due interest_due total_due paid_principal "
        "paid_interest paid_mora paid_fine status".split()
    ),
}

_R105C215_COLUMN_SQL = """
SELECT c.relname::text AS relation_name,
       a.attname::text AS column_name,
       pg_catalog.has_column_privilege(
           $1,c.oid,a.attnum,'SELECT'
       ) AS owner_select,
       pg_catalog.has_column_privilege(
           session_user,c.oid,a.attnum,'SELECT'
       ) AS app_select
FROM pg_catalog.pg_class c
JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
JOIN pg_catalog.pg_attribute a ON a.attrelid=c.oid
WHERE n.nspname='public'
  AND c.relkind IN ('r','p')
  AND c.relname=ANY($2::text[])
  AND a.attnum>0 AND NOT a.attisdropped
ORDER BY c.relname,a.attname
"""


def verify_r105c215_columns(rows, required_columns=R105C215_REQUIRED_COLUMNS):
    """Require every projected column, not merely one SELECT grant."""
    expected = {
        (relation, column)
        for relation, columns in required_columns.items()
        for column in columns
    }
    observed = {}
    try:
        for row in rows:
            key = (row["relation_name"], row["column_name"])
            if key in observed:
                raise V23ReadAttestationError("V23_READ_COLUMN_INVALID")
            if row["app_select"] is not False:
                raise V23ReadAttestationError("V23_READ_COLUMN_INVALID")
            observed[key] = row
        for key in expected:
            row = observed.get(key)
            if row is None or row["owner_select"] is not True:
                raise V23ReadAttestationError("V23_READ_COLUMN_INVALID")
            if row["app_select"] is not False:
                raise V23ReadAttestationError("V23_READ_COLUMN_INVALID")
    except (KeyError, TypeError, ValueError, AttributeError):
        raise V23ReadAttestationError("V23_READ_COLUMN_INVALID") from None


# R105C129 pg_get_functiondef() digest of the exact actor successor. The
# same immutable SQL body is accepted in the disposable PG18 fixture and in
# Oracle only when the respective, independently pinned owner profile matches.
EXPECTED_R105C129_ACTOR_SOURCE_SHA256 = "a2e1b0e63ede8d93c15df7be99d6af9de397e665cb41325891b94a24bc383d61"
EXPECTED_R105C129_ACTOR_OPERATIONAL_SHA256 = "a2e1b0e63ede8d93c15df7be99d6af9de397e665cb41325891b94a24bc383d61"
_R105C129_ACTOR_SIGNATURE = "fr_v23_actor(text,uuid,boolean)"


# pgcrypto is reached transitively by fr_v23_actor. Both public overloads are
# pinned because overload resolution is part of the dependency boundary.
EXPECTED_PGCRYPTO_DIGEST = {
    "digest(bytea,text)": "80ee243bb975482cebe0c882dde1cfd062a2d4fe4a66b3f96dfebbf0b29cb5ca",
    "digest(text,text)": "124dccf4fa7554899e3c698925fb8818b516daf19a0dd3507dfd94bd52909b88",
}

READ_EXECUTE = frozenset({
    "fr_v23_capital_days_scenario(text,uuid,uuid,uuid,date)",
    "fr_v23_closing_basis(text,uuid,uuid,date)",
    "fr_v23_contribution_position(text,uuid,uuid,uuid,date)",
    "fr_v23_cycle_directory(text,uuid,integer)",
    DASHBOARD_SIGNATURE,
    "fr_v23_cycle_summary(text,uuid,uuid)",
    "fr_v23_exit_position(text,uuid,uuid,uuid)",
    "fr_v23_expense_summary(text,uuid,uuid)",
    "fr_v23_form_options(text,uuid,uuid,text,integer)",
    "fr_v23_member_summary(text,uuid,uuid)",
    "fr_v23_read_policy(text,uuid,uuid)",
    "fr_v23_receipt(text,uuid,uuid)",
    "fr_v23_reconciliation_position(text,uuid,uuid,uuid)",
    "fr_v23_reserves(text,uuid,uuid)",
    "fr_v23_workspace(text,uuid,uuid,integer)",
})

_INVOKER_FUNCTIONS = frozenset({
    "fr_v23_admit_internal(uuid,uuid,uuid,uuid,date,integer)",
    "fr_v23_approval_authority_hash(uuid,uuid,uuid)",
    "fr_v23_approval_source_version()",
    "fr_v23_capacity_usage(uuid)",
    "fr_v23_immutable()",
    "fr_v23_ledger_scope_immutable()",
    "fr_v23_plan_change_immutable()",
    "fr_v23_upgrade_review_immutable()",
})
# Exact grants installed only by the disposable PG18 fixture; Oracle expects none for invokers.
_CI_OWNER_EXECUTE = frozenset({"fr_v23_admit_internal(uuid,uuid,uuid,uuid,date,integer)", "fr_v23_capacity_usage(uuid)"})
_CI_OWNER_NAME = "frcaixinha_pg18_v23_owner_ci"
_EXPECTED_CONFIG = ("search_path=pg_catalog, pg_temp",)
_READ_SQL_FUNCTIONS = frozenset(signature.split("(", 1)[0] for signature in READ_EXECUTE)

EXPECTED_V23_READ_RELATIONS = frozenset({
    "contract_acceptances", "contract_documents", "contributions", "cycles",
    "fr_v23_admission", "fr_v23_cycle_invite_revocations", "fr_v23_cycle_invites",
    "fr_v23_events", "fr_v23_expense_events", "fr_v23_member_consent",
    "fr_v23_policy", "fr_v23_receipts", "fr_v23_reservation_events",
    "ledger_accounts", "ledger_entries", "ledger_transactions", "loans",
    "member_lifecycle_requests", "memberships", "pix_payment_intents",
    "sessions", "tenants", "users",
})
R105C138_READ_RELATIONS = EXPECTED_V23_READ_RELATIONS | {"policies"}
R105C173_READ_RELATIONS = EXPECTED_V23_READ_RELATIONS | {"quotas"}
_RELATION_ATTESTATION_SQL = """
SELECT n.nspname::text AS schema_name,c.relname::text AS relation_name,c.relkind::text AS relkind,
 pg_catalog.pg_get_userbyid(c.relowner)::text AS owner_name,c.relrowsecurity AS rls,
 c.relforcerowsecurity AS force_rls,
 ARRAY(SELECT p FROM unnest(ARRAY['SELECT','INSERT','UPDATE','DELETE','TRUNCATE','REFERENCES','TRIGGER']) p
       WHERE pg_catalog.has_table_privilege(session_user,c.oid,p)) AS app_table_privileges,
 EXISTS(SELECT 1 FROM pg_catalog.pg_attribute a WHERE a.attrelid=c.oid AND a.attnum>0 AND NOT a.attisdropped
   AND EXISTS(SELECT 1 FROM unnest(ARRAY['INSERT','UPDATE','REFERENCES']) p
              WHERE pg_catalog.has_column_privilege(session_user,c.oid,a.attnum,p))) AS app_column_privilege,
 EXISTS(SELECT 1 FROM pg_catalog.aclexplode(CASE WHEN c.relacl IS NULL THEN pg_catalog.acldefault('r',c.relowner) WHEN pg_catalog.cardinality(c.relacl)>0 THEN c.relacl END) a
   WHERE a.grantee=0 AND a.privilege_type IN ('SELECT','INSERT','UPDATE','DELETE','TRUNCATE','REFERENCES','TRIGGER'))
 OR EXISTS(SELECT 1 FROM pg_catalog.pg_attribute ca CROSS JOIN LATERAL
   pg_catalog.aclexplode(CASE WHEN pg_catalog.cardinality(ca.attacl)>0 THEN ca.attacl END) a
   WHERE ca.attrelid=c.oid AND ca.attnum>0 AND NOT ca.attisdropped AND a.grantee=0
     AND a.privilege_type IN ('SELECT','INSERT','UPDATE','REFERENCES')) AS public_privilege,
 CASE WHEN c.relname=ANY($1::text[]) THEN
   (pg_catalog.has_table_privilege($2,c.oid,'SELECT')
    OR pg_catalog.has_any_column_privilege($2,c.oid,'SELECT')) ELSE true END AS v23_owner_select,
 CASE WHEN c.relname=ANY($1::text[]) THEN EXISTS(
   SELECT 1 FROM pg_catalog.pg_policy p WHERE p.polrelid=c.oid AND p.polcmd IN ('r','*') AND p.polpermissive
    AND (SELECT oid FROM pg_catalog.pg_roles WHERE rolname=$2)=ANY(p.polroles)
    AND COALESCE(pg_catalog.pg_get_expr(p.polqual,p.polrelid),'true') IN ('true','(true)'))
   ELSE true END AS v23_owner_select_policy,
 CASE WHEN c.relname=ANY($1::text[]) THEN NOT EXISTS(
   SELECT 1 FROM pg_catalog.pg_policy p WHERE p.polrelid=c.oid AND p.polcmd IN ('r','*') AND NOT p.polpermissive
    AND (0=ANY(p.polroles) OR (SELECT oid FROM pg_catalog.pg_roles WHERE rolname=$2)=ANY(p.polroles))
    AND COALESCE(pg_catalog.pg_get_expr(p.polqual,p.polrelid),'true') NOT IN ('true','(true)'))
   ELSE true END AS v23_owner_no_restrictive_filter
FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
WHERE n.nspname='public' AND c.relkind IN ('r','p') ORDER BY c.relname
"""

def _read_relation_references(function_rows, relation_names, expected_relations=EXPECTED_V23_READ_RELATIONS):
    """Resolve static SQL refs beyond pg_depend using exact pinned bodies."""
    observed={normalize_signature(row["signature"]):row for row in function_rows}
    closure=set(READ_EXECUTE)
    if DASHBOARD_SIGNATURE not in observed:
        closure.discard(DASHBOARD_SIGNATURE)
    if R105C138_READ_EXECUTE in observed:
        closure.add(R105C138_READ_EXECUTE)
    closure.update(R105C174_READ_EXECUTE.intersection(observed))
    if R105C215_SIGNATURE in observed:
        closure.add(R105C215_SIGNATURE)
    closure.update(R105C231_READ_EXECUTE.intersection(observed))
    if R105C244_SIGNATURE in observed:
        closure.add(R105C244_SIGNATURE)
    allowed_names={sig.split("(",1)[0] for sig in (*EXPECTED_V23_DEFINITIONS, *EXPECTED_R105C138_DEFINITIONS, DASHBOARD_SIGNATURE, *R105C174_READ_EXECUTE, R105C215_SIGNATURE, *R105C231_READ_EXECUTE, R105C244_SIGNATURE)}
    pat=re.compile(r"\b(?:FROM|JOIN|UPDATE|INTO|DELETE\s+FROM|TRUNCATE(?:\s+TABLE)?)\s+(?:ONLY\s+)?(?:(public)\.)?([a-z_][a-z0-9_]*)",re.I)
    changed=True
    while changed:
        changed=False
        for signature in tuple(closure):
            body=observed[signature]["definition"]
            _validate_attested_transaction_mode(body, allow_read_only_actor=_is_r105c129_actor_definition(body))
            # Pinned bodies provide the source inventory; pg_depend alone does
            # not describe every PL/pgSQL call. pg_catalog is trusted only under
            # the pinned PostgreSQL 18 and search_path checks.
            for schema, called in re.findall(
                    r"\b(public|pg_catalog)\.([a-z_][a-z_0-9]*)\s*\(", body, re.I):
                if schema.lower() == "public" and (
                        called not in allowed_names and called != "digest"):
                    raise V23ReadAttestationError("V23_READ_DEPENDENCY_INVALID")
            for name in re.findall(r"(?:public\.)?(fr_v23_[a-z_]+)\s*\(",body,re.I):
                if name not in allowed_names:
                    raise V23ReadAttestationError("V23_READ_DEPENDENCY_INVALID")
                for dep in {x for x in observed if x.split("(",1)[0]==name}-closure:
                    closure.add(dep); changed=True
    refs=set()
    for signature in closure:
        for match in pat.finditer(observed[signature]["definition"]):
            name = match.group(2)
            if name in relation_names:
                if match.group(1)!="public" or name not in expected_relations:
                    raise V23ReadAttestationError("V23_READ_DEPENDENCY_INVALID")
                refs.add(name)
    return refs

def verify_v23_relation_rows(rows, referenced_relations, *, function_owner="frc_ai_v23_owner", relation_owner="frc_ai_owner", expected_relations=EXPECTED_V23_READ_RELATIONS):
    """Reject GUC-capable app ACLs and incomplete definer read custody."""
    try:
        observed={}
        for row in rows:
            name=row["relation_name"]
            if type(name) is not str or name in observed:
                raise V23ReadAttestationError("V23_READ_RELATION_INVALID")
            observed[name]=row
        if (not expected_relations <= observed.keys()
                or set(referenced_relations)!=expected_relations):
            raise V23ReadAttestationError("V23_READ_DEPENDENCY_INVALID")
        for name,row in observed.items():
            if row["schema_name"]!="public" or row["relkind"] not in ("r","p"):
                raise V23ReadAttestationError("V23_READ_RELATION_INVALID")
            if name not in expected_relations:
                # Unrelated public relations are inventory evidence only.
                # Dependency closure rejects any function reference to them.
                continue
            quota_select_only_profile = (name == "quotas"
                                         and tuple(row["app_table_privileges"] or ()) == ("SELECT",)
                                         and row["app_column_privilege"] is False)
            if (row["rls"] is not True or row["force_rls"] is not True
                    or (tuple(row["app_table_privileges"] or ()) and not quota_select_only_profile)
                    or row["app_column_privilege"] is not False
                    or row["public_privilege"] is not False
                    or row["owner_name"]!=relation_owner
                    or row["v23_owner_select"] is not True
                    or row["v23_owner_select_policy"] is not True
                    or row["v23_owner_no_restrictive_filter"] is not True):
                raise V23ReadAttestationError("V23_READ_RELATION_INVALID")
    except V23ReadAttestationError:
        raise
    except (KeyError,TypeError,ValueError,AttributeError):
        raise V23ReadAttestationError("V23_READ_RELATION_INVALID") from None


def v23_relation_diagnostics(rows, referenced_relations, *, relation_owner="frc_ai_owner", expected_relations=EXPECTED_V23_READ_RELATIONS):
    """Return bounded relation failure reasons for disposable CI logs only."""
    observed = {row.get("relation_name"): row for row in rows if hasattr(row, "get")}
    problems = []
    missing = sorted(expected_relations - set(observed))
    if missing:
        problems.append({"kind": "missing_expected", "relations": missing})
    if set(referenced_relations) != expected_relations:
        problems.append({"kind": "reference_set", "referenced": sorted(set(referenced_relations))})
    for name in sorted(observed, key=lambda value: str(value)):
        row = observed[name]
        if not isinstance(name, str) or name not in expected_relations:
            continue
        app_privs = tuple(row.get("app_table_privileges") or ())
        quota_select_only_profile = name == "quotas" and app_privs == ("SELECT",) and row.get("app_column_privilege") is False
        checks = {"schema": row.get("schema_name") == "public", "relkind": row.get("relkind") in ("r", "p"), "rls": row.get("rls") is True, "force_rls": row.get("force_rls") is True, "app_table_privileges": not app_privs or quota_select_only_profile, "app_column_privilege": row.get("app_column_privilege") is False, "public_privilege": row.get("public_privilege") is False, "owner": row.get("owner_name") == relation_owner, "owner_select": row.get("v23_owner_select") is True, "owner_select_policy": row.get("v23_owner_select_policy") is True, "owner_no_restrictive_filter": row.get("v23_owner_no_restrictive_filter") is True}
        failed = [key for key, value in checks.items() if not value]
        if failed:
            problems.append({"relation": name, "failed": failed})
    return problems


class V23ReadAttestationError(ValueError):
    """Generic rejection; never includes SQL, identities, tokens, or hashes."""
def _validate_attested_transaction_mode(definition: str, *, allow_read_only_actor: bool) -> None:
    if re.search(r"\b(?:set_config|execute)\b", definition, re.I): raise V23ReadAttestationError("V23_READ_DEPENDENCY_INVALID")
    settings = re.findall(r"\bcurrent_setting\s*\(\s*'([^']+)'\s*\)", definition, re.I)
    settings = settings or re.findall(r"\bcurrent_setting\s*\(\s*'([^']+)'\s*::\s*text\s*\)", definition, re.I)
    if not settings:
        if re.search(r"\bcurrent_setting\s*\(", definition, re.I): raise V23ReadAttestationError("V23_READ_DEPENDENCY_INVALID")
        return
    if (not allow_read_only_actor or settings != ["transaction_read_only"] or not re.search(r"current_setting\s*\(\s*'transaction_read_only'(?:\s*::\s*text)?\s*\)\s*=\s*'on'", definition, re.I)):
        raise V23ReadAttestationError("V23_READ_DEPENDENCY_INVALID")


def _is_r105c129_actor_definition(definition: str) -> bool:
    return (bool(re.search(r"current_setting\s*\(\s*'transaction_read_only'(?:\s*::\s*text)?\s*\)\s*=\s*'on'", definition, re.I))
            and len(re.findall(r"current_setting\s*\(\s*'transaction_read_only'", definition, re.I)) == 1
            and bool(re.search(r"FOR\s+SHARE\s+OF\s+s\s*,\s*u\s*,\s*t\s*,\s*m", definition, re.I))
            and "ELSE" in definition
            and not re.search(r"\b(?:set_config|execute)\b", definition, re.I))

def normalize_signature(value: object) -> str:
    if type(value) is not str:
        raise V23ReadAttestationError("V23_READ_CATALOG_INVALID")
    value = re.sub(r",\s+", ",", value.strip())
    if value.startswith("public."):
        value = value[7:]
    return value
def verify_v23_catalog_rows(rows: Iterable[Mapping[str, object]], *, owner_name="frc_ai_v23_owner", disposable_ci=False, manual_successor=False, manual_transition=False) -> None:
    """Validate all V2.3 bodies and the explicitly selected execution profile."""
    try:
        observed = {}
        for row in rows:
            signature = normalize_signature(row["signature"])
            if signature in observed:
                raise V23ReadAttestationError("V23_READ_CATALOG_INVALID")
            definition = row["definition"]
            if type(definition) is not str:
                raise V23ReadAttestationError("V23_READ_CATALOG_INVALID")
            observed[signature] = row

        if (type(manual_successor) is not bool or type(manual_transition) is not bool
                or (manual_successor and manual_transition)
                or ((manual_successor or manual_transition) and
                    (disposable_ci or owner_name != "frc_ai_v23_owner"))):
            raise V23ReadAttestationError("V23_READ_CATALOG_INVALID")
        if manual_successor or manual_transition:
            from .v23_manual_boundary import ORACLE_PREDECESSOR_EXECUTE, ORACLE_MANUAL_EXECUTE
            actual_execute = {sig for sig,row in observed.items() if row["app_execute"] is True}
            exact_successor = ORACLE_PREDECESSOR_EXECUTE | ORACLE_MANUAL_EXECUTE
            # Only the explicitly selected transition accepts either *complete*
            # reviewed set. No fallback after failed metadata/body verification.
            if manual_transition and actual_execute == ORACLE_PREDECESSOR_EXECUTE:
                manual_successor = False
            elif actual_execute == exact_successor:
                manual_successor = True
            else:
                raise V23ReadAttestationError("V23_READ_CATALOG_INVALID")
        if type(disposable_ci) is not bool or (disposable_ci and owner_name != _CI_OWNER_NAME):
            raise V23ReadAttestationError("V23_READ_CATALOG_INVALID")
        baseline = set(EXPECTED_V23_DEFINITIONS)
        successor = baseline | set(EXPECTED_R105C138_DEFINITIONS)
        dashboard = baseline | set(DASHBOARD_DEFINITIONS)
        combined = baseline | set(EXPECTED_R105C138_DEFINITIONS) | set(DASHBOARD_DEFINITIONS)
        bases = (baseline, successor, dashboard, combined)
        from itertools import combinations
        optional_sets = [frozenset(combo) for size in range(len(R105C174_READ_EXECUTE)+1)
                         for combo in combinations(R105C174_READ_EXECUTE, size)]
        possible = tuple(base | optional for base in bases for optional in optional_sets)
        possible += tuple(profile | {R105C215_SIGNATURE} for profile in possible)
        base_possible = tuple(possible)
        for profile in base_possible:
            possible += (profile, profile | R105C231_READ_EXECUTE)
        possible += tuple(profile | {R105C244_SIGNATURE} for profile in possible)
        if set(observed) not in possible:
            raise V23ReadAttestationError("V23_READ_CATALOG_INVALID")
        expected = dict(EXPECTED_V23_DEFINITIONS)
        if R105C138_READ_EXECUTE in observed:
            expected.update(EXPECTED_R105C138_DEFINITIONS)
        if DASHBOARD_SIGNATURE in observed:
            expected[DASHBOARD_SIGNATURE] = "SOURCE_PINNED"
        for signature in R105C174_READ_EXECUTE.intersection(observed):
            expected[signature] = "SOURCE_PINNED"
        if R105C215_SIGNATURE in observed:
            expected[R105C215_SIGNATURE] = R105C215_DEFINITION_SHA256
        if R105C231_MEMBER_SIGNATURE in observed:
            expected[R105C231_MEMBER_SIGNATURE] = R105C231_MEMBER_DEFINITION_SHA256
        if R105C231_INTEGRITY_SIGNATURE in observed:
            expected[R105C231_INTEGRITY_SIGNATURE] = R105C231_INTEGRITY_DEFINITION_SHA256
        if R105C244_SIGNATURE in observed:
            expected[R105C244_SIGNATURE] = R105C244_DEFINITION_SHA256
        for signature, digest in expected.items():
            row = observed[signature]
            definition_digest = hashlib.sha256(row["definition"].encode("utf-8")).hexdigest()
            if signature == DASHBOARD_SIGNATURE:
                source = row.get("source")
                if (type(source) is not str or row.get("language_name") != "plpgsql"
                        or hashlib.sha256(source.encode("utf-8")).hexdigest()
                        != EXPECTED_R105C173_DASHBOARD_SOURCE_SHA256):
                    raise V23ReadAttestationError("V23_READ_CATALOG_INVALID")
                digest = EXPECTED_R105C173_DASHBOARD_DEFINITION_SHA256
            if signature in R105C174_READ_EXECUTE:
                source = row.get("source")
                expected_source = (EXPECTED_R105C174_QUOTA_SOURCE_SHA256
                                   if signature == QUOTA_DIRECTORY_SIGNATURE
                                   else EXPECTED_R105C174_CONTRACTS_SOURCE_SHA256)
                if (type(source) is not str or row.get("language_name") != "plpgsql"
                        or hashlib.sha256(source.encode("utf-8")).hexdigest() != expected_source):
                    raise V23ReadAttestationError("V23_READ_CATALOG_INVALID")
                digest = (EXPECTED_R105C174_QUOTA_DEFINITION_SHA256
                          if signature == QUOTA_DIRECTORY_SIGNATURE
                          else EXPECTED_R105C174_CONTRACTS_DEFINITION_SHA256)
            if signature == R105C215_SIGNATURE:
                body = row.get("source")
                if (type(body) is not str
                        or row.get("language_name") != "plpgsql"
                        or hashlib.sha256(body.encode("utf-8")).hexdigest()
                        != R105C215_SOURCE_SHA256):
                    raise V23ReadAttestationError("V23_READ_CATALOG_INVALID")
            if signature in R105C231_READ_EXECUTE:
                body = row.get("source")
                from .v23_previews_read import EXPECTED_MEMBER_SOURCE_SHA256, EXPECTED_INTEGRITY_SOURCE_SHA256
                expected_source = (EXPECTED_MEMBER_SOURCE_SHA256 if signature == R105C231_MEMBER_SIGNATURE
                                   else EXPECTED_INTEGRITY_SOURCE_SHA256)
                if (type(body) is not str or row.get("language_name") != "plpgsql"
                        or hashlib.sha256(body.encode("utf-8")).hexdigest() != expected_source):
                    raise V23ReadAttestationError("V23_READ_CATALOG_INVALID")
            if signature == R105C244_SIGNATURE:
                body = row.get('source')
                if (type(body) is not str or row.get('language_name') != 'plpgsql'
                        or hashlib.sha256(body.encode('utf-8')).hexdigest() != R105C244_SOURCE_SHA256):
                    raise V23ReadAttestationError('V23_READ_CATALOG_INVALID')
            accepted_digests = {digest}
            exact_r105c129_actor = (
                signature == _R105C129_ACTOR_SIGNATURE
                and definition_digest == EXPECTED_R105C129_ACTOR_OPERATIONAL_SHA256
                and _is_r105c129_actor_definition(row["definition"])
            )
            candidate_actor = (
                exact_r105c129_actor and disposable_ci
                and owner_name == _CI_OWNER_NAME
                and definition_digest == EXPECTED_R105C129_ACTOR_SOURCE_SHA256
            )
            operational_actor = (
                exact_r105c129_actor and not disposable_ci
                and owner_name == "frc_ai_v23_owner"
            )
            if candidate_actor or operational_actor:
                accepted_digests.add(definition_digest)
            if definition_digest not in accepted_digests:
                raise V23ReadAttestationError("V23_READ_CATALOG_INVALID")
            expected_definer = signature not in _INVOKER_FUNCTIONS
            _validate_attested_transaction_mode(
                row["definition"],
                allow_read_only_actor=(candidate_actor or operational_actor),
            )
            expected_owner = "frc_ai_owner" if signature in _INVOKER_FUNCTIONS else owner_name
            expected_execute = signature in READ_EXECUTE or signature == R105C138_READ_EXECUTE or signature in R105C174_READ_EXECUTE or signature == R105C215_SIGNATURE or signature in R105C231_READ_EXECUTE or signature == R105C244_SIGNATURE
            if manual_successor and signature in ORACLE_MANUAL_EXECUTE:
                expected_execute = True
            expected_owner_execute = expected_definer or (disposable_ci and signature in _CI_OWNER_EXECUTE)
            if (row["owner_name"] != expected_owner
                    or row["security_definer"] is not expected_definer
                    or tuple(row["function_config"] or ()) != _EXPECTED_CONFIG
                    or row["app_execute"] is not expected_execute
                    or row["public_execute"] is not False
                    or row["v23_owner_execute"] is not expected_owner_execute):
                raise V23ReadAttestationError("V23_READ_CATALOG_INVALID")
            if expected_definer and (
                row["owner_can_login"] is not False
                or row["owner_superuser"] is not False
                or row["owner_bypassrls"] is not False
            ):
                raise V23ReadAttestationError("V23_READ_CATALOG_INVALID")
    except V23ReadAttestationError:
        raise
    except (KeyError, TypeError, ValueError, AttributeError, UnicodeError):
        raise V23ReadAttestationError("V23_READ_CATALOG_INVALID") from None


def verify_pgcrypto_digest_rows(rows, *, relation_owner="frc_ai_owner"):
    """Pin the extension-owned helper used by the authenticated actor chain."""
    try:
        observed = {}
        for row in rows:
            signature = normalize_signature(row["signature"])
            if signature in observed:
                raise V23ReadAttestationError("V23_READ_HELPER_INVALID")
            observed[signature] = row
        if set(observed) != set(EXPECTED_PGCRYPTO_DIGEST):
            raise V23ReadAttestationError("V23_READ_HELPER_INVALID")
        for signature, digest in EXPECTED_PGCRYPTO_DIGEST.items():
            row = observed[signature]
            if (hashlib.sha256(row["definition"].encode("utf-8")).hexdigest() != digest
                    or row["schema_name"] != "public"
                    or row["owner_name"] != relation_owner
                    or row["security_definer"] is not False
                    or tuple(row["function_config"] or ()) != ()
                    or row["app_execute"] is not True
                    or row["public_execute"] is not True
                    or row["extension_name"] != "pgcrypto"
                    or row["language_name"] != "c"):
                raise V23ReadAttestationError("V23_READ_HELPER_INVALID")
    except V23ReadAttestationError:
        raise
    except (KeyError, TypeError, ValueError, AttributeError, UnicodeError):
        raise V23ReadAttestationError("V23_READ_HELPER_INVALID") from None


_PGCRYPTO_DIGEST_SQL = """
SELECT p.proname || '(' || pg_catalog.oidvectortypes(p.proargtypes) || ')' AS signature,
 pg_catalog.pg_get_functiondef(p.oid) AS definition,
 n.nspname AS schema_name, pg_catalog.pg_get_userbyid(p.proowner) AS owner_name,
 p.prosecdef AS security_definer, COALESCE(p.proconfig,ARRAY[]::text[]) AS function_config,
 pg_catalog.has_function_privilege(session_user,p.oid,'EXECUTE') AS app_execute,
 EXISTS(SELECT 1 FROM pg_catalog.aclexplode(CASE WHEN p.proacl IS NULL THEN pg_catalog.acldefault('f',p.proowner) WHEN pg_catalog.cardinality(p.proacl)>0 THEN p.proacl END) a
   WHERE a.grantee=0 AND a.privilege_type='EXECUTE') AS public_execute,
 e.extname AS extension_name, l.lanname AS language_name
FROM pg_catalog.pg_proc p
JOIN pg_catalog.pg_namespace n ON n.oid=p.pronamespace
JOIN pg_catalog.pg_language l ON l.oid=p.prolang
LEFT JOIN pg_catalog.pg_depend d ON d.classid='pg_catalog.pg_proc'::regclass
 AND d.objid=p.oid AND d.refclassid='pg_catalog.pg_extension'::regclass
 AND d.deptype='e'
LEFT JOIN pg_catalog.pg_extension e ON e.oid=d.refobjid
WHERE n.nspname='public' AND p.proname='digest'
ORDER BY signature
"""

async def verify_v23_read_catalog(connection, *, owner_name="frc_ai_v23_owner", relation_owner="frc_ai_owner", disposable_ci=False, require_obligations=False, manual_successor=False, manual_transition=False) -> None:
    """Read catalog metadata inside the caller's read-only transaction."""
    expected_profile = (owner_name, relation_owner)
    allowed_profile = (("frcaixinha_pg18_v23_owner_ci", "postgres") if disposable_ci else ("frc_ai_v23_owner", "frc_ai_owner"))
    if type(disposable_ci) is not bool or expected_profile != allowed_profile:
        raise V23ReadAttestationError("V23_READ_CATALOG_INVALID")
    rows = await connection.fetch(
        "SELECT p.proname || '(' || pg_catalog.oidvectortypes(p.proargtypes) || ')' AS signature, "
        "pg_catalog.pg_get_functiondef(p.oid) AS definition, p.prosrc AS source, l.lanname AS language_name, "
        "pg_catalog.pg_get_userbyid(p.proowner) AS owner_name, p.prosecdef AS security_definer, "
        "COALESCE(p.proconfig, ARRAY[]::text[]) AS function_config, "
        "pg_catalog.has_function_privilege(session_user, p.oid, 'EXECUTE') AS app_execute, "
        "EXISTS (SELECT 1 FROM pg_catalog.aclexplode(CASE WHEN p.proacl IS NULL THEN "
        "pg_catalog.acldefault('f', p.proowner) WHEN pg_catalog.cardinality(p.proacl)>0 THEN p.proacl END) a WHERE a.grantee=0 "
        "AND a.privilege_type='EXECUTE') AS public_execute, "
        "pg_catalog.has_function_privilege($1, p.oid, 'EXECUTE') AS v23_owner_execute, "
        "r.rolcanlogin AS owner_can_login, r.rolsuper AS owner_superuser, "
        "r.rolbypassrls AS owner_bypassrls "
        "FROM pg_catalog.pg_proc p JOIN pg_catalog.pg_namespace n ON n.oid=p.pronamespace "
        "JOIN pg_catalog.pg_language l ON l.oid=p.prolang "
        "JOIN pg_catalog.pg_roles r ON r.oid=p.proowner "
        "WHERE n.nspname='public' AND p.proname LIKE 'fr_v23_%'", owner_name
    )
    verify_v23_catalog_rows(rows, owner_name=owner_name, disposable_ci=disposable_ci,
                            manual_successor=manual_successor, manual_transition=manual_transition)
    successor_installed = any(normalize_signature(row["signature"]) in EXPECTED_R105C138_DEFINITIONS for row in rows)
    expected_relations = R105C138_READ_RELATIONS if successor_installed else EXPECTED_V23_READ_RELATIONS
    if any(normalize_signature(row["signature"]) in (DASHBOARD_SIGNATURE, *R105C174_READ_EXECUTE) for row in rows):
        expected_relations = expected_relations | {"quotas"}
    obligations_installed = any(
        normalize_signature(row["signature"]) == R105C215_SIGNATURE
        for row in rows
    )
    if type(require_obligations) is not bool:
        raise V23ReadAttestationError("V23_READ_CATALOG_INVALID")
    if require_obligations and not obligations_installed:
        raise V23ReadAttestationError("V23_READ_CATALOG_INVALID")
    loan_directory_installed = any(normalize_signature(row['signature']) == R105C244_SIGNATURE for row in rows)
    if obligations_installed or loan_directory_installed:
        expected_relations = expected_relations | {"loan_installments"}
    if any(normalize_signature(row["signature"]) in R105C231_READ_EXECUTE for row in rows):
        expected_relations = expected_relations | {"policies"}
    helper_rows = await connection.fetch(_PGCRYPTO_DIGEST_SQL)
    verify_pgcrypto_digest_rows(helper_rows, relation_owner=relation_owner)
    relation_rows = await connection.fetch(
        _RELATION_ATTESTATION_SQL, sorted(expected_relations), owner_name
    )
    relation_names = {row["relation_name"] for row in relation_rows}
    references = _read_relation_references(rows, relation_names, expected_relations)
    verify_v23_relation_rows(relation_rows, references, function_owner=owner_name, relation_owner=relation_owner, expected_relations=expected_relations)


    if obligations_installed:
        column_rows = await connection.fetch(
            _R105C215_COLUMN_SQL,
            owner_name,
            sorted(R105C215_REQUIRED_COLUMNS),
        )
        verify_r105c215_columns(column_rows)
    if loan_directory_installed:
        column_rows = await connection.fetch(_R105C215_COLUMN_SQL, owner_name, sorted(R105C244_REQUIRED_COLUMNS))
        verify_r105c215_columns(column_rows, R105C244_REQUIRED_COLUMNS)
