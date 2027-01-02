"""M22100: Read-only production OCI Postgres 18 security preflight.

No writes, migrations, payments, raw DSNs or token logging.
"""
from __future__ import annotations
import os
from urllib.parse import urlsplit
from typing import Callable, Mapping
from .production_auth_gate import require_production_auth, ProductionAuthBlocked

CONTRACT="AI_STUDIO_M22100_PG18_ROLE_PREFLIGHT_V1"
ROLES=("frc_ai_app","frc_ai_auth","frc_ai_verifier")
TABLES=("users","credentials","sessions","auth_login_proofs")
READONLY_OPTIONS="-c default_transaction_read_only=on -c statement_timeout=5000 -c lock_timeout=2000"


class DbPreflightBlocked(Exception):
    """Only fixed, redacted errors are emitted."""


def inspect_role(conn,role:str,database:str)->None:
    if role not in ROLES:
        raise DbPreflightBlocked("ROLE_INVALID")
    try:
        identity=conn.execute(
            "SELECT current_database(),current_user,session_user,"
            "current_setting('server_version_num')::integer,"
            "current_setting('transaction_read_only')").fetchone()
        tls=conn.execute(
            "SELECT COALESCE((SELECT ssl FROM pg_stat_ssl "
            "WHERE pid=pg_backend_pid()),false)").fetchone()
        flags=conn.execute(
            "SELECT rolcanlogin,rolsuper,rolbypassrls,"
            "rolcreatedb,rolcreaterole,rolreplication "
            "FROM pg_roles WHERE rolname=current_user").fetchone()
        rls=conn.execute(
            "SELECT relname,relrowsecurity,relforcerowsecurity "
            "FROM pg_class JOIN pg_namespace n ON n.oid=relnamespace "
            "WHERE n.nspname='public' AND relname IN "
            "('users','credentials','sessions','auth_login_proofs')").fetchall()
        # M18-A6: inspect effective column privileges, including inherited
        # table grants, without reading any application row.
        grants=conn.execute(
            "SELECT c.relname::text, "
            "ARRAY(SELECT v FROM unnest(ARRAY['SELECT','INSERT','UPDATE','DELETE',"
            "'TRUNCATE','REFERENCES','TRIGGER','MAINTAIN']) v "
            "WHERE has_table_privilege(current_user,c.oid,v) ORDER BY v), "
            + ", ".join(
                "ARRAY(SELECT a.attname::text FROM pg_attribute a "
                "WHERE a.attrelid=c.oid AND a.attnum>0 AND NOT a.attisdropped "
                "AND has_column_privilege(current_user,c.oid,a.attnum,'"
                + privilege + "') ORDER BY a.attname)"
                for privilege in ("SELECT","INSERT","UPDATE","REFERENCES")
            )
            + " FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
            "WHERE n.nspname='public' AND c.relkind='r' "
            "AND c.relname IN ('users','credentials','sessions','auth_login_proofs')"
        ).fetchall()
        auth_functions=conn.execute(
            "SELECT p.proname::text || '(' || oidvectortypes(p.proargtypes) || ')' "
            "FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace "
            "WHERE n.nspname='public' AND p.prokind='f' "
            "AND left(p.proname,5)='auth_' "
            "AND has_function_privilege(current_user,p.oid,'EXECUTE')"
        ).fetchall()
    except Exception:
        raise DbPreflightBlocked("PG_CATALOG_READ_FAILED") from None
    if (type(identity) not in (tuple,list) or len(identity)!=5
            or identity[0]!=database or identity[1]!=role
            or identity[2]!=role
            or type(identity[3]) is not int or not 180000<=identity[3]<190000
            or identity[4]!="on"
            or tls!=(True,)
            or flags!=(True,False,False,False,False,False)):
        raise DbPreflightBlocked("PG_IDENTITY_TLS_OR_PRIVILEGE_UNSAFE")
    if (type(rls) is not list or len(rls)!=len(TABLES)
            or {row[0] for row in rls}!=set(TABLES)
            or any(tuple(row[1:])!=(True,True) for row in rls)):
        raise DbPreflightBlocked("FORCE_RLS_MISSING")
    # No table-wide grants, direct session mutations, or extra columns.
    # The credentials FORCE RLS gate above is deliberately unchanged.
    expected_select = {
        "frc_ai_app": {"users": {"id","full_name"}},
        "frc_ai_auth": {
            "users": {"id","email","full_name","status","is_master"},
            "sessions": {"id","user_id","token_hash","active_role",
                         "active_tenant_id","expires_at","revoked_at","created_at"},
        },
        "frc_ai_verifier": {
            "users": {"id","email","full_name","status","is_master"},
            "credentials": {"user_id","password_hash"},
        },
    }[role]
    expected_insert = ({"proof_hash","user_id","expires_at","credential_fingerprint"}
                       if role == "frc_ai_verifier" else set())
    try:
        if (type(grants) is not list or len(grants)!=len(TABLES)
                or {row[0] for row in grants}!=set(TABLES)):
            raise ValueError()
        for name, table, select, insert, update, references in grants:
            if (any(type(v) is not list or any(type(x) is not str for x in v)
                    or len(v)!=len(set(v))
                    for v in (table,select,insert,update,references))
                    or table or update or references
                    or set(select)!=expected_select.get(name,set())
                    or set(insert)!=(expected_insert if name=="auth_login_proofs" else set())):
                raise ValueError()
        expected_functions = {
            "auth_active_membership_contexts(text)",
            "auth_active_memberships(text)",
            "auth_issue_pending_session(uuid, text, text)",
            "auth_login_rate_check(text)", "auth_login_rate_failure(text)",
            "auth_login_rate_success(text)",
            "auth_promote_pending_session(text, character varying, uuid)",
            "auth_refresh_session(text)", "auth_revoke_all_sessions(text)",
            "auth_revoke_owned_session(text, uuid)", "auth_revoke_session(text)",
            "auth_switch_session_context(text, character varying, uuid)",
        } if role=="frc_ai_auth" else set()
        if (type(auth_functions) is not list
                or len(auth_functions)!=len(expected_functions)
                or {name for (name,) in auth_functions}!=expected_functions):
            raise ValueError()
    except (TypeError, ValueError, IndexError):
        raise DbPreflightBlocked("ROLE_GRANTS_MISMATCH") from None


