"""R105C64 fixed synthetic Pix Orders profile and local journal tests."""
import base64
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import stat
from uuid import UUID

import httpx
import pytest

from app.mp_orders_api import build_create_order_pix_request
from app.mp_pix_execution import ProviderCredentials, ProviderRequestBlocked, _read_json
from app.mp_sandbox_probe import (
    MP_SANDBOX_AMOUNT_CENTS, MP_SANDBOX_APPLICATION_ID,
    MP_SANDBOX_PAYER_EMAIL, SandboxAttemptJournal, SandboxProbeBlocked,
    SandboxServerConfig, build_synthetic_pix_command, build_synthetic_order_request, build_users_me_request,
    run_fixture_contract, validate_users_me_identity, vault_test_token_in_memory,
    prepare_sandbox_admin_plan,
)
from app.oci_secret_bridge import SecretValue

RECEIVER = "9283746501"  # synthetic provider identity for local fixture tests only
OCID = "ocid1.vaultsecret.oc1.iad.abcdefgh1234"
REGION = "us-ashburn-1"
TOKEN = "synthetic-token-do-not-log-123456"
ORDER_ID = "ORD01HRYFWNYRE1MR1E60MW3X0T2P"
PAYMENT_ID = "PAY01HRYFXQ53Q3JPEC48MYWMR0TE"


def config(**overrides):
    values = {
        "MP_SANDBOX_RECEIVER_ACCOUNT_ID": RECEIVER,
        "MP_SANDBOX_APPLICATION_ID": MP_SANDBOX_APPLICATION_ID,
        "MP_TEST_ACCESS_TOKEN_SECRET_OCID": OCID,
        "OCI_REGION": REGION,
        "MP_SANDBOX_CREDENTIAL_ENVIRONMENT": "TEST",
        "MP_SANDBOX_ATTEMPT_JOURNAL_PATH": "/var/lib/fr-finance/mp-sandbox/attempt.jsonl",
    }
    values.update(overrides)
    return SandboxServerConfig.from_server_environment(values)


def response(*, live_mode="missing", receiver=RECEIVER, app=MP_SANDBOX_APPLICATION_ID):
    payload = {
        "id": ORDER_ID, "type": "online", "processing_mode": "automatic",
        "external_reference": build_synthetic_pix_command(receiver_account_id=RECEIVER).external_reference,
        "total_amount": "50.00", "country_code": "BRA", "user_id": receiver,
        "integration_data": {"application_id": app},
        "status": "action_required", "status_detail": "waiting_transfer",
        "transactions": {"payments": [{
            "id": PAYMENT_ID, "amount": "50.00", "status": "action_required",
            "status_detail": "waiting_transfer",
            "payment_method": {"id": "pix", "type": "bank_transfer",
                "qr_code": "000201SYNTHETIC", "qr_code_base64": "",
                "ticket_url": "https://www.mercadopago.com.br/sandbox/test"},
        }]},
    }
    if live_mode != "missing":
        payload["live_mode"] = live_mode
    return payload


class FakeVault:
    def __init__(self):
        self.calls = []
    def get_secret_bundle(self, secret_id, *, stage):
        from types import SimpleNamespace as NS
        self.calls.append((secret_id, stage))
        bundle = NS(content_type="BASE64", content=base64.b64encode(TOKEN.encode()).decode())
        data = NS(secret_id=secret_id, version_number=1, stages=["CURRENT"], secret_bundle_content=bundle)
        return NS(status=200, data=data)


def test_server_environment_config_is_required_and_application_is_pinned():
    assert config().receiver_account_id == RECEIVER
    with pytest.raises(SandboxProbeBlocked):
        config(MP_SANDBOX_RECEIVER_ACCOUNT_ID="")
    with pytest.raises(SandboxProbeBlocked):
        config(MP_SANDBOX_APPLICATION_ID="different")


def test_test_token_is_read_through_vault_bridge_in_memory():
    cfg, client = config(), FakeVault()
    token = vault_test_token_in_memory(config=cfg, secrets_client=client)
    assert token.secret == TOKEN
    assert "synthetic-token" not in repr(token)
    assert client.calls == [(OCID, "CURRENT")]


