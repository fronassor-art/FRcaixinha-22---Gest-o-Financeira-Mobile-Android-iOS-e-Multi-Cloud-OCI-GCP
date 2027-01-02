#!/usr/bin/env python3
"""CI-only Caddy rehearsal; synthetic backend, isolated CA, no Oracle or DB."""
import hashlib
import http.client
import json
import os
from pathlib import Path
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOST = "api.frfinance.invalid"
ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = ROOT / "infra/oci/staging-reuse/Caddyfile.template"


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def verify_adapted(config):
    require(config.get("admin", {}).get("disabled") is True, "ADMIN_SCOPE")
    servers = config["apps"]["http"]["servers"]
    require(len(servers) == 1, "SERVER_COUNT")
    server = next(iter(servers.values()))
    require(server.get("listen") == ["127.0.0.1:8443"], "LISTENER_SCOPE")
    require(set(server.get("protocols", [])) == {"h1", "h2"}, "PROTOCOL_SCOPE")
    require(server.get("automatic_https", {}).get("disable_redirects") is True,
            "REDIRECT_SCOPE")
    policies = config["apps"]["tls"]["automation"]["policies"]
    require(bool(policies) and all(p.get("issuers") and
            all(i.get("module") == "internal" for i in p["issuers"])
            for p in policies), "ISSUER_SCOPE")
    authorities = config.get("apps", {}).get("pki", {}).get("certificate_authorities", {})
    require(authorities.get("local", {}).get("install_trust") is False, "CA_TRUST_SCOPE")


class Backend(BaseHTTPRequestHandler):
    calls = []
    def do_GET(self):
        self.calls.append((self.path, tuple(k.lower() for k in self.headers)))
        self.send_response(200)
        self.send_header("Set-Cookie", "synthetic=1")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Credentials", "true")
        self.end_headers()
        self.wfile.write(b"FR_FINANCE_SYNTHETIC_HEALTH")
    def log_message(self, *args):
        pass


def request(ctx, method, path, headers=None):
    conn = http.client.HTTPSConnection(HOST, 8443, context=ctx, timeout=3)
    conn._create_connection = lambda addr, *a, **kw: socket.create_connection(
        ("127.0.0.1", 8443), timeout=3)
    try:
        conn.request(method, path, headers=headers or {})
        res = conn.getresponse()
        return res.status, {k.lower(): v for k, v in res.getheaders()}, res.read(4096)
    finally:
        conn.close()


