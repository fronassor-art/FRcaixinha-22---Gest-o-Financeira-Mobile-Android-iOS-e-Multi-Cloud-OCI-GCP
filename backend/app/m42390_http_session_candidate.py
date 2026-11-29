"""M42390 isolated ASGI contract. Never mount in the operational FastAPI app."""
from dataclasses import asdict
from hashlib import sha256
import json
import os
import re
from uuid import UUID

from fastapi import FastAPI, Request
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse

from app.m42370_session_context_candidate import SessionIntent, canonical
from app.m42270_password_recovery_candidate import RecoveryDenied

PREFIX="/ci/m42390"
MAX_BODY=4096
FIELDS=frozenset(SessionIntent.__dataclass_fields__)
UUID_FIELDS=("actor","nonce","tenant","grant","request")
ACTIONS=("CONTEXT_READ","LOGOUT")


def gate():
    expected={"GITHUB_ACTIONS":"true","FRCAIXINHA_CI_ISOLATED":"1",
              "CI_M42390_HTTP":"1","CI_M42370_DISPOSABLE":"1",
              "PIX_REAL":"OFF","PAGAMENTOS_REAIS":"OFF","ATIVACAO_REAL":"OFF"}
    if any(os.environ.get(k)!=v for k,v in expected.items()):
        raise RuntimeError("M42390_DISPOSABLE_ONLY")


def uuid_value(value):
    if type(value) is not str or len(value)!=36:
        raise ValueError("invalid")
    u=UUID(value)
    if str(u)!=value or not u.int:
        raise ValueError("invalid")
    return u


def intent_from_wire(data):
    if type(data) is not dict or set(data)!=FIELDS:
        raise ValueError("invalid")
    values=dict(data)
    for f in UUID_FIELDS:
        if values[f] is None and f in ("tenant","grant","request"):
            continue
        values[f]=uuid_value(values[f])
    c=SessionIntent(**values)
    canonical(c)
    return c


def intent_wire(c):
    canonical(c)
    return {k:str(v) if isinstance(v,UUID) else v for k,v in asdict(c).items()}


def exact_hex(value,n):
    if type(value) is not str or len(value)!=n or not re.fullmatch("[0-9a-f]+",value):
        raise ValueError("invalid")
    return bytes.fromhex(value)


def session_proof(c,sid,bearer,nonce,action):
    if type(sid) is not UUID or not sid.int or type(nonce) is not UUID or not nonce.int or action not in ACTIONS:
        raise RecoveryDenied("M42390_PROOF")
    exact_hex(bearer,64)
    return b"FR_FINANCE_M42390_REQUEST_V1\x00"+json.dumps({
        "context":sha256(canonical(c)).hexdigest(),"session":str(sid),
        "bearer_digest":sha256(bearer.encode("ascii")).hexdigest(),
        "nonce":str(nonce),"action":action},sort_keys=True,separators=(",",":")).encode("ascii")


def unique_pairs(pairs):
    result={}
    for k,v in pairs:
        if k in result:
            raise ValueError("invalid")
        result[k]=v
    return result


def reject_constant(value):
    raise ValueError("invalid")


class BadRequest(ValueError):
    pass


async def payload(request,fields):
    if (request.url.scheme!="https" or request.headers.getlist("host")!=["testserver"]
            or request.url.query or request.headers.getlist("cookie")
            or request.headers.getlist("origin") or request.headers.getlist("content-encoding")
            or request.headers.getlist("content-type")!=["application/json"]):
        raise BadRequest()
    length=request.headers.getlist("content-length")
    if length and (len(length)!=1 or not re.fullmatch(r"[0-9]{1,5}",length[0])
                   or int(length[0])>MAX_BODY):
        raise BadRequest()
    body=bytearray()
    async for chunk in request.stream():
        if len(body)+len(chunk)>MAX_BODY:
            raise BadRequest()
        body.extend(chunk)
    if length and len(body)!=int(length[0]):
        raise BadRequest()
    try:
        data=json.loads(body.decode("utf-8"),object_pairs_hook=unique_pairs,parse_constant=reject_constant)
    except (ValueError,UnicodeError,RecursionError):
        raise BadRequest() from None
    if type(data) is not dict or set(data)!=set(fields):
        raise BadRequest()
    return data


def bearer_header(request,required):
    values=request.headers.getlist("authorization")
    if not required:
        if values:
            raise BadRequest()
        return None
    if len(values)!=1 or not re.fullmatch(r"Bearer [0-9a-f]{64}",values[0]):
        raise RecoveryDenied("M42390_AUTH")
    return values[0][7:]


def response(body,status=200):
    return JSONResponse(body,status_code=status,headers={"Cache-Control":"no-store",
        "Pragma":"no-cache","X-Content-Type-Options":"nosniff",
        "Referrer-Policy":"no-referrer"})


def create_ci_app(*,issue,redeem,session_action):
    gate()
    api=FastAPI(docs_url=None,redoc_url=None,openapi_url=None,redirect_slashes=False)

    @api.middleware("http")
    async def envelope(request,call_next):
        try:
            gate()
        except RuntimeError:
            return response({"error":"unavailable"},503)
        out=await call_next(request)
        out.headers["Cache-Control"]="no-store"
        out.headers["Pragma"]="no-cache"
        out.headers["X-Content-Type-Options"]="nosniff"
        out.headers["Referrer-Policy"]="no-referrer"
        return out

    async def execute(request,operation):
        try:
            gate()
            common=("intent","signature")
            if operation=="challenge":
                data=await payload(request,common)
                bearer_header(request,False)
            elif operation=="login":
                data=await payload(request,common+("password",))
                bearer_header(request,False)
            else:
                data=await payload(request,common+("session","request_nonce"))
                bearer=bearer_header(request,True)
            # Malformed fields are uniform 400; valid but denied proofs uniform 401.
            try:
                c=intent_from_wire(data["intent"])
                signature=exact_hex(data["signature"],128)
                if operation=="login":
                    password=data["password"]
                    if type(password) is not str or not 16<=len(password)<=256:
                        raise ValueError("invalid")
                    password.encode("utf-8")
                elif operation not in ("challenge","login"):
                    sid=uuid_value(data["session"])
                    nonce=uuid_value(data["request_nonce"])
            except (ValueError,TypeError,UnicodeError):
                raise BadRequest() from None
            if operation=="challenge":
                issued=await run_in_threadpool(issue,c,signature)
                return response({"intent":intent_wire(issued),"mode":"SYNTHETIC_ONLY"},201)
            if operation=="login":
                sid,bearer=await run_in_threadpool(redeem,c,password,signature)
                return response({"session":str(sid),"bearer":bearer,"mode":"SYNTHETIC_ONLY"},201)
            result=await run_in_threadpool(session_action,c,sid,bearer,nonce,operation,signature)
            return response({"status":result,"mode":"SYNTHETIC_ONLY"})
        except RecoveryDenied:
            return response({"error":"denied"},401)
        except BadRequest:
            return response({"error":"invalid_request"},400)
        except Exception:
            # Never reflect exception text, secrets, SQL, or internal proof status.
            return response({"error":"unavailable"},503)

    @api.post(PREFIX+"/challenge")
    async def challenge(request:Request):
        return await execute(request,"challenge")

    @api.post(PREFIX+"/login")
    async def login(request:Request):
        return await execute(request,"login")

    @api.post(PREFIX+"/context")
    async def context(request:Request):
        return await execute(request,"CONTEXT_READ")

    @api.post(PREFIX+"/logout")
    async def logout(request:Request):
        return await execute(request,"LOGOUT")

    return api
