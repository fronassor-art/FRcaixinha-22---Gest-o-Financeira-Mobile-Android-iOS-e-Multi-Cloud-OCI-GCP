"""R105C478: empty institutional storage review and trigger-owner rehearsal.

No DB access, no apply mode. Oracle previews always ROLLBACK. Storage is
deliberately inert: no canonical reader, issuer, commercial trigger or data.
"""
from __future__ import annotations

import argparse
from ipaddress import IPv4Address, IPv4Network

OWNER = "frc_ai_owner"
LICENSE_DEFINITION = "5900920d154a803d21e9d6d10efc797c757af32dc366984339886969410220ea"
LICENSE_BODY = "4f952064be0652293dda0fd08e7b52ff4103831bf217b68e3b1ebbdb3c6f9bc7"
MARK = "FR_FINANCE_R105C478_EMPTY_STORAGE_REVIEW"
BASE = ("fr_v23_institutional_issuance_fence", "fr_v23_institutional_grant",
        "fr_v23_institutional_revocation")

def names(ci=False):
    return tuple("public." + n + ("_review_ci" if ci else "") for n in BASE)

def guard(ci=False, *, ci_server_addr=None, ci_backend_pid=None):
    target = "frcaixinha_ci" if ci else "frcaixinha_aistudio_dev"
    port = 5432 if ci else 5433
    address = "127.0.0.1"
    session_guard = ""
    if ci:
        # A Docker-published loopback endpoint is not loopback from the
        # server's perspective. Bind the disposable preview to the exact
        # private IPv4 address and backend PID of the attested connection.
        if not isinstance(ci_server_addr, str):
            raise ValueError("CI_SERVER_ADDRESS_REQUIRED")
        ip = IPv4Address(ci_server_addr)
        if not any(ip in IPv4Network(cidr) for cidr in
                   ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")):
            raise ValueError("CI_SERVER_ADDRESS_NOT_PRIVATE")
        if type(ci_backend_pid) is not int or not 0 < ci_backend_pid <= 2147483647:
            raise ValueError("CI_BACKEND_PID_REQUIRED")
        address = str(ip)
        session_guard = f"\n     OR pg_backend_pid() IS DISTINCT FROM {ci_backend_pid}"
    elif ci_server_addr is not None or ci_backend_pid is not None:
        raise ValueError("CI_PINS_FORBIDDEN_IN_ORACLE_PREVIEW")
    canon = "" if ci else f"""
  IF NOT EXISTS (SELECT 1 FROM pg_proc p JOIN pg_roles r ON r.oid=p.proowner
    WHERE p.oid=to_regprocedure('public.fr_v23_license(uuid,uuid)')
      AND r.rolname='frc_ai_v23_owner' AND p.prosecdef AND NOT r.rolcanlogin
      AND NOT r.rolsuper AND NOT r.rolbypassrls
      AND encode(sha256(convert_to(pg_get_functiondef(p.oid),'UTF8')),'hex')='{LICENSE_DEFINITION}'
      AND encode(sha256(convert_to(p.prosrc,'UTF8')),'hex')='{LICENSE_BODY}')
  THEN RAISE EXCEPTION 'R105C478_LICENSE_CATALOG_DRIFT'; END IF;
"""
    return f"""DO $r478$
BEGIN
  IF current_database()<>'{target}' OR current_user<>'postgres'
     OR session_user<>current_user OR inet_server_port() IS DISTINCT FROM {port}
     OR inet_server_addr() IS DISTINCT FROM '{address}'::inet{session_guard}
     OR current_setting('server_version_num')::int NOT BETWEEN 180000 AND 189999
     OR pg_is_in_recovery()
  THEN RAISE EXCEPTION 'R105C478_WRONG_TARGET'; END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='{OWNER}'
     AND NOT rolsuper AND NOT rolbypassrls)
  THEN RAISE EXCEPTION 'R105C478_OWNER_PROFILE'; END IF;
{canon}
END $r478$;
"""

def forward(ci=False, *, ci_server_addr=None, ci_backend_pid=None):
    f,g,v=names(ci)
    roles="PUBLIC,frcaixinha_app_role,frcaixinha_auth_role,frcaixinha_verifier_role"
    roles+=",frcaixinha_pg18_app,frcaixinha_pg18_auth,frcaixinha_pg18_verifier,frcaixinha_pg18_v23_owner_ci" if ci else ",frc_ai_v23_owner"
    out=guard(ci, ci_server_addr=ci_server_addr, ci_backend_pid=ci_backend_pid)+f"""
CREATE TABLE {f} (
 singleton boolean PRIMARY KEY CHECK(singleton),
 tenant_id uuid NOT NULL UNIQUE REFERENCES public.tenants(id),
 revision bigint NOT NULL DEFAULT 0 CHECK(revision>=0),
 institutional tstzrange,
 commercial tstzmultirange NOT NULL DEFAULT '{{}}'::tstzmultirange,
 CHECK(institutional IS NULL OR NOT (commercial && tstzmultirange(institutional))),
 CHECK(institutional IS NULL OR (NOT isempty(institutional) AND NOT lower_inf(institutional)
       AND NOT upper_inf(institutional) AND lower_inc(institutional) AND NOT upper_inc(institutional)))
);
CREATE TABLE {g} (
 singleton boolean PRIMARY KEY CHECK(singleton),
 tenant_id uuid NOT NULL UNIQUE REFERENCES {f}(tenant_id),
 admin_id uuid NOT NULL REFERENCES public.users(id),
 plan_tier varchar(20) NOT NULL REFERENCES public.platform_license_plans(tier)
   CHECK(plan_tier='INTERMEDIARIO'),
 members_limit integer NOT NULL CHECK(members_limit=50),
 quotas_limit integer NOT NULL CHECK(quotas_limit=50),
 recorded_at timestamptz NOT NULL,
 valid_from timestamptz NOT NULL CHECK(valid_from=recorded_at),
 valid_until timestamptz NOT NULL CHECK(valid_until='2028-01-01 03:00:00+00'::timestamptz),
 CHECK(valid_from>='2027-01-01 03:00:00+00'::timestamptz AND valid_from<valid_until),
 decision_hash text NOT NULL CHECK(decision_hash ~ '^[0-9a-f]{{64}}$'),
 auto_renew boolean NOT NULL DEFAULT false CHECK(NOT auto_renew)
);
CREATE TABLE {v} (
 singleton boolean PRIMARY KEY REFERENCES {g}(singleton),
 recorded_at timestamptz NOT NULL,
 revoked_at timestamptz,
 decision_hash text CHECK(decision_hash ~ '^[0-9a-f]{{64}}$'),
 CHECK((revoked_at IS NULL)=(decision_hash IS NULL)),
 CHECK(revoked_at IS NULL OR revoked_at>=recorded_at)
);
"""
    for t in (f,g,v):
        out+=f"""ALTER TABLE {t} OWNER TO {OWNER};
ALTER TABLE {t} ENABLE ROW LEVEL SECURITY;
ALTER TABLE {t} FORCE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE {t} FROM {roles};
COMMENT ON TABLE {t} IS '{MARK}';
"""
    return out

def reverse(ci=False, *, ci_server_addr=None, ci_backend_pid=None):
    tables=names(ci)
    out=guard(ci, ci_server_addr=ci_server_addr, ci_backend_pid=ci_backend_pid)
    for t in tables:
        out+=f"LOCK TABLE {t} IN ACCESS EXCLUSIVE MODE;\n"
    out+="DO $empty$\nBEGIN\n"
    for t in tables:
        out+=f"""  IF NOT EXISTS (SELECT 1 FROM pg_class c JOIN pg_roles r ON r.oid=c.relowner
    WHERE c.oid='{t}'::regclass AND r.rolname='{OWNER}' AND c.relrowsecurity AND c.relforcerowsecurity
      AND obj_description(c.oid,'pg_class')='{MARK}')
    OR EXISTS (SELECT 1 FROM {t})
    THEN RAISE EXCEPTION 'R105C478_REVERSE_REFUSES_NOT_EMPTY_OR_DRIFT'; END IF;
"""
    out+="END $empty$;\n"
    for t in reversed(tables):
        out+=f"DROP TABLE {t} RESTRICT;\n"
    return out

def render_review(undo=False):
    return "-- REVIEW ONLY: no concession, no runtime, no apply authorization.\nBEGIN;\nSET LOCAL lock_timeout='3s';\nSET LOCAL search_path=pg_catalog,pg_temp;\n"+(reverse() if undo else forward())+"ROLLBACK;\n"

# Applied only inside the existing synthetic canonical transaction, with the
# already-existing frc_ai_owner role (NOT the V2.3 license definer).
# The operational owner owns actual relations; the CI role is not table owner,
# so explicit column grants simulate a narrower boundary, not Oracle proof.
CI_TRIGGER_OWNER_SQL = """
DO $role$
BEGIN
 IF current_database()<>'frcaixinha_ci' OR current_user<>'postgres'
 OR session_user<>current_user OR inet_server_port() IS DISTINCT FROM 5432
 OR current_setting('server_version_num')::int NOT BETWEEN 180000 AND 189999
 OR NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='frc_ai_owner'
   AND NOT rolcanlogin AND NOT rolsuper AND NOT rolbypassrls AND NOT rolcreaterole
   AND NOT rolinherit AND NOT rolcreatedb)
 THEN RAISE EXCEPTION 'R105C478_CI_OWNER_ONLY'; END IF;
END $role$;
GRANT SELECT(singleton,tenant_id,revision,institutional,commercial),
 UPDATE(revision,institutional,commercial)
 ON public.fr_v23_institutional_issuance_fence_ci TO frc_ai_owner;
CREATE POLICY r105c478_fence_select ON public.fr_v23_institutional_issuance_fence_ci
 FOR SELECT TO frc_ai_owner USING(singleton);
CREATE POLICY r105c478_fence_update ON public.fr_v23_institutional_issuance_fence_ci
 FOR UPDATE TO frc_ai_owner USING(singleton) WITH CHECK(singleton);
GRANT SELECT(tenant_id,status,valid_from,valid_until)
 ON public.saas_license_entitlements TO frc_ai_owner;
CREATE POLICY r105c478_scoped_entitlement ON public.saas_license_entitlements
 FOR SELECT TO frc_ai_owner USING(EXISTS(
 SELECT 1 FROM public.fr_v23_institutional_issuance_fence_ci f
 WHERE f.singleton AND f.tenant_id=saas_license_entitlements.tenant_id));
ALTER FUNCTION public.r105c475_ci_reserve_institutional() OWNER TO frc_ai_owner;
ALTER FUNCTION public.r105c475_ci_refresh_commercial() OWNER TO frc_ai_owner;
"""

if __name__ == "__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--reverse",action="store_true")
    args=p.parse_args()
    print(render_review(args.reverse),end="")
