#!/usr/bin/env python3
"""F2-B-R8: private, transient Oracle integration candidate.
No public routes, real sessions, SQL mutations or persistent services.
The real mode needs reviewed deployment/CI and exact delivery pins.
"""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import platform
import pwd
import re
import resource
import signal
import socket
import ssl
import stat
import subprocess
import sys
import tempfile
import time

# Delivery directory is root-owned; -I -S avoids venv startup hooks.
sys.path.insert(0,str(Path(__file__).resolve().parent))
import frfinance_m18_15_f1_supervisor as f1
import frfinance_m18_15_f2b_oracle_preflight as r3
import frfinance_m18_15_f2b_oracle_reconcile as r4
from frfinance_m18_15_f2b_private_rollback import mount_scope
from frfinance_m18_15_f2b_mount_rollback import protected_mount
from frfinance_m18_15_f2b_readonly_supervisor import (
    Blocked, ORIGINAL, CANDIDATE, manifest, require, targets, protected_context,
)
from frfinance_m18_15_f2_fastapi_transport_ci import oracle_trial

BASE=Path("/opt/fr-finance/current")
VENV=Path("/opt/fr-finance/venv")
SITE=VENV/"lib/python3.12/site-packages"
JOURNAL=Path("/root/FR_FINANCE_M18_15_F2B_R7_VENV_ROLLBACK.json")
JOURNAL_PIN="86885e5dbff5f68d93c6eabd9479c95caf8bc3f7fa50b58fe51fb7c0bc2c2d23"
RECEIPT_PIN="34abe6b2143c607157f7481526630617376bb5627d6a35b04478a0d0fe550fe2"
SOURCE_SHA="a44450bfefe8e0aa33c0683739edf39af7e7f8ab"
TEMPLATE_BLOB="0314a859a397a6110d7827748e20b937595a06de"
ENV={"PATH":"/usr/sbin:/usr/bin:/sbin:/bin","LC_ALL":"C"}
TLS=Path("/etc/postgresql/18/frfinance/frfinance-e4-tls")


def out(key,value):
    print("R8_"+key+"="+str(value),flush=True)


def regular(path,limit=128*1024*1024):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as f:
        st=os.fstat(f.fileno())
        require(stat.S_ISREG(st.st_mode) and st.st_nlink==1 and st.st_size<=limit,
                "R8_REGULAR_FILE")
        raw=f.read(limit+1);end=os.fstat(f.fileno())
        require(len(raw)==st.st_size and (st.st_dev,st.st_ino,st.st_size,st.st_ctime_ns)==
                (end.st_dev,end.st_ino,end.st_size,end.st_ctime_ns),"R8_FILE_DRIFT")
        return raw


def blob(raw):
    return hashlib.sha1(("blob %d\0"%len(raw)).encode()+raw).hexdigest()


def digest_map(data):
    return hashlib.sha256(json.dumps(data,sort_keys=True,separators=(",",":")).encode()).hexdigest()


def safe_rel(value):
    return (type(value) is str and value not in ("",".") and not Path(value).is_absolute()
            and all(p not in ("",".","..") for p in value.split("/"))
            and "\\" not in value and all(ord(c)>=32 and ord(c)!=127 for c in value))


def root_component(path,group=None):
    st=path.lstat()
    require(st.st_uid==0 and (group is None or st.st_gid==group)
            and not st.st_mode&0o6022 and not os.listxattr(path,follow_symlinks=False)
            and not stat.S_ISLNK(st.st_mode),"R8_ROOT_CUSTODY")
    return st


