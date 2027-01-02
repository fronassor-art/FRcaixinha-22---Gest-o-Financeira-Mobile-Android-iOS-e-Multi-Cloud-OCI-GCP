"""R105C62-to-R105C64 regression: simulated fixture is not external proof."""
from dataclasses import fields

from app.mp_sandbox_probe import SandboxProbeResult


def test_fixture_result_label_does_not_claim_external_sandbox_attestation():
    names = {item.name for item in fields(SandboxProbeResult)}
    assert "fixture_contract_validated" in names
    assert "external_sandbox_homologation" in names
    assert "sandbox_response_verified" not in names
