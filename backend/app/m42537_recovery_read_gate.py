"""M42537: candidate recovery-bound read verification, no default authority.

No database, signing key, environment override or network client here.
A separately configured authority must sign only while its independent
recovery witness and ingress fence permit reads. Static pin alone is NOT
durable custody or proof of the real server state. M40840 remains binding.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
import inspect
import re
from secrets import token_bytes
from time import monotonic
from typing import Callable
from uuid import UUID

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

RECOVERY_PROTOCOL = "FRF-M42537-v2"
RECOVERY_STATE_ATTRIBUTE = "frfinance_recovery_read_verifier"
_HEX = re.compile(r"[0-9a-f]{64}\Z")
_VXID = re.compile(r"[0-9]+/[0-9]+\Z")


class RecoveryEvidenceDenied(RuntimeError):
    """Constant error; never reveal evidence or session identifiers."""


@dataclass(frozen=True, repr=False)
class RecoveryReadVerifier:
    public_key: Ed25519PublicKey = field(repr=False)
    instance: UUID
    epoch: int
    witness_tip: bytes = field(repr=False)
    state_digest: bytes = field(repr=False)
    request_signature: Callable = field(repr=False)

    def __post_init__(self):
        if (not isinstance(self.public_key, Ed25519PublicKey)
                or type(self.instance) is not UUID or self.instance.int == 0
                or type(self.epoch) is not int or not 0 < self.epoch < 2**63
                or type(self.witness_tip) is not bytes or len(self.witness_tip) != 32
                or type(self.state_digest) is not bytes or len(self.state_digest) != 32
                or not callable(self.request_signature)):
            raise RecoveryEvidenceDenied("M42537_EVIDENCE_DENIED")

    def payload(self, *, phase, nonce, user, session, tenant, role, pid, vxid, started,
                target, challenge, ticket_hash):
        if (phase not in ("ISSUE", "READ") or role != "TENANT_ADMIN"
                or any(type(v) is not UUID or v.int == 0 for v in (nonce,user,session,tenant))
                or type(pid) is not int or not 0 < pid <= 2147483647
                or type(vxid) is not str or len(vxid) > 32 or not _VXID.fullmatch(vxid)
                or not isinstance(started, datetime) or started.utcoffset() is None
                or type(target) is not str or not _HEX.fullmatch(target)
                or type(ticket_hash) is not bytes or len(ticket_hash) != 32
                or type(challenge) is not bytes or len(challenge) != 32):
            raise RecoveryEvidenceDenied("M42537_EVIDENCE_DENIED")
        micros = started.astimezone(timezone.utc).isoformat(timespec="microseconds")
        fields = ("FRF-M42537-READ|v1", str(self.instance), str(self.epoch),
                  self.witness_tip.hex(), self.state_digest.hex(), phase,
                  "READ_ENTRIES", role, str(nonce), str(user),
                  str(session), str(tenant), str(pid), vxid, micros, target,
                  ticket_hash.hex(), challenge.hex())
        return "|".join(fields).encode("ascii")

    async def authorize(self, *, ticket_or_seed, **context):
        # Never pass a raw ticket to the external verifier. Fresh challenge
        # per call, distinct phase and exact server-owned transaction identity.
        try:
            if type(ticket_or_seed) is not str or not _HEX.fullmatch(ticket_or_seed):
                raise RecoveryEvidenceDenied("M42537_EVIDENCE_DENIED")
            payload = self.payload(challenge=token_bytes(32),
                                   ticket_hash=sha256(ticket_or_seed.encode("ascii")).digest(),
                                   **context)
            # A coroutine can suppress wait_for's cancellation and return a
            # valid signature late. Reject it against the original deadline.
            deadline = monotonic() + 4
            pending = self.request_signature(payload)
            if not inspect.isawaitable(pending):
                raise RecoveryEvidenceDenied("M42537_EVIDENCE_DENIED")
            signature = await asyncio.wait_for(pending, timeout=4)
            if type(signature) is not bytes or len(signature) != 64:
                raise RecoveryEvidenceDenied("M42537_EVIDENCE_DENIED")
            self.public_key.verify(signature, payload)
            if monotonic() >= deadline:
                raise RecoveryEvidenceDenied("M42537_EVIDENCE_DENIED")
        except Exception:
            raise RecoveryEvidenceDenied("M42537_EVIDENCE_DENIED") from None
