"""Synthetic keys only; no DB, SMTP, real account or runtime override."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from uuid import uuid4, UUID

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
import pytest

from app.m42220_invitation_proof_candidate import (
    CandidateInvitationVerifier, InvitationIntent, InvitationProofDenied,
    canonical_message,
)


def public(key):
    return key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)


@pytest.fixture
def setup():
    a, b = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    verifier = CandidateInvitationVerifier(session_key=public(a),
        invitation_key=public(b), max_lifetime=30, capacity=2)
    intent = InvitationIntent(uuid4(), uuid4(), uuid4(), uuid4(), uuid4(),
                              "a"*64, "b"*64, 100, 120, 130)
    return a, b, verifier, intent


def signed(a, b, intent):
    return dict(session_signature=a.sign(canonical_message(intent, "SESSION_AUTHORITY")),
                invitation_signature=b.sign(canonical_message(intent, "INVITATION_AUTHORITY")))


def check(setup, *, intent=None, expected=None, now=105, signatures=None):
    a, b, verifier, original = setup
    intent = original if intent is None else intent
    expected = intent if expected is None else expected
    signatures = signed(a, b, intent) if signatures is None else signatures
    return verifier.verify_candidate(intent=intent, expected=expected, now=now, **signatures)


def test_valid_candidate_is_not_operation_and_replay_denied(setup):
    assert check(setup) == "CANDIDATE_PROOF_VERIFIED_NO_OPERATION"
    with pytest.raises(InvitationProofDenied, match="REPLAY"):
        check(setup)


@pytest.mark.parametrize("field,value", [
    ("session_id", uuid4()), ("actor_id", uuid4()), ("tenant_id", uuid4()),
    ("document_id", uuid4()), ("document_sha256", "c"*64),
    ("recipient_digest", "d"*64), ("request_id", uuid4()),
    ("expires_at", 121), ("session_expires_at", 131),
])
def test_signed_command_cannot_change_expected_context(setup, field, value):
    a, b, _, original = setup
    altered = replace(original, **{field: value})
    with pytest.raises(InvitationProofDenied):
        check(setup, intent=altered, expected=original)
    with pytest.raises(InvitationProofDenied):
        check(setup, intent=altered, expected=altered, signatures=signed(a, b, original))
    assert check(setup) == "CANDIDATE_PROOF_VERIFIED_NO_OPERATION"


@pytest.mark.parametrize("field,value", [
    ("actor_role", "MASTER"), ("actor_role", "TENANT_MEMBER"),
    ("target_role", "TENANT_ADMIN"), ("request_id", UUID(int=0)),
    ("document_sha256", "A"*64), ("recipient_digest", "mail@example.invalid"),
    ("issued_at", True), ("expires_at", 131),
])
def test_malformed_or_disallowed_scope(setup, field, value):
    with pytest.raises(InvitationProofDenied):
        canonical_message(replace(setup[3], **{field: value}), "SESSION_AUTHORITY")


@pytest.mark.parametrize("now", [99, 120, 121, True])
def test_invalid_time(setup, now):
    with pytest.raises(InvitationProofDenied):
        check(setup, now=now)


def test_lifetime_limit(setup):
    with pytest.raises(InvitationProofDenied):
        check(setup, intent=replace(setup[3], issued_at=90, expires_at=125))


def test_distinct_trust_roots_and_signature_domains(setup):
    a, b, _, intent = setup
    with pytest.raises(InvitationProofDenied):
        CandidateInvitationVerifier(session_key=public(a), invitation_key=public(a),
                                    max_lifetime=30, capacity=2)
    good = signed(a, b, intent)
    for bad in (
        dict(good, invitation_signature=a.sign(canonical_message(intent, "INVITATION_AUTHORITY"))),
        dict(good, session_signature=a.sign(canonical_message(intent, "INVITATION_AUTHORITY"))),
        dict(good, invitation_signature=good["session_signature"]),
        dict(good, session_signature=b""),
    ):
        with pytest.raises(InvitationProofDenied):
            check(setup, signatures=bad)
    assert check(setup) == "CANDIDATE_PROOF_VERIFIED_NO_OPERATION"


def test_concurrent_replay_only_one_success(setup):
    def attempt(_):
        try:
            return check(setup)
        except InvitationProofDenied:
            return "DENIED"
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(attempt, range(32)))
    assert results.count("CANDIDATE_PROOF_VERIFIED_NO_OPERATION") == 1
    assert results.count("DENIED") == 31


def test_capacity_fails_closed_expiry_and_clock_rollback(setup):
    original = setup[3]
    assert check(setup)
    assert check(setup, intent=replace(original, request_id=uuid4()))
    third = replace(original, request_id=uuid4())
    with pytest.raises(InvitationProofDenied, match="CAPACITY"):
        check(setup, intent=third)
    fresh = replace(third, issued_at=120, expires_at=130, session_expires_at=140)
    assert check(setup, intent=fresh, now=120)
    with pytest.raises(InvitationProofDenied, match="CLOCK_REGRESSION"):
        check(setup, now=105)