def source_check():
    pins=json.loads(regular(Path(__file__).with_name("frfinance_m18_15_f2b_runtime_pins.json")))
    require(pins["source_sha"]==SOURCE_SHA and len(pins["files"])==258,
            "R8_SOURCE_PIN_SCOPE")
    expected=pins["files"]
    for p in (BASE,BASE/"backend",BASE/"backend/app",*BASE.parents):
        root_component(p)
        require(p.resolve(strict=True)==p and p.is_dir(),"R8_SOURCE_PARENT")
    actual=set()
    for folder,dirs,files in os.walk(BASE/"backend/app",followlinks=False):
        for d in dirs:
            p=Path(folder)/d;root_component(p,987)
            require(p.is_dir() and p.resolve(strict=True)==p,"R8_SOURCE_DIR")
        for f in files:
            p=Path(folder)/f;actual.add(str(p.relative_to(BASE)))
    require(actual=={p for p in expected if p.startswith("backend/app/")},
            "R8_SOURCE_EXTRA_OR_MISSING")
    for name,pin in expected.items():
        require(safe_rel(name),"R8_SOURCE_RELATIVE")
        p=BASE/name;root_component(p,987)
        require(blob(regular(p))==pin,"R8_SOURCE_HASH")
    out("SOURCE_GIT_AND_CUSTODY","258_OF_258_PASS")


def journal_doc(raw):
    require(hashlib.sha256(raw).hexdigest()==JOURNAL_PIN,"R8_R7_JOURNAL_PIN")
    j=r3.unique_json(raw)
    require(j.get("checkpoint")=="M18-15-F2-B-R7" and j.get("source_sha")==SOURCE_SHA
            and j.get("receipt")==RECEIPT_PIN and len(j.get("rows",[]))==41810,
            "R8_R7_JOURNAL_SCOPE")
    require(all(re.fullmatch("[a-f0-9]{64}",j.get(k,""))
                for k in ("files_digest","links_digest")),"R8_R7_JOURNAL_DIGEST")
    return j


def venv_check():
    root_component(JOURNAL,0)
    require(stat.S_IMODE(JOURNAL.lstat().st_mode)==0o600,"R8_JOURNAL_MODE")
    j=journal_doc(regular(JOURNAL,16*1024*1024))
    rows={}
    for row in j["rows"]:
        require(type(row) is list and len(row)==10
                and (row[0]=="." or safe_rel(row[0])) and row[0] not in rows
                and row[4:6]==[1001,1001] and row[6] in ("link","dir","file"),
                "R8_JOURNAL_ROW")
        rows[row[0]]=row
    actual={};files={};links={}
    for folder,dirs,names in os.walk(VENV,followlinks=False):
        p=Path(folder)
        for q in ([p] if p==VENV else [])+[p/n for n in dirs+names]:
            rel=q.relative_to(VENV).as_posix()
            st=q.lstat()
            kind="link" if stat.S_ISLNK(st.st_mode) else "dir" if stat.S_ISDIR(st.st_mode) else "file"
            require(rel in rows and rel not in actual and (st.st_uid,st.st_gid)==(0,987)
                    and not os.listxattr(q,follow_symlinks=False),"R8_VENV_CUSTODY")
            old=rows[rel]
            require([st.st_dev,st.st_ino,stat.S_IMODE(st.st_mode)]==old[1:4]
                    and [kind,st.st_size,st.st_mtime_ns]==old[6:9],"R8_VENV_METADATA_DRIFT")
            if kind=="link":
                dest=q.resolve(strict=True);links[rel]=str(dest)
                require((rel=="lib64" and dest==VENV/"lib") or
                        (rel in ("bin/python","bin/python3","bin/python3.12")
                         and dest==Path("/usr/bin/python3").resolve(strict=True)),
                        "R8_VENV_LINK")
            else:
                root_component(q,987)
                if kind=="file":files[rel]=hashlib.sha256(regular(q)).hexdigest()
            actual[rel]=True
    require(set(actual)==set(rows) and len(files)==40522 and len(links)==4
            and digest_map(files)==j["files_digest"] and digest_map(links)==j["links_digest"],
            "R8_VENV_CONTENT_DRIFT")
    out("R7_CONTENT_AND_CUSTODY","41810_ENTRIES_40522_FILES_PASS")


