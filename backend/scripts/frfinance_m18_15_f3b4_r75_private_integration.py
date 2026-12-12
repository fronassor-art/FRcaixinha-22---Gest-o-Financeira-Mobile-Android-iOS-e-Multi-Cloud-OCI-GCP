#!/usr/bin/env python3
"""R75: private real application pool/ASGI rehearsal on restored E6.

The restored PGDATA is a read-only lower layer; only transient overlay
pages may change. No business queries, real login, HTTP listener, migration,
cutover, service unit changes or production authority. Existing SSH only.
"""
import asyncio
import contextlib
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import platform
import pwd
import re
import resource
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import types

SELF="frfinance_m18_15_f3b4_r75_private_integration.py"
R74="frfinance_m18_15_f3b4_r74_persistent_delivery.py"
R74_PIN="d75961ca84f6809f8081e368e5c0772406624619"
RESTORE_HEAD="599a476e151eff6963c833e251e6c0caf5ba18bd"
ROOT=Path("/data/data/com.termux/files/home/fr-finance")
PREFIX=ROOT.parent.parent/"usr"
LOCK=Path("/run/frfinance-f3b3b-f3b4-lock")
INTENT=Path("/root/FR_FINANCE_M18_15_F3B4_R73_PERSISTENT_INTENT.jsonl")
DEBIAN="/root/.venvs/oci-cli/bin/python"
APPROVAL="AUTORIZO_R75_INTEGRACAO_PRIVADA_E6_SEM_ESCRITA_PERSISTENTE"
WINDOW="AUTORIZO_JANELA_COOPERATIVA_E6_SEM_STARTS_EXTERNOS"
REVIEW_APPROVAL="AUTORIZO_R75_4_INTEGRACAO_PRIVADA_HOST_REVISADO"
# Evidence supplied by the operator, not an automatic authorization.
REVIEW={"version":1,"operation":"PRIVATE_E6_OVERLAY_ONLY",
    "restore_plan_sha256":"90ca823d395928b9cf4f9359698cb8e949207d1f5654f2048e192d862b583339",
    "restore_receipt_sha256":"bdfc6eeaf515640ea1f73a58e2a6782c07386bbaf869222fccb33c168beec766",
    "historical_host_sha256":"d873d9ea5a7056467b68a00aab7d50175de0ab3e0b1de776efddb8f203a461ea",
    "observed_host_sha256":"7105c3030df0163f4cdab5c0e5e806de3313f9d40a4a539d60f494fa26f9fd4b",
    "dpkg_status_sha256":"1a3e8c586206f494bdeaf5e241fea3592212c586bf60f3fcde0a9bcc262ef71a",
    "review_utc":"2026-12-08T12:37:17Z","compatibility":"OPERATOR_REVIEW_PASS",
    "authority":"TERMUX_UNCHANGED","production":"BLOCKED"}
PHASES=("INTENT","STARTING","TRANSACTION","VERIFIED","STOPPING","OFFLINE_VERIFIED","COMPLETE")
MARKERS=("R75_ROLE_TLS_BEFORE=3_OF_3_PASS","R75_APPLICATION_POOL=2_PHYSICAL_AND_REUSE_PASS",
         "R75_ASGI_HEALTH=PASS","R75_ROLE_TLS_AFTER=3_OF_3_PASS","R75_POOL_CLOSED=PASS")
NAMESPACE_MARKER="R75_OVERLAY_STOP_AND_LOWER_PRESERVED=PASS"
ENV={"PATH":"/usr/sbin:/usr/bin:/sbin:/bin","LC_ALL":"C"}

class Blocked(RuntimeError):pass
def req(ok,reason):
    if not ok:raise Blocked(reason)
# R75.5: fixed stage vocabulary only. Never serialize arbitrary exceptions,
# subprocess stderr, database messages, DSNs, or application output.
WORKER_STAGES=("WORKER_IMPORT","WORKER_IDENTITY","WORKER_INPUT","WORKER_CONFIG",
    "WORKER_APP_IMPORT","WORKER_LIFESPAN","WORKER_TLS_BEFORE","WORKER_POOL_OPEN",
    "WORKER_POOL_PHYSICAL","WORKER_POOL_REUSE","WORKER_POOL_CLOSE","WORKER_ASGI_HEALTH",
    "WORKER_TLS_AFTER")
NS_STAGES=("NS_IMPORT","NS_IDENTITY","NS_NETWORK","NS_PRE_MOUNT","NS_OVERLAY",
    "NS_SOURCE_BEFORE","NS_PG_CONFIG","NS_RUNTIME","NS_PG_START","NS_WORKER_EXEC",
    "NS_PG_STOP","NS_PG_STOP_AFTER_FAILURE","NS_LOWER_PRESERVATION","NS_LISTENERS",
    "NS_LOWER_MANIFEST","NS_ORIGINAL_MANIFEST","NS_MOUNT_BEFORE","NS_MOUNT_AFTER",
    "NS_SOURCE_AFTER")
WORKER_DIAGNOSTICS=frozenset("R75_DIAG_"+v for v in WORKER_STAGES)
NS_DIAGNOSTICS=frozenset("R75_DIAG_"+v for v in NS_STAGES)
DIAGNOSTICS=WORKER_DIAGNOSTICS|NS_DIAGNOSTICS
PG_SETTING_DIAGNOSTICS=frozenset("R75_DIAG_NS_PG_SETTING_"+v.upper() for v in (
    "data_directory","config_file","hba_file","ssl","ssl_cert_file","ssl_key_file",
    "ssl_ca_file","port","listen_addresses","unix_socket_directories","external_pid_file",
    "logging_collector","log_destination","default_transaction_read_only","archive_mode",
    "archive_command","restore_command","primary_conninfo","primary_slot_name",
    "shared_preload_libraries","session_preload_libraries","local_preload_libraries",
    "ssl_passphrase_command","autovacuum","max_worker_processes","max_parallel_workers",
    "max_logical_replication_workers","max_wal_senders","archive_library",
    "ssl_passphrase_command_supports_reload"))
DIAGNOSTICS=DIAGNOSTICS|PG_SETTING_DIAGNOSTICS

class Diagnostic(Blocked):
    def __init__(self,code):
        req(code in DIAGNOSTICS,"R75_DIAGNOSTIC_SCOPE")
        super().__init__(code)

