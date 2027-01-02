"""R105C490: binding precondition for institutional concession on the existing DB.

Read-only SQL and rollback-only storage preview. Neither grants rights nor
authorizes application use. Pins are supplied by the operator, not embedded.
"""
import re
from . import frfinance_r105c478_institutional_storage_review as storage

BINDING_SQL = """
WITH official AS (
 SELECT id,admin_user_id,status FROM public.tenants WHERE is_owner_box IS TRUE
), matched AS (
 SELECT t.id,t.admin_user_id,t.status FROM official t
 WHERE encode(sha256(convert_to(t.id::text,'UTF8')),'hex')=$1::text
 AND encode(sha256(convert_to(t.admin_user_id::text,'UTF8')),'hex')=$2::text
)
SELECT (SELECT count(*) FROM official) AS owner_boxes,
 (SELECT count(*) FROM matched) AS pinned_boxes,
 (SELECT count(*) FROM matched t JOIN public.users u ON u.id=t.admin_user_id
  JOIN public.memberships m ON m.tenant_id=t.id AND m.user_id=u.id
  WHERE t.status='ATIVO' AND u.status='ACTIVE' AND u.is_master IS TRUE
    AND m.role='TENANT_ADMIN' AND m.status='ATIVA') AS eligible_bindings,
 (SELECT count(*) FROM public.platform_license_plans p
  WHERE p.tier='INTERMEDIARIO' AND p.status='ACTIVE'
    AND p.members_limit=50 AND p.quotas_limit=50) AS eligible_plans,
 (SELECT count(*) FROM public.saas_license_entitlements e JOIN matched t ON t.id=e.tenant_id
  WHERE e.status='ACTIVE'
   AND e.valid_from < TIMESTAMPTZ '2028-01-01 03:00:00+00'
   AND e.valid_until > greatest(transaction_timestamp(),TIMESTAMPTZ '2027-01-01 03:00:00+00')) AS commercial_overlaps,
 (SELECT count(*) FROM public.saas_payment_intents i JOIN matched t ON t.id=i.tenant_id
  WHERE i.status IN ('PENDING','APPROVED')) AS commercial_review_required,
 (SELECT count(*) FROM public.contract_documents WHERE published_at IS NOT NULL) AS published_documents,
 (SELECT count(*) FROM public.cycles c JOIN matched t ON t.id=c.tenant_id) AS registered_cycles,
 coalesce((SELECT rolsuper AND rolbypassrls FROM pg_roles WHERE rolname=current_user),false) AS operator_full_visibility
"""

def pins(tenant_sha256, admin_sha256):
    if any(type(v) is not str or re.fullmatch("[0-9a-f]{64}",v) is None
           for v in (tenant_sha256,admin_sha256)):
        raise ValueError("R105C490_BINDING_PINS_REQUIRED")
    return tenant_sha256,admin_sha256

def binding_report(row):
    """Validate count evidence only, not a signature, identity or grant token."""
    required = {"owner_boxes":1,"pinned_boxes":1,"eligible_bindings":1,
                "eligible_plans":1,"commercial_overlaps":0,"commercial_review_required":0}
    other = ("published_documents","registered_cycles")
    if any(type(row.get(k)) is not int or row[k]<0 for k in (*required,*other)):
        raise ValueError("R105C490_INVALID_EVIDENCE")
    blocking = [k for k,v in required.items() if row[k]!=v]
    if row.get("operator_full_visibility") is not True:
        blocking.append("operator_full_visibility")
    return {"binding_prerequisites_match": not blocking,"blocking":blocking,
            "published_documents":row["published_documents"],
            "registered_cycles":row["registered_cycles"],
            "concession_authorized":False,"production_authorized":False}

def oracle_guard(tenant_sha256,admin_sha256):
    """Retarget R478 review to verified R489 peer/session and role split.
    The superuser is an operator only; no privileged definer is installed.
    """
    a,b=pins(tenant_sha256,admin_sha256)
    probe=BINDING_SQL.replace("$1::text", "'"+a+"'::text").replace("$2::text", "'"+b+"'::text")
    return f"""DO $r490$
DECLARE evidence record;
BEGIN
 IF current_database()<>'frcaixinha_aistudio_dev' OR session_user<>'frc_ai_owner'
 OR current_user<>session_user OR current_setting('port')<>'5433'
 OR inet_server_addr() IS NOT NULL
 OR current_setting('server_version_num')::int NOT BETWEEN 180000 AND 189999
 OR pg_is_in_recovery()
 THEN RAISE EXCEPTION 'R105C490_WRONG_ORACLE_PEER_TARGET'; END IF;
 IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='frc_ai_owner' AND rolsuper AND rolbypassrls)
 OR NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='frc_ai_v23_owner'
 AND NOT rolsuper AND NOT rolbypassrls AND NOT rolcanlogin
 AND NOT rolcreaterole AND NOT rolcreatedb AND NOT rolinherit)
 THEN RAISE EXCEPTION 'R105C490_ROLE_PROFILE_DRIFT'; END IF;
 IF NOT EXISTS (SELECT 1 FROM pg_proc p JOIN pg_roles r ON r.oid=p.proowner
 WHERE p.oid=to_regprocedure('public.fr_v23_license(uuid,uuid)')
 AND r.rolname='frc_ai_v23_owner' AND p.prosecdef
 AND encode(sha256(convert_to(pg_get_functiondef(p.oid),'UTF8')),'hex')='{storage.LICENSE_DEFINITION}'
 AND encode(sha256(convert_to(p.prosrc,'UTF8')),'hex')='{storage.LICENSE_BODY}')
 THEN RAISE EXCEPTION 'R105C490_LICENSE_PREDECESSOR_DRIFT'; END IF;
 IF transaction_timestamp() < TIMESTAMPTZ '2027-01-01 03:00:00+00'
 OR transaction_timestamp() >= TIMESTAMPTZ '2028-01-01 03:00:00+00'
 THEN RAISE EXCEPTION 'R105C490_WINDOW_CLOSED'; END IF;
 SELECT * INTO STRICT evidence FROM ({probe}) AS q;
 IF evidence.owner_boxes<>1 OR evidence.pinned_boxes<>1 OR evidence.eligible_bindings<>1
 OR evidence.eligible_plans<>1 OR evidence.commercial_overlaps<>0
 OR evidence.commercial_review_required<>0 OR NOT evidence.operator_full_visibility
 THEN RAISE EXCEPTION 'R105C490_BINDING_PREREQUISITES'; END IF;
END $r490$;
"""

def render_empty_storage_review(tenant_sha256,admin_sha256,*,undo=False):
    """Inert R478 table DDL only, always rolls back. No trigger/reader/grant."""
    if type(undo) is not bool:
        raise ValueError("R105C490_INVALID_DIRECTION")
    previous=storage.reverse() if undo else storage.forward()
    predecessor=storage.guard()
    if not previous.startswith(predecessor):
        raise ValueError("R105C490_STORAGE_PREDECESSOR_DRIFT")
    body=previous[len(predecessor):].replace(storage.MARK,"FR_FINANCE_R105C490_EMPTY_STORAGE_REVIEW")
    return ("-- R105C490 REVIEW ONLY; no permission to execute.\nBEGIN;\n"
            "SET LOCAL lock_timeout='3s';\nSET LOCAL search_path=pg_catalog,pg_temp;\n"
            +oracle_guard(tenant_sha256,admin_sha256)+body+"ROLLBACK;\n")
