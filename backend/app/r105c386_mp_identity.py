"""R105C386: a local, operator-only identity probe. No financial permission.

No automatic credential access or provider traffic; disabled by default.
Requires a short-lived root-provisioned permit; never returns token or IDs.
"""
from __future__ import annotations
import asyncio
from dataclasses import dataclass, field
from hashlib import sha256
from hmac import compare_digest
import http.client
import json
import os
from pathlib import Path
import re
import socket
import stat
import struct
import threading
import time
from uuid import UUID
from fastapi import APIRouter, Request, HTTPException
from . import r105c382_systemd_mp as custody
from .m40840_financial_sql_release_no_go import require_nonproduction_financial_sql
from .member_readonly_pilot import IDENTITY_ROUTE, IDENTITY_ENABLE, identity_probe_http_allowed

ROUTE=IDENTITY_ROUTE
ENABLE=IDENTITY_ENABLE
SOCKET_DIR=Path("/run/frfinance-mp-identity")
SOCKET_PATH=SOCKET_DIR/"caddy.sock"
UPSTREAM_HOST="frfinance-mp-identity.internal"
HEX=re.compile(r"[0-9a-f]{64}\Z")
MP_ID=re.compile(r"[1-9][0-9]{0,39}\Z")
router=APIRouter()
_lock=threading.Lock()
_used=False

class ProbeBlocked(RuntimeError):
    pass

def _block():
    return ProbeBlocked("R105C386_IDENTITY_ONLY_BLOCKED")

@dataclass(frozen=True,repr=False)
class Permit:
    tenant_id: str
    fingerprint: str
    nonce_digest: str
    expires: int
    def __repr__(self):
        return "Permit(redacted=True)"

@dataclass(frozen=True,repr=False)
class IdentityMaterial:
    account_id: str
    token: str=field(repr=False)
    def __repr__(self):
        return "IdentityMaterial(redacted=True)"

def _enabled():
    env=os.environ
    try:
        require_nonproduction_financial_sql(env)
        return (identity_probe_http_allowed(env) and env.get(ENABLE)=="1" and env.get("ENVIRONMENT")=="staging"
                and env.get("PRODUCTION")=="BLOCKED"
                and env.get("FR_FINANCE_REAL_PAYMENTS")=="OFF"
                and env.get("FR_FINANCE_PIX_REAL")=="0"
                and env.get("FR_FINANCE_REAL_USER_ACTIVATION")=="0"
                and env.get("FRCAIXINHA_TEST_AUTH") in (None,"","0","OFF")
                and env.get("CREDENTIALS_DIRECTORY")==custody.CREDENTIAL_DIR
                and os.geteuid()!=0)
    except Exception:
        return False

def _permit(raw,now):
    try:
        doc=json.loads(raw,object_pairs_hook=custody._unique)
        if (type(doc) is not dict or set(doc)!={"version","purpose","official_tenant_id",
                "account_fingerprint","nonce_sha256","issued_at","expires_at"}
                or type(doc["version"]) is not int or doc["version"]!=1
                or doc["purpose"]!="OFFICIAL_TENANT_IDENTITY_ONLY"
                or type(doc["official_tenant_id"]) is not str
                or str(UUID(doc["official_tenant_id"]))!=doc["official_tenant_id"]
                or any(type(doc[k]) is not str or not HEX.fullmatch(doc[k])
                       for k in ("account_fingerprint","nonce_sha256"))
                or type(doc["issued_at"]) is not int or type(doc["expires_at"]) is not int
                or not doc["issued_at"]<=now<doc["expires_at"]
                or not 0<doc["expires_at"]-doc["issued_at"]<=600):
            raise _block()
        return Permit(doc["official_tenant_id"],doc["account_fingerprint"],
                      doc["nonce_sha256"],doc["expires_at"])
    except Exception:
        raise _block() from None

def _material(raw,permit):
    # No synthetic M3100 binding, no inferred OAuth consent.
    try:
        doc=json.loads(raw,object_pairs_hook=custody._unique)
        if (type(doc) is not dict or set(doc)!=custody._FIELDS
                or type(doc["version"]) is not int or doc["version"]!=1
                or doc["purpose"]!="TENANT_FINANCIAL"
                or doc["tenant_id"]!=permit.tenant_id
                or type(doc["provider_account_id"]) is not str
                or not MP_ID.fullmatch(doc["provider_account_id"])
                or not compare_digest(sha256(doc["provider_account_id"].encode("ascii")).hexdigest(),
                                      permit.fingerprint)
                or type(doc["access_token"]) is not str
                or not custody._TOKEN.fullmatch(doc["access_token"])):
            raise _block()
        return IdentityMaterial(doc["provider_account_id"],doc["access_token"])
    except Exception:
        raise _block() from None