@contextlib.contextmanager
def diagnose(stage):
    code="R75_DIAG_"+stage
    req(code in DIAGNOSTICS,"R75_DIAGNOSTIC_SCOPE")
    try:
        yield
    except Diagnostic:
        raise
    except Exception:
        raise Diagnostic(code) from None

def check_child(rc,raw,markers,allowed,fallback):
    req(len(raw)<=256*1024,"R75_CHILD_OUTPUT_LIMIT")
    lines=raw.decode("ascii",errors="replace").splitlines()
    # A child error can only narrow a failure; it can never authorize success.
    # Reject ambiguous, repeated, out-of-scope and unrecognized diagnostics.
    candidates=[line for line in lines if line.startswith("R75_DIAG_")]
    if rc!=0 and len(candidates)==1 and candidates[0] in allowed:
        raise Diagnostic(candidates[0])
    req(rc==0 and not candidates and all(lines.count(m)==1 for m in markers),fallback)

def emit_child_diagnostic(exc,mode):
    allowed=(WORKER_DIAGNOSTICS if mode=="--worker" else
        DIAGNOSTICS if mode=="--namespace" else frozenset())
    if isinstance(exc,Diagnostic) and str(exc) in allowed:
        print(str(exc),flush=True)

def canonical(v):return json.dumps(v,sort_keys=True,separators=(",",":"),ensure_ascii=True,allow_nan=False).encode("ascii")
def sha(v):return hashlib.sha256(v).hexdigest()
def blob(v):return hashlib.sha1(("blob %d\0"%len(v)).encode()+v).hexdigest()
def pin(v,n=64):return type(v) is str and re.fullmatch("[0-9a-f]{%d}"%n,v) is not None and v!="0"*n
def parse(raw,limit=16384):
    req(type(raw) is bytes and 0<len(raw)<=limit,"R75_JSON_LIMIT")
    def unique(pairs):
        out={}
        for k,v in pairs:
            req(k not in out,"R75_DUPLICATE");out[k]=v
        return out
    obj=json.loads(raw,object_pairs_hook=unique)
    req(canonical(obj)==raw,"R75_CANONICAL")
    return obj

def evidence(plan,receipt,approved,review=None):
    req(pin(approved) and type(plan) is dict and sha(canonical(plan))==approved,"R75_PLAN_PIN")
    req(set(plan)=={"version","review_sha256","source_head","executor_sha256","host",
        "operation","authority","cutover","production"} and type(plan["version"]) is int and plan["version"]==1
        and plan["source_head"]==RESTORE_HEAD and pin(plan["review_sha256"]) and pin(plan["executor_sha256"])
        and plan["operation"]=="RESTORE_EXISTING_E6_ONLY" and plan["authority"]=="TERMUX_UNCHANGED"
        and plan["cutover"]=="NOT_AUTHORIZED" and plan["production"]=="BLOCKED","R75_PLAN_SCOPE")
    h=plan["host"]
    hashes={"original_manifest","candidate_manifest","source_manifest","journal_sha256","host_sha256","rollback_cipher_sha256"}
    states={"target_start_exclusion":"COOPERATIVE_WINDOW_ATTESTED","capacity":"REMEASURED_PASS",
        "source_freshness":"RECHECKED_NOT_FREEZE","physical_backup_verified":"EXACT_CANDIDATE_MATCH"}
    req(type(h) is dict and set(h)==hashes|set(states) and all(pin(h[k]) for k in hashes)
        and all(h[k]==v for k,v in states.items()) and h["original_manifest"]!=h["candidate_manifest"],"R75_HOST_PLAN")
    req(type(receipt) is dict and set(receipt)=={"authority","candidate_entries","candidate_manifest","nonce",
        "original","plan_sha256","production","result","source"}
        and receipt["authority"]=="TERMUX_UNCHANGED" and receipt["plan_sha256"]==approved
        and receipt["production"]=="BLOCKED" and receipt["result"]=="PERSISTENT_CANDIDATE_VERIFIED_NOT_PROMOTED"
        and receipt["original"]=="UNCHANGED" and receipt["source"]=="TERMUX_RECHECKED_NOT_FREEZE"
        and type(receipt["candidate_entries"]) is int and receipt["candidate_entries"]>0
        and pin(receipt["candidate_manifest"]) and pin(receipt["nonce"])
        and receipt["candidate_manifest"] not in (h["original_manifest"],h["candidate_manifest"]),"R75_RESTORE_RECEIPT")
    ev={"plan":plan,"receipt":receipt,"approved":approved}
    if review is not None:
        req(type(review) is dict and canonical(review)==canonical(REVIEW)
            and approved==review["restore_plan_sha256"]
            and sha(canonical(receipt))==review["restore_receipt_sha256"]
            and h["host_sha256"]==review["historical_host_sha256"],"R75_REVIEW_BINDING")
        ev["review"]=dict(review)
    return ev

def approval_token(ev):
    if "review" in ev:
        return REVIEW_APPROVAL+":"+ev["approved"]+":"+sha(canonical(ev["review"]))
    return APPROVAL+":"+ev["approved"]

def require_reviewed_host(review,observed,package):
    req(type(review) is dict and canonical(review)==canonical(REVIEW)
        and pin(observed) and observed==review["observed_host_sha256"]
        and pin(package) and package==review["dpkg_status_sha256"],
        "R75_REVIEW_OBSERVATION")

def journal_bytes(approved):
    req(pin(approved),"R75_PLAN_PIN")
    return b"".join(canonical({"plan":approved,"phase":p})+b"\n" for p in PHASES)
def completed_journal(path,approved,*,uid=0):
    st=path.lstat()
    req(path.resolve(strict=True)==path and stat.S_ISREG(st.st_mode) and st.st_uid==uid
        and stat.S_IMODE(st.st_mode)==0o600 and st.st_nlink==1 and st.st_size<=4096,"R75_INTENT_CUSTODY")
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as f:
        opened=os.fstat(f.fileno());raw=f.read(4097);after=os.fstat(f.fileno())
    req((st.st_dev,st.st_ino,st.st_size,st.st_ctime_ns)==
        (opened.st_dev,opened.st_ino,opened.st_size,opened.st_ctime_ns)==
        (after.st_dev,after.st_ino,after.st_size,after.st_ctime_ns)
        and raw==journal_bytes(approved),"R75_INTENT_NOT_COMPLETE")
    return sha(raw)

def load_r74(raw):
    req(blob(raw)==R74_PIN,"R75_R74_CODE_PIN")
    mod=types.ModuleType("verified_r74");mod.__file__=R74
    exec(compile(raw,R74,"exec"),mod.__dict__)
    return mod

