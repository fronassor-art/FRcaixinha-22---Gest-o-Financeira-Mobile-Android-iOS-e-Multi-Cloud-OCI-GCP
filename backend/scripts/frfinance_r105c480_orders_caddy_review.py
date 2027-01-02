"""Offline Caddy Orders Pix IN review candidate, no install/start/IO.

Use existing Caddy only. This composer produces a non-authorized candidate
for review; not a live configuration, not a general HTTP proxy. Binary
validation and root-owned predecessor/socket attestation remain mandatory.
"""
import copy
import hashlib
import json
import re

from .frfinance_r105c386_caddy_candidate import (
    compose as compose_identity, SERVER as IDENTITY_SERVER, unique,
)

SERVER="frfinance_r105c480_orders_in_review"
HOST="frfinance-mp-orders.internal"
LISTEN="unix//run/frfinance-mp-identity/orders.sock|0660"
UPSTREAM="api.mercadopago.com"
ORDER_PATH=r"^/v1/orders/ORD[A-Z0-9]{12,77}$"
POST_URI="/v1/orders"
HEX=re.compile(r"[0-9a-f]{64}\Z")

def _proxy():
    return {"handler":"reverse_proxy","upstreams":[{"dial":UPSTREAM+":443"}],
        "transport":{"protocol":"http","dial_timeout":"4s","response_header_timeout":"8s",
                     "tls":{"server_name":UPSTREAM}},
        "headers":{"request":{"set":{"Host":[UPSTREAM],"Accept-Encoding":["identity"]},
             "delete":["Cookie","Proxy-Authorization","X-Fr-Identity-Probe","X-Forwarded-Host",
                       "X-Forwarded-For","X-Forwarded-Proto","Forwarded"]}}}

def server_candidate():
    # Both the parsed path and raw URI must match. The raw URI excludes a
    # query, encoded/traversal variants and trailing slash. No wildcard host,
    # redirect following, retry policy, Money Out, OAuth or identity route.
    return {"listen":[LISTEN],"automatic_https":{"disable":True},
        "read_timeout":"6s","read_header_timeout":"3s","write_timeout":"12s",
        "routes":[
          {"match":[{"host":[HOST],"method":["POST"],"path":[POST_URI],
                     "expression":"{http.request.uri} == '/v1/orders'",
                     "header":{"Content-Type":["application/json"]},
                     "header_regexp":{"X-Idempotency-Key":{"pattern":"^pix_[0-9a-f]{40}$"}}}],
           "handle":[{"handler":"request_body","max_size":4096},_proxy()],"terminal":True},
          {"match":[{"host":[HOST],"method":["GET"],"path_regexp":{"pattern":ORDER_PATH},
                     "expression":"{http.request.uri}.matches('^/v1/orders/ORD[A-Z0-9]{12,77}$')"}],
           "handle":[{"handler":"request_body","max_size":1},_proxy()],"terminal":True},
          {"handle":[{"handler":"static_response","status_code":404}],"terminal":True}
        ]}

def route_review(host,method,raw_uri):
    """Independent exact URI classifier for tests; not Caddy validation."""
    if host!=HOST or type(raw_uri) is not str:
        return None
    if method=="POST" and raw_uri==POST_URI:
        return "CREATE_PIX_ORDER"
    if method=="GET" and re.fullmatch(ORDER_PATH,raw_uri):
        return "READ_PIX_ORDER"
    return None

def compose_review(base_bytes, gate_bytes, *, expected_config_sha256, expected_gate_sha256):
    # Hashes must be separately collected by the operator from the actual
    # protected configuration. Do not infer them here or install the result.
    for data,expected in ((base_bytes,expected_config_sha256),(gate_bytes,expected_gate_sha256)):
        if (type(data) is not bytes or type(expected) is not str or not HEX.fullmatch(expected)
                or len(data)>1048576 or hashlib.sha256(data).hexdigest()!=expected):
            raise ValueError("R105C480_PREDECESSOR_HASH_MISMATCH")
    base=json.loads(base_bytes,object_pairs_hook=unique)
    if type(base) is not dict or base.get("admin",{}).get("disabled") is not True:
        raise ValueError("R105C480_CADDY_ADMIN_SCOPE")
    candidate=copy.deepcopy(base)
    servers=candidate["apps"]["http"]["servers"]
    if set(servers)!={"srv0",IDENTITY_SERVER}:
        raise ValueError("R105C480_CADDY_LISTENER_SCOPE")
    identity=servers.pop(IDENTITY_SERVER)
    if compose_identity(candidate)["apps"]["http"]["servers"][IDENTITY_SERVER]!=identity:
        raise ValueError("R105C480_IDENTITY_SCOPE_DRIFT")
    servers[IDENTITY_SERVER]=identity
    servers[SERVER]=server_candidate()
    check=copy.deepcopy(candidate)
    del check["apps"]["http"]["servers"][SERVER]
    if check!=base:
        raise ValueError("R105C480_UNEXPECTED_DELTA")
    out=(json.dumps(candidate,sort_keys=True,separators=(",",":"))+"\n").encode()
    old=expected_config_sha256.encode()
    if gate_bytes.count(old)!=1:
        raise ValueError("R105C480_GATE_HASH_SCOPE")
    new=hashlib.sha256(out).hexdigest().encode()
    candidate_gate=gate_bytes.replace(old,new,1)
    if candidate_gate.replace(new,old,1)!=gate_bytes:
        raise ValueError("R105C480_GATE_SCOPE")
    compile(candidate_gate,"review-gate","exec")
    return {"candidate":out,"candidate_gate":candidate_gate,
            "original_config_sha256":expected_config_sha256,"original_gate_sha256":expected_gate_sha256,
            "candidate_config_sha256":new.decode(),
            "candidate_gate_sha256":hashlib.sha256(candidate_gate).hexdigest(),
            "binary_validation":False,"deployment_authorized":False,"network_authorized":False}
