#!/usr/bin/env python3
"""F3C: trial the exact four R18A backend changes on existing E6.
Source and PGDATA are private overlays only; no installed file is modified.
No application writes, real login, invitation, public HTTPS or authority change.
"""
import asyncio
import contextlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import resource
import re
import signal
import stat
import subprocess
import sys
import tempfile
import time
sys.path.insert(0,str(Path(__file__).resolve().parent))
import frfinance_m18_15_f2b_oracle_trial as r8
import frfinance_m18_15_f3b3c_delivery as d
req=r8.require
APP_SHA="bdbf9a0f0b9fb768cd96dc32d98e6dcc3ba83e98"
APP=r8.BASE/"backend/app"
PREFIX="backend/app/"
HERE=Path(__file__).resolve().parent
RESULT={"app_source_sha":APP_SHA,"app_files":259,"runtime_roles":"3_OF_3_PASS",
        "private_https":"PASS_HEALTH_ONLY","old_source":"PRESERVED",
        "pgdata":"PRESERVED","real_sessions":"NONE","production":"BLOCKED"}

def delta():
    return {path:(alias,pin) for alias,(path,pin) in d.DEPLOY_BLOBS.items() if path.startswith(PREFIX)}

def expected():
    p=json.loads(r8.regular(HERE/"frfinance_m18_15_f2b_runtime_pins.json"))
    req(p["source_sha"]==r8.SOURCE_SHA and len(p["files"])==258,"F3C_BASE_PINS")
    changed=delta();req(len(changed)==4 and len(set(changed)-set(p["files"]))==1,"F3C_DELTA_SCOPE")
    return dict(p["files"],**{k:v[1] for k,v in changed.items()})

def verify_files(base,pins):
    app=base/"backend/app"
    actual=set()
    for folder,dirs,files in os.walk(app,followlinks=False):
        for name in dirs:
            p=Path(folder)/name
            req(p.is_dir() and not p.is_symlink(),"F3C_SOURCE_DIR")
        for name in files:actual.add(str((Path(folder)/name).relative_to(base)))
    req(actual=={n for n in pins if n.startswith(PREFIX)},"F3C_SOURCE_SCOPE")
    for name,pin in pins.items():
        req(r8.safe_rel(name),"F3C_SOURCE_PATH")
        p=base/name
        req(p.resolve(strict=True)==p and r8.blob(r8.regular(p))==pin,"F3C_SOURCE_BLOB")

def verify_checkout(base,head,git,pins):
    """Native checkout scope is Git's pinned tree, not untracked local files.
    No extra file is transmitted; installed Oracle scope remains strict.
    """
    d.hexhead(head)
    def cmd(*args):
        return subprocess.check_output([str(git),"-C",str(base),*args],
            stderr=subprocess.DEVNULL,timeout=30)
    req(cmd("rev-parse","HEAD").decode("ascii").strip()==head
        and not cmd("status","--porcelain","--untracked-files=no"),"F3C_LOCAL_HEAD")
    # Requirements are part of the 259-blob contract, as is the app subtree.
    scopes=["backend/app",*sorted(n for n in pins if not n.startswith(PREFIX))]
    raw=cmd("ls-tree","-r","-z","--full-tree",head,"--",*scopes)
    req(0<len(raw)<=1024*1024 and raw.endswith(b"\0"),"F3C_LOCAL_TREE")
    actual={}
    for line in raw[:-1].split(b"\0"):
        match=re.fullmatch(rb"100644 blob ([0-9a-f]{40})\t([^\x00\t\r\n]+)",line)
        req(match is not None,"F3C_LOCAL_TREE_ENTRY")
        name=match[2].decode("utf-8","strict")
        req(r8.safe_rel(name) and name not in actual,"F3C_LOCAL_TREE_PATH")
        actual[name]=match[1].decode("ascii")
    req(actual==pins,"F3C_LOCAL_TRACKED_SCOPE")
    for name,pin in pins.items():
        p=base/name
        req(p.resolve(strict=True)==p and r8.blob(r8.regular(p))==pin,"F3C_LOCAL_BLOB")
    req(cmd("rev-parse","HEAD").decode("ascii").strip()==head
        and not cmd("status","--porcelain","--untracked-files=no"),"F3C_LOCAL_HEAD_DRIFT")