def run_trial(binary, template=TEMPLATE):
    require(os.geteuid() != 0, "TRIAL_UNPRIVILEGED_ONLY")
    binary = Path(binary).resolve(strict=True)
    require(binary.is_file() and os.access(binary, os.X_OK), "CADDY_BINARY_REQUIRED")
    print("CADDY_BINARY_SHA256=" + hashlib.sha256(binary.read_bytes()).hexdigest(), flush=True)
    with tempfile.TemporaryDirectory(prefix="frfinance-https-ci-") as tmp:
        home = Path(tmp)
        env = {"PATH": "/usr/bin:/bin", "HOME": tmp, "XDG_DATA_HOME": tmp+"/data",
               "XDG_CONFIG_HOME": tmp+"/config", "XDG_CACHE_HOME": tmp+"/cache",
               "FR_FINANCE_API_FQDN": HOST, "LC_ALL": "C"}
        def cmd(*args):
            return subprocess.run([str(binary), *args], env=env, cwd=home,
                                  check=True, capture_output=True, timeout=40)
        print(cmd("version").stdout.decode().strip(), flush=True)
        config = json.loads(cmd("adapt", "--adapter", "caddyfile",
                                "--config", str(template)).stdout)
        verify_adapted(config)
        config_path = home / "private.json"
        config_path.write_text(json.dumps(config))
        cmd("validate", "--config", str(config_path))
        Backend.calls = []
        backend = ThreadingHTTPServer(("127.0.0.1", 8000), Backend)
        thread = threading.Thread(target=backend.serve_forever, daemon=True)
        thread.start()
        process = None
        try:
            process = subprocess.Popen([str(binary), "run", "--config", str(config_path)],
                                       env=env, cwd=home, stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL)
            cert = home / "data/caddy/pki/authorities/local/root.crt"
            deadline = time.monotonic() + 30
            while True:
                require(process.poll() is None, "CADDY_EXITED")
                require(time.monotonic() < deadline, "TLS_START_TIMEOUT")
                try:
                    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                    ctx.load_verify_locations(cafile=str(cert))
                    with socket.create_connection(("127.0.0.1", 8443), timeout=1) as raw:
                        with ctx.wrap_socket(raw, server_hostname=HOST):
                            pass
                    break
                except (OSError, ssl.SSLError):
                    time.sleep(.25)
            for negative_context, hostname in (
                (ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT), HOST),
                (ctx, "wrong.frfinance.invalid"),
            ):
                try:
                    with socket.create_connection(("127.0.0.1", 8443), timeout=3) as raw:
                        with negative_context.wrap_socket(raw, server_hostname=hostname):
                            pass
                except ssl.SSLError:
                    continue
                raise RuntimeError("TLS_NEGATIVE_ACCEPTED")
            print("PRIVATE_TLS_NEGATIVES=2_OF_2_PASS", flush=True)
            status, headers, body = request(ctx, "GET", "/api/health", {
                "Authorization":"Bearer synthetic", "Cookie":"test=1",
                "Origin":"https://unapproved.invalid"})
            require(status == 200 and body == b"FR_FINANCE_SYNTHETIC_HEALTH", "HEALTH_ROUTE")
            require(len(Backend.calls) == 1 and Backend.calls[0][0] == "/api/health",
                    "UPSTREAM_COUNT")
            require(not ({"authorization","cookie","origin"} & set(Backend.calls[0][1])),
                    "UPSTREAM_HEADER")
            require(not ({"set-cookie","access-control-allow-origin",
                          "access-control-allow-credentials"} & set(headers)),
                    "DOWNSTREAM_HEADER")
            require("no-store" in headers.get("cache-control",""), "CACHE_POLICY")
            cases = [("POST","/api/health"),("HEAD","/api/health"),
                     ("OPTIONS","/api/health"),("GET","/api/health?x=1"),
                     ("GET","/api/health/"),("GET","/api/%68ealth"),
                     ("GET","/api//health"),("GET","/api/x/../health"),
                     ("GET","/api/v1/auth/status"),("GET","/api/health/checkpoint"),
                     ("GET","/docs"),("GET","/openapi.json")]
            for i,(method,path) in enumerate(cases):
                status,_,_ = request(ctx,method,path)
                require(status in (400,403,404,405,421) and len(Backend.calls)==1,
                        "DENY_ROUTE_"+str(i))
            for port in (80,443,2019):
                with socket.socket() as sock:
                    sock.settimeout(1)
                    require(sock.connect_ex(("127.0.0.1",port)) != 0, "EXTRA_LISTENER")
            print("PRIVATE_HTTPS_SYNTHETIC_ROUTE_MATRIX=PASS", flush=True)
            print("PRIVATE_HTTPS_NEGATIVE_ROUTES=12_OF_12_PASS", flush=True)
        finally:
            if process is not None and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
            backend.shutdown()
            backend.server_close()
            thread.join(timeout=3)
    print("ORACLE_RUNTIME_ATTESTED=NO PUBLIC_HTTPS_AUTHORIZED=NO PRODUCTION=BLOCKED")


def main():
    require(os.environ.get("GITHUB_ACTIONS") == "true" and os.geteuid() != 0,
            "CI_UNPRIVILEGED_ONLY")
    run_trial(sys.argv[1])


if __name__ == "__main__":
    main()
