"""R105C480 — review-only exact Orders Pix IN request boundary.

No transport, credentials lookup, HTTP client, network, release or ledger.
This is a precondition for a future reviewed private socket adapter; it does
not authorize sending any request. Keep M40740 and M40840 unchanged.
"""
from __future__ import annotations
from collections import Counter
from dataclasses import dataclass
from hmac import compare_digest
import re

import httpx

from .mp_orders_api import (
    build_create_order_pix_request, build_read_order_pix_request,
)
from .mp_pix_execution import ProviderRequestBlocked
from .pix_automation_contract import build_pix_command

MAX_REQUEST_BYTES = 4096

@dataclass(frozen=True)
class OrderEgressReview:
    operation: str
    request_shape_verified: bool = True
    network_authorized: bool = False
    financial_effect_applied: bool = False

def _headers(request):
    # Retain multiplicity, not a dict that would hide duplicate headers.
    return Counter((k.lower(),v) for k,v in request.headers.raw
                   if k.lower()!=b"authorization")

def review_order_request(*, request, command, credentials, payer_email=None, order_id=None):
    """Verify exact request generated from an already resolved obligation.

    Does not prove the obligation is current or credentials are authorized.
    Header/body equality excludes extra fields, query, scope drift, duplicate
    headers, an altered idempotency key, user-supplied merchant or payment mode.
    Only redacted metadata is returned, never the URL, token, email or body.
    """
    try:
        if (type(request) is not httpx.Request or request.extensions
                or not re.fullmatch(r"pix_[0-9a-f]{40}",command.idempotency_key)
                or not re.fullmatch(r"FRC_[0-9a-f]{40}",command.external_reference)
                or build_pix_command(command.obligation,requested_cents=command.amount_cents,
                                     attempt=command.attempt)!=command):
            raise ValueError()
        if order_id is None and payer_email is not None:
            expected=build_create_order_pix_request(command=command,credentials=credentials,
                                                    payer_email=payer_email)
            operation="CREATE_PIX_ORDER"
        elif order_id is not None and payer_email is None:
            expected=build_read_order_pix_request(command=command,credentials=credentials,
                                                  order_id=order_id)
            operation="READ_PIX_ORDER"
        else:
            raise ValueError()
        auth=request.headers.get_list("authorization")
        if (request.method!=expected.method or request.url!=expected.url
                or request.url.raw_path!=expected.url.raw_path
                or request.url.userinfo or request.url.fragment
                or len(auth)!=1 or not compare_digest(auth[0],expected.headers["authorization"])
                or _headers(request)!=_headers(expected)
                or len(request.content)>MAX_REQUEST_BYTES
                or not compare_digest(request.content,expected.content)):
            raise ValueError()
        return OrderEgressReview(operation)
    except Exception:
        # Never expose transport URLs, credential material, request data or
        # exception text in the review failure.
        raise ProviderRequestBlocked("R105C480_ORDERS_EGRESS_REVIEW_BLOCKED") from None