def audit_production_db(env:Mapping[str,str],connect:Callable|None=None)->tuple[str,...]:
    if env.get("FR_FINANCE_DB_PREFLIGHT_CONFIRM")!="READ_ONLY_OCI":
        raise DbPreflightBlocked("OPERATOR_CONFIRMATION_REQUIRED")
    try:
        require_production_auth(env)
    except ProductionAuthBlocked:
        raise DbPreflightBlocked("OCI_PRODUCTION_CONFIG_BLOCKED") from None
    if connect is None:
        import psycopg
        connect=psycopg.connect
    dbname=urlsplit(env["DATABASE_URL"]).path[1:]
    checked=[]
    for role,name in (
        ("frc_ai_app","DATABASE_URL"),
        ("frc_ai_auth","AUTH_DATABASE_URL"),
        ("frc_ai_verifier","AUTH_VERIFIER_DATABASE_URL"),
    ):
        try:
            with connect(env[name],connect_timeout=5,options=READONLY_OPTIONS) as conn:
                inspect_role(conn,role,dbname)
        except DbPreflightBlocked:
            raise
        except Exception:
            raise DbPreflightBlocked("OCI_CONNECTION_OR_TLS_NOT_READY") from None
        checked.append(role)
    return tuple(checked)


def main()->int:
    try:
        assert audit_production_db(os.environ)==ROLES
    except (DbPreflightBlocked,AssertionError) as exc:
        print("M22100_OCI_DB_PREFLIGHT=BLOCKED")
        print("M22100_CAUSE="+str(exc))
        return 2
    print("M22100_OCI_DB_PREFLIGHT=READ_ONLY_PASS")
    print("M22100_TLS_RLS_GRANTS=CATALOG_VERIFIED")
    print("M22100_LOGIN_E2E=NOT_VERIFIED")
    print("M22100_RESTORE_TEST=NOT_VERIFIED")
    print("M22100_REAL_PIX=DISABLED")
    return 0


if __name__=="__main__":
    raise SystemExit(main())