def history_check(ident):
    # Bind known receipt semantics to actual directory identities, not a
    # claim that historical manifest algorithms have become equivalent.
    names={"E2_RECEIPT":"M18_H3D_E6_E2_R1_a121fb7752e2078f.prepared.json",
           "E3_INTENT":"M18_H3D_E6_E3_a121fb7752e2078f.intent.json",
           "E3_RECEIPT":"M18_H3D_E6_E3_a121fb7752e2078f.offline.json",
           "FGH_INTENT":"M18_H3D_E6_FGH_a121fb7752e2078f.intent.json",
           "FGH_RECEIPT":"M18_H3D_E6_FGH_a121fb7752e2078f.result.json"}
    docs={}
    for label,name in names.items():
        raw=r3.protected_bytes(Path("/root")/name)
        require(hashlib.sha256(raw).hexdigest()==r4.PINS[label],"R8_RECEIPT_PIN")
        docs[label]=r3.unique_json(raw)
    e2,i,e3,fi,fr=(docs[k] for k in names)
    require(i.get("e2_receipt_sha256")==e3.get("e2_receipt_sha256")==r4.PINS["E2_RECEIPT"]
            and fi.get("e3_receipt")==r4.PINS["E3_RECEIPT"]
            and fr.get("intent_sha256")==r4.PINS["FGH_INTENT"],"R8_RECEIPT_LINK")
    require(e2.get("preventive_manifest_sha256")==i.get("preventive_manifest_sha256")
            ==e3.get("preventive_manifest_sha256")
            =="3c5e271370e38c1570b1cc5da20fd7d5891f9ce5aa1a57583d001fa2ec717e81",
            "R8_PREVENTIVE_LINK")
    require(i.get("original_path")==str(ORIGINAL) and i.get("candidate_path")==str(CANDIDATE)
            and i.get("original_id")==list(ident[0]) and i.get("candidate_id")==list(ident[1])
            and e2.get("candidate")==str(CANDIDATE) and e2.get("candidate_dev")==ident[1][0]
            and e2.get("candidate_ino")==ident[1][1],"R8_HISTORICAL_DIRECTORY_ID")
    require(e2.get("candidate_offline_checksums") is True
            and e3.get("status")=="OFFLINE_EXCHANGE_ROLLBACK_PASS"
            and fr.get("status")=="PRIVATE_RECOVERY_AND_ROLLBACK_PASS","R8_HISTORICAL_STATUS")
    out("RECEIPT_CHAIN_AND_IDENTITY","PASS_NOT_FULL_MANIFEST_EQUIVALENCE")


def hba_rules(raw):
    """Match the reviewed five-rule E4 policy, in first-match order.

    Accept only the unquoted ASCII subset used by E4. In particular do not
    use shlex: quoted "all" and unquoted all have different HBA meanings.
    Do not edit HBA, accept arbitrary reject rules, or enable local sockets.
    """
    require(isinstance(raw, bytes) and 0 < len(raw) <= 128 * 1024,
            "R8_HBA_INPUT")
    require(all(b in (9, 10, 13) or 32 <= b <= 126 for b in raw)
            and b"\\" not in raw, "R8_HBA_UNSUPPORTED_SYNTAX")
    normalized = raw.replace(b"\r\n", b"\n")
    require(b"\r" not in normalized, "R8_HBA_UNSUPPORTED_SYNTAX")
    rows = []
    for line in normalized.decode("ascii").split("\n"):
        body = line.partition("#")[0].strip(" \t")
        if not body:
            continue
        require('"' not in body and "'" not in body, "R8_HBA_UNSUPPORTED_SYNTAX")
        rows.append(re.split(r"[ \t]+", body))
    require(len(rows) == 5, "R8_HBA_RULE_COUNT")
    require(rows[0] == ["local", "all", "frc_ai_owner", "peer",
                        "map=frfinance_restore"], "R8_HBA_OWNER_PEER_MAP")
    require(rows[1] == ["local", "all", "all", "reject"],
            "R8_HBA_LOCAL_DENY")
    tls = rows[2]
    require(len(tls) == 5 and tls[0:2] == ["hostssl", "frcaixinha_aistudio_dev"]
            and tls[3:5] == ["127.0.0.1/32", "scram-sha-256"],
            "R8_HBA_TLS_SCOPE")
    roles = tls[2].split(",")
    expected = {"frc_ai_app", "frc_ai_auth", "frc_ai_verifier"}
    require(set(r3.DSNS) == expected and len(roles) == len(expected)
            and set(roles) == expected, "R8_HBA_TLS_ROLES")
    require(rows[3] == ["host", "all", "all", "0.0.0.0/0", "reject"],
            "R8_HBA_IPV4_DENY")
    require(rows[4] == ["host", "all", "all", "::/0", "reject"],
            "R8_HBA_IPV6_DENY")
    return len(rows)


