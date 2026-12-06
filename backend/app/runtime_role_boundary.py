"""R18: live PostgreSQL identity and privilege boundary for runtime connections.

Checks actual connected identity, not a DSN label. No role mutation or release
authority. Maintenance/backup owner is deliberately outside the runtime set.
The existing production, GUC and custody gates remain independent.
"""
from urllib.parse import urlsplit, parse_qsl

GROUPS={"frc_ai_app":"frcaixinha_app_role","frc_ai_auth":"frcaixinha_auth_role",
        "frc_ai_verifier":"frcaixinha_verifier_role"}
FIELDS=("identity_ok","scope_ok","attributes_ok","membership_ok","admin_ok",
        "ownership_ok","rls_ok")
SQL="""WITH me AS (
 SELECT oid,rolname,rolcanlogin FROM pg_catalog.pg_roles WHERE rolname=current_user
), reachable AS (
 SELECT r.* FROM pg_catalog.pg_roles r,me
 WHERE r.oid=me.oid OR pg_catalog.pg_has_role(me.oid,r.oid,'MEMBER')
)
SELECT
 (current_user::text=$1::text AND session_user::text=$1::text AND me.rolcanlogin) AS identity_ok,
 (pg_catalog.current_database()=$3::text AND pg_catalog.current_setting('port')::int=$4::int
  AND pg_catalog.current_setting('server_version_num')::int BETWEEN 180000 AND 189999) AS scope_ok,
 NOT EXISTS (SELECT 1 FROM reachable WHERE rolsuper OR rolbypassrls OR rolcreaterole
             OR rolcreatedb OR rolreplication) AS attributes_ok,
 NOT EXISTS (SELECT 1 FROM reachable WHERE rolname<>$1::text AND
             (rolname<>$2::text OR rolcanlogin)) AS membership_ok,
 NOT EXISTS (SELECT 1 FROM pg_catalog.pg_auth_members a JOIN reachable r ON a.member=r.oid
             WHERE a.admin_option) AS admin_ok,
 (NOT EXISTS (SELECT 1 FROM pg_catalog.pg_database x JOIN reachable r ON x.datdba=r.oid
              WHERE x.datname=pg_catalog.current_database())
  AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_namespace x JOIN reachable r ON x.nspowner=r.oid
                  WHERE x.nspname='public')
  AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_class x JOIN reachable r ON x.relowner=r.oid
                  JOIN pg_catalog.pg_namespace n ON n.oid=x.relnamespace WHERE n.nspname='public')
  AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_proc x JOIN reachable r ON x.proowner=r.oid
                  JOIN pg_catalog.pg_namespace n ON n.oid=x.pronamespace WHERE n.nspname='public')
 ) AS ownership_ok,
 (pg_catalog.current_setting('row_security')='on') AS rls_ok
FROM me"""

class RuntimeRoleBlocked(RuntimeError):
    """Constant diagnostics only; never includes SQL credentials or role graph."""

def required(env):
    return env.get("FRCAIXINHA_TERMUX_LOCAL_API")=="1" or env.get("ENVIRONMENT") in ("staging","production")

def scope(dsn,expected,env):
    if expected not in GROUPS:
        raise RuntimeRoleBlocked("R18_ROLE_SCOPE")
    try:
        p=urlsplit(dsn)
        if p.scheme!="postgresql" or p.username!=expected or not p.password or not p.hostname or p.fragment:
            raise ValueError()
        options=parse_qsl(p.query,keep_blank_values=True,strict_parsing=True)
        if (not dsn.isascii() or any(ch.isspace() or ord(ch)<32 for ch in dsn)
                or p.netloc.count("@")!=1 or "," in p.hostname or "\\" in p.hostname
                or "%" in p.username or "%" in p.hostname or p.path.count("/")!=1
                or len(options)!=len({k for k,v in options})):
            raise ValueError()
        database=p.path[1:]
        port=p.port
        if env.get("ENVIRONMENT")=="production":
            if port!=5432 or not database.endswith("_prod") or p.query!="sslmode=verify-full":
                raise ValueError()
        elif (p.hostname!="127.0.0.1" or port!=5433 or database!="frcaixinha_aistudio_dev"):
            raise ValueError()
        if env.get("ENVIRONMENT")=="staging" and options!=[("sslmode","verify-full")]:
            raise ValueError()
        if env.get("ENVIRONMENT") not in ("staging","production") and any(
            (k not in ("sslmode","connect_timeout")) or
            (k=="sslmode" and v not in ("disable","prefer")) or
            (k=="connect_timeout" and (not v.isascii() or not v.isdecimal() or not 1<=int(v)<=30))
            for k,v in options):
            raise ValueError()
        if not database or "/" in database or "%" in database:
            raise ValueError()
        return (expected,GROUPS[expected],database,port)
    except (ValueError,TypeError,AttributeError):
        raise RuntimeRoleBlocked("R18_DSN_SCOPE") from None

def validate(row):
    if row is None:
        raise RuntimeRoleBlocked("R18_METADATA_MISSING")
    for field in FIELDS:
        try:good=row[field] is True
        except (KeyError,TypeError,IndexError):good=False
        if not good:
            raise RuntimeRoleBlocked("R18_"+field.upper())
    return True

async def verify(conn,parameters):
    try:row=await conn.fetchrow(SQL,*parameters)
    except Exception:raise RuntimeRoleBlocked("R18_METADATA_UNAVAILABLE") from None
    validate(row)

def pool_callbacks(dsn,env):
    if not required(env):return {}
    parameters=scope(dsn,"frc_ai_app",env)
    async def check(conn):
        await verify(conn,parameters)
    # Initial physical connections and every checkout (including reuse).
    return {"init":check,"setup":check}

async def connect(connector,dsn,expected,env,**kwargs):
    parameters=scope(dsn,expected,env) if required(env) else None
    conn=await connector(dsn,**kwargs)
    if parameters is not None:
        try:await verify(conn,parameters)
        except BaseException:
            # A rejected connection must not reach any credential or session
            # query. Terminate only this client connection.
            conn.terminate()
            raise
    return conn
