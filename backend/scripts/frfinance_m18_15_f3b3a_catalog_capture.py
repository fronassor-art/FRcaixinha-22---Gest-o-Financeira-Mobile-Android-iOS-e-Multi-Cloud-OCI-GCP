#!/usr/bin/env python3
"""F3B3A: catalog-only capture. No application rows or authority change.

CI mode uses the existing disposable F2B database. Operational mode must be
separately approved by the operator in chat, then explicitly confirmed on the
local tty, after CI and exact SHA source sync. The local confirmation is a
safety interlock, not a substitute for approval or an application release gate.
"""
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import resource
import secrets
import stat
import subprocess
import sys
from datetime import datetime, timezone

sys.path.insert(0, str(Path(__file__).resolve().parent))
from frfinance_m18_15_f3b2_semantic_review import CATALOG as OLD_CATALOG, unique

CATALOG = dict(OLD_CATALOG)
CATALOG.update({
    "default_acl": """SELECT jsonb_build_array(pg_get_userbyid(d.defaclrole),
        CASE WHEN d.defaclnamespace=0 THEN 'GLOBAL' ELSE n.nspname::text END,d.defaclobjtype,
        CASE WHEN a.grantee=0 THEN 'PUBLIC' ELSE pg_get_userbyid(a.grantee)::text END,
        pg_get_userbyid(a.grantor),a.privilege_type,a.is_grantable) obj
        FROM pg_default_acl d LEFT JOIN pg_namespace n ON n.oid=d.defaclnamespace
        CROSS JOIN LATERAL aclexplode(d.defaclacl) a
        WHERE d.defaclnamespace=0 OR n.nspname='public'""",
    "extensions": """SELECT jsonb_build_array(e.extname,e.extversion,n.nspname,
        pg_get_userbyid(e.extowner),e.extrelocatable) obj
        FROM pg_extension e JOIN pg_namespace n ON n.oid=e.extnamespace""",
    "public_types": """SELECT jsonb_build_array(t.typname,t.typtype,t.typcategory,
        pg_get_userbyid(t.typowner),t.typnotnull,format_type(t.typbasetype,t.typtypmod),
        t.typdefault,ARRAY(SELECT e.enumlabel FROM pg_enum e
          WHERE e.enumtypid=t.oid ORDER BY e.enumsortorder)) obj
        FROM pg_type t JOIN pg_namespace n ON n.oid=t.typnamespace
        WHERE n.nspname='public'""",
    "user_schemas": """SELECT jsonb_build_array(n.nspname,pg_get_userbyid(n.nspowner)) obj
        FROM pg_namespace n WHERE n.nspname NOT IN ('information_schema','pg_catalog')
        AND n.nspname !~ '^pg_'""",
})
PREFIX = Path("/data/data/com.termux/files/usr")
HOME = Path("/data/data/com.termux/files/home")
ROOT = HOME / "fr-finance"
BRANCH = "atualizacao-ai-studio-9b46a63187"
REPO = "fronassor-art/FRcaixinha-22---Gest-o-Financeira-Mobile-Android-iOS-e-Multi-Cloud-OCI-GCP"
REMOTES = {p+REPO+s for p in ("https://github.com/","git@github.com:") for s in ("",".git")}
AUTH = "AUTORIZO_F3B3A_CATALOGO_READONLY"
BASE_FILE = "backend/scripts/frfinance_m18_15_f3b2_semantic_review.py"
THIS_FILE = "backend/scripts/frfinance_m18_15_f3b3a_catalog_capture.py"
CONTEXT_KEYS = {"section","name","tables","rls_tables","forced_rls_tables","technical_roles",
                "unsupported_relations","other_user_schemas","wal_level","archive_mode",
                "archive_configured"}
MAX_REPORT = 128 * 1024

class Blocked(RuntimeError): pass

def req(ok, reason):
    if not ok: raise Blocked(reason)