def tls_component(p):
    st=p.lstat()
    pg=pwd.getpwnam("postgres")
    require(p.resolve(strict=True)==p and stat.S_ISREG(st.st_mode)
            and st.st_nlink==1 and st.st_uid in (0,pg.pw_uid)
            and not st.st_mode&0o6022,"R8_TLS_FILE_CUSTODY")
    for parent in p.parents:
        x=parent.lstat()
        require(stat.S_ISDIR(x.st_mode) and x.st_uid in (0,pg.pw_uid)
                and not x.st_mode&0o022,"R8_TLS_PARENT_CUSTODY")
    return st


def tls_ca():
    # Existing local CA only, never generate or install a new trust root.
    cert=TLS/"server.crt"
    tls_component(cert)
    key=tls_component(TLS/"server.key")
    require(stat.S_IMODE(key.st_mode) in (0o600,0o640)
            and (key.st_uid==pwd.getpwnam("postgres").pw_uid or
                 key.st_gid==pwd.getpwnam("postgres").pw_gid),"R8_TLS_KEY_SCOPE")
    tls_component(TLS/"pg_hba.conf")
    require(hba_rules(regular(TLS/"pg_hba.conf",128*1024))==5,"R8_HBA")
    out("HBA_SCOPE","5_OF_5_PASS")
    choices={}
    for p in (TLS/"ca.crt",TLS/"root.crt",Path("/etc/fr-finance/ca.crt"),
              Path("/etc/fr-finance/pg-ca.crt"),Path("/etc/fr-finance/postgresql-ca.crt")):
        if not p.exists():continue
        require(p.resolve(strict=True)==p,"R8_CA_LINK")
        st=p.lstat()
        require(st.st_uid in (0,pwd.getpwnam("postgres").pw_uid)
                and not st.st_mode&0o022,"R8_CA_CUSTODY")
        for parent in p.parents:
            st=parent.lstat()
            require(stat.S_ISDIR(st.st_mode) and st.st_uid in (0,pwd.getpwnam("postgres").pw_uid)
                    and not st.st_mode&0o022,"R8_CA_PARENT")
        raw=regular(p,128*1024)
        result=subprocess.run(["/usr/bin/openssl","verify","-CAfile",str(p),
              "-no-CApath","-no-CAstore","-verify_ip","127.0.0.1",str(cert)],env=ENV,capture_output=True,timeout=5)
        if result.returncode==0:choices[hashlib.sha256(raw).hexdigest()]=raw
    require(len(choices)==1,"R8_EXISTING_CA_MISSING_OR_AMBIGUOUS")
    out("PG_CA_EXISTING_CHAIN","PASS")
    return next(iter(choices.values()))


def runtime_values():
    raw=r3.protected_bytes(r3.RUNTIME,runtime=True)
    r3.parse_runtime(raw)
    values={}
    for line in raw.decode().splitlines():
        match=re.fullmatch(r"([A-Z][A-Z0-9_]*)='([^'\x00-\x1f\x7f]*)'",line)
        if match:values[match[1]]=match[2]
    selected={role:values[key] for role,key in r3.DSNS.items()}
    targets(selected,ci=False)
    return raw,selected


def unprivileged(account,*args):
    a=pwd.getpwnam(account)
    return ["/usr/bin/setpriv","--reuid="+str(a.pw_uid),"--regid="+str(a.pw_gid),
            "--clear-groups","--bounding-set=-all","--inh-caps=-all",
            "--ambient-caps=-all","--no-new-privs",*map(str,args)]