def pack(r74,head,files,raw74,ev,code_pin,token,window):
    ev=evidence(ev["plan"],ev["receipt"],ev["approved"],ev.get("review"))
    req(pin(head,40) and pin(code_pin) and token==approval_token(ev) and window==WINDOW,"R75_APPROVAL")
    req(blob(raw74)==R74_PIN,"R75_R74_CODE_PIN")
    r74.checked_files(files)
    return canonical({"head":head,"files":{n:r74.b64(v) for n,v in files.items()},
        "r74":r74.b64(raw74),"evidence":ev,"code_sha256":code_pin,"token":token,"window":window})
def unpack(raw,head,digest):
    req(pin(digest) and sha(raw)==digest,"R75_BUNDLE_PIN")
    obj=parse(raw,4*1024*1024)
    req(type(obj) is dict and set(obj)=={"head","files","r74","evidence","code_sha256","token","window"}
        and obj["head"]==head and type(obj["files"]) is dict,"R75_BUNDLE_SCOPE")
    import base64
    raw74=base64.b64decode(obj["r74"],validate=True)
    r74=load_r74(raw74)
    req(set(obj["files"])==set(r74.PINS),"R75_FILE_SCOPE")
    files=r74.checked_files({n:r74.unb64(v,256*1024) for n,v in obj["files"].items()})
    req(pack(r74,head,files,raw74,obj["evidence"],obj["code_sha256"],obj["token"],obj["window"])==raw,
        "R75_BUNDLE_CANONICAL")
    return r74,files,obj

def receipt_result(head,ev,code_pin,journal):
    result={"source_head":head,"executor_sha256":code_pin,"restore_plan_sha256":ev["approved"],
        "candidate_manifest":ev["receipt"]["candidate_manifest"],"candidate_entries":ev["receipt"]["candidate_entries"],
        "completed_intent_sha256":journal,"result":"PRIVATE_POOL_ASGI_VERIFIED_OVERLAY_DISCARDED",
        "authority":"TERMUX_UNCHANGED","production":"BLOCKED","persistent_db_writes":"NONE",
        "public_listener":"NONE","real_sessions":"NONE"}
    if "review" in ev:result["host_review_sha256"]=sha(canonical(ev["review"]))
    return result
def verify_result(raw,head,ev,code_pin):
    v=parse(raw)
    req(type(v) is dict and pin(v.get("completed_intent_sha256")) and
        v==receipt_result(head,ev,code_pin,sha(journal_bytes(ev["approved"]))),"R75_RESULT_BINDING")
    return v

def app_row(row):
    req(row is not None and row["role"]==row["login"]=="frc_ai_app"
        and row["db"]=="frcaixinha_aistudio_dev" and row["ro"]==row["default_ro"]=="on"
        and row["rls"]=="on" and row["ssl"] is True and row["tls"] in ("TLSv1.2","TLSv1.3")
        and type(row["pid"]) is int and row["pid"]>0 and 180000<=row["version"]<190000,"R75_POOL_METADATA")
    return row["pid"]
POOL_SQL="""SELECT current_user::text AS role,session_user::text AS login,current_database()::text AS db,
 current_setting('transaction_read_only') AS ro,current_setting('default_transaction_read_only') AS default_ro,
 current_setting('row_security') AS rls,ssl,version AS tls,pg_backend_pid() AS pid,
 current_setting('server_version_num')::int AS version FROM pg_catalog.pg_stat_ssl WHERE pid=pg_backend_pid()"""

async def actual_pool(database):
    with diagnose("WORKER_POOL_OPEN"):
        pool=await database.get_db_pool()
    async def query(conn):
        async with conn.transaction(readonly=True):
            return app_row(await conn.fetchrow(POOL_SQL))
    try:
        with diagnose("WORKER_POOL_PHYSICAL"):
            async with pool.acquire() as a,pool.acquire() as b:
                first=await asyncio.gather(query(a),query(b))
                req(len(set(first))==2,"R75_POOL_PHYSICAL_CONNECTIONS")
        with diagnose("WORKER_POOL_REUSE"):
            async with pool.acquire() as c:
                req(await query(c) in first,"R75_POOL_REUSE")
        print(MARKERS[1],flush=True)
    finally:
        with diagnose("WORKER_POOL_CLOSE"):
            await asyncio.wait_for(database.close_db_pool(),15)
    with diagnose("WORKER_POOL_CLOSE"):
        req(database._db_pool is None and database._db_pool_binding is None,"R75_POOL_CLOSE")
    print(MARKERS[4],flush=True)

async def probe_app(values,ca,home,package):
    import frfinance_m18_15_f2b_oracle_trial as r8
    import frfinance_m18_15_f2_fastapi_transport_ci as f2
    with diagnose("WORKER_CONFIG"):
        resolved=r8.targets(values,ci=False)
        os.environ.clear()
        os.environ.update(f2.OFF,PATH="/usr/bin:/bin",LC_ALL="C",HOME=str(home),
            TMPDIR=str(home),PGSSLROOTCERT=str(ca),FR_FINANCE_PIX_REAL="0",
            FR_FINANCE_REAL_USER_ACTIVATION="0",FR_FINANCE_REAL_MAIL="0")
        os.environ.update(DATABASE_URL=resolved[0].dsn())
        # Explicit named DSNs; never enable the synthetic authentication exception.
        for t in resolved:
            if t.role=="frc_ai_auth":os.environ["AUTH_DATABASE_URL"]=t.dsn()
            if t.role=="frc_ai_verifier":os.environ["AUTH_VERIFIER_DATABASE_URL"]=t.dsn()
        os.chdir(home);f2.protected_app_namespace(package)
    with diagnose("WORKER_APP_IMPORT"):
        import asyncpg,httpx
        from app.main import app
        from app.config import settings
        from app import database
        from app.runtime_role_boundary import scope,verify
        req(settings.DATABASE_URL==resolved[0].dsn() and not settings.SECRET_KEY
            and not settings.is_email_provider_configured,"R75_RUNTIME_CONFIG")
    async def roles(stage):
        for t in resolved:
            params=scope(t.dsn(),t.role,os.environ)
            conn=await asyncpg.connect(user=t.role,password=t.password,host="127.0.0.1",port=5433,
                database=t.database,ssl=r8.protected_context(ca),timeout=5,command_timeout=5)
            try:
                async with conn.transaction(readonly=True):
                    await verify(conn,params)
                    row=await conn.fetchrow("SELECT current_setting('transaction_read_only') AS ro, current_setting('default_transaction_read_only') AS defro, ssl FROM pg_catalog.pg_stat_ssl WHERE pid=pg_backend_pid()")
                    req(row is not None and row["ro"]==row["defro"]=="on" and row["ssl"] is True,"R75_ROLE_TLS")
            finally:await conn.close(timeout=5)
        print(MARKERS[0 if stage=="before" else 3],flush=True)
    with diagnose("WORKER_LIFESPAN"):
        async with app.router.lifespan_context(app):
            with diagnose("WORKER_TLS_BEFORE"):
                await roles("before")
            await actual_pool(database)
            with diagnose("WORKER_ASGI_HEALTH"):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://private.invalid",
                    timeout=10,trust_env=False) as client:
                    response=await client.get("/api/health")
                    req(response.status_code==200 and response.json()=={
                        "status":"ONLINE","app":"FR Finance","framework":"FastAPI (Python)",
                        "database_backend":"PostgreSQL com Row-Level Security (RLS)",
                        "database_configured":True,"environment":"sandbox-development"},"R75_HEALTH")
                    # No synthetic or real session; no readiness bypass, no business route.
                    print(MARKERS[2],flush=True)
            with diagnose("WORKER_TLS_AFTER"):
                await roles("after")

