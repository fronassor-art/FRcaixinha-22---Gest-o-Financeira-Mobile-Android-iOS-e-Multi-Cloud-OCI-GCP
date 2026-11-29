"""M42460: recoverable CAS journal candidate. No operational adapter or gate."""
from dataclasses import dataclass, replace
from hashlib import sha256
from secrets import token_bytes
from time import monotonic_ns
from typing import Protocol

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from app.m42430_security_evidence_candidate import Scope, EvidenceDenied, _scope
from app.m42450_trust_state_candidate import TrustState, state_digest

DOMAIN = b"FR_FINANCE_M42460_JOURNAL_V1\x00"
MAX_RECEIPTS = 1024
TTL_NS = 15_000_000_000


@dataclass(frozen=True, slots=True, repr=False)
class Intent:
    operation: bytes
    expected: bytes
    candidate: TrustState


@dataclass(frozen=True, slots=True, repr=False)
class Receipt:
    operation: bytes
    expected: bytes
    intended: bytes
    committed: bool


@dataclass(frozen=True, slots=True, repr=False)
class Quarantine:
    incident: bytes
    evidence: bytes
    prior_journal: bytes
    policy: bytes
    proof_digest: bytes
    excluded_keys: tuple = ()


@dataclass(frozen=True, slots=True, repr=False)
class Journal:
    genesis: bytes
    state: TrustState
    receipts: tuple = ()
    pending: Intent | None = None
    quarantine: Quarantine | None = None


class JournalBackend(Protocol):
    """External atomic durable CAS over the ENTIRE journal, not the protected DB.

    Must persist complete typed states, including pending intent and key history,
    before acknowledging. CAS must compare the full journal digest. No reset,
    truncation or competing writer outside this protocol. Not implemented here.
    """
    def read(self, scope: Scope) -> Journal: ...
    def compare_and_swap(self, scope: Scope, expected: bytes, new: Journal) -> bool: ...


class LatestWitness(Protocol):
    """Independent latest-state authority, not a signer of caller-supplied data.

    Must independently establish latest durable journal digest and sign the
    supplied fresh nonce. A replayable snapshot or blind signer is insufficient.
    The witness must have independently pinned identity, custody and freshness.
    """
    def latest(self, scope: Scope, nonce: bytes) -> tuple[bytes, bytes]: ...


def _bytes32(value):
    if type(value) is not bytes or len(value) != 32:
        raise EvidenceDenied("M42460_FORMAT")
    return value


def _transition(old, new):
    state_digest(old)
    state_digest(new)
    if new.scope != old.scope or new.revision != old.revision + 1:
        raise EvidenceDenied("M42460_TRANSITION")
    if new.used_keys == old.used_keys:
        if (new.head.anchor.count < old.head.anchor.count
                or (new.head.anchor.count == old.head.anchor.count
                    and new.head.anchor.root != old.head.anchor.root)):
            raise EvidenceDenied("M42460_ROLLBACK")
    elif (len(new.used_keys) != len(old.used_keys) + 2
          or new.used_keys[:-2] != old.used_keys
          or new.head.anchor != old.head.anchor):
        raise EvidenceDenied("M42460_KEY_HISTORY")
    # Full event continuity and four rotation proofs remain M42450's job.
    # This storage boundary is not an authorization endpoint.


def journal_digest(scope, journal, genesis):
    _scope(scope)
    if (type(journal) is not Journal or journal.genesis != _bytes32(genesis)
            or type(journal.receipts) is not tuple
            or len(journal.receipts) > MAX_RECEIPTS
            or type(journal.state) is not TrustState or journal.state.scope != scope):
        raise EvidenceDenied("M42460_JOURNAL")
    current = genesis
    seen = set()
    chain = sha256(DOMAIN + b"GENESIS\x00" + _scope(scope) + genesis).digest()
    for receipt in journal.receipts:
        if (type(receipt) is not Receipt or type(receipt.committed) is not bool
                or _bytes32(receipt.operation) in seen
                or _bytes32(receipt.expected) != current
                or _bytes32(receipt.intended) == current):
            raise EvidenceDenied("M42460_HISTORY")
        seen.add(receipt.operation)
        chain = sha256(DOMAIN + b"RECEIPT\x00" + chain + receipt.operation
                       + receipt.expected + receipt.intended
                       + bytes((receipt.committed,))).digest()
        if receipt.committed:
            current = receipt.intended
    if state_digest(journal.state) != current:
        raise EvidenceDenied("M42460_HISTORY")
    pending = journal.pending
    tail = b"\x00"
    if pending is not None:
        if (type(pending) is not Intent or len(journal.receipts) >= MAX_RECEIPTS
                or _bytes32(pending.operation) in seen
                or _bytes32(pending.expected) != current):
            raise EvidenceDenied("M42460_PENDING")
        _transition(journal.state, pending.candidate)
        tail = b"\x01" + pending.operation + pending.expected + state_digest(pending.candidate)
    q = journal.quarantine
    # Preserve the v1 digest for non-quarantined historical records.
    if q is not None:
        if (type(q) is not Quarantine or pending is not None
                or type(q.excluded_keys) is not tuple or len(q.excluded_keys) > 2):
            raise EvidenceDenied("M42470_QUARANTINE_FORMAT")
        excluded = tuple(_bytes32(k) for k in q.excluded_keys)
        if len(set(excluded)) != len(excluded) or set(excluded) & set(journal.state.used_keys):
            raise EvidenceDenied("M42470_QUARANTINE_FORMAT")
        tail += (b"QUARANTINE\x00" + _bytes32(q.incident) + _bytes32(q.evidence)
                 + _bytes32(q.prior_journal) + _bytes32(q.policy)
                 + _bytes32(q.proof_digest) + bytes((len(excluded),)) + b"".join(excluded))
    return sha256(DOMAIN + b"HEAD\x00" + chain + current
                  + len(journal.receipts).to_bytes(4, "big") + tail).digest()