def sql(mode):
    req(mode in ("ci","termux"), "SQL_MODE")
    identity = (
        "current_database()='frfinance_f2b_ci' AND current_user='postgres' "
        "AND session_user='postgres' AND inet_server_addr() IS NULL"
        if mode=="ci" else
        "current_database()='frcaixinha_aistudio_dev' AND current_user='frc_ai_owner' "
        "AND session_user='frc_ai_owner' AND inet_server_addr()=inet '127.0.0.1' "
        "AND inet_server_port()=5433 AND current_setting('data_directory')="
        "'/data/data/com.termux/files/usr/var/lib/frcaixinha_aistudio_pg18'"
    )
    statements=[r"""\set ON_ERROR_STOP on
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL search_path = pg_catalog;
SET LOCAL statement_timeout = '10s';
SET LOCAL lock_timeout = '2s';
SET LOCAL TIME ZONE 'UTC';
SET LOCAL DateStyle = 'ISO, YMD';
SET LOCAL IntervalStyle = 'iso_8601';
SET LOCAL extra_float_digits = 3;
SET LOCAL bytea_output = 'hex';
SET LOCAL row_security = on;
SELECT ("""+identity+r""")
    AND current_setting('port')='5433'
    AND current_setting('server_version_num')::int BETWEEN 180000 AND 189999
    AND current_setting('transaction_read_only')='on'
    AND current_setting('transaction_isolation')='repeatable read'
    AND current_setting('row_security')='on'
    AND NOT pg_is_in_recovery() AS scope_ok \gset
\if :scope_ok
\else
SELECT 1/0;
\endif
SELECT (count(*)=3 AND coalesce(bool_and(rolcanlogin AND NOT rolsuper
    AND NOT rolbypassrls AND NOT rolcreatedb AND NOT rolcreaterole
    AND NOT rolreplication),false)) AS roles_ok
FROM pg_roles WHERE rolname IN ('frc_ai_app','frc_ai_auth','frc_ai_verifier') \gset
\if :roles_ok
\else
SELECT 1/0;
\endif
SELECT jsonb_build_object('section','context','name','f3b3a_catalog_v1',
    'tables',count(*) FILTER (WHERE c.relkind IN ('r','p')),
    'rls_tables',count(*) FILTER (WHERE c.relkind IN ('r','p') AND c.relrowsecurity),
    'forced_rls_tables',count(*) FILTER (WHERE c.relkind IN ('r','p') AND c.relforcerowsecurity),
    'technical_roles',3,
    'unsupported_relations',count(*) FILTER (WHERE c.relkind IN ('p','f','m') OR c.relispartition
        OR EXISTS (SELECT 1 FROM pg_inherits i WHERE i.inhrelid=c.oid OR i.inhparent=c.oid)),
    'other_user_schemas',(SELECT count(*) FROM pg_namespace
        WHERE nspname NOT IN ('public','information_schema','pg_catalog') AND nspname !~ '^pg_'),
    'wal_level',current_setting('wal_level'),
    'archive_mode',current_setting('archive_mode'),
    'archive_configured',coalesce(current_setting('archive_command',true),'')<>''
        OR coalesce(current_setting('archive_library',true),'')<>'')
FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public';"""]
    # Only reviewed catalog queries. Never read a user table, sequence state,
    # password catalog, or export function bodies, role config or command text.
    for name,query in CATALOG.items():
        statements.append("""SELECT jsonb_build_object('section','catalog','name','%s','count',count(*),
            'sha256',encode(sha256(convert_to(coalesce(jsonb_agg(obj ORDER BY obj::text COLLATE "C"),'[]'::jsonb)::text,'UTF8')),'hex'))
            FROM (%s) q;"""%(name,query))
    return "\n".join(statements+["ROLLBACK;"])+"\n"

def parse(raw):
    req(type(raw) is bytes and 0<len(raw)<=MAX_REPORT and raw.endswith(b"\n"),"REPORT_SIZE")
    context=None
    entries={}
    for line in raw.decode("utf-8","strict").splitlines():
        row=json.loads(line,object_pairs_hook=unique)
        req(type(row) is dict,"REPORT_OBJECT")
        if row.get("section")=="context":
            req(context is None and set(row)==CONTEXT_KEYS and row["name"]=="f3b3a_catalog_v1","CONTEXT")
            for k in ("tables","rls_tables","forced_rls_tables","technical_roles",
                      "unsupported_relations","other_user_schemas"):
                req(type(row[k]) is int and 0<=row[k]<=100000,"CONTEXT_COUNT")
            req(row["technical_roles"]==3 and row["forced_rls_tables"]<=row["rls_tables"]<=row["tables"]
                and row["wal_level"] in ("minimal","replica","logical")
                and row["archive_mode"] in ("off","on","always")
                and type(row["archive_configured"]) is bool,"CONTEXT_VALUE")
            context=row
        else:
            req(set(row)=={"section","name","count","sha256"} and row["section"]=="catalog"
                and type(row["name"]) is str and row["name"] in CATALOG and row["name"] not in entries,
                "CATALOG_SCOPE")
            req(type(row["count"]) is int and 0<=row["count"]<=100000
                and type(row["sha256"]) is str and re.fullmatch("[0-9a-f]{64}",row["sha256"]),"CATALOG_VALUE")
            entries[row["name"]]=(row["count"],row["sha256"])
    req(context is not None and set(entries)==set(CATALOG),"REPORT_INCOMPLETE")
    return context,entries

