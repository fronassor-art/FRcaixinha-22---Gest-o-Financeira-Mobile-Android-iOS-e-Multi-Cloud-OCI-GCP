"""M42470 emergency containment and offline recovery proposal. NEVER activates."""
from dataclasses import dataclass, replace
from hashlib import sha256

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from app.m42430_security_evidence_candidate import EvidenceDenied, _scope, _verified
from app.m42450_trust_state_candidate import TrustState, state_digest, MAX_KEYS
from app.m42460_trust_journal_candidate import (
    Journal, JournaledTrustStore, Quarantine, Receipt, _bytes32, journal_digest,
)

DOMAIN = b"FR_FINANCE_M42470_INCIDENT_V1\x00"


@dataclass(frozen=True, slots=True, repr=False)
class RecoveryPolicy:
    # Synthetic candidate roles, not operational appointments or quorum approval.
    owner: bytes
    reviewer: bytes
    evidence_authority: bytes

    def keys(self):
        keys = tuple(_bytes32(k) for k in (self.owner, self.reviewer, self.evidence_authority))
        if len(set(keys)) != 3:
            raise EvidenceDenied("M42470_POLICY")
        return keys


@dataclass(frozen=True, slots=True, repr=False)
class RecoveryProposal:
    quarantined_digest: bytes
    incident: bytes
    evidence: bytes
    candidate: TrustState
    proof_digest: bytes
    activation_authorized: bool = False


def _policy(policy, record, floor_key):
    if type(policy) is not RecoveryPolicy:
        raise EvidenceDenied("M42470_POLICY")
    keys = policy.keys()
    forbidden = set(record.state.used_keys) | {_bytes32(floor_key)}
    if record.pending is not None:
        forbidden.update(record.pending.candidate.used_keys)
    if record.quarantine is not None:
        forbidden.update(record.quarantine.excluded_keys)
    if set(keys) & forbidden:
        raise EvidenceDenied("M42470_POLICY_SEPARATION")
    return keys, sha256(DOMAIN + b"POLICY\x00" + b"".join(keys)).digest()


def _evidence(value):
    value = _bytes32(value)
    if value == bytes(32):
        raise EvidenceDenied("M42470_EMPTY_EVIDENCE")
    return value


def _proofs(keys, message, proofs):
    if type(proofs) is not tuple or len(proofs) != len(keys):
        raise EvidenceDenied("M42470_PROOF")
    for key, sig in zip(keys, proofs):
        if type(sig) is not bytes or len(sig) != 64:
            raise EvidenceDenied("M42470_PROOF")
        try:
            Ed25519PublicKey.from_public_bytes(key).verify(sig, message)
        except (ValueError, InvalidSignature):
            raise EvidenceDenied("M42470_PROOF") from None
    return sha256(DOMAIN + b"PROOFS\x00" + b"".join(proofs)).digest()


def quarantine_message(record, policy, floor_key, incident, evidence):
    if type(record) is not Journal or record.quarantine is not None:
        raise EvidenceDenied("M42470_ALREADY_QUARANTINED")
    scope = record.state.scope
    _, policy_hash = _policy(policy, record, floor_key)
    digest = journal_digest(scope, record, record.genesis)
    return (DOMAIN + b"CONTAIN\x00" + _scope(scope) + digest + policy_hash
            + _bytes32(floor_key) + _evidence(incident) + _evidence(evidence))


class IncidentController:
    """Trusted internal caller only; policy must be independently pinned.

    This is not mounted in HTTP or used by any authorization decision.
    Existing authoritative latest witness must be available. No bypass if it
    is compromised or unavailable. No method to remove quarantine.
    """
    def __init__(self, store, policy):
        if type(store) is not JournaledTrustStore or type(policy) is not RecoveryPolicy:
            raise EvidenceDenied("M42470_POLICY")
        policy.keys()
        self._store = store
        self._policy = policy

    def quarantine(self, scope, expected, incident, evidence, proofs):
        old = self._store.inspect(scope)
        digest = self._store._digest(old)
        if _bytes32(expected) != digest:
            raise EvidenceDenied("M42470_CONFLICT")
        floor = self._store._witness_key
        keys, policy_hash = _policy(self._policy, old, floor)
        msg = quarantine_message(old, self._policy, floor, incident, evidence)
        proof_digest = _proofs(keys, msg, proofs)
        receipts, excluded = old.receipts, ()
        if old.pending is not None:
            p = old.pending
            excluded = p.candidate.used_keys[len(old.state.used_keys):]
            receipts += (Receipt(p.operation, p.expected, state_digest(p.candidate), False),)
        marker = Quarantine(incident, evidence, digest, policy_hash, proof_digest, excluded)
        new = replace(old, pending=None, receipts=receipts, quarantine=marker)
        if not self._store._write(old, new):
            raise EvidenceDenied("M42470_CONFLICT")
        return self._store._digest(new)

    def proposal_message(self, scope, record, new_anchor_key, new_witness_key, new_head, evidence):
        self._store._check_scope(scope)
        if type(record) is not Journal or record.state.scope != scope or record.quarantine is None:
            raise EvidenceDenied("M42470_NOT_QUARANTINED")
        floor = self._store._witness_key
        keys, policy_hash = _policy(self._policy, record, floor)
        if policy_hash != record.quarantine.policy:
            raise EvidenceDenied("M42470_POLICY_CHANGED")
        old = record.state
        a, w = _bytes32(new_anchor_key), _bytes32(new_witness_key)
        denied = set(old.used_keys) | set(record.quarantine.excluded_keys) | set(keys) | {floor}
        if a == w or {a, w} & denied or len(old.used_keys) + 2 > MAX_KEYS:
            raise EvidenceDenied("M42470_KEY_REUSE")
        # No rewrite or rewind. Independent evidence must review the actual
        # head; a valid signature does not prove that a compromised head is true.
        if _verified(scope, new_head, a) != old.head.anchor:
            raise EvidenceDenied("M42470_HEAD_CHANGED")
        candidate = TrustState(scope, old.revision + 1, a, w, new_head, old.used_keys + (a, w))
        digest = self._store._digest(record)
        message = (DOMAIN + b"PROPOSE_ONLY\x00" + _scope(scope) + digest + policy_hash
                   + floor + record.quarantine.incident + _evidence(evidence)
                   + state_digest(candidate))
        return message, candidate

    def review_recovery(self, scope, expected, new_anchor_key, new_witness_key, new_head, evidence, proofs):
        """Verify all three independent attestations and both new key PoPs.

        Returns evidence ONLY. Never writes, rotates floor, removes quarantine,
        creates a root or grants authorization. Incident closure requires a
        separately authorized, independently reviewed implementation.
        """
        record = self._store.inspect(scope)
        digest = self._store._digest(record)
        if _bytes32(expected) != digest:
            raise EvidenceDenied("M42470_CONFLICT")
        message, candidate = self.proposal_message(
            scope, record, new_anchor_key, new_witness_key, new_head, evidence)
        keys = self._policy.keys() + (new_anchor_key, new_witness_key)
        proof_digest = _proofs(keys, message, proofs)
        # Reject changes between proof verification and readback.
        if self._store._digest(self._store.inspect(scope)) != digest:
            raise EvidenceDenied("M42470_CONFLICT")
        return RecoveryProposal(digest, record.quarantine.incident, evidence, candidate, proof_digest)
