"""R105C484 — exact private Orders hop, exercised solely in isolated CI.

No socket or real credential is opened. The fixed internal URL models the
already validated Caddy Unix listener; MockTransport is the only I/O port.
A live client still requires peer/socket custody and explicit release.
"""
from __future__ import annotations

import os

import httpx

from .m40840_financial_sql_release_no_go import require_nonproduction_financial_sql
from .mp_pix_execution import ProviderCredentials, ProviderRequestBlocked, ProviderOutcomeUnknown
from .r105c480_orders_egress_review import review_order_request

PRIVATE_HOST = "frfinance-mp-orders.internal"
PRIVATE_SOCKET = "/run/frfinance-mp-identity/orders.sock"
SYNTHETIC_TOKEN = "R105C397-SYNTHETIC-NOT-A-TOKEN"


def _require_synthetic(credentials):
    require_nonproduction_financial_sql(os.environ)
    if (os.environ.get("ENVIRONMENT") != "ci"
            or os.environ.get("FRCAIXINHA_CI_ISOLATED") != "1"
            or os.environ.get("PRODUCTION") != "BLOCKED"
            or type(credentials) is not ProviderCredentials
            or credentials.environment != "HOMOLOGACAO"
            or credentials.access_token != SYNTHETIC_TOKEN
            or credentials.capability_out is not False
            or credentials.server_approved_for_real_network is not False):
        raise ProviderRequestBlocked("R105C484_PRIVATE_HOP_CI_ONLY")


def build_private_order_request(*, request, command, credentials,
                                payer_email=None, order_id=None):
    """Project the canonical reviewed request onto the fixed internal host.

    Keep exact bytes and key; never accept a destination, headers or socket
    from the caller. This is a synthetic HTTP representation, not a TCP URL
    to dial and not permission to perform a transaction.
    """
    _require_synthetic(credentials)
    review_order_request(request=request, command=command, credentials=credentials,
                         payer_email=payer_email, order_id=order_id)
    headers = {"Host": PRIVATE_HOST, "Authorization": request.headers["authorization"],
               "Accept": "application/json", "Accept-Encoding": "identity",
               "Connection": "close"}
    if request.method == "POST":
        headers["Content-Type"] = "application/json"
        headers["X-Idempotency-Key"] = request.headers["x-idempotency-key"]
    return httpx.Request(request.method, "http://" + PRIVATE_HOST +
                         request.url.raw_path.decode("ascii"),
                         headers=headers, content=request.content)


async def send_private_order(*, request, command, credentials, transport,
                             payer_email=None, order_id=None):
    if type(transport) is not httpx.MockTransport:
        raise ProviderRequestBlocked("R105C484_PRIVATE_HOP_CI_ONLY")
    hop = build_private_order_request(request=request, command=command,
                                      credentials=credentials, payer_email=payer_email,
                                      order_id=order_id)
    try:
        async with httpx.AsyncClient(transport=transport, trust_env=False,
                                     follow_redirects=False, timeout=6.0) as client:
            response = await client.send(hop, follow_redirects=False)
    except httpx.HTTPError:
        raise ProviderOutcomeUnknown(
            "Resultado externo incerto: consultar provedor antes de repetir"
        ) from None
    if (response.headers.get_list("content-encoding") not in ([], ["identity"])
            or len(response.headers.get_list("content-type")) != 1
            or response.headers["content-type"].split(";",1)[0].strip().lower()
               != "application/json"):
        raise ProviderRequestBlocked("R105C484_PRIVATE_RESPONSE_BLOCKED")
    return response