def prepare_upper(upper,folder):
    # Upper contains exactly the four candidate blobs, not a second checkout.
    for rel,(alias,pin) in delta().items():
        value=r8.regular(folder/alias)
        req(r8.blob(value)==pin,"F3C_DELTA_HASH")
        dest=upper/rel.removeprefix(PREFIX)
        if dest.parent!=upper and not dest.parent.exists():
            dest.parent.mkdir(mode=0o700);os.chown(dest.parent,0,987);dest.parent.chmod(0o550)
        with dest.open("xb") as f:f.write(value)
        os.chown(dest,0,987);dest.chmod(0o440)
    os.chown(upper,0,987);upper.chmod(0o550)

def mount_app(work,parent_mount):
    req(os.geteuid()==0 and os.getpid()==1
        and os.readlink("/proc/self/ns/mnt")!=parent_mount
        and work.parent==Path("/tmp") and work.name.startswith("frfinance-f2b-r8-f3c-"),"F3C_NAMESPACE")
    mount_source_layer(work,APP,HERE)
    verify_files(r8.BASE,expected())
    print("F3C_SOURCE_OVERLAY=259_OF_259_PASS",flush=True)

def mount_source_layer(work,app,folder):
    req(os.geteuid()==0 and os.getpid()==1,"F3C_SOURCE_NAMESPACE")
    lower=work/"app-lower";upper=work/"app-upper";scratch=work/"app-work"
    for p in (lower,upper,scratch):p.mkdir(mode=0o700)
    prepare_upper(upper,folder)
    r8.f1.command(["mount","--bind",app,lower])
    r8.f1.command(["mount","-o","remount,bind,ro,nosuid,nodev,noexec",lower])
    r8.protected_mount(Path("/proc/self/mountinfo").read_text(),lower)
    opts="lowerdir="+str(lower)+",upperdir="+str(upper)+",workdir="+str(scratch)+",index=off,metacopy=off,redirect_dir=off,nosuid,nodev,noexec"
    req(all("," not in str(p) and ":" not in str(p) for p in (lower,upper,scratch)),"F3C_LAYER_PATH")
    r8.f1.command(["mount","-t","overlay","overlay","-o",opts,app])
    r8.f1.command(["mount","-o","remount,ro,nosuid,nodev,noexec",app])
    r8.protected_mount(Path("/proc/self/mountinfo").read_text(),app)

async def checked_role(target,ca):
    import asyncpg
    # Load exactly the verified candidate module, outside the app namespace
    # (the existing ASGI harness binds that namespace itself later).
    path=APP/"runtime_role_boundary.py"
    req(r8.blob(r8.regular(path))==delta()[PREFIX+path.name][1],"F3C_ROLE_MODULE")
    spec=importlib.util.spec_from_file_location("frfinance_private_role_boundary",path)
    mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
    parameters=mod.scope(target.dsn(),target.role,{"ENVIRONMENT":"staging"})
    conn=await asyncpg.connect(user=target.role,password=target.password,
        host="127.0.0.1",port=5433,database=target.database,ssl=r8.protected_context(ca),
        timeout=5,command_timeout=5)
    try:
        async with conn.transaction(readonly=True):
            await mod.verify(conn,parameters)
            row=await conn.fetchrow("SELECT current_setting('transaction_read_only') AS ro, ssl FROM pg_catalog.pg_stat_ssl WHERE pid=pg_backend_pid()")
            req(row is not None and row["ro"]=="on" and row["ssl"] is True,"F3C_ROLE_TLS_READONLY")
    finally:await conn.close(timeout=5)

def worker(work,binary,template,parent_net):
    print("R8_WORKER_STAGE=ENTRY",flush=True)
    r8.worker_access(work,binary,template)
    sys.path.insert(0,str(r8.SITE))
    import asyncpg,psycopg,uvicorn
    resolved=r8.targets(r8.r3.unique_json(sys.stdin.buffer.read(32769)),ci=False)
    ca=work/"pg-ca.crt"
    def check(stage):
        for target in resolved:
            try:asyncio.run(checked_role(target,ca))
            except RuntimeError as exc:
                reason=str(exc)
                if re.fullmatch(r"(?:R18|F3C)_[A-Z0-9_]{1,70}",reason):
                    print("R8_REASON="+target.role.upper()+"_"+reason,flush=True)
                raise
        print("F3C_ROLE_BOUNDARY_"+stage.upper()+"=3_OF_3_PASS",flush=True)
    r8.oracle_trial(binary,work/"asgi",database_url=resolved[0].dsn(),
        readonly_probe=check,template=template,parent_net=parent_net)