def canonical(value):
    return json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=True).encode("ascii")

def protect(entries,key):
    req(type(key) is bytes and len(key)==32 and set(entries)==set(CATALOG),"HMAC_SCOPE")
    return {name:{"count":count,"hmac_sha256":hmac.new(key,
        b"FR_FINANCE_F3B3A_CATALOG_V1\0"+canonical([name,count,digest]),hashlib.sha256).hexdigest()}
        for name,(count,digest) in entries.items()}

def compare(left,right):
    _,a=parse(left);_,b=parse(right)
    key=b"\x18"*32 # CI fixtures only; production keys are random and local.
    p,q=protect(a,key),protect(b,key)
    return {name for name in CATALOG if not hmac.compare_digest(canonical(p[name]),canonical(q[name]))}

def preflight(head):
    req(re.fullmatch("[0-9a-f]{40}",head) is not None,"HEAD_FORMAT")
    req(os.environ.get("PREFIX")==str(PREFIX) and Path.home()==HOME
        and os.geteuid()!=0 and sys.stdin.isatty(),"NATIVE_TERMUX_TTY")
    req(ROOT.resolve(strict=True)==ROOT and Path.cwd()==ROOT,"PROJECT_DIRECTORY")
    env={"PATH":str(PREFIX/"bin"),"HOME":str(HOME),"LC_ALL":"C"}
    def git(*args):
        return subprocess.check_output([str(PREFIX/"bin/git"),"-C",str(ROOT),*args],
            env=env,stderr=subprocess.DEVNULL,timeout=15)
    req(git("rev-parse","HEAD").decode().strip()==head
        and git("branch","--show-current").decode().strip()==BRANCH
        and git("remote","get-url","origin").decode().strip() in REMOTES
        and not git("status","--porcelain","--untracked-files=no"),"SOURCE_BASELINE")
    for rel in (BASE_FILE,THIS_FILE):
        p=ROOT/rel
        req(p.resolve(strict=True)==p and p.is_file() and p.read_bytes()==git("show",head+":"+rel),"SOURCE_BLOB")

def private_dir(path,owner):
    req(path.is_absolute() and path.resolve(strict=True)==path,"RECEIPT_DIRECTORY")
    st=path.lstat()
    req(stat.S_ISDIR(st.st_mode) and st.st_uid==owner and not st.st_mode&0o077,"RECEIPT_CUSTODY")
    return st

def persist(path,record):
    owner=os.geteuid()
    before=private_dir(path,owner)
    fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        st=os.fstat(fd)
        req((st.st_dev,st.st_ino)==(before.st_dev,before.st_ino),"RECEIPT_DIRECTORY_DRIFT")
        name="F3B3A_catalog_"+secrets.token_hex(16)+".json"
        raw=canonical(record)+b"\n"
        f=os.open(name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=fd)
        with os.fdopen(f,"wb") as stream:
            stream.write(raw);stream.flush();os.fsync(stream.fileno())
            st=os.fstat(stream.fileno())
            req(stat.S_ISREG(st.st_mode) and st.st_uid==owner and stat.S_IMODE(st.st_mode)==0o600
                and st.st_nlink==1 and st.st_size==len(raw),"RECEIPT_FILE_CUSTODY")
        with os.fdopen(os.open(name,os.O_RDONLY|os.O_NOFOLLOW,dir_fd=fd),"rb") as stream:
            req(stream.read(len(raw)+1)==raw,"RECEIPT_READBACK")
        os.fsync(fd)
        req((path.lstat().st_dev,path.lstat().st_ino)==(before.st_dev,before.st_ino),"RECEIPT_DIRECTORY_DRIFT")
        return name
    finally:os.close(fd)