# Explicit PostgreSQL overrides; never start the original or use pg_ctlcluster.
PG_SETTINGS={"data_directory":str(CANDIDATE),"config_file":str(r3.CONFIG),
    "hba_file":str(TLS/"pg_hba.conf"),"ssl":"on","ssl_cert_file":str(TLS/"server.crt"),
    "ssl_key_file":str(TLS/"server.key"),"ssl_ca_file":"","port":"5433",
    "listen_addresses":"127.0.0.1","unix_socket_directories":"",
    "external_pid_file":"","logging_collector":"off","log_destination":"stderr",
    "default_transaction_read_only":"on","archive_mode":"off","archive_command":"",
    "restore_command":"","primary_conninfo":"","primary_slot_name":"",
    "shared_preload_libraries":"","session_preload_libraries":"",
    "local_preload_libraries":"","ssl_passphrase_command":""}


def pg_args():
    return [r3.PG_BIN/"postgres","-D",CANDIDATE,
            *[v for k,value in PG_SETTINGS.items() for v in ("-c",k+"="+value)]]


def pg_config_check():
    for k,value in PG_SETTINGS.items():
        got=f1.command(unprivileged("postgres",*pg_args(),"-C",k),limit=15).strip()
        require(got==value,"R8_PG_CONFIG_"+k.upper())
    require(f1.command(unprivileged("postgres",*pg_args(),"-C","ssl_min_protocol_version")).strip()
            in ("TLSv1.2","TLSv1.3"),"R8_PG_TLS_MINIMUM")
    out("PG_EXPLICIT_CONFIG","PASS")


async def pg_probe(target,ca,negative):
    import asyncpg
    ctx=protected_context(ca)
    async def connect(password=target.password,tls=ctx):
        return await asyncpg.connect(user=target.role,password=password,
            host="127.0.0.1",port=5433,database=target.database,ssl=tls,
            timeout=5,command_timeout=5)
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
                                                 "rolcreatedb","rolreplication")),"R8_PG_METADATA")
    finally:
        await conn.close(timeout=5)
    if negative:
        for pw,tls,allowed in (
                ("wrong-private-probe-password",ctx,(asyncpg.InvalidPasswordError,)),
                (target.password,False,(asyncpg.InvalidAuthorizationSpecificationError,)),
                (target.password,ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT),(ssl.SSLError,))):
            try:bad=await connect(pw,tls)
            except allowed:continue
            else:
                await bad.close(timeout=5)
                raise Blocked("R8_PG_NEGATIVE_CONNECTION_ACCEPTED")


WORKER_CODE = (
    "frfinance_m18_15_f2b_oracle_trial.py",
    "frfinance_m18_15_f2b_private_rollback.py",
    "frfinance_m18_15_f1_supervisor.py",
    "frfinance_m18_15_f2b_oracle_preflight.py",
    "frfinance_m18_15_f2b_oracle_reconcile.py",
    "frfinance_m18_15_f2b_readonly_supervisor.py",
    "frfinance_m18_15_f2b_mount_rollback.py",
    "frfinance_m18_15_f2_fastapi_transport_ci.py",
    "frfinance_m18_15_private_https_ci.py",
)


def stage_worker(work, binary, template):
    # Explicit modes after creation: the authenticated delivery uses umask 077.
    # Only this root-owned temporary tree changes; no installed file is chmod'ed.
    require(work.is_dir() and work.resolve(strict=True)==work
            and work.stat().st_uid==0 and not work.stat().st_mode&0o022,
            "R8_WORKSPACE_CUSTODY")
    work.chmod(0o711)
    code=work/"code"
    code.mkdir(mode=0o700)
    os.chown(code,0,987)
    for name in WORKER_CODE:
        p=code/name
        p.write_bytes(regular(Path(__file__).with_name(name)))
        os.chown(p,0,987)
        p.chmod(0o440)
    tpl=code/"Caddyfile"
    tpl.write_bytes(regular(template,128*1024))
    os.chown(tpl,0,987)
    tpl.chmod(0o440)
    code.chmod(0o550)
    # Copy the independently verified package binary, not its archive hierarchy.
    # dpkg extraction and inherited umask cannot block traversal of this path.
    executable=code/"caddy"
    raw=regular(binary)
    executable.write_bytes(raw)
    os.chown(executable,0,987)
    executable.chmod(0o550)
    require(regular(executable)==raw,"R8_WORKER_BINARY_COPY")
    return executable,tpl