def test_users_me_request_and_validator_only_attest_receiver_identity():
    cfg = config()
    request = build_users_me_request(token=SecretValue(TOKEN))
    assert request.method == "GET"
    assert request.url == "https://api.mercadolibre.com/users/me"
    assert request.headers["authorization"] == "Bearer " + TOKEN
    result = validate_users_me_identity(response_data={"id": RECEIVER}, config=cfg)
    assert result == {
        "receiver_identity_validated": True,
        "application_binding_validated": False,
        "sandbox_environment_validated": False,
    }
    with pytest.raises(SandboxProbeBlocked):
        validate_users_me_identity(response_data={"id": "111"}, config=cfg)


def test_synthetic_profile_is_fixed_50_apro_and_stable_idempotency():
    cfg = config()
    first = build_synthetic_pix_command(receiver_account_id=cfg.receiver_account_id)
    second = build_synthetic_pix_command(receiver_account_id=cfg.receiver_account_id)
    assert first == second
    assert first.amount_cents == MP_SANDBOX_AMOUNT_CENTS == 5000
    assert str(first.obligation.tenant_id).endswith("c641")
    assert str(first.obligation.cycle_id).endswith("c642")
    assert str(first.obligation.member_id).endswith("c643")
    assert str(first.obligation.obligation_id).endswith("c644")
    creds = ProviderCredentials(
        account_id=RECEIVER, access_token=TOKEN, environment="HOMOLOGACAO",
        account_binding_verified=True, capability_in=True,
    )
    command, request = build_synthetic_order_request(config=cfg, token=SecretValue(TOKEN))
    assert command == first
    body = json.loads(request.content)
    assert body["total_amount"] == "50.00"
    assert body["payer"] == {"email": "test_payer@example.com", "first_name": "APRO"}
    assert request.headers["x-idempotency-key"] == first.idempotency_key
    assert str(first.obligation.member_id) not in request.content.decode()


def test_sandbox_builder_rejects_live_values_or_non_test_profile():
    command = build_synthetic_pix_command(receiver_account_id=RECEIVER)
    creds = ProviderCredentials(account_id=RECEIVER, access_token=TOKEN,
        environment="HOMOLOGACAO", account_binding_verified=True, capability_in=True)
    # The shared builder has no APRO switch and rejects unknown sandbox flags.
    with pytest.raises(TypeError):
        build_create_order_pix_request(command=command, credentials=creds,
            payer_email="member@example.invalid", sandbox_profile=True)
    real_path_request = build_create_order_pix_request(
        command=command, credentials=creds, payer_email="member@example.invalid")
    assert json.loads(real_path_request.content)["payer"] == {"email": "member@example.invalid"}
    with pytest.raises(SandboxProbeBlocked):
        build_synthetic_pix_command(receiver_account_id="")


@pytest.mark.asyncio
async def test_fixture_without_live_mode_is_valid_but_not_external_sandbox_proof():
    result = await run_fixture_contract(
        config=config(), token=SecretValue(TOKEN), mock_provider_response=response())
    assert result.fixture_contract_validated is True
    assert result.external_sandbox_homologation is False
    assert result.checkout.amount_cents == 5000
    assert result.checkout.ledger_written is False
    assert TOKEN not in repr(result)


@pytest.mark.asyncio
async def test_live_mode_true_bad_receiver_or_wrong_application_rejected():
    for bad in (response(live_mode=True), response(receiver="1"), response(app="1")):
        with pytest.raises(SandboxProbeBlocked):
            await run_fixture_contract(config=config(), token=SecretValue(TOKEN), mock_provider_response=bad)


@pytest.mark.asyncio
async def test_duplicate_values_and_bad_fixture_rejected():
    with pytest.raises(SandboxProbeBlocked):
        await run_fixture_contract(config=config(), token=SecretValue(TOKEN), mock_provider_response=[])
    bad = response()
    bad["external_reference"] = "other"
    with pytest.raises(ProviderRequestBlocked):
        await run_fixture_contract(config=config(), token=SecretValue(TOKEN), mock_provider_response=bad)