def worker(work,parent_net):
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    import frfinance_m18_15_f2b_oracle_trial as r8
    with diagnose("WORKER_IDENTITY"):
        req(os.geteuid()==997 and os.getegid()==987 and not os.getgroups()
            and sys.flags.isolated and sys.flags.no_site and sys.dont_write_bytecode
            and os.readlink("/proc/self/ns/net")!=parent_net,"R75_WORKER_ID")
        status=Path("/proc/self/status").read_text()
        req(all(re.search(r"^"+k+r":\s+0+$",status,re.M) for k in ("CapEff","CapPrm","CapBnd"))
            and re.search(r"^NoNewPrivs:\s+1$",status,re.M),"R75_WORKER_CAPS")
        req(Path(__file__).resolve().parent==work/"code" and not os.access(work,os.W_OK),"R75_WORKER_PATH")
    with diagnose("WORKER_INPUT"):
        sys.path.insert(0,str(r8.SITE))
        values=parse(sys.stdin.buffer.read(32769),32768)
    with diagnose("WORKER_IMPORT"):
        asyncio.run(probe_app(values,work/"pg-ca.crt",work/"asgi",r8.BASE/"backend/app"))

def pg_args(r8):
    settings=dict(r8.PG_SETTINGS)
    settings.update(autovacuum="off",max_worker_processes="0",max_parallel_workers="0",
        max_logical_replication_workers="0",max_wal_senders="0",archive_library="",
        ssl_passphrase_command_supports_reload="off")
    req(settings["data_directory"]==str(r8.CANDIDATE) and settings["listen_addresses"]=="127.0.0.1"
        and settings["default_transaction_read_only"]=="on" and settings["archive_mode"]=="off"
        and settings["ssl"]=="on","R75_PG_CONFIG")
    return settings,[r8.r3.PG_BIN/"postgres","-D",r8.CANDIDATE,
        *[v for k,value in settings.items() for v in ("-c",k+"="+value)]]

def protected_topology(raw,original,candidate,lower):
    """Exactly the R8 private overlay topology, not an exception to leaf protection."""
    from frfinance_m18_15_f2b_mount_rollback import private_mounts,protected_mount
    parent=original.parent
    req(candidate.parent==parent and candidate!=original and parent not in lower.parents
        and lower!=parent,"R75_MOUNT_PATH_SCOPE")
    rows=private_mounts(raw)
    protected_mount(raw,original)
    protected_mount(raw,lower)
    parent_opts=[opts for path,opts,_ in rows if path==str(parent)]
    req(len(parent_opts)==1 and {"ro","nosuid","nodev","noexec"}<=parent_opts[0]
        and "rw" not in parent_opts[0],"R75_PARENT_READONLY")
    descendants=[path for path,_,_ in rows if path.startswith(str(parent)+"/")]
    # The two mounts created by mount_scope are mandatory and exhaustive.
    # This rejects duplicates, other siblings and nested mounts at either leaf.
    req(sorted(descendants)==sorted((str(original),str(candidate))),"R75_PARENT_CHILDREN")
    candidate_opts=[opts for path,opts,_ in rows if path==str(candidate)]
    req(len(candidate_opts)==1 and {"rw","nosuid","nodev","noexec"}<=candidate_opts[0]
        and "ro" not in candidate_opts[0],"R75_OVERLAY_FLAGS")
    # Paths are canonical fixed paths without mountinfo escape characters.
    # Capture exact records, including mount IDs, devices, roots, flags,
    # filesystem type and superblock options; compare across the rehearsal.
    scope={str(parent),str(original),str(candidate),str(lower)}
    records=[line for line in raw.splitlines() if line.split()[4] in scope]
    req(len(records)==4,"R75_MOUNT_RECORDS")
    overlay=[line for line in records if line.split()[4]==str(candidate)]
    req(len(overlay)==1 and overlay[0].split(" - ",1)[1].split()[0]=="overlay",
        "R75_OVERLAY_TYPE")
    # Exact backing layers must be the already-created temporary workspace.
    opts=set(overlay[0].split(" - ",1)[1].split()[2].split(","))
    req({"lowerdir="+str(lower),"upperdir="+str(lower.parent/"upper"),
        "workdir="+str(lower.parent/"overlay-work")}<=opts,"R75_OVERLAY_BACKING")
    return tuple(sorted(records))

