#!/usr/bin/env python3
"""F2-B candidate gates and executable CI rehearsal; no Oracle start mode.

The existing E6 recovery candidate is the only permissible operational
PGDATA candidate. A read-only SQL session does not make PGDATA read-only.
No host runtime.env is read by this module or by the CI worker.
"""
import asyncio
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import ssl
import stat
import sys
import tempfile
from urllib.parse import quote, unquote

from frfinance_m18_15_f2_fastapi_transport_ci import namespace_guard, trial

ORIGINAL = Path("/var/lib/postgresql/18/frfinance")
CANDIDATE = Path("/var/lib/postgresql/18/.frfinance-e6-e2-a121fb7752e2078f-r1")
ROLES = ("frc_ai_app", "frc_ai_auth", "frc_ai_verifier")
CI_DB = "frfinance_f2b_ci"
ORACLE_DB = "frcaixinha_aistudio_dev"
PORT = 5433
MAX_DSN = 4096


class Blocked(RuntimeError):
    """Fixed reason only, no DSN, path contents, credentials or raw errors."""


def require(ok, reason):
    if not ok:
        raise Blocked(reason)


@dataclass(frozen=True, repr=False)
class Target:
    role: str
    database: str
    password: str

    def dsn(self):
        return (f"postgresql://{self.role}:{quote(self.password,safe='')}"
                f"@127.0.0.1:{PORT}/{self.database}?sslmode=verify-full")


def parse_target(value, role, *, ci):
    database = CI_DB if ci else ORACLE_DB
    require(role in ROLES and type(value) is str and len(value)<=MAX_DSN,
            "F2B_DSN_TYPE")
    pattern = (r"postgresql://"+role+r":((?:[A-Za-z0-9._~-]|%[0-9A-Fa-f]{2})+)"
               +r"@127\.0\.0\.1:5433/"+database+r"\?sslmode=verify-full")
    m = re.fullmatch(pattern,value)
    require(m is not None,"F2B_DSN_SCOPE")
    try:
        password=unquote(m[1],encoding="utf-8",errors="strict")
    except UnicodeError:
        raise Blocked("F2B_DSN_ENCODING") from None
    require(len(password)>=16 and bool(password.strip()) and
            all(ord(c)>=32 and ord(c)!=127 for c in password),
            "F2B_DSN_PASSWORD")
    return Target(role,database,password)


def targets(values, *, ci):
    require(set(values)==set(ROLES),"F2B_ROLE_SET")
    result=tuple(parse_target(values[r],r,ci=ci) for r in ROLES)
    require(len({t.password for t in result})==3,"F2B_ROLE_SECRET_REUSE")
    return result


def directory_identity(original, candidate):
    # Pure inspection. No start, rename, mount, chmod, chown or restore.
    result=[]
    for p in (original,candidate):
        st=p.lstat()
        require(stat.S_ISDIR(st.st_mode) and p.resolve(strict=True)==p,
                "F2B_PGDATA_PATH")
        require(not (p/"postmaster.pid").exists() and
                not (p/"postmaster.pid").is_symlink(),"F2B_PGDATA_ONLINE")
        require((p/"PG_VERSION").is_file() and not (p/"PG_VERSION").is_symlink()
                and (p/"PG_VERSION").read_text().strip()=="18","F2B_PG_VERSION")
        require((p/"pg_wal").is_dir() and not (p/"pg_wal").is_symlink(),
                "F2B_WAL_EXTERNAL")
        tablespaces=p/"pg_tblspc"
        require(tablespaces.is_dir() and not tablespaces.is_symlink() and
                not any(tablespaces.iterdir()),"F2B_TABLESPACE_EXTERNAL")
        result.append((st.st_dev,st.st_ino))
    require(result[0]!=result[1] and result[0][0]==result[1][0],
            "F2B_PGDATA_ALIAS_OR_DEVICE")
    return tuple(result)