def worker_access(work,binary,template):
    require(os.geteuid()==997 and os.getegid()==987 and not os.getgroups(),
            "R8_WORKER_IDENTITY")
    require(sys.version_info[:2]==(3,12) and sys.flags.no_site
            and sys.flags.isolated and sys.dont_write_bytecode,"R8_PYTHON_NO_SITE")
    code=Path(__file__).resolve().parent
    require(code==work/"code" and binary==code/"caddy" and template==code/"Caddyfile",
            "R8_WORKER_STAGE_PATHS")
    for p in [code, *[code/n for n in WORKER_CODE], binary, template, work/"pg-ca.crt"]:
        st=p.lstat()
        require(st.st_uid==0 and not st.st_mode&0o022 and not p.is_symlink()
                and os.access(p,os.R_OK) and not os.access(p,os.W_OK),
                "R8_WORKER_STAGE_ACCESS")
    require(os.access(code,os.X_OK) and os.access(binary,os.X_OK)
            and os.access(work/"asgi",os.R_OK|os.W_OK|os.X_OK)
            and not os.access(work,os.W_OK),"R8_WORKER_STAGE_EXEC")
    status=Path("/proc/self/status").read_text()
    for key in ("CapEff","CapPrm","CapBnd"):
        require(re.search(r"^"+key+r":\s+0+$",status,re.M),"R8_WORKER_CAPS")
    require(re.search(r"^NoNewPrivs:\s+1$",status,re.M),"R8_WORKER_NNP")
    out("WORKER_ACCESS","PASS")


def worker_command(python,work,binary,template,mode,*extra):
    require(mode in ("--worker-access","--worker"),"R8_WORKER_COMMAND_MODE")
    return [python,"-I","-B","-S",work/"code"/Path(__file__).name,
            mode,work,binary,template,*extra]


def worker_report(child,markers):
    # Never print stderr, exceptions with arguments, DSNs, or arbitrary stdout.
    require(len(child.stdout)<=256*1024,"R8_WORKER_OUTPUT_LIMIT")
    lines=child.stdout.decode(errors="replace").splitlines()
    for line in lines:
        if re.fullmatch(r"R8_(?:BLOCKED|REASON|WORKER_STAGE)=[A-Za-z0-9_]{1,100}",line):
            print(line,flush=True)
    for marker in markers:
        if marker in lines:print(marker,flush=True)
    if child.returncode:
        out("WORKER_EXIT",child.returncode if 0<child.returncode<256 else "SIGNALLED")
        require("R8_WORKER_STAGE=ENTRY" in lines,"R8_WORKER_ENTRY_NOT_REACHED")
        raise Blocked("R8_PRIVATE_WORKER")
    require(all(m in lines for m in markers),"R8_PRIVATE_WORKER_MARKERS")


def worker(work,binary,template,parent_net):
    out("WORKER_STAGE","ENTRY")
    worker_access(work,binary,template)
    out("WORKER_STAGE","DEPENDENCIES")
    sys.path.insert(0,str(SITE))
    import asyncpg
    import psycopg
    import uvicorn
    out("WORKER_STAGE","DSN")
    raw=sys.stdin.buffer.read(32769)
    require(0<len(raw)<=32768,"R8_DSN_PIPE")
    resolved=targets(r3.unique_json(raw),ci=False)
    ca=work/"pg-ca.crt"
    def checked(stage):
        out("WORKER_STAGE","PG_"+stage.upper())
        for t in resolved:asyncio.run(pg_probe(t,ca,stage=="before"))
        out("WORKER_STAGE","ASGI" if stage=="before" else "POST_PROBE")
        out("PG_TLS_READONLY_"+stage.upper(),"3_OF_3_PASS")
        if stage=="before":out("PG_CONNECTION_NEGATIVES","9_OF_9_PASS")
    oracle_trial(binary,work/"asgi",database_url=resolved[0].dsn(),
                 readonly_probe=checked,template=template,parent_net=parent_net)