def capture(head):
    preflight(head)
    directory=HOME/".local/share/fr-finance/dev-backups"
    private_dir(directory,os.geteuid())
    print("F3B3A_SCOPE=CATALOG_ONLY_NO_APPLICATION_ROWS",flush=True)
    print("F3B3A_TARGET=TERMUX_PG18_ORIGINAL_5433",flush=True)
    req(input("Confirme a autorizacao especifica: "+AUTH+"\n").strip()==AUTH,"OPERATOR_CONFIRMATION")
    preflight(head)
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    os.umask(0o077)
    env={"HOME":str(HOME),"PATH":str(PREFIX/"bin"),"LC_ALL":"C",
         "PGPASSFILE":"/dev/null","PGCONNECT_TIMEOUT":"5",
         "PGOPTIONS":"-c default_transaction_read_only=on -c statement_timeout=10000 -c lock_timeout=2000"}
    print("F3B3A_PASSWORD=ENTER_LOCALLY_HIDDEN",flush=True)
    p=subprocess.run([str(PREFIX/"bin/psql"),"-X","-W","-qAt","-v","ON_ERROR_STOP=1",
        "-h","127.0.0.1","-p","5433","-U","frc_ai_owner","-d","frcaixinha_aistudio_dev","-f","-"],
        input=sql("termux").encode("utf-8"),stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
        env=env,timeout=180)
    req(p.returncode==0,"CATALOG_OR_CONNECTION")
    context,entries=parse(p.stdout)
    preflight(head)
    key=secrets.token_bytes(32)
    record={"schema":"FR_FINANCE_F3B3A_LOCAL_V1","head":head,
        "captured_utc":datetime.now(timezone.utc).isoformat(),
        "scope":"TERMUX_PG18_CATALOG_ONLY","comparison_key_hex":key.hex(),
        "catalog":protect(entries,key),"context":context,"authority":"TERMUX_UNCHANGED",
        "freshness":"NOT_ATTESTED","semantic_equivalence":"NOT_ATTESTED",
        "cutover":"NOT_AUTHORIZED","production":"BLOCKED"}
    name=persist(directory,record)
    print("F3B3A_DATABASE_IDENTITY=PASS")
    print("F3B3A_TECHNICAL_ROLES=3_OF_3_PASS")
    print("F3B3A_CATALOG_SECTIONS="+str(len(entries)))
    # No raw hashes, HMACs, key, catalog definitions or application data in chat.
    for k in ("tables","rls_tables","forced_rls_tables","unsupported_relations",
              "other_user_schemas","wal_level","archive_mode","archive_configured"):
        print("F3B3A_"+k.upper()+"="+str(context[k]).upper())
    print("F3B3A_PRIVATE_RECEIPT="+name)
    print("F3B3A_PRIVATE_RECEIPT_CUSTODY=0600_READBACK_PASS")
    print("F3B3A_RESULT=CATALOG_CAPTURE_PASS_REVIEW_REQUIRED")
    print("F3B3A_DB_CONNECTIONS=ONE_READONLY")
    print("F3B3A_DB_WRITES=NONE")
    print("F3B3A_APPLICATION_ROWS=NOT_READ")
    print("F3B3A_DATABASE_AUTHORITY=TERMUX_UNCHANGED")
    print("F3B3A_SEMANTIC_EQUIVALENCE=NOT_ATTESTED")
    print("F3B3A_CUTOVER=NOT_AUTHORIZED")
    print("F3B3A_PRODUCTION=BLOCKED")

def main(args):
    if args==["--review"]:
        print("F3B3A_CATALOG_SECTIONS="+str(len(CATALOG)))
        print("F3B3A_OPERATIONAL_AUTHORIZATION=SPECIFIC_REQUIRED")
        print("F3B3A_APPLICATION_ROWS=NOT_READ")
        print("F3B3A_CUTOVER=NOT_AUTHORIZED")
        print("F3B3A_PRODUCTION=BLOCKED")
    elif args==["--ci-sql"]:
        req(os.environ.get("GITHUB_ACTIONS")=="true","CI_ONLY")
        print(sql("ci"),end="")
    elif len(args)==4 and args[0]=="--ci-compare":
        req(os.environ.get("GITHUB_ACTIONS")=="true","CI_ONLY")
        def read(path):
            with Path(path).open("rb") as f:return f.read(MAX_REPORT+1)
        changed=compare(read(args[1]),read(args[2]))
        expected={"match":set(),"acl_policy":{"default_acl","policies"}}
        req(args[3] in expected and changed==expected[args[3]],"CI_EXPECTATION")
        print("F3B3A_CI_"+args[3].upper()+"=PASS")
    elif len(args)==3 and args[:2]==["--termux-readonly","--expected-head"]:
        capture(args[2])
    else:raise Blocked("MODE")
    return 0

if __name__=="__main__":
    try:rc=main(sys.argv[1:])
    except Exception as exc:
        print("F3B3A_BLOCKED="+type(exc).__name__)
        if isinstance(exc,Blocked) and re.fullmatch("[A-Z0-9_]{1,80}",str(exc)):
            print("F3B3A_REASON="+str(exc))
        print("F3B3A_PRODUCTION=BLOCKED")
        rc=1
    sys.exit(rc)