def witness_message(scope, nonce, digest):
    return DOMAIN + b"LATEST\x00" + _scope(scope) + _bytes32(nonce) + _bytes32(digest)


class JournaledTrustStore:
    """M42450-compatible internal adapter; no automatic recovery or bootstrap.

    Only a trusted M42450 caller may submit validated transitions. The storage
    backend and independent witness are separate deployment prerequisites.
    Recovery of an interrupted prepare can only abort, never execute it.
    """
    def __init__(self, scope, genesis, backend, witness, witness_key, *, clock=monotonic_ns):
        _scope(scope)
        self._scope = scope
        self._genesis = _bytes32(genesis)
        self._backend = backend
        self._witness = witness
        self._witness_key = _bytes32(witness_key)
        self._clock = clock

    def _check_scope(self, scope):
        if type(scope) is not Scope or scope != self._scope:
            raise EvidenceDenied("M42460_SCOPE")

    def _digest(self, record):
        digest = journal_digest(self._scope, record, self._genesis)
        if (self._witness_key in record.state.used_keys
                or (record.pending is not None
                    and self._witness_key in record.pending.candidate.used_keys)):
            raise EvidenceDenied("M42460_WITNESS_KEY_REUSE")
        return digest

    def inspect(self, scope):
        self._check_scope(scope)
        nonce = token_bytes(32)
        start = self._clock()
        if type(start) is not int or start < 0:
            raise EvidenceDenied("M42460_CLOCK")
        try:
            record = self._backend.read(scope)
            digest = self._digest(record)
            proof = self._witness.latest(scope, nonce)
        except EvidenceDenied:
            raise
        except Exception:
            raise EvidenceDenied("M42460_UNAVAILABLE") from None
        if (type(proof) is not tuple or len(proof) != 2
                or _bytes32(proof[0]) != digest
                or type(proof[1]) is not bytes or len(proof[1]) != 64):
            raise EvidenceDenied("M42460_STALE_OR_INVALID")
        try:
            Ed25519PublicKey.from_public_bytes(self._witness_key).verify(
                proof[1], witness_message(scope, nonce, digest))
        except (InvalidSignature, ValueError):
            raise EvidenceDenied("M42460_WITNESS") from None
        end = self._clock()
        if type(end) is not int or not start <= end < start + TTL_NS:
            raise EvidenceDenied("M42460_CLOCK")
        return record

    def read(self, scope):
        record = self.inspect(scope)
        if record.quarantine is not None:
            raise EvidenceDenied("M42470_QUARANTINED")
        if record.pending is not None:
            raise EvidenceDenied("M42460_RECONCILIATION_REQUIRED")
        return record.state

    def _write(self, old, new):
        if old.quarantine is not None:
            raise EvidenceDenied("M42470_QUARANTINED")
        expected, intended = self._digest(old), self._digest(new)
        try:
            result = self._backend.compare_and_swap(self._scope, expected, new)
        except Exception:
            raise EvidenceDenied("M42460_WRITE_UNCERTAIN") from None
        if result is False:
            return False
        if result is not True:
            raise EvidenceDenied("M42460_WRITE_UNCERTAIN")
        try:
            observed = self.inspect(self._scope)
            if self._digest(observed) != intended:
                raise EvidenceDenied("M42460_WRITE_UNCERTAIN")
        except EvidenceDenied:
            raise EvidenceDenied("M42460_WRITE_UNCERTAIN") from None
        return True

    def compare_and_swap(self, scope, expected, new):
        self._check_scope(scope)
        _bytes32(expected)
        old = self.inspect(scope)
        if old.quarantine is not None:
            raise EvidenceDenied("M42470_QUARANTINED")
        if old.pending is not None:
            raise EvidenceDenied("M42460_RECONCILIATION_REQUIRED")
        if state_digest(old.state) != expected:
            return False
        if len(old.receipts) >= MAX_RECEIPTS:
            raise EvidenceDenied("M42460_CAPACITY")
        _transition(old.state, new)
        intent = Intent(token_bytes(32), expected, new)
        prepared = replace(old, pending=intent)
        if not self._write(old, prepared):
            return False
        receipt = Receipt(intent.operation, expected, state_digest(new), True)
        final = replace(prepared, state=new, receipts=old.receipts + (receipt,), pending=None)
        if not self._write(prepared, final):
            # A reconciler may have fenced this operation. No retry.
            raise EvidenceDenied("M42460_WRITE_UNCERTAIN")
        return True

    def reconcile(self, scope, operation):
        """Explicit recovery: return existing terminal receipt or fence+abort.

        A pending intent alone never authorizes completion. CAS removes it and
        adds a terminal abort receipt, so a delayed writer cannot commit against
        the old prepared digest. An unknown outcome remains denied.
        """
        self._check_scope(scope)
        _bytes32(operation)
        old = self.inspect(scope)
        for receipt in old.receipts:
            if receipt.operation == operation:
                return receipt
        intent = old.pending
        if intent is None or intent.operation != operation:
            raise EvidenceDenied("M42460_UNKNOWN_OPERATION")
        receipt = Receipt(operation, intent.expected, state_digest(intent.candidate), False)
        final = replace(old, receipts=old.receipts + (receipt,), pending=None)
        if not self._write(old, final):
            raise EvidenceDenied("M42460_RECONCILIATION_CONFLICT")
        return receipt