def namespace(work,binary,template,parent_net,parent_mount):
    require(os.geteuid()==0 and os.getpid()==1,"R8_NAMESPACE_INIT")
    f1.command(["ip","link","set","lo","up"])
    f1.private_namespace(parent_net)
    lower=mount_scope(ORIGINAL,CANDIDATE,work,parent_mount,ci=False)
    initial=manifest(lower)
    # Read-only source/venv and configuration bindings are namespace-local.
    for path in (BASE,VENV,r3.CONFIG.parent):
        f1.command(["mount","--bind",path,path])
        f1.command(["mount","-o","remount,bind,ro,nosuid,nodev",path])
    pg_config_check()
    # Real restricted process must be able to import the staged supervisor
    # before PostgreSQL starts; no credentials are passed to this check.
    pre=subprocess.run(unprivileged("frfinance",*worker_command(
        VENV/"bin/python3",work,binary,template,"--worker-access")),
        env=ENV,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,timeout=15)
    worker_report(pre,("R8_WORKER_ACCESS=PASS",))
    _,selected=runtime_values()
    pg=subprocess.Popen(unprivileged("postgres",*pg_args()),env=ENV,
                        stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        deadline=time.monotonic()+35
        while True:
            require(pg.poll() is None and time.monotonic()<deadline,"R8_PG_STARTUP")
            p=subprocess.run([str(r3.PG_BIN/"pg_isready"),"-h","127.0.0.1","-p","5433",
               "-U","frc_ai_app","-d","frcaixinha_aistudio_dev"],env=ENV,
               stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=5)
            if p.returncode==0:break
            time.sleep(.25)
        out("PG_CANDIDATE_OVERLAY_STARTED","PASS")
        child=subprocess.run(unprivileged("frfinance",*worker_command(
            VENV/"bin/python3",work,binary,template,"--worker",parent_net)),
            input=json.dumps(selected,separators=(",",":")).encode(),env=ENV,
            stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=150)
        markers=("R8_WORKER_ACCESS=PASS","R8_PG_TLS_READONLY_BEFORE=3_OF_3_PASS",
                 "R8_PG_CONNECTION_NEGATIVES=9_OF_9_PASS",
                 "F2B_ASGI_HEALTH=PASS_DATABASE_CONFIGURED","F2_NEGATIVE_ROUTES=16_OF_16_PASS",
                 "F2_PRIVATE_HEADER_FILTER=PASS","R8_PG_TLS_READONLY_AFTER=3_OF_3_PASS",
                 "F2_DATABASE_ATTEMPTS=0")
        worker_report(child,markers)
    finally:
        if pg.poll() is None:
            pg.send_signal(signal.SIGINT)
            try:pg.wait(timeout=30)
            except subprocess.TimeoutExpired:
                pg.kill();pg.wait(timeout=5)
                raise Blocked("R8_PG_STOP_TIMEOUT")
        require(pg.returncode==0,"R8_PG_STOP_FAILED")
        out("PG_CONTROLLED_STOP","PASS")
    require(manifest(lower)==initial,"R8_CANDIDATE_LOWER_DRIFT")
    protected_mount(Path("/proc/self/mountinfo").read_text(),ORIGINAL)
    protected_mount(Path("/proc/self/mountinfo").read_text(),lower)
    require(not f1.command(["ss","-ltnH"]).strip() and not f1.command(["ss","-lunH"]).strip(),
            "R8_PRIVATE_LISTENER_REMAINED")
    out("NAMESPACE_PRIVATE_ROLLBACK","PASS")


def launch_namespace(cmd):
    p=subprocess.Popen(cmd,env=ENV,stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,start_new_session=True)
    try:
        raw,_=p.communicate(timeout=240)
    except BaseException:
        try:os.killpg(p.pid,signal.SIGKILL)
        except ProcessLookupError:pass
        p.communicate(timeout=15)
        raise
    require(len(raw)<=256*1024,"R8_NAMESPACE_OUTPUT_LIMIT")
    return p.returncode,raw


def interrupted(signum,frame):
    raise KeyboardInterrupt("R8_INTERRUPTED")


def run(template):
    require(os.geteuid()==0 and platform.machine()=="aarch64"
            and "VERSION_CODENAME=noble" in Path("/etc/os-release").read_text().splitlines(),
            "R8_ORACLE_MODE")
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    require(blob(regular(template,128*1024))==TEMPLATE_BLOB,"R8_TEMPLATE_BLOB")
    f1.vm_identity();baseline=f1.host_snapshot()
    require(baseline[0]==r3.FIREWALL_PIN and baseline[1][-1]==r3.CONTROL_PIN,"R8_HOST_BASELINE")
    ident=r4.verify_r3_manifests()
    history_check(ident)
    source_check();venv_check();runtime,_=runtime_values()
    ca=tls_ca()
    require((pwd.getpwnam("frfinance").pw_uid,pwd.getpwnam("frfinance").pw_gid)==(997,987),
            "R8_RUNTIME_ACCOUNT")
    try:
        with tempfile.TemporaryDirectory(prefix="frfinance-f2b-r8-",dir="/tmp") as tmp:
            work=Path(tmp);work.chmod(0o711)
            p=work/"pg-ca.crt";p.write_bytes(ca);p.chmod(0o444)
            state=work/"asgi";state.mkdir(mode=0o700);os.chown(state,997,987)
            verified_binary=f1.acquire(work,"arm64",False)
            binary,tpl=stage_worker(work,verified_binary,template)
            code=work/"code"
            cmd=["unshare","--net","--mount","--pid","--fork","--kill-child=SIGKILL",
                 "--mount-proc","--propagation","private","/usr/bin/python3","-B",str(code/Path(__file__).name),
                 "--namespace",str(work),str(binary),str(tpl),
                 os.readlink("/proc/self/ns/net"),os.readlink("/proc/self/ns/mnt")]
            rc,raw=launch_namespace(cmd)
            lines=raw.decode(errors="replace").splitlines()
            for line in lines:
                if re.fullmatch(r"(?:R8|F2|F2B)_[A-Z0-9_]+=[A-Z0-9_]+",line):print(line,flush=True)
            require(rc==0 and "R8_NAMESPACE_PRIVATE_ROLLBACK=PASS" in lines,
                    "R8_NAMESPACE_RESULT")
            require(not (work/"lower").is_mount() and not ORIGINAL.is_mount()
                    and not CANDIDATE.is_mount(),"R8_HOST_MOUNT_LEAK")
    finally:
        require(r4.verify_r3_manifests()==ident and f1.host_snapshot()==baseline
                and r3.protected_bytes(r3.RUNTIME,runtime=True)==runtime,"R8_HOST_OR_PGDATA_DRIFT")
        source_check();venv_check()
        out("ORIGINAL_AND_CANDIDATE_EXACT_AFTER","PASS")
    out("PRIVATE_INTEGRATION","PASS_REVIEW_REQUIRED")
    out("SQL_MUTATIONS","NONE")
    out("PUBLIC_HTTPS","NOT_AUTHORIZED")
    out("PRODUCTION","BLOCKED")


if __name__=="__main__":
    try:
        if len(sys.argv)==3 and sys.argv[1]=="--oracle":
            for sig in (signal.SIGTERM,signal.SIGINT,signal.SIGHUP):signal.signal(sig,interrupted)
            run(Path(sys.argv[2]))
        elif len(sys.argv)==7 and sys.argv[1]=="--namespace":
            namespace(*(Path(p) for p in sys.argv[2:5]),*sys.argv[5:])
        elif len(sys.argv)==5 and sys.argv[1]=="--worker-access":
            out("WORKER_STAGE","ENTRY")
            worker_access(*(Path(p) for p in sys.argv[2:5]))
        elif len(sys.argv)==6 and sys.argv[1]=="--worker":
            worker(*(Path(p) for p in sys.argv[2:5]),sys.argv[5])
        else:raise Blocked("R8_MODE")
    except BaseException as exc:
        out("BLOCKED",type(exc).__name__)
        if isinstance(exc,RuntimeError) and re.fullmatch("[A-Z0-9_]{1,100}",str(exc)):
            out("REASON",str(exc))
        out("PRODUCTION","BLOCKED")
        sys.exit(1)
