#!/usr/bin/env python3
"""R76: CI-only real pool + Uvicorn + Caddy in one disposable PG18 network.
No operational CLI, installation, public certificate, real session or cutover.
R75.6 is preserved byte-for-byte; its receipt is not a production grant.
"""
import asyncio
import json
import os
from pathlib import Path
import re
import socket
import ssl
import subprocess

import frfinance_m18_15_f2_fastapi_transport_ci as f2
import frfinance_m18_15_private_https_ci as https
import frfinance_m18_15_f3b4_r75_private_integration as r75

def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)

def ci_scope(parent_net):
    require(os.environ.get("GITHUB_ACTIONS")=="true" and os.geteuid()!=0
        and not os.getgroups() and os.readlink("/proc/self/ns/net")!=parent_net,
        "R76_CI_ONLY")
    status=Path("/proc/self/status").read_text()
    require(all(re.search(r"^"+key+r":\s+0+$",status,re.M)
        for key in ("CapEff","CapPrm","CapBnd"))
        and re.search(r"^NoNewPrivs:\s+1$",status,re.M),"R76_CAPS")
    def ip(*args):
        return json.loads(subprocess.check_output(["/usr/sbin/ip","-j",*args],timeout=5))
    links=ip("link","show")
    require(len(links)==1 and links[0]["ifname"]=="lo" and "UP" in links[0]["flags"],
        "R76_LOOPBACK")
    for family in ("-4","-6"):
        require(not ip(family,"route","show","table","main"),"R76_ROUTE")

def check_health(status,headers,body,calls):
    require(status==200 and json.loads(body)=={
        "status":"ONLINE","app":"FR Finance","framework":"FastAPI (Python)",
        "database_backend":"PostgreSQL com Row-Level Security (RLS)",
        "database_configured":True,"environment":"sandbox-development"},"R76_HEALTH")
    require(len(calls)==1 and calls[0][:2]==("GET","/api/health")
        and not {b"authorization",b"cookie",b"origin"} & calls[0][2],"R76_UPSTREAM")
    require("no-store" in headers.get("cache-control","") and not
        {"strict-transport-security","set-cookie","access-control-allow-origin",
         "access-control-allow-credentials"} & headers.keys(),"R76_HEADERS")

def check_denied(status,calls):
    require(status in (400,403,404,405,421) and len(calls)==1,"R76_DENIED_ROUTE")

def tls_context(cert):
    ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.load_verify_locations(cafile=str(cert))
    return ctx

def handshake(ctx,hostname):
    with socket.create_connection(("127.0.0.1",8443),timeout=2) as raw:
        with ctx.wrap_socket(raw,server_hostname=hostname) as peer:
            require(peer.version() in ("TLSv1.2","TLSv1.3"),"R76_TLS_VERSION")

def tls_negatives(ctx):
    for bad,host in ((ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT),https.HOST),
                     (ctx,"wrong.frfinance.invalid")):
        try:handshake(bad,host)
        except ssl.SSLError:continue
        raise RuntimeError("R76_TLS_NEGATIVE_ACCEPTED")

async def wait_ready(predicate,reason,seconds):
    deadline=asyncio.get_running_loop().time()+seconds
    while not await predicate():
        require(asyncio.get_running_loop().time()<deadline,reason)
        await asyncio.sleep(.15)

async def metadata(conn):
    async with conn.transaction(readonly=True):
        return r75.app_row(await conn.fetchrow(r75.POOL_SQL))

