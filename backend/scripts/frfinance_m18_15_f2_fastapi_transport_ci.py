#!/usr/bin/env python3
"""F2 preparation: actual FastAPI source, NO database or Oracle execution.

The disposable CI namespace starts the existing ASGI application only.
The F1 template is retained byte-for-byte in the repository; derive an
F2 private-only candidate that strips the application's upstream HSTS.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from unittest.mock import patch

from frfinance_m18_15_private_https_ci import HOST, request, verify_adapted, require

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = ROOT / "infra/oci/staging-reuse/Caddyfile.template"
OFF = {
    "ENVIRONMENT": "staging", "PIX_REAL": "OFF",
    "PAGAMENTOS_REAIS": "OFF", "ATIVACAO_REAL": "OFF",
    "FR_FINANCE_PIX_REAL": "OFF", "FR_FINANCE_REAL_PAYMENTS": "OFF",
    "FR_FINANCE_REAL_USER_ACTIVATION": "OFF", "FR_FINANCE_REAL_MAIL": "OFF",
    "FRCAIXINHA_TEST_AUTH": "0", "FRCAIXINHA_TERMUX_LOCAL_API": "0",
    "FRCAIXINHA_CI_ISOLATED": "0", "AI_STUDIO_M2040_CI_EVIDENCE_READS": "0",
    "FR_FINANCE_ACCESS_MAIL_ENABLE": "OFF", "FR_FINANCE_ACCESS_MAIL_WORKER": "OFF",
    "FRC_MP_OCI_STAGING_ENABLED": "0", "FRC_MP_ACCEPT_LIVE_NOTIFICATIONS": "0",
    "AI_STUDIO_IN_APP_NOTIFICATIONS": "0",
}
NEGATIVES = [
    ("POST", "/api/health"), ("HEAD", "/api/health"),
    ("OPTIONS", "/api/health"), ("GET", "/api/health?x=1"),
    ("GET", "/api/health/"), ("GET", "/api/%68ealth"),
    ("GET", "/api//health"), ("GET", "/api/x/../health"),
    ("GET", "/api/v1/auth/status"), ("GET", "/api/health/checkpoint"),
    ("GET", "/docs"), ("GET", "/openapi.json"),
    ("GET", "/api/docs"), ("GET", "/api/redoc"),
    ("GET", "/api/health/runtime"), ("GET", "/api/health/features"),
]


def private_candidate(source):
    anchor = "            header_down -Set-Cookie\n"
    require(source.count(anchor) == 1 and
            "header_down -Strict-Transport-Security" not in source,
            "F2_TEMPLATE_ANCHOR")
    return source.replace(anchor, anchor +
                          "            header_down -Strict-Transport-Security\n")


def namespace_guard(parent):
    require(os.environ.get("GITHUB_ACTIONS") == "true" and os.geteuid() != 0
            and os.getpid() == 1 and not os.getgroups(), "F2_CI_NAMESPACE_ONLY")
    require(os.readlink("/proc/self/ns/net") != parent, "F2_NETNS_IDENTITY")
    status = Path("/proc/self/status").read_text()
    for key in ("CapEff", "CapPrm", "CapBnd"):
        require(re.search(r"^"+key+r":\s+0+$", status, re.M), "F2_CAPABILITIES")
    require(re.search(r"^NoNewPrivs:\s+1$", status, re.M), "F2_NO_NEW_PRIVS")
    def ip(*args):
        return json.loads(subprocess.check_output(["/usr/sbin/ip", "-j", *args],
                                                  timeout=5))
    links = ip("link", "show")
    require(len(links) == 1 and links[0]["ifname"] == "lo"
            and "UP" in links[0]["flags"], "F2_LOOPBACK_ONLY")
    for family in ("-4", "-6"):
        require(not ip(family, "route", "show", "table", "main"), "F2_EXTERNAL_ROUTE")


def wait_until(predicate, reason, seconds=20):
    deadline = time.monotonic()+seconds
    while not predicate():
        require(time.monotonic() < deadline, reason)
        time.sleep(.1)


def trial(binary, home, *, database_url="", readonly_probe=None):
    return _trial(binary, home, database_url=database_url, readonly_probe=readonly_probe,
                  source_root=ROOT, template=TEMPLATE, ci=True)


def oracle_trial(binary, home, *, database_url, readonly_probe, template, parent_net):
    """Private operator-only transport; no CI override or real session."""
    require(os.geteuid() == 997 and os.getegid() == 987 and not os.getgroups(),
            "F2_ORACLE_WORKER_ID")
    require(os.readlink("/proc/self/ns/net") != parent_net, "F2_ORACLE_NETNS")
    status = Path("/proc/self/status").read_text()
    for key in ("CapEff", "CapPrm", "CapBnd"):
        require(re.search(r"^"+key+r":\s+0+$", status, re.M), "F2_ORACLE_CAPS")
    require(re.search(r"^NoNewPrivs:\s+1$", status, re.M), "F2_ORACLE_NNP")
    links = json.loads(subprocess.check_output(["/usr/sbin/ip","-j","link","show"], timeout=5))
    require(len(links)==1 and links[0]["ifname"]=="lo" and "UP" in links[0]["flags"],
            "F2_ORACLE_LOOPBACK")
    for family in ("-4","-6"):
        require(not json.loads(subprocess.check_output(
            ["/usr/sbin/ip","-j",family,"route","show","table","main"], timeout=5)),
            "F2_ORACLE_ROUTE")
    require(bool(database_url) and callable(readonly_probe), "F2_ORACLE_PROBE")
    return _trial(binary, home, database_url=database_url, readonly_probe=readonly_probe,
                  source_root=Path("/opt/fr-finance/current"), template=template, ci=False)


def protected_app_namespace(package):
    # The reviewed repository has a namespace package (no __init__.py).
    # Bind only its verified directory, not arbitrary sys.path siblings.
    import importlib.machinery
    import types
    require(package.is_dir() and package.resolve(strict=True)==package
            and not (package/"__init__.py").exists() and "app" not in sys.modules,
            "F2_ORACLE_APP_PACKAGE")
    spec=importlib.machinery.ModuleSpec("app",loader=None,is_package=True)
    spec.submodule_search_locations=[str(package)]
    module=types.ModuleType("app")
    module.__spec__=spec
    module.__package__="app"
    module.__path__=[str(package)]
    sys.modules["app"]=module


def _trial(binary, home, *, database_url, readonly_probe, source_root, template, ci):
    # Configured mode is gated by CI or the dedicated private Oracle wrapper;
    # neither exposes a DB probe route.
    require((not database_url and readonly_probe is None) or
            (os.environ.get("GITHUB_ACTIONS") == "true" and
             bool(database_url) and callable(readonly_probe)) or
            (not ci and bool(database_url) and callable(readonly_probe)),
            "F2_CONFIGURED_CI_ONLY")
    # Environment is built from scratch before importing the real app.
    os.environ.clear()
    os.environ.update(OFF, PATH="/usr/bin:/bin", LC_ALL="C", HOME=str(home),
                      TMPDIR=str(home))
    if ci:
        os.environ["GITHUB_ACTIONS"] = "true"
    else:
        os.environ.update(FR_FINANCE_PIX_REAL="0", FR_FINANCE_REAL_USER_ACTIVATION="0",
                          FR_FINANCE_REAL_MAIL="0")
    if database_url:
        os.environ["DATABASE_URL"] = database_url
    os.chdir(home)
    if ci:
        sys.path.insert(0, str(source_root/"backend"))
    import asyncpg
    import psycopg
    import uvicorn

    db_attempts = []
    def deny_db(*args, **kwargs):
        db_attempts.append(True)
        raise RuntimeError("F2_DATABASE_FORBIDDEN")
    calls = []
    if readonly_probe is not None:
        readonly_probe("before")
    with patch.object(asyncpg, "connect", deny_db), \
         patch.object(asyncpg, "create_pool", deny_db), \
         patch.object(psycopg, "connect", deny_db), \
         patch.object(psycopg.Connection, "connect", deny_db), \
         patch.object(psycopg.AsyncConnection, "connect", deny_db):
        if not ci:
            # Load only the protected app package, never a writable backend
            # sibling or automatic .pth hook from the installed environment.
            protected_app_namespace(source_root/"backend"/"app")
        from app.main import app
        from app.config import settings
        require(settings.DATABASE_URL == database_url and not settings.SECRET_KEY
                and not settings.is_email_provider_configured
                and not settings.BACKEND_CORS_ORIGINS, "F2_EMPTY_CONFIG")
        require(sum(getattr(r, "path", None) == "/api/health"
                    and "GET" in getattr(r, "methods", ()) for r in app.routes)==1,
                "F2_HEALTH_ROUTE_IDENTITY")

        async def measured(scope, receive, send):
            if scope["type"] == "http":
                calls.append((scope["method"], scope["path"],
                              {k.lower() for k, _ in scope["headers"]}))
            await app(scope, receive, send)

        backend = uvicorn.Server(uvicorn.Config(
            measured, host="127.0.0.1", port=8000, lifespan="on",
            proxy_headers=False, access_log=False, log_level="critical",
            interface="asgi3", loop="asyncio"))
        thread = threading.Thread(target=backend.run, daemon=True)
        thread.start()
        caddy = None
        try:
            wait_until(lambda: backend.started, "F2_ASGI_STARTUP")
            candidate = private_candidate(template.read_text())
            cfg = home/"Caddyfile"
            cfg.write_text(candidate)
            print("F2_CANDIDATE_SHA256="+hashlib.sha256(cfg.read_bytes()).hexdigest(),flush=True)
            env = {"PATH":"/usr/bin:/bin","HOME":str(home),
                   "XDG_DATA_HOME":str(home/"data"),"XDG_CONFIG_HOME":str(home/"config"),
                   "XDG_CACHE_HOME":str(home/"cache"),"FR_FINANCE_API_FQDN":HOST,"LC_ALL":"C"}
            def cmd(*args):
                return subprocess.check_output([str(binary),*args],env=env,
                                               cwd=home,stderr=subprocess.PIPE,timeout=30)
            config = json.loads(cmd("adapt","--adapter","caddyfile","--config",str(cfg)))
            verify_adapted(config)
            adapted = home/"private.json"
            adapted.write_text(json.dumps(config))
            cmd("validate","--config",str(adapted))
            caddy = subprocess.Popen([str(binary),"run","--config",str(adapted)],
                                     cwd=home,env=env,stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL)
            cert = home/"data/caddy/pki/authorities/local/root.crt"
            context = None
            def ready():
                nonlocal context
                require(caddy.poll() is None, "F2_CADDY_EXITED")
                try:
                    ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                    ctx.load_verify_locations(cafile=str(cert))
                    with socket.create_connection(("127.0.0.1",8443),timeout=1) as raw:
                        with ctx.wrap_socket(raw,server_hostname=HOST):
                            pass
                    context=ctx
                    return True
                except OSError:
                    return False
            wait_until(ready,"F2_TLS_STARTUP",30)
            status, headers, body=request(context,"GET","/api/health",{
                "Authorization":"Bearer synthetic-not-a-session",
                "Cookie":"frcaixinha_session=synthetic-not-a-session",
                "Origin":"https://unapproved.invalid"})
            require(status==200,"F2_HEALTH_HTTP")
            require(json.loads(body)=={
                "status":"ONLINE","app":"FR Finance","framework":"FastAPI (Python)",
                "database_backend":"PostgreSQL com Row-Level Security (RLS)",
                "database_configured":bool(database_url),"environment":"sandbox-development"},
                "F2_HEALTH_CONTRACT")
            require(len(calls)==1 and calls[0][:2]==("GET","/api/health")
                    and not {b"authorization",b"cookie",b"origin"} & calls[0][2],
                    "F2_UPSTREAM_SCOPE")
            require("no-store" in headers.get("cache-control","") and
                    not {"strict-transport-security","set-cookie",
                         "access-control-allow-origin","access-control-allow-credentials"}
                        & headers.keys(), "F2_RESPONSE_SCOPE")
            for i,(method,path) in enumerate(NEGATIVES):
                status,_,_=request(context,method,path)
                require(status in (400,403,404,405,421) and len(calls)==1,
                        "F2_DENIED_ROUTE_"+str(i))
            require(not db_attempts,"F2_DATABASE_ATTEMPT")
            print("F2B_ASGI_HEALTH=PASS_DATABASE_CONFIGURED" if database_url else
                  "F2_REAL_ASGI_HEALTH=PASS_DATABASE_UNCONFIGURED",flush=True)
            print("F2_NEGATIVE_ROUTES=16_OF_16_PASS",flush=True)
            print("F2_PRIVATE_HEADER_FILTER=PASS",flush=True)
        finally:
            if caddy is not None and caddy.poll() is None:
                caddy.terminate()
                try:
                    caddy.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    caddy.kill()
                    caddy.wait(timeout=5)
            backend.should_exit=True
            thread.join(timeout=15)
            require(not thread.is_alive(),"F2_ASGI_SHUTDOWN")
        require(not db_attempts,"F2_DATABASE_ATTEMPT_AT_SHUTDOWN")
    if readonly_probe is not None:
        readonly_probe("after")
    for port in (80,443,2019,8000,8443) + (() if database_url else (5433,)):
        with socket.socket() as sock:
            sock.settimeout(.5)
            require(sock.connect_ex(("127.0.0.1",port))!=0,"F2_LISTENER_REMAINED")
    print("F2_DATABASE_ATTEMPTS=0",flush=True)


def main():
    require(len(sys.argv)==3,"F2_ARGUMENTS")
    namespace_guard(sys.argv[2])
    binary=Path(sys.argv[1]).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="frfinance-f2-ci-") as tmp:
        trial(binary,Path(tmp))
    print("F2_CI_ONLY=PASS",flush=True)
    print("ORACLE_REAL_RUNTIME=NOT_AUTHORIZED PRODUCTION=BLOCKED",flush=True)


if __name__=="__main__":
    main()