def namespace(work,binary,template,parent_net,parent_mount):
    req(os.geteuid()==0 and os.getpid()==1,"F3C_NAMESPACE_INIT")
    r8.f1.command(["ip","link","set","lo","up"]);r8.f1.private_namespace(parent_net)
    lower=r8.mount_scope(r8.ORIGINAL,r8.CANDIDATE,work,parent_mount,ci=False)
    baseline=r8.manifest(lower)
    for path in (r8.BASE,r8.VENV,r8.r3.CONFIG.parent):
        r8.f1.command(["mount","--bind",path,path])
        r8.f1.command(["mount","-o","remount,bind,ro,nosuid,nodev",path])
    mount_app(work,parent_mount)
    r8.pg_config_check()
    pre=subprocess.run(r8.unprivileged("frfinance",*r8.worker_command(
        r8.VENV/"bin/python3",work,binary,template,"--worker-access")),
        env=r8.ENV,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=15)
    r8.worker_report(pre,("R8_WORKER_ACCESS=PASS",))
    _,selected=r8.runtime_values()
    pg=subprocess.Popen(r8.unprivileged("postgres",*r8.pg_args()),env=r8.ENV,
        stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        deadline=time.monotonic()+35
        while True:
            req(pg.poll() is None and time.monotonic()<deadline,"F3C_PG_STARTUP")
            p=subprocess.run([str(r8.r3.PG_BIN/"pg_isready"),"-h","127.0.0.1","-p","5433",
                "-U","frc_ai_app","-d","frcaixinha_aistudio_dev"],env=r8.ENV,
                stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=5)
            if p.returncode==0:break
            time.sleep(.25)
        child=subprocess.run(r8.unprivileged("frfinance",r8.VENV/"bin/python3","-I","-B","-S",
            work/"code"/Path(__file__).name,"--worker",work,binary,template,parent_net),
            input=json.dumps(selected,separators=(",",":")).encode(),env=r8.ENV,
            stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=150)
        r8.worker_report(child,("R8_WORKER_ACCESS=PASS","F3C_ROLE_BOUNDARY_BEFORE=3_OF_3_PASS",
            "F3C_ROLE_BOUNDARY_AFTER=3_OF_3_PASS","F2B_ASGI_HEALTH=PASS_DATABASE_CONFIGURED",
            "F2_NEGATIVE_ROUTES=16_OF_16_PASS","F2_PRIVATE_HEADER_FILTER=PASS","F2_DATABASE_ATTEMPTS=0"))
    finally:
        if pg.poll() is None:
            pg.send_signal(signal.SIGINT)
            try:pg.wait(timeout=30)
            except subprocess.TimeoutExpired:
                pg.kill();pg.wait(timeout=5);raise r8.Blocked("F3C_PG_STOP_TIMEOUT")
        req(pg.returncode==0,"F3C_PG_STOP")
    req(r8.manifest(lower)==baseline,"F3C_PGDATA_DRIFT")
    for path in (r8.ORIGINAL,lower,APP):
        r8.protected_mount(Path("/proc/self/mountinfo").read_text(),path)
    req(not r8.f1.command(["ss","-ltnH"]).strip() and not r8.f1.command(["ss","-lunH"]).strip(),"F3C_LISTENER")
    verify_files(r8.BASE,expected())
    print("F3C_PRIVATE_ROLLBACK=PASS",flush=True)

def run():
    req(os.geteuid()==0 and platform.machine()=="aarch64"
        and "VERSION_CODENAME=noble" in Path("/etc/os-release").read_text().splitlines()
        and not sys.stdin.isatty() and not sys.stdout.isatty(),"F3C_ORACLE_MODE")
    req(sys.stdin.buffer.read(256)==(d.DEPLOY_APPROVAL+"\n").encode(),"F3C_APPROVAL")
    r8.f1.vm_identity();baseline=r8.f1.host_snapshot()
    req(baseline[0]==r8.r3.FIREWALL_PIN and baseline[1][-1]==r8.r3.CONTROL_PIN,"F3C_HOST_BASELINE")
    ident=r8.r4.verify_r3_manifests();r8.history_check(ident)
    r8.source_check();r8.venv_check();runtime,_=r8.runtime_values()
    ca=r8.tls_ca()
    template=HERE/"deploy-Caddyfile"
    req(r8.blob(r8.regular(template))==r8.TEMPLATE_BLOB,"F3C_TEMPLATE")
    try:
        with tempfile.TemporaryDirectory(prefix="frfinance-f2b-r8-f3c-",dir="/tmp") as tmp:
            work=Path(tmp);work.chmod(0o711)
            p=work/"pg-ca.crt";p.write_bytes(ca);p.chmod(0o444)
            state=work/"asgi";state.mkdir(mode=0o700);os.chown(state,997,987)
            binary,tpl=r8.stage_worker(work,r8.f1.acquire(work,"arm64",False),template)
            code=work/"code"
            for name in (Path(__file__).name,d.SELF,"frfinance_m18_15_f2b_runtime_pins.json",*d.DEPLOY_BLOBS):
                p=code/name
                with p.open("xb") as f:f.write(r8.regular(HERE/name))
                os.chown(p,0,987);p.chmod(0o440)
            rc,raw=r8.launch_namespace(["unshare","--net","--mount","--pid","--fork","--kill-child=SIGKILL",
                "--mount-proc","--propagation","private","/usr/bin/python3","-I","-B","-S",str(code/Path(__file__).name),
                "--namespace",str(work),str(binary),str(tpl),os.readlink("/proc/self/ns/net"),os.readlink("/proc/self/ns/mnt")])
            lines=raw.decode("ascii").splitlines()
            if rc:
                reasons=[line.split("=",1)[1] for line in lines if re.fullmatch(r"(?:R8|F3B3C)_REASON=[A-Z0-9_]{1,100}",line)]
                raise r8.Blocked(reasons[0] if reasons else "F3C_PRIVATE_TRIAL")
            req(all(lines.count(marker)==1 for marker in (
                "F3C_SOURCE_OVERLAY=259_OF_259_PASS","F3C_ROLE_BOUNDARY_BEFORE=3_OF_3_PASS",
                "F3C_ROLE_BOUNDARY_AFTER=3_OF_3_PASS","F2B_ASGI_HEALTH=PASS_DATABASE_CONFIGURED",
                "F2_NEGATIVE_ROUTES=16_OF_16_PASS","F2_DATABASE_ATTEMPTS=0","F3C_PRIVATE_ROLLBACK=PASS")),"F3C_PRIVATE_TRIAL")
            req(not any(p.is_mount() for p in (work/"lower",work/"app-lower",APP,r8.ORIGINAL,r8.CANDIDATE)),"F3C_HOST_MOUNT_LEAK")
    finally:
        req(r8.r4.verify_r3_manifests()==ident and r8.f1.host_snapshot()==baseline
            and r8.r3.protected_bytes(r8.r3.RUNTIME,runtime=True)==runtime,"F3C_HOST_DRIFT")
        r8.source_check();r8.venv_check()
    return d.canonical(RESULT)

def native(head):
    import frfinance_m18_15_f3b3c_operational as op
    cap=op.cap;cap.preflight(head)
    files=d.source_blobs(cap.ROOT,head,cap.PREFIX/"bin/git",definitions="deploy")
    verify_checkout(cap.ROOT,head,cap.PREFIX/"bin/git",expected())
    print("F3C_LOCAL_TRACKED_BLOBS=259_OF_259_PASS",flush=True)
    _,audit=d.downloaded("FR_Finance_Auditoria_OCI_Readonly",d.AUDIT_SHA)
    network=d.network_helper()
    req(input("Confirme a autorizacao: "+d.DEPLOY_APPROVAL+"\n").strip()==d.DEPLOY_APPROVAL,"F3C_CONFIRMATION")
    d.recover(network);cap.preflight(head)
    req(d.source_blobs(cap.ROOT,head,cap.PREFIX/"bin/git",definitions="deploy")==files,"F3C_LOCAL_DRIFT")
    verify_checkout(cap.ROOT,head,cap.PREFIX/"bin/git",expected())
    env=d.canonical({"audit":d.b64(audit),"bundle":d.b64(d.bundle(head,files,definitions="deploy"))})
    print("F3C_DISPATCH=PRIVATE_TRIAL_NO_RETRY",flush=True)
    try:
        rc,out=d.bounded(["proot-distro","login","debian","--",d.DEBIAN_PY,"-I","-B","-u","-c",
            files[d.SELF].decode("utf-8"),"--debian-deploy",head],payload=env,limit=d.MAX_FRAME,timeout=850)
        result=d.report(out,rc,definitions="deploy")
        req(result==d.canonical(RESULT),"F3C_RESULT")
    except BaseException:
        print("F3C_REMOTE_STATE=UNCONFIRMED_NO_RETRY",flush=True);raise
    cap.preflight(head)
    req(d.source_blobs(cap.ROOT,head,cap.PREFIX/"bin/git",definitions="deploy")==files,"F3C_LOCAL_DRIFT")
    verify_checkout(cap.ROOT,head,cap.PREFIX/"bin/git",expected())
    print("F3C_RESULT="+result.decode("ascii"))

def ci_worker(work,parent):
    req(os.environ.get("GITHUB_ACTIONS")=="true" and os.geteuid()==0 and os.getpid()==1
        and os.readlink("/proc/self/ns/mnt")!=parent and work.parent==Path("/tmp")
        and work.name.startswith("frfinance-f3c-ci-") and work.resolve(strict=True)==work,"F3C_CI_SCOPE")
    app=work/"fixture"
    mount_source_layer(work,app,work/"payload")
    for rel,(_,pin) in delta().items():
        req(r8.blob(r8.regular(app/rel.removeprefix(PREFIX)))==pin,"F3C_CI_BLOB")
    req((app/"untouched").read_bytes()==b"original untouched","F3C_CI_UNTOUCHED")
    probe="""import os,sys
from pathlib import Path
p=Path(sys.argv[1])
assert (p/'runtime_role_boundary.py').read_bytes()
assert (p/'routers/auth.py').read_bytes()
assert not os.access(p,os.W_OK)
assert not os.access(p/'runtime_role_boundary.py',os.W_OK)
"""
    r8.f1.command(["/usr/bin/setpriv","--reuid=997","--regid=987","--clear-groups",
        "--bounding-set=-all","--inh-caps=-all","--ambient-caps=-all","--no-new-privs",
        "/usr/bin/python3","-I","-B","-S","-c",probe,app])
    print("F3C_CI_SOURCE_READONLY=PASS",flush=True)

def ci():
    req(os.environ.get("GITHUB_ACTIONS")=="true" and os.geteuid()==0,"F3C_CI_ONLY")
    root=HERE.parents[1]
    verify_files(root,expected())
    with tempfile.TemporaryDirectory(prefix="frfinance-f3c-ci-",dir="/tmp") as tmp:
        work=Path(tmp);work.chmod(0o711)
        app=work/"fixture";app.mkdir(mode=0o700)
        (app/"routers").mkdir(mode=0o700)
        payload=work/"payload";payload.mkdir(mode=0o700)
        for rel,(alias,_) in delta().items():
            (payload/alias).write_bytes(r8.regular(root/rel))
            if not rel.endswith("runtime_role_boundary.py"):
                (app/rel.removeprefix(PREFIX)).write_bytes(b"old synthetic")
        (app/"untouched").write_bytes(b"original untouched")
        for p in (app,*app.rglob("*")):
            os.chown(p,0,987);p.chmod(0o550 if p.is_dir() else 0o440)
        baseline=r8.manifest(app)
        rc,raw=r8.launch_namespace(["unshare","--mount","--pid","--fork","--kill-child=SIGKILL",
            "--mount-proc","--propagation","private","/usr/bin/env","GITHUB_ACTIONS=true",
            "/usr/bin/python3","-I","-B","-S",str(Path(__file__).resolve()),
            "--ci-worker",str(work),os.readlink("/proc/self/ns/mnt")])
        req(rc==0 and raw.splitlines().count(b"F3C_CI_SOURCE_READONLY=PASS")==1,"F3C_CI_LAYER")
        req(r8.manifest(app)==baseline and not app.is_mount() and not (work/"app-lower").is_mount(),
            "F3C_CI_HOST_DRIFT")
    print("F3C_CI_SOURCE_OVERLAY_ROLLBACK=PASS")

def main(args):
    resource.setrlimit(resource.RLIMIT_CORE,(0,0));os.umask(0o077)
    if args==["--oracle-private"]:
        with contextlib.redirect_stdout(sys.stderr):raw=run()
        sys.stdout.buffer.write(d.wire(raw,remote=False,definitions="deploy"));sys.stdout.buffer.flush()
    elif len(args)==6 and args[0]=="--namespace":
        namespace(*(Path(p) for p in args[1:4]),*args[4:])
    elif len(args)==5 and args[0]=="--worker":
        worker(*(Path(p) for p in args[1:4]),args[4])
    elif args==["--ci-source-layer"]:ci()
    elif len(args)==3 and args[0]=="--ci-worker":ci_worker(Path(args[1]),args[2])
    elif len(args)==2 and args[0]=="--termux":
        native(d.hexhead(args[1]))
        print("F3C_RESTORE=NOT_EXECUTED\nF3C_PERMANENT_SERVICE_CHANGES=NONE\nF3C_PRODUCTION=BLOCKED")
    else:raise r8.Blocked("F3C_MODE")
if __name__=="__main__":
    try:
        for sig in (signal.SIGTERM,signal.SIGINT,signal.SIGHUP):signal.signal(sig,r8.interrupted)
        main(sys.argv[1:])
    except BaseException as exc:
        print("F3B3C_REASON="+(str(exc) if isinstance(exc,RuntimeError) and __import__("re").fullmatch("[A-Z0-9_]{1,100}",str(exc)) else "F3C_FAILURE_"+type(exc).__name__.upper()),flush=True)
        sys.exit(1)
