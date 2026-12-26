"""Synthetic quarantine and proposal tests; no operational custody or persistence."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from hashlib import sha256
from threading import Barrier

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.m42430_security_evidence_candidate import EvidenceDenied, Event
from app.m42440_anchor_freshness_candidate import witness_message as advance_message
from app.m42450_trust_state_candidate import Advance, state_digest, TrustState
from app.m42460_trust_journal_candidate import Intent, journal_digest
from app.m42470_incident_recovery_candidate import (
    RecoveryPolicy, IncidentController, quarantine_message,
)
from test_m42460_trust_journal_candidate import env, pub, signed

INCIDENT = sha256(b"synthetic incident").digest()
EVIDENCE = sha256(b"synthetic evidence").digest()
REVIEW = sha256(b"synthetic independent review").digest()


@pytest.fixture
def incident(env):
    scope, a, w, floor, rows, old, new, backend, witness, adapter = env
    authorities = tuple(Ed25519PrivateKey.generate() for _ in range(3))
    policy = RecoveryPolicy(*(pub(k) for k in authorities))
    store = adapter()
    controller = IncidentController(store, policy)
    def prepare(record=None):
        record = store.inspect(scope) if record is None else record
        msg = quarantine_message(record, policy, pub(floor), INCIDENT, EVIDENCE)
        return store._digest(record), tuple(k.sign(msg) for k in authorities)
    def contain():
        digest, proofs = prepare()
        return controller.quarantine(scope, digest, INCIDENT, EVIDENCE, proofs)
    return store, controller, authorities, policy, prepare, contain


def test_quarantine_survives_reopen_and_blocks_old_advance(env, incident):
    scope, a, w, floor, rows, old, new, backend, witness, adapter = env
    store, ctl, keys, policy, prepare, contain = incident
    op = Advance(store, scope)
    digest = contain()
    assert store._digest(adapter().inspect(scope)) == digest
    with pytest.raises(EvidenceDenied, match="QUARANTINED"):
        adapter().read(scope)
    with pytest.raises(EvidenceDenied, match="QUARANTINED"):
        store.compare_and_swap(scope, state_digest(old), new)
    with pytest.raises(EvidenceDenied, match="COMMIT_UNCERTAIN"):
        op.accept(rows, new.head, w.sign(advance_message(op.challenge, new.head)))
    assert backend.calls == 1


@pytest.mark.parametrize("index", range(3))
def test_all_independent_containment_proofs_required(env, incident, index):
    scope, a, w, floor, rows, old, new, backend, witness, adapter = env
    store, ctl, keys, policy, prepare, contain = incident
    digest, proofs = prepare()
    bad = list(proofs)
    bad[index] = bytes(64)
    with pytest.raises(EvidenceDenied, match="PROOF"):
        ctl.quarantine(scope, digest, INCIDENT, EVIDENCE, tuple(bad))
    assert backend.calls == 0


@pytest.mark.parametrize("field", ["incident", "evidence", "expected", "proof_order"])
def test_containment_binding(env, incident, field):
    scope, a, w, floor, rows, old, new, backend, witness, adapter = env
    store, ctl, keys, policy, prepare, contain = incident
    digest, proofs = prepare()
    args = dict(expected=digest, incident=INCIDENT, evidence=EVIDENCE, proofs=proofs)
    if field == "proof_order":
        args["proofs"] = proofs[::-1]
    else:
        args[field] = sha256(b"changed").digest()
    with pytest.raises(EvidenceDenied):
        ctl.quarantine(scope, **args)
    assert backend.calls == 0


def test_policy_keys_must_be_independent(env, incident):
    scope, a, w, floor, rows, old, new, backend, witness, adapter = env
    store, ctl, keys, policy, prepare, contain = incident
    for bad in (replace(policy, owner=policy.reviewer), replace(policy, owner=pub(a)),
                replace(policy, reviewer=pub(floor))):
        with pytest.raises(EvidenceDenied, match="POLICY"):
            quarantine_message(store.inspect(scope), bad, pub(floor), INCIDENT, EVIDENCE)


def test_pending_rotation_fenced_and_keys_excluded(env, incident):
    scope, a, w, floor, rows, old, new, backend, witness, adapter = env
    store, ctl, keys, policy, prepare, contain = incident
    b, z = (Ed25519PrivateKey.generate() for _ in range(2))
    candidate = TrustState(scope, 1, pub(b), pub(z), signed(b, scope, rows[:1]),
                           old.used_keys + (pub(b), pub(z)))
    backend.fail_at, backend.failure = 1, "after"
    with pytest.raises(EvidenceDenied):
        store.compare_and_swap(scope, state_digest(old), candidate)
    pending = store.inspect(scope)
    contain()
    record = store.inspect(scope)
    assert record.pending is None and record.state == old
    assert record.quarantine.excluded_keys == (pub(b), pub(z))
    receipt = record.receipts[-1]
    assert not receipt.committed and receipt.operation == pending.pending.operation
    assert store.reconcile(scope, receipt.operation) == receipt
    late = replace(pending, state=candidate, pending=None,
                   receipts=(replace(receipt, committed=True),))
    assert not backend.compare_and_swap(scope, store._digest(pending), late)
    fresh = Ed25519PrivateKey.generate()
    with pytest.raises(EvidenceDenied, match="KEY_REUSE"):
        ctl.proposal_message(scope, record, pub(b), pub(fresh), candidate.head, REVIEW)


def test_stale_snapshot_cannot_remove_quarantine(env, incident):
    scope, a, w, floor, rows, old, new, backend, witness, adapter = env
    store, ctl, keys, policy, prepare, contain = incident
    before = backend.record
    contain()
    backend.record = before
    with pytest.raises(EvidenceDenied, match="STALE_OR_INVALID"):
        adapter().read(scope)


def test_quarantine_uncertain_never_retries(env, incident):
    scope, a, w, floor, rows, old, new, backend, witness, adapter = env
    store, ctl, keys, policy, prepare, contain = incident
    digest, proofs = prepare()
    backend.fail_at, backend.failure = 1, "after"
    with pytest.raises(EvidenceDenied, match="WRITE_UNCERTAIN"):
        ctl.quarantine(scope, digest, INCIDENT, EVIDENCE, proofs)
    assert adapter().inspect(scope).quarantine is not None
    with pytest.raises(EvidenceDenied, match="CONFLICT"):
        ctl.quarantine(scope, digest, INCIDENT, EVIDENCE, proofs)
    assert backend.calls == 1


def test_no_containment_without_current_witness(env, incident):
    scope, a, w, floor, rows, old, new, backend, witness, adapter = env
    store, ctl, keys, policy, prepare, contain = incident
    digest, proofs = prepare()
    witness.mode = "down"
    with pytest.raises(EvidenceDenied, match="UNAVAILABLE"):
        ctl.quarantine(scope, digest, INCIDENT, EVIDENCE, proofs)
    assert backend.calls == 0


def proposal(env, incident):
    scope, a, w, floor, rows, old, new, backend, witness, adapter = env
    store, ctl, keys, policy, prepare, contain = incident
    digest = contain()
    record = store.inspect(scope)
    b, z = (Ed25519PrivateKey.generate() for _ in range(2))
    head = signed(b, scope, rows[:1])
    msg, candidate = ctl.proposal_message(scope, record, pub(b), pub(z), head, REVIEW)
    return digest, b, z, head, tuple(k.sign(msg) for k in keys + (b, z)), candidate


def test_recovery_is_review_only_no_state_change(env, incident):
    scope, a, w, floor, rows, old, new, backend, witness, adapter = env
    store, ctl, keys, policy, prepare, contain = incident
    digest, b, z, head, proofs, candidate = proposal(env, incident)
    result = ctl.review_recovery(scope, digest, pub(b), pub(z), head, REVIEW, proofs)
    assert result.candidate == candidate and result.activation_authorized is False
    assert result.candidate.used_keys == old.used_keys + (pub(b), pub(z))
    assert store._digest(store.inspect(scope)) == digest and backend.calls == 1
    with pytest.raises(EvidenceDenied, match="QUARANTINED"):
        store.compare_and_swap(scope, state_digest(old), result.candidate)


@pytest.mark.parametrize("index", range(5))
def test_recovery_requires_every_proof(env, incident, index):
    scope, a, w, floor, rows, old, new, backend, witness, adapter = env
    store, ctl, keys, policy, prepare, contain = incident
    digest, b, z, head, proofs, candidate = proposal(env, incident)
    bad = list(proofs)
    bad[index] = bytes(64)
    with pytest.raises(EvidenceDenied, match="PROOF"):
        ctl.review_recovery(scope, digest, pub(b), pub(z), head, REVIEW, tuple(bad))
    assert backend.calls == 1


@pytest.mark.parametrize("kind", ["old_anchor", "old_witness", "floor", "owner", "equal", "different_history"])
def test_recovery_rejects_reused_keys_and_changed_history(env, incident, kind):
    scope, a, w, floor, rows, old, new, backend, witness, adapter = env
    store, ctl, keys, policy, prepare, contain = incident
    digest, b, z, head, proofs, candidate = proposal(env, incident)
    ak, wk = pub(b), pub(z)
    if kind == "different_history":
        head = signed(b, scope, rows)
    else:
        wk = {"old_anchor": pub(a), "old_witness": pub(w), "floor": pub(floor),
              "owner": pub(keys[0]), "equal": ak}[kind]
    with pytest.raises(EvidenceDenied):
        ctl.proposal_message(scope, store.inspect(scope), ak, wk, head, REVIEW)
    assert backend.calls == 1


def test_recovery_policy_cannot_be_swapped(env, incident):
    scope, a, w, floor, rows, old, new, backend, witness, adapter = env
    store, ctl, keys, policy, prepare, contain = incident
    digest, b, z, head, proofs, candidate = proposal(env, incident)
    other = IncidentController(store, replace(policy, owner=pub(Ed25519PrivateKey.generate())))
    with pytest.raises(EvidenceDenied, match="POLICY_CHANGED"):
        other.review_recovery(scope, digest, pub(b), pub(z), head, REVIEW, proofs)


def test_recovery_not_before_quarantine(env, incident):
    scope, a, w, floor, rows, old, new, backend, witness, adapter = env
    store, ctl, keys, policy, prepare, contain = incident
    with pytest.raises(EvidenceDenied, match="NOT_QUARANTINED"):
        ctl.proposal_message(scope, store.inspect(scope), pub(a), pub(w), old.head, REVIEW)


def test_competing_quarantine_only_one_winner(env, incident):
    scope, a, w, floor, rows, old, new, backend, witness, adapter = env
    store, ctl, keys, policy, prepare, contain = incident
    digest, proofs = prepare()
    barrier = Barrier(4, timeout=5)
    def worker(_):
        barrier.wait()
        try:
            ctl.quarantine(scope, digest, INCIDENT, EVIDENCE, proofs)
            return True
        except EvidenceDenied:
            return False
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sum(pool.map(worker, range(4))) == 1
    assert store.inspect(scope).quarantine is not None


def test_tampered_marker_detected(env, incident):
    scope, a, w, floor, rows, old, new, backend, witness, adapter = env
    store, ctl, keys, policy, prepare, contain = incident
    contain()
    record = backend.record
    backend.record = replace(record, quarantine=replace(record.quarantine, evidence=REVIEW))
    with pytest.raises(EvidenceDenied, match="STALE_OR_INVALID"):
        store.inspect(scope)
