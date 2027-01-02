"""M42460 synthetic memory authorities; no service, DB, filesystem or real keys."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier, Lock
from uuid import uuid4

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from app.m42430_security_evidence_candidate import (
    Scope, Event, SignedAnchor, EvidenceDenied, snapshot, anchor_message,
)
from app.m42440_anchor_freshness_candidate import witness_message as advance_message
from app.m42450_trust_state_candidate import TrustState, state_digest, Advance, rotate, rotation_message
from app.m42460_trust_journal_candidate import (
    Journal, JournaledTrustStore, Intent, Receipt, journal_digest, witness_message, TTL_NS,
)


def pub(key):
    return key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)


def signed(key, scope, rows):
    anchor = snapshot(scope, rows)
    return SignedAnchor(anchor, key.sign(anchor_message(anchor)))


class MemoryBackend:
    def __init__(self, scope, journal):
        self.scope, self.record, self.latest = scope, journal, journal
        self.genesis = journal.genesis
        self.lock = Lock()
        self.calls = 0
        self.fail_at = None
        self.failure = None

    def read(self, scope):
        assert scope == self.scope
        with self.lock:
            return self.record

    def compare_and_swap(self, scope, expected, new):
        with self.lock:
            assert scope == self.scope
            self.calls += 1
            fail = self.failure if self.calls == self.fail_at else None
            if fail == "before":
                raise OSError("synthetic")
            if journal_digest(scope, self.record, self.genesis) != expected:
                return False
            if fail == "false_ack":
                return True
            self.record = self.latest = new
            if fail == "after":
                raise OSError("synthetic")
            return True


class MemoryWitness:
    def __init__(self, backend, key):
        self.backend, self.key = backend, key
        self.saved = None
        self.mode = None

    def latest(self, scope, nonce):
        if self.mode == "down":
            raise OSError("synthetic")
        if self.mode == "replay":
            return self.saved
        with self.backend.lock:
            digest = journal_digest(scope, self.backend.latest, self.backend.genesis)
        signature = self.key.sign(witness_message(scope, nonce, digest))
        if self.mode == "bad":
            signature = bytes(64)
        self.saved = (digest, signature)
        return self.saved


@pytest.fixture
def env():
    scope = Scope(uuid4(), "tenant", uuid4())
    a, w, floor = (Ed25519PrivateKey.generate() for _ in range(3))
    rows = (Event(1, 1), Event(2, 2))
    old = TrustState(scope, 0, pub(a), pub(w), signed(a, scope, rows[:1]), (pub(a), pub(w)))
    new = replace(old, revision=1, head=signed(a, scope, rows))
    genesis = state_digest(old)
    backend = MemoryBackend(scope, Journal(genesis, old))
    witness = MemoryWitness(backend, floor)
    def adapter(**kw):
        return JournaledTrustStore(scope, genesis, backend, witness, pub(floor), **kw)
    return scope, a, w, floor, rows, old, new, backend, witness, adapter


def test_m42450_advance_and_reopen(env):
    scope, a, w, floor, rows, old, new, backend, witness, adapter = env
    store = adapter()
    op = Advance(store, scope)
    result = op.accept(rows, new.head, w.sign(advance_message(op.challenge, new.head)))
    assert result == new
    assert adapter().read(scope) == new
    record = store.inspect(scope)
    assert record.pending is None and len(record.receipts) == 1
    assert record.receipts[0].committed is True
    assert backend.calls == 2


@pytest.mark.parametrize("step,mode,expected", [
    (1, "before", "old"), (1, "after", "pending"), (1, "false_ack", "old"),
    (2, "before", "pending"), (2, "after", "new"), (2, "false_ack", "pending"),
])
def test_interrupted_cas(env, step, mode, expected):
    scope, a, w, floor, rows, old, new, backend, witness, adapter = env
    backend.fail_at, backend.failure = step, mode
    store = adapter()
    with pytest.raises(EvidenceDenied, match="WRITE_UNCERTAIN"):
        store.compare_and_swap(scope, state_digest(old), new)
    assert backend.calls == step
    restored = adapter()
    record = restored.inspect(scope)
    if expected == "pending":
        with pytest.raises(EvidenceDenied, match="RECONCILIATION_REQUIRED"):
            restored.read(scope)
        pending = record.pending
        result = restored.reconcile(scope, pending.operation)
        assert result.committed is False and restored.read(scope) == old
        assert restored.reconcile(scope, pending.operation) == result
        # A previously prepared writer cannot commit against a fenced digest.
        late = replace(record, state=new, pending=None,
                       receipts=(replace(result, committed=True),))
        assert not backend.compare_and_swap(scope, journal_digest(scope, record, record.genesis), late)
    elif expected == "new":
        assert restored.read(scope) == new
        assert restored.reconcile(scope, record.receipts[0].operation).committed
    else:
        assert restored.read(scope) == old and not record.receipts


def test_restore_old_journal_denied(env):
    scope, a, w, floor, rows, old, new, backend, witness, adapter = env
    before = backend.record
    assert adapter().compare_and_swap(scope, state_digest(old), new)
    backend.record = before
    with pytest.raises(EvidenceDenied, match="STALE_OR_INVALID"):
        adapter().read(scope)


@pytest.mark.parametrize("mode,error", [("replay", "WITNESS"), ("down", "UNAVAILABLE"), ("bad", "WITNESS")])
def test_independent_witness_failure(env, mode, error):
    scope, a, w, floor, rows, old, new, backend, witness, adapter = env
    store = adapter()
    store.read(scope)
    witness.mode = mode
    with pytest.raises(EvidenceDenied, match=error):
        store.compare_and_swap(scope, state_digest(old), new)
    assert backend.calls == 0


@pytest.mark.parametrize("end", [-1, TTL_NS, True])
def test_freshness_clock(env, end):
    scope, a, w, floor, rows, old, new, backend, witness, adapter = env
    ticks = iter((0, end))
    with pytest.raises(EvidenceDenied, match="CLOCK"):
        adapter(clock=lambda: next(ticks)).read(scope)


def test_wrong_scope_and_genesis(env):
    scope, a, w, floor, rows, old, new, backend, witness, adapter = env
    with pytest.raises(EvidenceDenied, match="SCOPE"):
        adapter().read(replace(scope, object_id=uuid4()))
    store = JournaledTrustStore(scope, bytes(32), backend, witness, pub(floor))
    with pytest.raises(EvidenceDenied, match="JOURNAL"):
        store.read(scope)
    assert backend.calls == 0


@pytest.mark.parametrize("field", ["expected", "operation", "intended", "committed"])
def test_receipt_corruption(env, field):
    scope, a, w, floor, rows, old, new, backend, witness, adapter = env
    assert adapter().compare_and_swap(scope, state_digest(old), new)
    record = backend.record
    value = {"expected": bytes(32), "operation": b"x", "intended": bytes(32), "committed": 1}[field]
    backend.record = replace(record, receipts=(replace(record.receipts[0], **{field: value}),))
    with pytest.raises(EvidenceDenied):
        adapter().read(scope)


def test_duplicate_operation_and_truncated_history(env):
    scope, a, w, floor, rows, old, new, backend, witness, adapter = env
    assert adapter().compare_and_swap(scope, state_digest(old), new)
    record = backend.record
    for receipts in ((), record.receipts * 2):
        backend.record = replace(record, receipts=receipts)
        with pytest.raises(EvidenceDenied):
            adapter().read(scope)


def test_rotation_preserves_retired_key_history(env):
    scope, a, w, floor, rows, old, new, backend, witness, adapter = env
    b, z = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    head = signed(b, scope, rows[:1])
    msg = rotation_message(old, pub(b), pub(z), head)
    rotated = rotate(adapter(), scope, state_digest(old), pub(b), pub(z), head,
                     tuple(k.sign(msg) for k in (a, w, b, z)))
    assert rotated.used_keys == old.used_keys + (pub(b), pub(z))
    with pytest.raises(EvidenceDenied, match="KEY_HISTORY"):
        adapter().compare_and_swap(scope, state_digest(rotated),
                                   replace(old, revision=2))
    assert adapter().read(scope) == rotated


def test_floor_key_cannot_become_anchor_key(env):
    scope, a, w, floor, rows, old, new, backend, witness, adapter = env
    z = Ed25519PrivateKey.generate()
    head = signed(floor, scope, rows[:1])
    candidate = TrustState(scope, 1, pub(floor), pub(z), head, old.used_keys + (pub(floor), pub(z)))
    with pytest.raises(EvidenceDenied, match="WITNESS_KEY_REUSE"):
        adapter().compare_and_swap(scope, state_digest(old), candidate)
    assert backend.calls == 0


def test_no_rollback_or_same_count_fork(env):
    scope, a, w, floor, rows, old, new, backend, witness, adapter = env
    assert adapter().compare_and_swap(scope, state_digest(old), new)
    for candidate in (replace(old, revision=2),
                      replace(new, revision=2, head=signed(a, scope, (Event(1, 7), Event(2, 8))))):
        with pytest.raises(EvidenceDenied, match="ROLLBACK"):
            adapter().compare_and_swap(scope, state_digest(new), candidate)


def test_concurrent_writers_at_most_one_commit(env):
    scope, a, w, floor, rows, old, new, backend, witness, adapter = env
    barrier = Barrier(4, timeout=5)
    def worker(_):
        store = adapter()
        barrier.wait()
        try:
            return store.compare_and_swap(scope, state_digest(old), new)
        except EvidenceDenied:
            return False
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(worker, range(4)))
    assert sum(results) == 1
    record = adapter().inspect(scope)
    assert record.state == new and len(record.receipts) == 1


def test_unknown_recovery_no_write(env):
    scope, a, w, floor, rows, old, new, backend, witness, adapter = env
    with pytest.raises(EvidenceDenied, match="UNKNOWN_OPERATION"):
        adapter().reconcile(scope, bytes(32))
    assert backend.calls == 0


def test_reconciliation_cas_uncertainty(env):
    scope, a, w, floor, rows, old, new, backend, witness, adapter = env
    backend.fail_at, backend.failure = 1, "after"
    with pytest.raises(EvidenceDenied):
        adapter().compare_and_swap(scope, state_digest(old), new)
    pending = adapter().inspect(scope).pending
    backend.fail_at = 2
    with pytest.raises(EvidenceDenied, match="WRITE_UNCERTAIN"):
        adapter().reconcile(scope, pending.operation)
    assert adapter().reconcile(scope, pending.operation).committed is False
    assert adapter().read(scope) == old