# R105C390-A: existing Caddy is a DynamicUser systemd service.
# Trust the root-managed /run path and exact kernel peer cgroup, never a
# hardcoded dynamic UID, arbitrary peer, or elevated service privilege.
CADDY_CGROUP="0::/system.slice/caddy.service"

def _socket_precheck():
    parent=SOCKET_DIR.parent.lstat()
    directory=SOCKET_DIR.lstat()
    endpoint=SOCKET_PATH.lstat()
    owner=directory.st_uid
    if (not stat.S_ISDIR(parent.st_mode) or parent.st_uid!=0 or parent.st_mode&0o022
            or not stat.S_ISDIR(directory.st_mode) or owner in (0,os.geteuid())
            or directory.st_gid!=os.getegid() or stat.S_IMODE(directory.st_mode)!=0o750
            or not stat.S_ISSOCK(endpoint.st_mode) or endpoint.st_uid!=owner
            or endpoint.st_gid!=os.getegid() or stat.S_IMODE(endpoint.st_mode)!=0o660):
        raise _block()
    for path in (SOCKET_DIR,SOCKET_PATH):
        if {"system.posix_acl_access","system.posix_acl_default"} & set(
                os.listxattr(path,follow_symlinks=False)):
            raise _block()
    return (owner,directory.st_dev,directory.st_ino,endpoint.st_dev,endpoint.st_ino)

def _peer_is_caddy(pid,uid,endpoint):
    if pid<=1 or uid!=endpoint[0] or uid in (0,os.geteuid()):
        return False
    try:
        return Path(f"/proc/{pid}/cgroup").read_text().splitlines()==[CADDY_CGROUP]
    except (OSError,UnicodeError):
        return False

class _PrivateConnection(http.client.HTTPConnection):
    def __init__(self):
        super().__init__(UPSTREAM_HOST,timeout=5)
    def connect(self):
        endpoint=_socket_precheck()
        sock=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
        try:
            sock.settimeout(5)
            sock.connect(str(SOCKET_PATH))
            pid,uid,_=struct.unpack("3i",sock.getsockopt(
                socket.SOL_SOCKET,socket.SO_PEERCRED,struct.calcsize("3i")))
            if not _peer_is_caddy(pid,uid,endpoint) or _socket_precheck()!=endpoint:
                raise _block()
            self.sock=sock
        except BaseException:
            sock.close()
            raise

def _identity_get(material):
    conn=None
    try:
        conn=_PrivateConnection()
        conn.request("GET","/users/me",headers={
            "Host":UPSTREAM_HOST,"Authorization":"Bearer "+material.token,
            "Accept":"application/json","Accept-Encoding":"identity","Connection":"close"})
        response=conn.getresponse()
        if (response.status!=200 or response.getheader("Content-Encoding","identity")!="identity"
                or response.getheader("Content-Type","").split(";",1)[0].strip().lower()
                !="application/json"):
            raise _block()
        raw=response.read(custody._MAX_RESPONSE+1)
        if not 0<len(raw)<=custody._MAX_RESPONSE:
            raise _block()
        obj=json.loads(raw,object_pairs_hook=custody._unique)
        if (type(obj) is not dict or type(obj.get("id")) not in (str,int)
                or str(obj["id"])!=material.account_id or obj.get("site_id")!="MLB"):
            raise _block()
    except Exception:
        raise _block() from None
    finally:
        if conn is not None:
            conn.close()

def _local_request(request):
    h=request.headers
    return (request.client is not None and request.client.host=="127.0.0.1"
            and request.url.path==ROUTE and not request.url.query
            and h.getlist("host")==["127.0.0.1:8000"]
            and h.getlist("content-length") in ([],["0"])
            and all(not k.startswith("x-forwarded-") and k not in
                    ("forwarded","transfer-encoding") for k in h.keys()))

def _consume():
    global _used
    with _lock:
        if _used:
            raise _block()
        _used=True

@router.post(ROUTE,include_in_schema=False)
async def operator_identity(request: Request):
    if not _enabled() or not _local_request(request):
        raise HTTPException(404,"Not found")
    try:
        values=request.headers.getlist("x-fr-identity-probe")
        if len(values)!=1 or not HEX.fullmatch(values[0]):
            raise _block()
        permit=_permit(custody._read_credential(custody.CREDENTIAL_DIR,os.geteuid(),
                       name=custody.IDENTITY_PERMIT_ID),int(time.time()))
        if not compare_digest(sha256(values[0].encode("ascii")).hexdigest(),permit.nonce_digest):
            raise _block()
        _consume()
    except Exception:
        raise HTTPException(404,"Not found") from None
    try:
        material=_material(custody._read_credential(custody.CREDENTIAL_DIR,os.geteuid()),permit)
        if int(time.time())>=permit.expires:
            raise _block()
        await asyncio.to_thread(_identity_get,material)
    except Exception:
        raise HTTPException(503,"Identity unavailable") from None
    return {"identity_verified":True,"financial_authorization":False}