async def transport(binary,template,home):
    import uvicorn
    from app.main import app
    from app import database
    require(os.environ.get("ENVIRONMENT")=="staging" and
        os.environ.get("FRCAIXINHA_TEST_AUTH")=="0","R76_ENV")
    calls=[]
    async def measured(scope,receive,send):
        if scope["type"]=="http":
            calls.append((scope["method"],scope["path"],
                {k.lower() for k,_ in scope["headers"]}))
        await app(scope,receive,send)
    # Preserve the same event loop for actual asyncpg connections and ASGI.
    server=uvicorn.Server(uvicorn.Config(measured,host="127.0.0.1",port=8000,
        lifespan="off",proxy_headers=False,access_log=False,log_level="critical",
        interface="asgi3",loop="asyncio"))
    env={"PATH":"/usr/bin:/bin","LC_ALL":"C","HOME":str(home),
        "XDG_DATA_HOME":str(home/"data"),"XDG_CONFIG_HOME":str(home/"config"),
        "XDG_CACHE_HOME":str(home/"cache"),"FR_FINANCE_API_FQDN":https.HOST}
    def caddy_cmd(*args):
        return subprocess.check_output([str(binary),*args],env=env,cwd=home,
            stderr=subprocess.DEVNULL,timeout=30)
    cfg=home/"Caddyfile"
    cfg.write_text(f2.private_candidate(template.read_text()))
    adapted=json.loads(await asyncio.to_thread(caddy_cmd,"adapt","--adapter","caddyfile",
        "--config",str(cfg)))
    https.verify_adapted(adapted)
    config=home/"private.json";config.write_text(json.dumps(adapted))
    await asyncio.to_thread(caddy_cmd,"validate","--config",str(config))
    async with app.router.lifespan_context(app):
        pool=await database.get_db_pool()
        task=None;proxy=None
        try:
            # Keep two physical read-only probe connections alive during HTTPS.
            async with pool.acquire() as a,pool.acquire() as b:
                before=await asyncio.gather(metadata(a),metadata(b))
                require(len(set(before))==2,"R76_POOL_PHYSICAL")
                task=asyncio.create_task(server.serve())
                async def backend_ready():
                    require(not task.done(),"R76_UVICORN_EXIT")
                    return server.started
                await wait_ready(backend_ready,"R76_UVICORN_START",20)
                proxy=await asyncio.create_subprocess_exec(str(binary),"run","--config",str(config),
                    cwd=home,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                cert=home/"data/caddy/pki/authorities/local/root.crt"
                ctx=None
                async def proxy_ready():
                    nonlocal ctx
                    require(proxy.returncode is None and not task.done(),"R76_PROXY_EXIT")
                    try:
                        ctx=tls_context(cert)
                        await asyncio.to_thread(handshake,ctx,https.HOST)
                        return True
                    except OSError:return False
                await wait_ready(proxy_ready,"R76_TLS_START",30)
                await asyncio.to_thread(tls_negatives,ctx)
                status,headers,body=await asyncio.to_thread(https.request,ctx,"GET","/api/health",{
                    "Authorization":"Bearer synthetic-not-a-session",
                    "Cookie":"frcaixinha_session=synthetic-not-a-session",
                    "Origin":"https://unapproved.invalid"})
                check_health(status,headers,body,calls)
                for method,path in f2.NEGATIVES:
                    status,_,_=await asyncio.to_thread(https.request,ctx,method,path)
                    check_denied(status,calls)
                after=await asyncio.gather(metadata(a),metadata(b))
                require(before==after and len(calls)==1,"R76_POOL_DURING_HTTPS")
                print("R76_CI_TLS_NEGATIVES=2_OF_2_PASS",flush=True)
                print("R76_CI_NEGATIVE_ROUTES=16_OF_16_PASS",flush=True)
                print("R76_CI_REAL_POOL_DURING_HTTPS=PASS",flush=True)
            async with pool.acquire() as reused:
                require(await metadata(reused) in before,"R76_POOL_REUSE")
        finally:
            try:
                if proxy is not None and proxy.returncode is None:
                    proxy.terminate()
                    try:await asyncio.wait_for(proxy.wait(),10)
                    except asyncio.TimeoutError:
                        proxy.kill();await asyncio.wait_for(proxy.wait(),5)
                        raise RuntimeError("R76_PROXY_STOP_TIMEOUT")
            finally:
                try:
                    if task is not None:
                        server.should_exit=True
                        await asyncio.wait_for(task,20)
                finally:
                    await asyncio.wait_for(database.close_db_pool(),15)
    require(database._db_pool is None and database._db_pool_binding is None,"R76_POOL_CLOSE")
    for port in (80,443,2019,8000,8443):
        with socket.socket() as sock:
            sock.settimeout(.5)
            require(sock.connect_ex(("127.0.0.1",port))!=0,"R76_LISTENER_REMAINED")
    print("R76_CI_TRANSPORT_CLEANUP=PASS",flush=True)

async def ci_trial(values,ca,home,package,binary,template,parent_net):
    ci_scope(parent_net)
    require(binary.is_file() and os.access(binary,os.X_OK) and template.is_file()
        and home.is_dir(),"R76_FIXTURE")
    await r75.probe_app(values,ca,home,package)
    print("R75_CI_REAL_POOL_ASGI=PASS",flush=True)
    await transport(binary,template,home)