def manifest(root):
    """Stable hash of relative entries, metadata and bytes, no data in output.
    Refuse links, special files and cross-device trees. Does not replace E6
    receipt validation or prove protection against a concurrent host root.
    """
    root=root.resolve(strict=True)
    base=root.lstat()
    require(stat.S_ISDIR(base.st_mode),"F2B_MANIFEST_ROOT")
    h=hashlib.sha256()
    count=0
    for p in [root,*sorted(root.rglob("*"),key=lambda x:x.as_posix())]:
        st=p.lstat()
        require(st.st_dev==base.st_dev and
                (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode)),
                "F2B_MANIFEST_SPECIAL")
        row=[str(p.relative_to(root)),st.st_mode,st.st_uid,st.st_gid,st.st_size if p.is_file() else 0]
        if stat.S_ISREG(st.st_mode):
            require(st.st_nlink==1,"F2B_MANIFEST_HARDLINK")
            fd=os.open(p,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
            with os.fdopen(fd,"rb") as f:
                opened=os.fstat(f.fileno())
                require((opened.st_dev,opened.st_ino,opened.st_size)==
                        (st.st_dev,st.st_ino,st.st_size),"F2B_MANIFEST_RACE")
                digest=hashlib.sha256()
                for block in iter(lambda:f.read(1024*1024),b""):
                    digest.update(block)
                final=os.fstat(f.fileno())
                require((final.st_size,final.st_mtime_ns,final.st_ctime_ns)==
                        (st.st_size,st.st_mtime_ns,st.st_ctime_ns),"F2B_MANIFEST_RACE")
                row.append(digest.hexdigest())
        h.update((json.dumps(row,ensure_ascii=True,separators=(",",":"))+"\n").encode())
        count+=1
    return count,h.hexdigest()


def protected_context(ca):
    require(ca.is_file() and not ca.is_symlink(),"F2B_CA_FILE")
    ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version=ssl.TLSVersion.TLSv1_2
    ctx.load_verify_locations(cafile=str(ca))
    require(ctx.check_hostname and ctx.verify_mode==ssl.CERT_REQUIRED,"F2B_CA_POLICY")
    return ctx


async def probe(target, ca, *, ci, negatives):
    """One explicit metadata-only read transaction, separate from HTTP health.
    Negative DDL is permitted solely on the disposable CI database.
    """
    import asyncpg
    require(ci and target.database==CI_DB and
            os.environ.get("GITHUB_ACTIONS")=="true","F2B_PROBE_CI_ONLY")
    ctx=protected_context(ca)
    async def connect(password=target.password, tls=ctx):
        return await asyncpg.connect(user=target.role,password=password,
            host="127.0.0.1",port=PORT,database=target.database,
            ssl=tls,timeout=5,command_timeout=5)
    conn=await connect()
    try:
        async with conn.transaction(readonly=True):
            row=await conn.fetchrow("""
                SELECT current_user AS role, session_user AS login,
                current_database() AS db, current_setting('transaction_read_only') AS ro,
                current_setting('default_transaction_read_only') AS default_ro,
                current_setting('server_version_num')::int AS ver,
                s.ssl, s.version AS tls, r.rolsuper, r.rolbypassrls,
                r.rolcreaterole, r.rolcreatedb, r.rolreplication
                FROM pg_stat_ssl s JOIN pg_roles r ON r.rolname=current_user
                WHERE s.pid=pg_backend_pid()
            """)
            require(row is not None and row["role"]==row["login"]==target.role
                    and row["db"]==target.database and row["ro"]==row["default_ro"]=="on"
                    and 180000<=row["ver"]<190000 and row["ssl"] is True
                    and row["tls"] in ("TLSv1.2","TLSv1.3")
                    and not any(row[k] for k in ("rolsuper","rolbypassrls","rolcreaterole",
                                                  "rolcreatedb","rolreplication")),
                    "F2B_PG_METADATA")
        if negatives:
            try:
                async with conn.transaction(readonly=True):
                    await conn.execute("CREATE TABLE public.f2b_forbidden_ci(id integer)")
            except asyncpg.ReadOnlySQLTransactionError:
                pass
            else:
                raise Blocked("F2B_DDL_NOT_DENIED")
    finally:
        await conn.close(timeout=5)
    if negatives:
        for bad_password,bad_tls,allowed in (
                ("wrong-synthetic-password",ctx,(asyncpg.InvalidPasswordError,)),
                (target.password,False,(asyncpg.InvalidAuthorizationSpecificationError,)),
                (target.password,ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT),(ssl.SSLError,))):
            try:
                unexpected=await connect(bad_password,bad_tls)
            except allowed:
                continue
            else:
                await unexpected.close(timeout=5)
                raise Blocked("F2B_NEGATIVE_CONNECTION_ACCEPTED")


