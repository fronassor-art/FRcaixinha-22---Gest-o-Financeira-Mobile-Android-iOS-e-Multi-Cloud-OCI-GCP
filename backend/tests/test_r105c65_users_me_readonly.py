"""Offline R105C65 identity reader and APRO isolation regressions."""
import json
import subprocess
import sys

import httpx
import pytest

from app.mp_sandbox_probe import (
    MP_SANDBOX_APPLICATION_ID, SandboxServerConfig,
    build_synthetic_order_request,
)
from app.oci_secret_bridge import SecretValue
from scripts.frfinance_r105c65_users_me_readonly import (
    IdentityReadBlocked, check_users_me_identity, main,
)

TOKEN = "synthetic-secret-never-print"
RECEIVER = "9283746501"


def config():
    return SandboxServerConfig.from_server_environment({
        "MP_SANDBOX_RECEIVER_ACCOUNT_ID": RECEIVER,
        "MP_SANDBOX_APPLICATION_ID": MP_SANDBOX_APPLICATION_ID,
        "MP_TEST_ACCESS_TOKEN_SECRET_OCID": "ocid1.vaultsecret.oc1.iad.abcdefgh1234",
        "OCI_REGION": "us-ashburn-1",
        "MP_SANDBOX_CREDENTIAL_ENVIRONMENT": "TEST",
        "MP_SANDBOX_ATTEMPT_JOURNAL_PATH": "/var/lib/fr-finance/mp-sandbox/test.jsonl",
    })


def transport(status=200, payload=None, headers=None):
    async def handler(request):
        assert request.method == "GET"
        assert str(request.url) == "https://api.mercadolibre.com/users/me"
        assert request.headers["authorization"] == "Bearer " + TOKEN
        return httpx.Response(
            status, content=payload if payload is not None else json.dumps({"id": RECEIVER}).encode(),
            headers=headers,
        )
    return httpx.MockTransport(handler)


@pytest.mark.asyncio
async def test_users_me_positive_identity_only():
    assert await check_users_me_identity(
        config=config(), token=SecretValue(TOKEN), transport=transport()) is True


@pytest.mark.asyncio
@pytest.mark.parametrize("status,payload,headers,reason", [
    (302, b"", {"location": "https://other.example/"}, "PROVIDER_STATUS_REJECTED"),
    (401, b'{"message":"secret"}', None, "PROVIDER_STATUS_REJECTED"),
    (200, b'{"id":"other"}', None, "RECEIVER_ID_MISMATCH"),
    (200, b'{"id":"9283746501","id":"other"}', None, "PROVIDER_RESPONSE_UNVERIFIED"),
    (200, b"x" * 16385, None, "RESPONSE_LIMIT"),
    (200, b'{"id":"9283746501"}', {"content-length": "20000"}, "RESPONSE_LIMIT"),
])
async def test_users_me_rejects_unsafe_or_unverifiable_response(status, payload, headers, reason):
    with pytest.raises(IdentityReadBlocked, match=reason) as error:
        await check_users_me_identity(
            config=config(), token=SecretValue(TOKEN),
            transport=transport(status, payload, headers),
        )
    assert TOKEN not in str(error.value)


def test_plan_does_not_read_vault_or_network(capsys, monkeypatch):
    def forbidden(*_args, **_kwargs):
        raise AssertionError("external call")
    monkeypatch.setattr("scripts.frfinance_r105c65_users_me_readonly.vault_test_token_in_memory", forbidden)
    assert main(["--plan"]) == 0
    output = capsys.readouterr().out
    assert "RECEIVER_ID_MATCH=NOT_RUN" in output
    assert TOKEN not in output


def test_sandbox_apro_remains_local_to_fixed_synthetic_command():
    command, request = build_synthetic_order_request(config=config(), token=SecretValue(TOKEN))
    body = json.loads(request.content)
    assert body["payer"] == {"email": "test_payer@example.com", "first_name": "APRO"}
    assert command.amount_cents == 5000
    assert request.headers["x-idempotency-key"] == command.idempotency_key
    assert TOKEN not in repr(command)


def test_module_cli_plan_smoke_without_external_call():
    result = subprocess.run(
        [sys.executable, "-m", "scripts.frfinance_r105c65_users_me_readonly", "--plan"],
        capture_output=True, text=True, check=False, timeout=5,
    )
    assert result.returncode == 0
    assert "RECEIVER_ID_MATCH=NOT_RUN" in result.stdout
    assert TOKEN not in result.stdout + result.stderr
