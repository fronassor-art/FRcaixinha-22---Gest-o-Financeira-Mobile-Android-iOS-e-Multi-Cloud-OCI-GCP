#!/usr/bin/env python3
"""R105C67 revision: bounded Mercado Libre /users/me identity read, manually gated.

This script never creates an Order, reads the database, or prints the token or
provider body. --plan performs no OCI or external I/O. --execute-readonly is
reserved for a later, specifically authorized manual operation on Oracle.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys

import httpx

from app.mp_sandbox_probe import (
    SandboxServerConfig, SandboxProbeBlocked, build_users_me_request, load_private_config,
    validate_users_me_identity, vault_test_token_in_memory,
)
from app.oci_secret_bridge import SecretValue, VaultUnavailable

URL = "https://api.mercadolibre.com/users/me"
MAX_RESPONSE_BYTES = 16384
AUTHORIZATION_PREFIX = "AUTORIZO_R105C67_USERS_ME_READONLY_"


class IdentityReadBlocked(RuntimeError):
    """Safe reason only; no provider body, identifier or credential."""


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate")
        result[key] = value
    return result


async def check_users_me_identity(
    *, config: SandboxServerConfig, token: SecretValue, transport=None,
) -> bool:
    """Bounded fixed-host GET; injected transport is for offline tests only."""
    if type(config) is not SandboxServerConfig or type(token) is not SecretValue:
        raise IdentityReadBlocked("INVALID_LOCAL_CONFIGURATION")
    if transport is not None and type(transport) is not httpx.MockTransport:
        raise IdentityReadBlocked("SIMULATED_TRANSPORT_REQUIRED")
    try:
        request = build_users_me_request(token=token)
        if (request.method != "GET" or str(request.url) != URL
                or request.url.scheme != "https"
                or request.url.host != "api.mercadolibre.com"
                or request.url.port not in (None, 443)):
            raise IdentityReadBlocked("DESTINATION_MISMATCH")
        async with httpx.AsyncClient(
            transport=transport, trust_env=False, follow_redirects=False,
            timeout=httpx.Timeout(6.0),
        ) as client:
            async with client.stream(
                "GET", request.url, headers=request.headers,
            ) as response:
                if response.status_code != 200:
                    raise IdentityReadBlocked("PROVIDER_STATUS_REJECTED")
                declared = response.headers.get("content-length")
                if declared is not None and (
                    not declared.isdecimal() or int(declared) > MAX_RESPONSE_BYTES
                ):
                    raise IdentityReadBlocked("RESPONSE_LIMIT")
                chunks = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(chunks) + len(chunk) > MAX_RESPONSE_BYTES:
                        raise IdentityReadBlocked("RESPONSE_LIMIT")
                    chunks.extend(chunk)
        payload = json.loads(
            chunks.decode("utf-8"), object_pairs_hook=_unique_object,
            parse_constant=lambda _value: (_ for _ in ()).throw(ValueError("constant")),
        )
        validate_users_me_identity(response_data=payload, config=config)
        return True
    except IdentityReadBlocked:
        raise
    except SandboxProbeBlocked:
        raise IdentityReadBlocked("RECEIVER_ID_MISMATCH") from None
    except (httpx.HTTPError, UnicodeError, ValueError, TypeError, VaultUnavailable):
        raise IdentityReadBlocked("PROVIDER_RESPONSE_UNVERIFIED") from None


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="R105C67 bounded /users/me identity read")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--plan", action="store_true")
    mode.add_argument("--execute-readonly", action="store_true")
    parser.add_argument("--authorization", default="")
    args = parser.parse_args(argv)
    if args.plan:
        print("R105C67_USERS_ME_PLAN=PASS")
        print("DESTINATION=" + URL)
        print("METHOD=GET; OCI_VAULT=CURRENT_IN_MEMORY; ORDERS=NONE; DB_ACCESS=NONE")
        print("RECEIVER_ID_MATCH=NOT_RUN; APPLICATION_AND_TEST_PROOF=NOT_ATTESTED")
        return 0
    try:
        config = load_private_config()
        if args.authorization != AUTHORIZATION_PREFIX + config.receiver_account_id:
            raise IdentityReadBlocked("SPECIFIC_AUTHORIZATION_REQUIRED")
        token = vault_test_token_in_memory(config=config)
        result = asyncio.run(check_users_me_identity(config=config, token=token))
        if not result:
            raise IdentityReadBlocked("RECEIVER_ID_MISMATCH")
    except IdentityReadBlocked as exc:
        print("R105C67_USERS_ME_RESULT=BLOCKED; REASON=" + str(exc))
        print("TOKEN_EXPOSED=NO; ORDERS=NONE; DB_ACCESS=NONE")
        return 2
    except Exception:
        print("R105C67_USERS_ME_RESULT=BLOCKED; REASON=LOCAL_OR_VAULT_UNAVAILABLE")
        print("TOKEN_EXPOSED=NO; ORDERS=NONE; DB_ACCESS=NONE")
        return 2
    print("R105C67_USERS_ME_RESULT=PASS; RECEIVER_ID_MATCH=PASS")
    print("APPLICATION_AND_TEST_PROOF=NOT_ATTESTED; TOKEN_EXPOSED=NO; ORDERS=NONE; DB_ACCESS=NONE")
    return 0


if __name__ == "__main__":
    sys.exit(main())