def integrated_mount_scope(original):
    """No Oracle path or arbitrary host mount accepted by the CI extension."""
    require(original.is_absolute() and original.name == "original"
            and original.parent.parent == Path("/tmp")
            and re.fullmatch(r"frfinance-f2b-integrated-ci-[A-Za-z0-9]{8}",
                             original.parent.name) is not None,
            "F2B_INTEGRATED_FIXTURE_SCOPE")
    require(original.resolve(strict=True) == original, "F2B_INTEGRATED_FIXTURE_LINK")


def verify_integrated_mount(original):
    # Local import avoids a dependency cycle at module import time.
    from frfinance_m18_15_f2b_mount_rollback import protected_mount
    integrated_mount_scope(original)
    protected_mount(Path("/proc/self/mountinfo").read_text(), original)


def run(binary,ca,parent,original=None):
    namespace_guard(parent)
    require(os.environ.get("GITHUB_ACTIONS")=="true","F2B_CI_ONLY")
    with socket.socket() as sock:
        sock.settimeout(1)
        require(sock.connect_ex(("192.0.2.1",443))!=0,"F2B_EGRESS")
    if original is not None:
        verify_integrated_mount(original)
    values={r:f"postgresql://{r}:ci-only-password-{i}-not-secret@127.0.0.1:5433/{CI_DB}?sslmode=verify-full"
            for i,r in enumerate(ROLES)}
    resolved=targets(values,ci=True)
    def checked(stage):
        for t in resolved:
            asyncio.run(probe(t,ca,ci=True,negatives=(stage=="before")))
        print("F2B_TLS_READONLY_3_OF_3_"+stage.upper()+"=PASS",flush=True)
        if stage=="before":
            print("F2B_PG_NEGATIVES=12_OF_12_PASS",flush=True)
    with tempfile.TemporaryDirectory(prefix="frfinance-f2b-ci-") as tmp:
        trial(binary,Path(tmp),database_url=resolved[0].dsn(),readonly_probe=checked)
    if original is not None:
        verify_integrated_mount(original)
        print("F2B_INTEGRATED_ASGI_ORIGINAL_MOUNT=PASS_BEFORE_AFTER",flush=True)
    print("F2B_DISPOSABLE_TRANSPORT=PASS",flush=True)
    print("ORACLE_OPERATIONAL_F2B=NOT_EXECUTED PRODUCTION=BLOCKED",flush=True)


if __name__=="__main__":
    try:
        require((len(sys.argv)==5 and sys.argv[1]=="--ci") or
                (len(sys.argv)==6 and sys.argv[1]=="--ci-protected"),
                "F2B_NO_ORACLE_START_MODE")
        original = Path(sys.argv[5]) if len(sys.argv)==6 else None
        run(Path(sys.argv[2]).resolve(strict=True),Path(sys.argv[3]),sys.argv[4],original)
    except BaseException as exc:
        print("F2B_BLOCKED="+type(exc).__name__,flush=True)
        if isinstance(exc,Blocked):
            print("F2B_REASON="+str(exc),flush=True)
        sys.exit(1)
