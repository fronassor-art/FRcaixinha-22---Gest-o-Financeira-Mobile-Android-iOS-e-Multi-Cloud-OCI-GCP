"""M42440: single-scope, in-memory witness freshness candidate; no runtime mount."""
from dataclasses import dataclass
from hashlib import sha256
from threading import Lock
from time import monotonic_ns
from uuid import UUID
import secrets

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from app.m42430_security_evidence_candidate import (
    Scope,SignedAnchor,EvidenceDenied,anchor_message,verify_continuity,_verified,
)

DOMAIN=b"FR_FINANCE_M42440_WITNESS_V1\x00"
TTL_NS=15_000_000_000


@dataclass(frozen=True,slots=True,repr=False)
class Challenge:
    nonce: bytes
    previous_digest: bytes


def anchor_digest(signed):
    if (type(signed) is not SignedAnchor or type(signed.signature) is not bytes
            or len(signed.signature)!=64):
        raise EvidenceDenied("M42440_INVALID")
    return sha256(DOMAIN+b"ANCHOR\x00"+anchor_message(signed.anchor)+signed.signature).digest()


def witness_message(challenge,current):
    if (type(challenge) is not Challenge or type(challenge.nonce) is not bytes
            or len(challenge.nonce)!=32 or type(challenge.previous_digest) is not bytes
            or len(challenge.previous_digest)!=32):
        raise EvidenceDenied("M42440_INVALID")
    return DOMAIN+b"OBSERVE\x00"+challenge.nonce+challenge.previous_digest+anchor_digest(current)


class FreshnessVerifier:
    """One pinned scope and two independently provisioned public keys.

    Caller MUST restore the latest independently authenticated anchor on startup.
    Memory is not durable, and a fresh witness signature is not proof that the
    witness has consulted an authoritative latest-state store. No financial use.
    """
    def __init__(self,scope,anchor_key,witness_key,previous,*,clock=monotonic_ns):
        if (type(scope) is not Scope or type(anchor_key) is not bytes
                or type(witness_key) is not bytes or len(anchor_key)!=32
                or len(witness_key)!=32 or anchor_key==witness_key):
            raise EvidenceDenied("M42440_KEY_SEPARATION")
        _verified(scope,previous,anchor_key)
        self._scope=scope
        self._anchor_key=anchor_key
        self._witness_key=witness_key
        self._previous=previous
        self._clock=clock
        self._last=None
        self._pending=None
        self._lock=Lock()

    def _now(self):
        now=self._clock()
        if type(now) is not int or now<0 or (self._last is not None and now<self._last):
            self._pending=None
            raise EvidenceDenied("M42440_CLOCK")
        self._last=now
        return now

    def begin(self):
        with self._lock:
            now=self._now()
            if self._pending is not None and now<self._pending[1]:
                raise EvidenceDenied("M42440_PENDING")
            challenge=Challenge(secrets.token_bytes(32),anchor_digest(self._previous))
            self._pending=(challenge,now+TTL_NS)
            return challenge

    def latest(self):
        with self._lock:
            return self._previous

    def accept(self,challenge,events,current,witness_signature):
        with self._lock:
            now=self._now()
            pending=self._pending
            if pending is None or type(challenge) is not Challenge or challenge!=pending[0]:
                raise EvidenceDenied("M42440_CHALLENGE")
            # Consume even on bad proof. A fresh challenge is required for retry.
            self._pending=None
            if now>=pending[1]:
                raise EvidenceDenied("M42440_EXPIRED")
            if type(witness_signature) is not bytes or len(witness_signature)!=64:
                raise EvidenceDenied("M42440_WITNESS")
            try:
                Ed25519PublicKey.from_public_bytes(self._witness_key).verify(
                    witness_signature,witness_message(challenge,current))
            except (InvalidSignature,ValueError) as exc:
                raise EvidenceDenied("M42440_WITNESS") from None
            result=verify_continuity(self._scope,events,self._previous,current,self._anchor_key)
            if self._now()>=pending[1]:
                raise EvidenceDenied("M42440_EXPIRED")
            self._previous=current
            return result