def test_attempt_journal_persists_immutable_reference_and_blocks_replay(tmp_path):
    command = build_synthetic_pix_command(receiver_account_id=RECEIVER)
    path = tmp_path / "mp-sandbox-attempt.jsonl"
    journal = SandboxAttemptJournal(path)
    assert journal.reserve_once(command) == "RESERVED"
    with pytest.raises(SandboxProbeBlocked, match="replay blocked"):
        journal.reserve_once(command)
    record = path.read_text().splitlines()
    assert len(record) == 1
    event = json.loads(record[0])
    assert event["idempotency_key"] == command.idempotency_key
    assert event["external_reference"] == command.external_reference
    assert TOKEN not in path.read_text()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_uncertain_result_is_terminal_and_cannot_be_retried(tmp_path):
    command = build_synthetic_pix_command(receiver_account_id=RECEIVER)
    journal = SandboxAttemptJournal(tmp_path / "attempt.jsonl")
    journal.reserve_once(command)
    journal.transition("DISPATCHING")
    journal.transition("UNCERTAIN")
    with pytest.raises(SandboxProbeBlocked):
        journal.transition("DISPATCHING")
    with pytest.raises(SandboxProbeBlocked, match="replay blocked"):
        journal.reserve_once(command)


def test_acknowledged_result_is_terminal_and_duplicate_transition_rejected(tmp_path):
    journal = SandboxAttemptJournal(tmp_path / "attempt.jsonl")
    journal.reserve_once(build_synthetic_pix_command(receiver_account_id=RECEIVER))
    journal.transition("DISPATCHING")
    journal.transition("ACKNOWLEDGED")
    with pytest.raises(SandboxProbeBlocked):
        journal.transition("ACKNOWLEDGED")


def test_concurrent_reservation_allows_exactly_one_attempt(tmp_path):
    command = build_synthetic_pix_command(receiver_account_id=RECEIVER)
    journal_path = tmp_path / "concurrent.jsonl"
    def reserve(_):
        try:
            return SandboxAttemptJournal(journal_path).reserve_once(command)
        except SandboxProbeBlocked:
            return "BLOCKED"
    with ThreadPoolExecutor(max_workers=12) as pool:
        results = list(pool.map(reserve, range(24)))
    assert results.count("RESERVED") == 1
    assert results.count("BLOCKED") == 23
    assert len(journal_path.read_text().splitlines()) == 1


def test_journal_tampering_is_detected(tmp_path):
    command = build_synthetic_pix_command(receiver_account_id=RECEIVER)
    path = tmp_path / "tampered.jsonl"
    journal = SandboxAttemptJournal(path)
    journal.reserve_once(command)
    event = json.loads(path.read_text())
    event["idempotency_key"] = "changed"
    path.write_text(json.dumps(event) + "\n")
    with pytest.raises(SandboxProbeBlocked, match="corrupt"):
        journal.reserve_once(command)


def test_response_size_and_existing_real_money_gate_remain_closed():
    with pytest.raises(ProviderRequestBlocked):
        _read_json(httpx.Response(200, content=b"x" * 65537))
    source = Path(__file__).parents[1].joinpath("app/mp_pix_execution.py").read_text()
    assert "M40740_REDE_FINANCEIRA_REAL_BLOQUEADA" in source
    assert 'type(transport) is not httpx.MockTransport' in source
    assert 'trust_env=False,follow_redirects=False' in source


def test_future_admin_plan_is_sandbox_only_and_does_not_enable_network():
    plan = prepare_sandbox_admin_plan(config=config())
    assert plan.outbound_enabled is False
    assert plan.requires_owner_test_credential_attestation is True
    assert plan.retry_post_on_uncertain_result is False
    assert plan.application_id == MP_SANDBOX_APPLICATION_ID
    assert plan.amount_cents == 5000
    assert len(plan.idempotency_key) <= 64
    assert "GET api.mercadolibre.com/users/me" in plan.ordered_steps[0]


def test_config_object_cannot_bypass_server_side_allowlist():
    with pytest.raises(SandboxProbeBlocked):
        SandboxServerConfig(RECEIVER, "wrong-app", OCID, REGION, "TEST", "/tmp/a.jsonl")


def test_journal_rejects_noncanonical_attempt_command(tmp_path):
    from dataclasses import replace
    canonical = build_synthetic_pix_command(receiver_account_id=RECEIVER)
    altered = replace(canonical, amount_cents=4900)
    with pytest.raises(SandboxProbeBlocked, match="fixed synthetic"):
        SandboxAttemptJournal(tmp_path / "only.jsonl").reserve_once(altered)