def namespace(work,parent_net,parent_mount,candidate_pin,original_pin):
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    import frfinance_m18_15_f2b_oracle_trial as r8
    import frfinance_m18_15_f3_deployment_trial as f3
    with diagnose("NS_IDENTITY"):
        req(os.geteuid()==0 and os.getpid()==1,"R75_NAMESPACE")
    with diagnose("NS_NETWORK"):
        r8.f1.command(["ip","link","set","lo","up"]);r8.f1.private_namespace(parent_net)
    with diagnose("NS_PRE_MOUNT"):
        req(r8.manifest(r8.ORIGINAL)[1]==original_pin and r8.manifest(r8.CANDIDATE)[1]==candidate_pin,"R75_PRE_MOUNT_DRIFT")
    with diagnose("NS_OVERLAY"):
        lower=r8.mount_scope(r8.ORIGINAL,r8.CANDIDATE,work,parent_mount,ci=False)
        baseline=r8.manifest(lower)
        req(baseline[1]==candidate_pin,"R75_LOWER_PIN")
    with diagnose("NS_MOUNT_BEFORE"):
        topology=protected_topology(Path("/proc/self/mountinfo").read_text(),
            r8.ORIGINAL,r8.CANDIDATE,lower)
    with diagnose("NS_SOURCE_BEFORE"):
        for path in (r8.BASE,r8.VENV,r8.r3.CONFIG.parent):
            r8.f1.command(["mount","--bind",path,path])
            r8.f1.command(["mount","-o","remount,bind,ro,nosuid,nodev",path])
        f3.verify_files(r8.BASE,f3.expected())
    with diagnose("NS_PG_CONFIG"):
        settings,args=pg_args(r8)
        for k,value in settings.items():
            stage="NS_PG_SETTING_"+k.upper()
            with diagnose(stage if "R75_DIAG_"+stage in PG_SETTING_DIAGNOSTICS else "NS_PG_CONFIG"):
                req(r8.f1.command(r8.unprivileged("postgres",*args,"-C",k),limit=15).strip()==value,"R75_PG_SETTING_"+k.upper())
    with diagnose("NS_RUNTIME"):
        _,selected=r8.runtime_values()
    with diagnose("NS_PG_START"):
        pg=subprocess.Popen(r8.unprivileged("postgres",*args),env=ENV,
            stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    primary_failed=False
    try:
        with diagnose("NS_PG_START"):
            deadline=time.monotonic()+35
            while True:
                req(pg.poll() is None and time.monotonic()<deadline,"R75_PG_START")
                p=subprocess.run([str(r8.r3.PG_BIN/"pg_isready"),"-h","127.0.0.1","-p","5433",
                    "-U","frc_ai_app","-d","frcaixinha_aistudio_dev"],env=ENV,stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=5)
                if p.returncode==0:break
                time.sleep(.25)
        with diagnose("NS_WORKER_EXEC"):
            child=subprocess.run(r8.unprivileged("frfinance",r8.VENV/"bin/python3","-I","-B","-S",
                work/"code"/SELF,"--worker",work,parent_net),input=canonical(selected),env=ENV,
                stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=150)
            check_child(child.returncode,child.stdout,MARKERS,WORKER_DIAGNOSTICS,"R75_WORKER_RESULT")
        for m in MARKERS:print(m,flush=True)
    except BaseException:
        primary_failed=True
        raise
    finally:
        with diagnose("NS_PG_STOP_AFTER_FAILURE" if primary_failed else "NS_PG_STOP"):
            if pg.poll() is None:
                pg.send_signal(signal.SIGINT)
                try:pg.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    pg.kill();pg.wait(timeout=5);raise Blocked("R75_PG_STOP_TIMEOUT")
            req(pg.returncode==0,"R75_PG_STOP")
    with diagnose("NS_LOWER_MANIFEST"):
        req(r8.manifest(lower)==baseline,"R75_LOWER_DRIFT")
    with diagnose("NS_ORIGINAL_MANIFEST"):
        req(r8.manifest(r8.ORIGINAL)[1]==original_pin,"R75_ORIGINAL_DRIFT")
    with diagnose("NS_MOUNT_AFTER"):
        req(protected_topology(Path("/proc/self/mountinfo").read_text(),
            r8.ORIGINAL,r8.CANDIDATE,lower)==topology,"R75_MOUNT_TOPOLOGY_DRIFT")
    with diagnose("NS_LISTENERS"):
        req(not r8.f1.command(["ss","-ltnH"]).strip() and not r8.f1.command(["ss","-lunH"]).strip(),"R75_LISTENER")
    with diagnose("NS_SOURCE_AFTER"):
        f3.verify_files(r8.BASE,f3.expected())
    print(NAMESPACE_MARKER,flush=True)

def historical_package_match(stable,host,runtime_pin,units,expected,previous):
    """Prove a historical aggregate with exactly one substituted digest.
    Diagnostic only: a match never authorizes the current host.
    """
    req(len(host)==4 and len(host[1])==11 and pin(expected),"R75_DPKG_SCOPE")
    req(stable["host"]==sha(canonical([*host,runtime_pin,units])),"R75_DPKG_OBSERVATION")
    current=sha(canonical(stable))
    if current==expected:return None
    for old in previous:
        if not pin(old) or old==host[1][0]:continue
        old_host=(host[0],(old,*host[1][1:]),host[2],host[3])
        prior={**stable,"host":sha(canonical([*old_host,runtime_pin,units]))}
        if sha(canonical(prior))==expected:return current
    return None

def historical_package_digests():
    """Bounded reads of Ubuntu's existing package status backups only."""
    import gzip
    import io
    limit=16*1024*1024
    paths=[Path("/var/lib/dpkg/status-old"),Path("/var/backups/dpkg.status.0")]
    paths.extend(Path("/var/backups/dpkg.status.%d.gz"%n) for n in range(1,8))
    for p in paths:
        try:
            if p.resolve(strict=True)!=p:continue
            fd=os.open(p,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
            with os.fdopen(fd,"rb") as f:
                st=os.fstat(f.fileno())
                if not stat.S_ISREG(st.st_mode) or st.st_uid!=0 or st.st_nlink!=1 or st.st_mode&0o022 or not 0<st.st_size<=limit:continue
                raw=f.read(limit+1);end=os.fstat(f.fileno())
            if len(raw)!=st.st_size or (st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns)!=(end.st_dev,end.st_ino,end.st_size,end.st_mtime_ns,end.st_ctime_ns):continue
            if p.suffix==".gz":
                with gzip.GzipFile(fileobj=io.BytesIO(raw)) as f:raw=f.read(limit+1)
            if 0<len(raw)<=limit:yield sha(raw)
        except (OSError,EOFError,ValueError,RuntimeError):continue

def require_restore_baseline(stable,candidate,h,receipt):
    # Preserve every original predicate. Report only names, never host data.
    checks=(("HOST",sha(canonical(stable))==h["host_sha256"]),
        ("SOURCE",stable["source"]==h["source_manifest"]),
        ("JOURNAL",stable["journal"]==h["journal_sha256"]),
        ("ORIGINAL",stable["original"][1]==h["original_manifest"]),
        ("CANDIDATE",candidate==(receipt["candidate_entries"],receipt["candidate_manifest"])))
    failed="_".join(name for name,ok in checks if not ok)
    req(not failed,"R75_BASELINE_"+failed)

def host_state(guard,files,ev):
    import frfinance_m18_15_f2b_oracle_trial as r8
    import frfinance_m18_15_f3d_source_install as source
    import frfinance_m18_15_f3d_r59_source_executor as r59
    import frfinance_m18_15_f3d_r27_supervisor as r27
    import frfinance_m18_15_f3_review as inventory
    import frfinance_m18_15_f3b3c_delivery as delivery
    from frfinance_m18_15_f2b_readonly_supervisor import directory_identity,manifest
    from frfinance_m18_15_f2b_mount_rollback import mount_rows
    guard.check();delivery.prior_absent(owned=LOCK)
    units=r59.maintenance(r8,inventory);r8.f1.vm_identity()
    host=r8.f1.host_snapshot()
    req(host[0]==r8.r3.FIREWALL_PIN and host[1][-1]==r8.r3.CONTROL_PIN,"R75_HOST_BASELINE")
    ids=directory_identity(r8.ORIGINAL,r8.CANDIDATE);r8.history_check(ids);r8.venv_check()
    runtime,_=r8.runtime_values();r8.tls_ca()
    tx=source.SourceTransaction(r8.BASE,r59.JOURNAL,*source.pins(),
        {rel:files[n] for n,(rel,_) in r59.PAYLOAD.items()},0,987,0)
    actual=r59.full_source(tx);req(actual==r27.new_delta(tx),"R75_SOURCE_NOT_INSTALLED")
    tx.read_journal()
    source_pin=sha(canonical([tx.binding,actual]));journal=sha(r8.regular(tx.journal))
    rows=mount_rows(Path("/proc/self/mountinfo").read_text())
    req(bool(rows) and not any(p==str(x) or p.startswith(str(x)+"/") for p,_,_ in rows
        for x in (r8.ORIGINAL,r8.CANDIDATE)),"R75_HOST_MOUNT")
    for p in (r8.ORIGINAL,r8.CANDIDATE):
        req(not any(os.path.lexists(p/n) for n in ("postmaster.pid","standby.signal","recovery.signal")),"R75_ONLINE_OR_RECOVERY")
    controls=[r8.r3.control_fields(r8.r3.pg_command("pg_controldata",p)) for p in (r8.ORIGINAL,r8.CANDIDATE)]
    req(controls[0]==controls[1],"R75_CLUSTER_ID")
    original=manifest(r8.ORIGINAL);candidate=manifest(r8.CANDIDATE)
    stable={"identity":ids,"original":original,"source":source_pin,"journal":journal,
        "system":controls[0],"host":sha(canonical([host[0],host[1],host[2],host[3],sha(runtime),units]))}
    h=ev["plan"]["host"];receipt=ev["receipt"]
    try:
        require_restore_baseline(stable,candidate,h,receipt)
    except Blocked as exc:
        if str(exc)!="R75_BASELINE_HOST":raise
        # Other four predicates already match. Do not accept or change a pin.
        completed_journal(INTENT,ev["approved"])
        observed=historical_package_match(stable,host,sha(runtime),units,
            h["host_sha256"],historical_package_digests())
        req(r59.maintenance(r8,inventory)==units and r8.f1.host_snapshot()==host,"R75_DPKG_DRIFT")
        guard.check()
        if not observed:raise Blocked("R75_BASELINE_HOST_DPKG_NOT_PROVEN") from None
        if "review" not in ev:raise Blocked("R75_DPKG_MATCH_"+observed.upper()) from None
        # A separate exact operator approval is required by pack/unpack.
        # Reproduce the old aggregate on every observation; do not change R74.
        require_reviewed_host(ev["review"],observed,host[1][0])
    else:
        req("review" not in ev,"R75_REVIEW_NOT_APPLICABLE")
    req(r59.maintenance(r8,inventory)==units and r8.f1.host_snapshot()==host,"R75_UNITS_DRIFT")
    r8.r3.pg_command("pg_checksums","--check","-D",r8.CANDIDATE,limit=180)
    guard.check()
    return stable,candidate,completed_journal(INTENT,ev["approved"])

def trial(guard,files,ev,stage,bootstrap):
    import frfinance_m18_15_f2b_oracle_trial as r8
    import frfinance_m18_15_f3b3c_delivery as delivery
    from frfinance_m18_15_f3b4_r69_persistent_review import footprint,capacity,ROLLBACK_PARENT
    from frfinance_m18_15_f2b_mount_rollback import mount_rows
    before=host_state(guard,files,ev)
    measured=footprint(r8.CANDIDATE);pg=os.statvfs(r8.CANDIDATE);back=os.statvfs(ROLLBACK_PARENT)
    req(capacity(measured,pg.f_bavail*pg.f_frsize,back.f_bavail*back.f_frsize,
        r8.CANDIDATE.stat().st_dev==ROLLBACK_PARENT.stat().st_dev)["capacity_scenario_fits"],"R75_CAPACITY")
    req((pwd.getpwnam("frfinance").pw_uid,pwd.getpwnam("frfinance").pw_gid)==(997,987),"R75_ACCOUNT")
    req(host_state(guard,files,ev)==before,"R75_BEFORE_DRIFT")
    work=Path(tempfile.mkdtemp(prefix="frfinance-f2b-r8-r75-",dir="/tmp"))
    try:
        work.chmod(0o711);code=work/"code";code.mkdir(mode=0o700);os.chown(code,0,987)
        needed=set(r8.WORKER_CODE)|{"frfinance_m18_15_f3_deployment_trial.py",
            "frfinance_m18_15_f3b3c_delivery.py","frfinance_m18_15_f2b_runtime_pins.json"}
        for n,raw in {**{n:files[n] for n in needed},SELF:bootstrap}.items():
            p=code/n
            with p.open("xb") as f:f.write(raw)
            os.chown(p,0,987);p.chmod(0o440);req(p.read_bytes()==raw,"R75_WORKER_STAGE")
        code.chmod(0o550)
        ca=work/"pg-ca.crt";ca.write_bytes(r8.tls_ca());ca.chmod(0o444)
        home=work/"asgi";home.mkdir(mode=0o700);os.chown(home,997,987)
        rc,raw=r8.launch_namespace(["unshare","--net","--mount","--pid","--fork","--kill-child=SIGKILL",
            "--mount-proc","--propagation","private","/usr/bin/python3","-I","-B","-S",str(code/SELF),
            "--namespace",str(work),os.readlink("/proc/self/ns/net"),os.readlink("/proc/self/ns/mnt"),
            ev["receipt"]["candidate_manifest"],ev["plan"]["host"]["original_manifest"]])
        check_child(rc,raw,(*MARKERS,NAMESPACE_MARKER),DIAGNOSTICS,"R75_PRIVATE_TRIAL")
    finally:
        rows=mount_rows(Path("/proc/self/mountinfo").read_text())
        req(bool(rows) and not any(p==str(work) or p.startswith(str(work)+"/") for p,_,_ in rows),"R75_WORK_MOUNT_LEAK")
        r8.f1.offline()
        req(work.resolve(strict=True)==work and work.parent==Path("/tmp") and work.name.startswith("frfinance-f2b-r8-r75-"),"R75_CLEANUP_SCOPE")
        shutil.rmtree(work)
        # Also prove host preservation on a failed namespace trial. A failed
        # preservation check supersedes the functional diagnostic.
        delivery.prior_absent(owned=LOCK)
        req(host_state(guard,files,ev)==before,"R75_AFTER_DRIFT")
    return before[2]

def remote(head,digest,bootstrap_pin):
    req(os.geteuid()==0 and platform.machine()=="aarch64" and "VERSION_CODENAME=noble" in Path("/etc/os-release").read_text().splitlines()
        and not sys.stdin.isatty() and not sys.stdout.isatty(),"R75_REMOTE_ENV")
    # Initial envelope is length framed by the fixed bootstrap, without
    # evaluating any received code until its exact historical pin matches.
    raw=read_initial()
    r74,files,obj=unpack(raw,head,digest)
    req(obj["code_sha256"]==bootstrap_pin,"R75_BOOTSTRAP_PIN")
    bootstrap=read_initial()
    req(sha(bootstrap)==bootstrap_pin,"R75_BOOTSTRAP_BYTES")
    req(sha(files["frfinance_m18_15_f3b4_r73_oracle_persistent.py"])==obj["evidence"]["plan"]["executor_sha256"],"R75_RESTORE_EXECUTOR")
    old=r74.load(files,"frfinance_m18_15_f3b3c_delivery.py")
    lock=r74.load(files,"frfinance_m18_15_f3d_r27_supervisor.py")
    old["vm_identity"]();old["prior_absent"]()
    with lock["Exclusive"](LOCK) as guard:
        stage=LOCK/"code";stage.mkdir(mode=0o700);created=set()
        try:
            for n,v in files.items():
                p=stage/n
                with p.open("xb") as stream:created.add(n);stream.write(v)
                p.chmod(0o400);old["custody"](p,{0o400});req(p.read_bytes()==v,"R75_STAGE")
            sys.path.insert(0,str(stage))
            with contextlib.redirect_stdout(sys.stderr):
                journal=trial(guard,files,obj["evidence"],stage,bootstrap)
            for n in created:
                req((stage/n).read_bytes()==files[n],"R75_STAGE_DRIFT")
        finally:
            old["prior_absent"](owned=LOCK);guard.check()
            req({p.name for p in stage.iterdir()}==created,"R75_STAGE_DRIFT")
            for n in created:
                p=stage/n;old["custody"](p,{0o400});req(p.read_bytes()==files[n],"R75_STAGE_DRIFT");p.unlink()
            stage.rmdir()
    old["prior_absent"]()
    sys.stdout.buffer.write(canonical(receipt_result(head,obj["evidence"],bootstrap_pin,journal)))
    sys.stdout.buffer.flush()

def read_initial():
    import select
    end=time.monotonic()+90;fd=sys.stdin.fileno()
    def exact(n):
        out=bytearray()
        while len(out)<n:
            left=end-time.monotonic()
            req(left>0 and bool(select.select([fd],[],[],left)[0]),"R75_INPUT_TIMEOUT")
            v=os.read(fd,min(65536,n-len(out)));req(bool(v),"R75_INPUT_EOF");out.extend(v)
        return bytes(out)
    n=int.from_bytes(exact(4),"big");req(0<n<=4*1024*1024,"R75_INPUT_LIMIT")
    return exact(n)
def initial(raw):
    req(0<len(raw)<=4*1024*1024,"R75_INPUT_LIMIT")
    return len(raw).to_bytes(4,"big")+raw

def exchange(r74,argv,payload):
    with r74.process(argv) as p:
        r74.write_all(p.stdin.fileno(),payload,time.monotonic()+90)
        p.stdin.close()
        import select
        end=time.monotonic()+850;out=bytearray()
        while True:
            left=end-time.monotonic()
            req(left>0 and bool(select.select([p.stdout.fileno()],[],[],left)[0]),"R75_TIMEOUT")
            part=os.read(p.stdout.fileno(),16385-len(out))
            if not part:break
            out.extend(part);req(len(out)<=16384,"R75_OUTPUT_LIMIT")
        raw=bytes(out);rc=p.wait(timeout=30)
        if rc:
            try:obj=parse(raw)
            except Exception:raise Blocked("R75_REMOTE_STATE_UNCONFIRMED") from None
            req(type(obj) is dict and set(obj)=={"reason"} and re.fullmatch("R75_[A-Z0-9_]{1,80}",obj["reason"]),"R75_REMOTE_STATE_UNCONFIRMED")
            raise Blocked(obj["reason"])
        return raw

def debian(head,digest,bootstrap_pin):
    req(Path(sys.executable).resolve()==Path(DEBIAN).resolve() and not sys.stdin.isatty()
        and not sys.stdout.isatty(),"R75_DEBIAN_ENV")
    env=parse(read_initial(),4*1024*1024)
    req(type(env) is dict and set(env)=={"bundle","audit","bootstrap"},"R75_ENVELOPE")
    import base64
    raw=base64.b64decode(env["bundle"],validate=True);bootstrap=base64.b64decode(env["bootstrap"],validate=True)
    req(sha(bootstrap)==bootstrap_pin and len(bootstrap)<=256*1024,"R75_BOOTSTRAP_PIN")
    r74,files,obj=unpack(raw,head,digest)
    req(obj["code_sha256"]==bootstrap_pin,"R75_BOOTSTRAP_PIN")
    old=r74.load(files,"frfinance_m18_15_f3b3c_delivery.py")
    audit=old["load_verified"](r74.unb64(env["audit"],256*1024),old["AUDIT_SHA"],"r75_locator","verified_audit.py")
    attempts=[];results=[];failures=[]
    def once(dest):
        try:
            req(not attempts,"R75_NO_RETRY");attempts.append(True)
            dest=str(ipaddress.IPv4Address(dest))
            old["custody"](old["KEY"],{0o400,0o600});old["custody"](old["KNOWN"],{0o400,0o600,0o644})
            rc,_=old["bounded"](["/usr/bin/ssh-keygen","-F",dest,"-f",str(old["KNOWN"])],limit=16384,timeout=10)
            req(rc==0,"R75_KNOWN_HOST")
            cmd="sudo -n /usr/bin/python3 -I -B -u -c "+shlex.quote(bootstrap.decode())+" --remote "+head+" "+digest+" "+bootstrap_pin
            argv=["/usr/bin/ssh","-F","/dev/null","-T","-o","StrictHostKeyChecking=yes","-o",
                "UserKnownHostsFile="+str(old["KNOWN"]),"-o","GlobalKnownHostsFile=/dev/null","-o","IdentitiesOnly=yes",
                "-o","PreferredAuthentications=publickey","-o","PasswordAuthentication=no","-o","KbdInteractiveAuthentication=no",
                "-o","ClearAllForwardings=yes","-o","ForwardAgent=no","-o","ForwardX11=no","-o","ConnectTimeout=12",
                "-o","ServerAliveInterval=10","-o","ServerAliveCountMax=3","-i",str(old["KEY"]),"ubuntu@"+dest,cmd]
            result=exchange(r74,argv,initial(raw)+initial(bootstrap))
            verify_result(result,head,obj["evidence"],bootstrap_pin);results.append(result);return 0
        except BaseException as exc:failures.append(reason(exc));raise
    audit["ssh_audit"]=once;audit["https_status"]=lambda *a,**kw:None
    with open(os.devnull,"w") as sink,contextlib.redirect_stdout(sink):
        try:rc=audit["debian"]()
        except SystemExit as exc:rc=exc.code
        except Exception:
            if failures:raise Blocked(failures[0]) from None
            raise
    req(not failures and rc in (None,0) and attempts==[True] and len(results)==1,"R75_DEBIAN_RESULT")
    sys.stdout.buffer.write(results[0]);sys.stdout.buffer.flush()

def native(head,approved,plan_json,receipt_json,review=None):
    import frfinance_m18_15_f3b4_r74_persistent_delivery as r74
    import frfinance_m18_15_f3b3a_catalog_capture as cap
    import frfinance_m18_15_f3b3c_delivery as delivery
    ev=evidence(parse(plan_json.encode("ascii")),parse(receipt_json.encode("ascii")),approved,review)
    files,raw74=r74.native_sources(head);req(blob(raw74)==R74_PIN,"R75_R74_CODE_PIN")
    cap.preflight(head)
    git=str(PREFIX/"bin/git")
    def own():
        p=ROOT/"backend/scripts"/SELF
        raw=subprocess.check_output([git,"-C",str(ROOT),"show",head+":backend/scripts/"+SELF],timeout=30)
        req(p.resolve(strict=True)==p and p.read_bytes()==raw and 0<len(raw)<=256*1024,"R75_NATIVE_CODE")
        return raw
    subprocess.check_call([git,"-C",str(ROOT),"merge-base","--is-ancestor",RESTORE_HEAD,head],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=30)
    bootstrap=own();code_pin=sha(bootstrap)
    _,audit=delivery.downloaded("FR_Finance_Auditoria_OCI_Readonly",delivery.AUDIT_SHA)
    token=approval_token(ev)
    req(input("Confirme a autorizacao: "+token+"\n").strip()==token,"R75_APPROVAL")
    window=input("Confirme a janela de manutencao: "+WINDOW+"\n").strip()
    raw=pack(r74,head,files,raw74,ev,code_pin,token,window)
    envelope=canonical({"audit":r74.b64(audit),"bundle":r74.b64(raw),"bootstrap":r74.b64(bootstrap)})
    try:
        print("R75_DISPATCH=EXISTING_SSH_SINGLE_ATTEMPT",flush=True)
        result=exchange(r74,["proot-distro","login","debian","--",DEBIAN,"-I","-B","-u","-c",
            bootstrap.decode(),"--debian",head,sha(raw),code_pin],initial(envelope))
        verify_result(result,head,ev,code_pin)
        cap.preflight(head);req(r74.native_sources(head)==(files,raw74) and own()==bootstrap,"R75_LOCAL_DRIFT")
    except BaseException:
        print("R75_REMOTE_STATE=UNCONFIRMED_NO_RETRY",flush=True);raise
    print("R75_RECEIPT="+result.decode("ascii"))
    print("R75_PRIVATE_POOL_ASGI=PASS\nR75_PERSISTENT_DB_WRITES=NONE\nR75_DATABASE_AUTHORITY=TERMUX_UNCHANGED\nR75_PRODUCTION=BLOCKED")

def reason(exc):
    v=str(exc)
    return v if re.fullmatch(r"R75_[A-Z0-9_]{1,80}",v) else "R75_REMOTE_STATE_UNCONFIRMED"
def main(args):
    resource.setrlimit(resource.RLIMIT_CORE,(0,0));os.umask(0o077)
    if len(args)==5 and args[0]=="--native":native(*args[1:])
    elif len(args)==5 and args[0]=="--native-reviewed":native(*args[1:],review=REVIEW)
    elif len(args)==4 and args[0]=="--debian":debian(*args[1:])
    elif len(args)==4 and args[0]=="--remote":remote(*args[1:])
    elif len(args)==3 and args[0]=="--worker":
        with diagnose("WORKER_IMPORT"):worker(Path(args[1]),args[2])
    elif len(args)==6 and args[0]=="--namespace":
        with diagnose("NS_IMPORT"):namespace(Path(args[1]),*args[2:])
    else:raise Blocked("R75_MODE")
if __name__=="__main__":
    try:main(sys.argv[1:])
    except BaseException as exc:
        code=reason(exc)
        if sys.argv[1:2] in (["--worker"],["--namespace"]):
            emit_child_diagnostic(exc,sys.argv[1])
        if sys.argv[1:2] in (["--remote"],["--debian"]):
            try:sys.stdout.buffer.write(canonical({"reason":code}));sys.stdout.buffer.flush()
            except Exception:pass
        print("R75_REASON="+code,file=sys.stderr,flush=True);sys.exit(1)
