"""M42220: candidate dual-authority member-invitation proof, no operational wiring.

This verifies a bounded, canonical command and consumes a nonce in ONE
process only. It does not authorize real delivery, access or database writes.
Trust roots, current session lookup and durable transactional replay protection
must be independently provided and reviewed before any operational integration.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import re
from threading import Lock
from uuid import UUID

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey


class InvitationProofDenied(ValueError):
    """No secrets, identifiers or signature bytes in errors."""


_HEX64 = re.compile(r"[0-9a-f]{64}\Z")
_PURPOSES = ("SESSION_AUTHORITY", "INVITATION_AUTHORITY")


@dataclass(frozen=True, slots=True, repr=False)
class InvitationIntent:
    request_id: UUID
    session_id: UUID
    actor_id: UUID
    tenant_id: UUID
    document_id: UUID
    document_sha256: str
    recipient_digest: str
    issued_at: int
    expires_at: int
    session_expires_at: int
    actor_role: str = "TENANT_ADMIN"
    target_role: str = "TENANT_MEMBER"


def canonical_message(intent: InvitationIntent, purpose: str) -> bytes:
    """Separate the two signature domains; never include raw email or token."""
    if type(intent) is not InvitationIntent or purpose not in _PURPOSES:
        raise InvitationProofDenied("INVITATION_PROOF_INVALID")
    identifiers = (intent.request_id, intent.session_id, intent.actor_id,
                   intent.tenant_id, intent.document_id)
    if (any(type(v) is not UUID or v.int == 0 for v in identifiers)
            or type(intent.actor_role) is not str
            or intent.actor_role != "TENANT_ADMIN"
            or type(intent.target_role) is not str
            or intent.target_role != "TENANT_MEMBER"
            or any(type(v) is not str or not _HEX64.fullmatch(v)
                   for v in (intent.document_sha256, intent.recipient_digest))
            or any(type(v) is not int or not 0 <= v < 2**63
                   for v in (intent.issued_at, intent.expires_at,
                             intent.session_expires_at))
            or not intent.issued_at < intent.expires_at <= intent.session_expires_at):
        raise InvitationProofDenied("INVITATION_PROOF_INVALID")
    fields = {
        "version": "FR_FINANCE_M42220_V1",
        "operation": "INVITE_MEMBER",
        "purpose": purpose,
        "request_id": str(intent.request_id),
        "session_id": str(intent.session_id),
        "actor_id": str(intent.actor_id),
        "tenant_id": str(intent.tenant_id),
        "document_id": str(intent.document_id),
        "document_sha256": intent.document_sha256,
        "recipient_digest": intent.recipient_digest,
        "issued_at": intent.issued_at,
        "expires_at": intent.expires_at,
        "session_expires_at": intent.session_expires_at,
        "actor_role": intent.actor_role,
        "target_role": intent.target_role,
    }
    return json.dumps(fields, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True).encode("ascii")


class CandidateInvitationVerifier:
    """Independent public keys; bounded local replay model, NOT a runtime gate."""

    def __init__(self, *, session_key: bytes, invitation_key: bytes,
                 max_lifetime: int, capacity: int):
        if (type(session_key) is not bytes or type(invitation_key) is not bytes
                or len(session_key) != 32 or len(invitation_key) != 32
                or session_key == invitation_key
                or type(max_lifetime) is not int or not 1 <= max_lifetime < 2**31
                or type(capacity) is not int or not 1 <= capacity < 2**31):
            raise InvitationProofDenied("INVITATION_TRUST_ROOTS_INVALID")
        self._session = Ed25519PublicKey.from_public_bytes(session_key)
        self._invitation = Ed25519PublicKey.from_public_bytes(invitation_key)
        self._max_lifetime = max_lifetime
        self._capacity = capacity
        self._used: dict[UUID, int] = {}
        self._lock = Lock()
        self._last_now = -1

    def verify_candidate(self, *, intent: InvitationIntent,
                         expected: InvitationIntent, session_signature: bytes,
                         invitation_signature: bytes, now: int) -> str:
        """Expected context must come from independent authoritative lookup.

        A valid result is only a candidate proof, never an invitation receipt.
        Callers cannot promote it to operational authorization. No callbacks
        execute here and no persistent state or network is accessed.
        """
        a = canonical_message(intent, "SESSION_AUTHORITY")
        b = canonical_message(intent, "INVITATION_AUTHORITY")
        if (type(expected) is not InvitationIntent
                or canonical_message(expected, "SESSION_AUTHORITY") != a
                or type(now) is not int or not 0 <= now < 2**63
                or not intent.issued_at <= now < intent.expires_at
                or intent.expires_at - intent.issued_at > self._max_lifetime
                or any(type(v) is not bytes or len(v) != 64
                       for v in (session_signature, invitation_signature))):
            raise InvitationProofDenied("INVITATION_PROOF_INVALID")
        try:
            self._session.verify(session_signature, a)
            self._invitation.verify(invitation_signature, b)
        except InvalidSignature:
            raise InvitationProofDenied("INVITATION_SIGNATURE_INVALID") from None
        with self._lock:
            # Never resurrect an expired nonce after local clock rollback.
            if now < self._last_now:
                raise InvitationProofDenied("INVITATION_CLOCK_REGRESSION")
            self._last_now = now
            self._used = {k: v for k, v in self._used.items() if v > now}
            if intent.request_id in self._used:
                raise InvitationProofDenied("INVITATION_REPLAY")
            if len(self._used) >= self._capacity:
                raise InvitationProofDenied("INVITATION_REPLAY_CAPACITY")
            self._used[intent.request_id] = intent.expires_at
        return "CANDIDATE_PROOF_VERIFIED_NO_OPERATION"
