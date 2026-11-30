#!/usr/bin/env python3
"""M41150/M41160/M41170 FastAPI ledger read proof; disposable PG18 only."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import sys
from urllib.parse import urlsplit
from uuid import UUID, uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "backend" / "tests"))

DATABASE = "fr_m40700_disposable_ci"
PORT = 55439
DATABASE_PASSWORD = "only_m41050_disposable_ci"


def require_disposable() -> str:
    expected = {
        "GITHUB_ACTIONS": "true",
        "FRCAIXINHA_CI_ISOLATED": "1",
        "CI_M41050_DISPOSABLE": "1",
        "CI_M41150_DISPOSABLE": "1",
        "CI_M41160_DISPOSABLE": "1",
        "CI_M41170_DISPOSABLE": "1",
        "PIX_REAL": "OFF",
        "PAGAMENTOS_REAIS": "OFF",
        "ATIVACAO_REAL": "OFF",
    }
    if any(os.environ.get(key) != value for key, value in expected.items()):
        raise RuntimeError("M41150_DISPOSABLE_ONLY")
    if any(os.environ.get(key) for key in (
        "DATABASE_URL", "AUTH_DATABASE_URL", "AUTH_VERIFIER_DATABASE_URL",
    )):
        raise RuntimeError("M41150_UNEXPECTED_DATABASE_DSN_PRESENT")

    dsn = os.environ.get("CI_M41150_DATABASE_URL", "")
    try:
        parsed = urlsplit(dsn)
        valid = (
            parsed.scheme == "postgresql"
            and parsed.hostname == "127.0.0.1"
            and parsed.port == PORT
            and parsed.path == "/" + DATABASE
            and parsed.username == "postgres"
            and parsed.password == DATABASE_PASSWORD
            and not parsed.query
            and not parsed.fragment
            and os.environ.get("CI_M41050_DATABASE_URL") == dsn
            and os.environ.get("CI_M40700_DATABASE_URL") == dsn
            and os.environ.get("CI_M41080_DATABASE_URL") == dsn
            and os.environ.get("CI_M41090_DATABASE_URL") == dsn
            and os.environ.get("CI_M41100_DATABASE_URL") == dsn
            and os.environ.get("CI_M41140_DATABASE_URL") == dsn
            and os.environ.get("CI_M41160_DATABASE_URL") == dsn
        )
    except (ValueError, AttributeError, TypeError):
        valid = False
    if not valid:
        raise RuntimeError("M41150_DISPOSABLE_DATABASE_IDENTITY_DENIED")
    return dsn



# M42534 — evidence algorithm for a quiesced disposable fixture only.
# CP26-0061/0062/0063/0066/0257; CTM 13.1/13.4. Not a production
# authority, durable checkpoint store, actual restore, or permission to reopen.
def m42534_state_digest(owner):
    from hashlib import sha256
    from m41620_identity_commitment_disposable import require_registry

    require_registry(owner)
    digest = sha256(b"FRF-M42534-STATE|v1")
    # One consistent snapshot; never serialize these rows to logs or artifacts.
    # Fixed, fully qualified fixture tables only; include revoked_at/consumed_at
    # and complete reservation/capability records, not just row counts.
    with owner.transaction():
        owner.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        for table in (
            "m40650.sessions",
            "m40700.identity_commitments",
            "m40700.ticket_context",
            "m41050.session_caps",
            "m41050.read_target_reservations",
        ):
            data = owner.execute(
                "SELECT COALESCE(pg_catalog.jsonb_agg(pg_catalog.to_jsonb(t) "
                "ORDER BY pg_catalog.to_jsonb(t)::text)::text,'[]') FROM "
                + table + " AS t"
            ).fetchone()[0].encode("utf-8")
            digest.update(table.encode("ascii") + b"\\x00")
            digest.update(len(data).to_bytes(8, "big"))
            digest.update(data)
    require_registry(owner)
    return digest.digest()


def m42534_evidence_payload(instance, epoch, state, challenge):
    if (type(instance) is not bytes or len(instance) != 16
            or type(epoch) is not int or not 0 < epoch < 2**63
            or type(state) is not bytes or len(state) != 32
            or type(challenge) is not bytes or len(challenge) != 32):
        raise ValueError("M42534_INVALID_EVIDENCE")
    return (b"FRF-M42534-RECOVERY|v1|" + instance + epoch.to_bytes(8, "big")
            + state + challenge)


class M42534EvidenceCheck:
    """Single-use evidence verifier for CI; never issues a session or capability.

    External pin (epoch/state/key) must survive rollback independently. This
    fixture only holds it in process memory; restart and custody are NO-GO.
    """
    def __init__(self, public_key, instance, epoch, state):
        from secrets import token_bytes
        from threading import Lock
        self._challenge = token_bytes(32)
        self._expected = m42534_evidence_payload(instance, epoch, state, self._challenge)
        self._state = state
        self._public_key = public_key
        self._lock = Lock()
        self._used = False

    @property
    def challenge(self):
        return self._challenge

    def check(self, observed_state, instance, epoch, claimed_state, challenge, signature):
        from cryptography.exceptions import InvalidSignature
        from hmac import compare_digest
        with self._lock:
            if self._used:
                return False
            # Consume even on denial. Timeout, malformed or missing proof
            # requires a fresh challenge, not fallback to database state.
            self._used = True
            try:
                if (type(observed_state) is not bytes or len(observed_state) != 32
                        or type(signature) is not bytes or len(signature) != 64):
                    return False
                actual = m42534_evidence_payload(instance, epoch, claimed_state, challenge)
                if not compare_digest(actual, self._expected):
                    return False
                if not compare_digest(observed_state, self._state):
                    return False
                self._public_key.verify(signature, actual)
                return True
            except (ValueError, TypeError, InvalidSignature):
                return False


def exercise_m42534_evidence(before, after):
    from concurrent.futures import ThreadPoolExecutor
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from secrets import token_bytes

    require_disposable()
    assert before != after
    instance = uuid4().bytes
    signer = Ed25519PrivateKey.generate()  # ephemeral fixture only
    current_epoch = 2
    # Emulated external high-water pin, not derived from a restored candidate.
    def gate():
        return M42534EvidenceCheck(signer.public_key(), instance, current_epoch, after)

    def proof(g, *, epoch=current_epoch, state=after, scope=instance, key=signer):
        return key.sign(m42534_evidence_payload(scope, epoch, state, g.challenge))

    g = gate()
    valid = proof(g)
    assert g.check(after, instance, current_epoch, after, g.challenge, valid)
    assert not g.check(after, instance, current_epoch, after, g.challenge, valid)

    # Even a correctly signed old epoch/state with a fresh challenge is denied.
    g = gate()
    assert not g.check(before, instance, 1, before, g.challenge,
                       proof(g, epoch=1, state=before))
    g = gate()
    assert not g.check(before, instance, current_epoch, before, g.challenge,
                       proof(g, state=before))
    # Fresh externally signed evidence cannot attest an observed old snapshot.
    g = gate()
    assert not g.check(before, instance, current_epoch, after, g.challenge, proof(g))
    # Cross-instance, future epoch, forged key, replay, missing or malformed proof.
    other = uuid4().bytes
    g = gate()
    assert not g.check(after, other, current_epoch, after, g.challenge, proof(g, scope=other))
    g = gate()
    assert not g.check(after, instance, 3, after, g.challenge, proof(g, epoch=3))
    g = gate()
    assert not g.check(after, instance, current_epoch, after, g.challenge,
                       proof(g, key=Ed25519PrivateKey.generate()))
    old_gate, g = gate(), gate()
    assert not g.check(after, instance, current_epoch, after, old_gate.challenge, proof(old_gate))
    g = gate()
    assert not g.check(after, instance, current_epoch, after, g.challenge, None)
    assert not g.check(after, instance, current_epoch, after, g.challenge, proof(g))
    g = gate()
    assert not g.check(after, instance, True, after, g.challenge, proof(g))
    g = gate()
    signature = proof(g)
    assert not g.check(after, instance, current_epoch, after, g.challenge,
                       bytes([signature[0] ^ 1]) + signature[1:])
    g = gate()
    signature = proof(g)
    def verify_once(_):
        return g.check(after, instance, current_epoch, after, g.challenge, signature)
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sum(pool.map(verify_once, range(4))) == 1
    print("M42534_EXTERNAL_PIN_STALE_EPOCH_STATE_DENIED=PASS_DISPOSABLE_ONLY")
    print("M42534_SIGNATURE_SCOPE_CHALLENGE_SINGLE_USE=PASS_DISPOSABLE_ONLY")
    print("M42534_EXTERNAL_DURABILITY_RESTORE_REOPENING=NOT_ATTESTED_NO_GO")



# M42535: independently held monotonic witness model, CI only.
# CTM 13.1/13.4; CP26-0061/0062/0063/0066/0257.
# No bootstrap from a restored record, no recovery/unlock API and no operational
# permission. The witness itself is volatile: durable independent custody,
# real restore, crash consistency and ingress fencing remain unproved.
def m42535_transition(instance, epoch, predecessor, state):
    if (type(predecessor) is not bytes or len(predecessor) != 32):
        raise ValueError("M42535_PREDECESSOR")
    return (b"FRF-M42535-TRANSITION|v1|" +
            m42534_evidence_payload(instance, epoch, state, predecessor))


class M42535Witness:
    def __init__(self, public_key, instance, initial_state, *, clock=None):
        from hashlib import sha256
        from threading import Lock
        from time import monotonic
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

        require_disposable()
        if not isinstance(public_key, Ed25519PublicKey):
            raise ValueError("M42535_KEY")
        self._instance, self._key = instance, public_key
        self._epoch, self._state = 1, initial_state
        self._tip = sha256(b"FRF-M42535-ROOT|v1|" +
                           m42534_evidence_payload(instance, 1, initial_state, bytes(32))).digest()
        self._history = [(self._epoch, self._tip, self._state)]
        self._lock = Lock()
        self._live = True
        self._pending = None
        self._clock = monotonic if clock is None else clock
        self._last = None

    def _invalidate(self):
        self._live = False
        self._pending = None

    def _now(self):
        from math import isfinite
        try:
            now = self._clock()
            if (type(now) not in (int, float) or not isfinite(now)
                    or (self._last is not None and now < self._last)):
                raise ValueError("M42535_CLOCK")
            self._last = now
            return now
        except Exception:
            self._invalidate()
            return None

    def lose(self):
        # Loss is latched; restoring local memory or reconnecting a signer is
        # not an authorization to reset the witness.
        with self._lock:
            self._invalidate()

    def history(self):
        with self._lock:
            return tuple(self._history)

    def pin(self):
        with self._lock:
            if not self._live or self._now() is None:
                return None
            return self._epoch, self._tip, self._state

    def advance(self, epoch, predecessor, state, signature):
        from cryptography.exceptions import InvalidSignature
        from hashlib import sha256
        from hmac import compare_digest
        with self._lock:
            if not self._live or self._now() is None:
                return False
            try:
                payload = m42535_transition(self._instance, epoch, predecessor, state)
                if (epoch != self._epoch + 1
                        or not compare_digest(predecessor, self._tip)
                        or compare_digest(state, self._state)
                        or any(compare_digest(state, row[2]) for row in self._history)
                        or type(signature) is not bytes or len(signature) != 64):
                    return False
                self._key.verify(signature, payload)
            except (TypeError, ValueError, InvalidSignature):
                return False
            # Compare-and-advance under the same lock: one successor only.
            self._tip = sha256(payload + signature).digest()
            self._epoch, self._state = epoch, state
            self._history.append((epoch, self._tip, state))
            self._pending = None
            return True

    def begin(self, expected_tip):
        from hmac import compare_digest
        with self._lock:
            if not self._live:
                return None
            now = self._now()
            if (now is None or type(expected_tip) is not bytes
                    or not compare_digest(expected_tip, self._tip)):
                return None
            if self._pending is not None and now < self._pending[1]:
                return None
            gate = M42534EvidenceCheck(self._key, self._instance, self._epoch, self._state)
            self._pending = gate, now + 10
            return gate.challenge

    def check(self, observed_state, instance, epoch, claimed_state, challenge, signature):
        with self._lock:
            if not self._live:
                return False
            now = self._now()
            pending, self._pending = self._pending, None
            if now is None or pending is None or now >= pending[1]:
                return False
            return pending[0].check(observed_state, instance, epoch, claimed_state,
                                    challenge, signature)


def exercise_m42535_witness(before, after):
    from concurrent.futures import ThreadPoolExecutor
    from hashlib import sha256
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    require_disposable()
    instance = uuid4().bytes
    key = Ed25519PrivateKey.generate()
    tick = [100.0]
    witness = M42535Witness(key.public_key(), instance, before, clock=lambda: tick[0])
    root = witness.pin()
    assert root is not None and root[0] == 1 and root[2] == before
    def sign_transition(epoch, predecessor, state, *, signer=key, scope=instance):
        return signer.sign(m42535_transition(scope, epoch, predecessor, state))
    def sign_check(epoch, state, challenge):
        return key.sign(m42534_evidence_payload(instance, epoch, state, challenge))

    first = witness.begin(root[1])
    assert first is not None and witness.begin(root[1]) is None
    first_sig = sign_check(1, before, first)
    signed = sign_transition(2, root[1], after)
    assert not witness.advance(3, root[1], after, sign_transition(3, root[1], after))
    assert not witness.advance(2, root[1], after,
                               sign_transition(2, root[1], after, scope=uuid4().bytes))
    assert not witness.advance(2, root[1], after,
                               sign_transition(2, root[1], after, signer=Ed25519PrivateKey.generate()))
    assert witness.history() == (root,)
    assert witness.advance(2, root[1], after, signed)
    current = witness.pin()
    assert current[0] == 2 and current[2] == after and current[1] != root[1]
    assert not witness.check(before, instance, 1, before, first, first_sig)
    assert witness.begin(root[1]) is None
    assert not witness.advance(2, root[1], after, signed)
    assert not witness.advance(3, current[1], before, sign_transition(3, current[1], before))
    assert not witness.advance(3, current[1], after, sign_transition(3, current[1], after))
    assert not witness.advance(3, root[1], sha256(b"new").digest(),
                               sign_transition(3, root[1], sha256(b"new").digest()))
    assert witness.history() == (root, current)

    # Two correctly signed competing successors of the same checkpoint.
    # These are synthetic commitments, not additional database snapshots.
    states = [sha256(b"FRF-M42535-SYNTHETIC|" + bytes([i]) + after).digest() for i in range(2)]
    signatures = [sign_transition(3, current[1], state) for state in states]
    def attempt(i):
        return witness.advance(3, current[1], states[i], signatures[i])
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(attempt, range(2)))
    assert sum(results) == 1
    tip = witness.pin()
    assert tip[0] == 3 and tip[2] == states[results.index(True)]
    assert witness.history() == (root, current, tip)
    assert witness.begin(current[1]) is None  # restarted client with stale pin

    challenge = witness.begin(tip[1])
    sig = sign_check(3, tip[2], challenge)
    def verify(_):
        return witness.check(tip[2], instance, 3, tip[2], challenge, sig)
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sum(pool.map(verify, range(4))) == 1

    challenge = witness.begin(tip[1])
    sig = sign_check(3, tip[2], challenge)
    tick[0] += 10
    assert not verify(0)  # expiry at the boundary, never extends on retry
    challenge = witness.begin(tip[1])
    sig = sign_check(3, tip[2], challenge)
    witness.lose()
    assert not verify(0)
    assert witness.pin() is None and witness.begin(tip[1]) is None
    newer = sha256(b"FRF-M42535-SYNTHETIC-NEW|" + after).digest()
    assert not witness.advance(4, tip[1], newer, sign_transition(4, tip[1], newer))
    assert witness.history() == (root, current, tip)

    # Independent witness fixture: monotonic rollback is a latched failure.
    clock_probe = M42535Witness(key.public_key(), instance, before, clock=lambda: tick[0])
    anchor = clock_probe.pin()
    challenge = clock_probe.begin(anchor[1])
    assert challenge is not None
    tick[0] -= 1
    assert not clock_probe.check(before, instance, 1, before, challenge,
                                 sign_check(1, before, challenge))
    tick[0] += 100
    assert clock_probe.pin() is None and clock_probe.begin(anchor[1]) is None
    print("M42535_CHAIN_NO_ROLLBACK_NO_FORK_CONCURRENT_CAS=PASS_DISPOSABLE_ONLY")
    print("M42535_WITNESS_LOSS_CLOCK_EXPIRY_DENIED_HISTORY_PRESERVED=PASS_DISPOSABLE_ONLY")
    print("M42535_DURABLE_WITNESS_RESTART_AND_REOPENING=NOT_ATTESTED_NO_GO")



# M42536: signed journal verification and ambiguous acknowledgement handling.
# CTM 13.1/13.4; CP26-0061/0062/0063/0066/0257; no matrix promotion.
# Anonymous temporary file in existing disposable CI; external witness is the
# volatile M42535 model. No production journal, actual restore or reopen path.
M42536_FRAME_SIZE = 136  # uint64 epoch + previous tip + state + Ed25519 signature
M42536_MAX_RECORDS = 128
M42536_MATCH = "MATCHED_EVIDENCE_ONLY_NO_GO"


def m42536_frame(instance, epoch, predecessor, state, signature):
    m42535_transition(instance, epoch, predecessor, state)
    if type(signature) is not bytes or len(signature) != 64:
        raise ValueError("M42536_SIGNATURE")
    return epoch.to_bytes(8, "big") + predecessor + state + signature


def m42536_validate(raw, *, instance, key, root):
    """Return a verified chain, never trust an embedded root or current tip."""
    from hashlib import sha256
    from hmac import compare_digest

    if (type(raw) is not bytes or len(raw) % M42536_FRAME_SIZE
            or len(raw) > M42536_FRAME_SIZE * M42536_MAX_RECORDS
            or root[0] != 1):
        raise ValueError("M42536_FORMAT")
    expected_root = sha256(b"FRF-M42535-ROOT|v1|" +
                           m42534_evidence_payload(instance, 1, root[2], bytes(32))).digest()
    if not compare_digest(expected_root, root[1]):
        raise ValueError("M42536_ROOT")
    history = [root]
    seen = {root[2]}
    for offset in range(0, len(raw), M42536_FRAME_SIZE):
        row = raw[offset:offset + M42536_FRAME_SIZE]
        epoch = int.from_bytes(row[:8], "big")
        predecessor, state, signature = row[8:40], row[40:72], row[72:]
        previous = history[-1]
        if (epoch != previous[0] + 1 or not compare_digest(predecessor, previous[1])
                or state in seen):
            raise ValueError("M42536_CHAIN")
        payload = m42535_transition(instance, epoch, predecessor, state)
        key.verify(signature, payload)
        history.append((epoch, sha256(payload + signature).digest(), state))
        seen.add(state)
    return tuple(history)


def m42536_read(stream):
    stream.seek(0)
    return stream.read(M42536_FRAME_SIZE * M42536_MAX_RECORDS + 1)


def m42536_inspect(stream, *, instance, key, root, witness, observed_state):
    """Fail closed on missing anchor, corrupt/partial journal or unequal tips."""
    from cryptography.exceptions import InvalidSignature
    from hmac import compare_digest

    require_disposable()
    try:
        pin = witness.pin()
        if pin is None:
            return "AUTHORITY_UNAVAILABLE_NO_GO"
        history = m42536_validate(m42536_read(stream), instance=instance, key=key, root=root)
        if history[-1] != pin:
            return "UNCONFIRMED_OR_MISSING_HISTORY_NO_GO"
        if (type(observed_state) is not bytes or len(observed_state) != 32
                or not compare_digest(observed_state, pin[2])):
            return "STATE_MISMATCH_NO_GO"
        # A changed or lost witness while reading invalidates the result.
        if witness.pin() != pin:
            return "AUTHORITY_CHANGED_NO_GO"
        return M42536_MATCH
    except (OSError, ValueError, TypeError, InvalidSignature, RuntimeError, AttributeError, IndexError):
        return "INVALID_OR_UNREADABLE_HISTORY_NO_GO"


class M42536Journal:
    """CI coordinator; append + fsync before witness CAS. No automatic repair."""
    def __init__(self, stream, *, instance, key, root, witness):
        from threading import Lock
        require_disposable()
        self.stream, self.instance, self.key = stream, instance, key
        self.root, self.witness = root, witness
        self.lock = Lock()
        self.stopped = False

    def advance(self, epoch, predecessor, state, signature, *, fault=None):
        import os
        from cryptography.exceptions import InvalidSignature
        from hashlib import sha256

        with self.lock:
            if self.stopped:
                return "STOPPED_NO_GO"
            try:
                pin = self.witness.pin()
                if pin is None:
                    self.stopped = True
                    return "STOPPED_NO_GO"
                raw = m42536_read(self.stream)
                chain = m42536_validate(raw, instance=self.instance, key=self.key, root=self.root)
                if chain[-1] != pin:
                    self.stopped = True
                    return "STOPPED_NO_GO"
                frame = m42536_frame(self.instance, epoch, predecessor, state, signature)
                if len(chain) > M42536_MAX_RECORDS:
                    return "DENIED_NO_GO"
                try:
                    candidate = m42536_validate(raw + frame, instance=self.instance,
                                                key=self.key, root=self.root)
                except (ValueError, TypeError, InvalidSignature):
                    return "DENIED_NO_GO"
                if candidate[:-1] != chain:
                    return "DENIED_NO_GO"
                self.stream.seek(0, os.SEEK_END)
                data = frame[:len(frame)//2] if fault == "partial" else frame
                if self.stream.write(data) != len(data):
                    raise OSError("M42536_SHORT_WRITE")
                self.stream.flush()
                os.fsync(self.stream.fileno())
                if fault in ("partial", "before_cas"):
                    raise OSError("M42536_SYNTHETIC_INTERRUPTION")
                if not self.witness.advance(epoch, predecessor, state, signature):
                    raise OSError("M42536_CAS_UNCERTAIN")
                if self.witness.pin() != candidate[-1] or fault == "after_cas":
                    raise OSError("M42536_ACK_UNCERTAIN")
                return "RECORDED_EVIDENCE_ONLY_NO_GO"
            except (OSError, ValueError, TypeError, InvalidSignature, RuntimeError, AttributeError):
                self.stopped = True
                return "UNCERTAIN_NO_GO"


def exercise_m42536_journal(before, after):
    from concurrent.futures import ThreadPoolExecutor
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from hashlib import sha256
    from io import BytesIO
    from tempfile import TemporaryFile

    require_disposable()
    instance = uuid4().bytes
    signer = Ed25519PrivateKey.generate()
    key = signer.public_key()
    def make_witness():
        return M42535Witness(key, instance, before)
    def sign(epoch, predecessor, state):
        return signer.sign(m42535_transition(instance, epoch, predecessor, state))
    def inspect(stream, root, witness, state=after, **overrides):
        args = dict(instance=instance, key=key, root=root, witness=witness, observed_state=state)
        args.update(overrides)
        return m42536_inspect(stream, **args)

    for fault in ("partial", "before_cas", "after_cas", None):
        witness = make_witness()
        root = witness.pin()
        with TemporaryFile(mode="w+b") as stream:
            coordinator = M42536Journal(stream, instance=instance, key=key, root=root, witness=witness)
            signature = sign(2, root[1], after)
            assert inspect(stream, root, witness, before) == M42536_MATCH
            result = coordinator.advance(2, root[1], after, signature, fault=fault)
            raw = m42536_read(stream)
            if fault is not None:
                assert result == "UNCERTAIN_NO_GO"
                assert coordinator.advance(2, root[1], after, signature) == "STOPPED_NO_GO"
                assert m42536_read(stream) == raw
            else:
                assert result == "RECORDED_EVIDENCE_ONLY_NO_GO"
            if fault == "partial":
                assert witness.pin() == root
                assert inspect(stream, root, witness, before) == "INVALID_OR_UNREADABLE_HISTORY_NO_GO"
            elif fault == "before_cas":
                assert witness.pin() == root
                assert inspect(stream, root, witness, before) == "UNCONFIRMED_OR_MISSING_HISTORY_NO_GO"
            else:
                assert witness.pin()[0] == 2
                # A new read-only verifier can distinguish a lost ACK from a
                # lost commit without retry, rewriting the journal or reopening.
                assert inspect(stream, root, witness) == M42536_MATCH
                assert inspect(BytesIO(b""), root, witness) == "UNCONFIRMED_OR_MISSING_HISTORY_NO_GO"
                assert inspect(stream, root, witness, before) == "STATE_MISMATCH_NO_GO"
                for corrupt in (raw[:-1], raw + raw, raw + b"x",
                                raw[:80] + bytes([raw[80] ^ 1]) + raw[81:],
                                raw[:40] + before + raw[72:],
                                bytes(M42536_FRAME_SIZE * (M42536_MAX_RECORDS + 1))):
                    assert inspect(BytesIO(corrupt), root, witness) == "INVALID_OR_UNREADABLE_HISTORY_NO_GO"
                assert inspect(stream, root, witness, key=Ed25519PrivateKey.generate().public_key()) != M42536_MATCH
                assert inspect(stream, root, witness, instance=uuid4().bytes) != M42536_MATCH
                assert m42536_read(stream) == raw
            witness.lose()
            assert inspect(stream, root, witness) == "AUTHORITY_UNAVAILABLE_NO_GO"

    # Concurrent appends to a single serialized CI coordinator: no fork or tail.
    witness = make_witness()
    root = witness.pin()
    with TemporaryFile(mode="w+b") as stream:
        coordinator = M42536Journal(stream, instance=instance, key=key, root=root, witness=witness)
        candidates = [after, sha256(b"FRF-M42536-SYNTHETIC|" + after).digest()]
        def attempt(state):
            return coordinator.advance(2, root[1], state, sign(2, root[1], state))
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(attempt, candidates))
        assert sorted(results) == ["DENIED_NO_GO", "RECORDED_EVIDENCE_ONLY_NO_GO"]
        assert len(m42536_read(stream)) == M42536_FRAME_SIZE
        assert len(witness.history()) == 2
        assert inspect(stream, root, witness, witness.pin()[2]) == M42536_MATCH

    print("M42536_PARTIAL_UNCONFIRMED_LOST_ACK_FAIL_CLOSED=PASS_DISPOSABLE_ONLY")
    print("M42536_SIGNED_HISTORY_TRUNCATION_TAMPER_CONCURRENT_APPEND=PASS_DISPOSABLE_ONLY")
    print("M42536_REAL_CRASH_EXTERNAL_DURABILITY_REOPENING=NOT_ATTESTED_NO_GO")


async def exercise(dsn: str) -> None:
    import asyncpg
    import psycopg
    from fastapi import FastAPI, HTTPException, Request
    from httpx import ASGITransport, AsyncClient

    import m41050_sql_sealed_context_pg18_disposable as fixture
    from m41240_target_signer_disposable import TargetSigner, TargetProofDenied
    from backend.app.dependencies import AuthenticatedSession, get_current_session
    from backend.app.routers import ledger
    import backend.app.m41150_fastapi_rls_context as gateway

    auth_dsn, app_dsn = fixture.connection_dsns(dsn)
    owner = fixture.connect(dsn, autocommit=True)
    signer = None
    identity_authority = None
    try:
        key = owner.execute(
            "SELECT key FROM m40700.verifier_secret WHERE singleton=true"
        ).fetchone()[0]
        if not key:
            raise AssertionError("M41150_FIXTURE_SIGNER_KEY_MISSING")

        challenge_key = bytes(owner.execute(
            "SELECT key FROM m41050.target_challenge_secret WHERE singleton=true"
        ).fetchone()[0])
        signer = TargetSigner(challenge_key=challenge_key)
        del challenge_key
        target_key = signer.take_bootstrap_key()
        assert target_key != key
        owner.execute(
            "INSERT INTO m41050.target_verifier_secret(singleton,key) VALUES(true,%s)",
            (target_key,),
        )
        del target_key
        for dsn_, role in ((auth_dsn, "m40680_auth"), (app_dsn, "m40650_app")):
            with psycopg.connect(dsn_, autocommit=True) as denied:
                denied.execute("SET ROLE " + role)
                try:
                    denied.execute("SELECT key FROM m41050.target_verifier_secret")
                except psycopg.errors.InsufficientPrivilege:
                    pass
                else:
                    raise AssertionError("M41240_TARGET_KEY_VISIBLE")
        print("M41240_DISTINCT_TARGET_KEY_AND_SQL_ACL=PASS")
        # The integrated provider must use the process-credential channel,
        # not the historical pipe or an in-process HMAC fallback.
        import socket
        assert signer._channel.getsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED) == 1
        assert signer._channel.getsockopt(socket.SOL_SOCKET, socket.SO_TYPE) == socket.SOCK_SEQPACKET
        print("M41250_LEDGER_SIGNER_CREDENTIAL_CHANNEL=PASS")
        for dsn_, role in ((auth_dsn, "m40680_auth"), (app_dsn, "m40650_app")):
            with psycopg.connect(dsn_, autocommit=True) as denied:
                denied.execute("SET ROLE " + role)
                try:
                    denied.execute("SELECT key FROM m41050.target_challenge_secret")
                except psycopg.errors.InsufficientPrivilege:
                    pass
                else:
                    raise AssertionError("M41260_CHALLENGE_KEY_VISIBLE")
                if role == "m40650_app":
                    assert denied.execute(
                        "SELECT m41050.read_target_challenge(%s,%s)",
                        ("a"*64, uuid4()),
                    ).fetchone()[0] is None
                else:
                    try:
                        denied.execute("SELECT m41050.read_target_challenge(%s,%s)", ("a"*64, uuid4()))
                    except psycopg.errors.InsufficientPrivilege:
                        pass
                    else:
                        raise AssertionError("M41260_AUTH_CAN_MINT_CHALLENGE")
        print("M41260_SQL_CHALLENGE_ACL_AND_READONLY=PASS")
        for dsn_, role in ((auth_dsn, "m40680_auth"), (app_dsn, "m40650_app")):
            with psycopg.connect(dsn_, autocommit=True) as denied:
                denied.execute("SET ROLE " + role)
                for sql in ("SELECT * FROM m41050.read_target_reservations",
                            "DELETE FROM m41050.read_target_reservations"):
                    try:
                        denied.execute(sql)
                    except psycopg.errors.InsufficientPrivilege:
                        pass
                    else:
                        raise AssertionError("M41290_RESERVATION_TABLE_EXPOSED")
                if role == "m40650_app":
                    try:
                        denied.execute("SELECT m40700.reserve_read_target(%s,%s,%s,%s,%s,%s)",
                                       ("a"*64, uuid4(), 1, "1/2", datetime.now(timezone.utc), "b"*64))
                    except psycopg.errors.InsufficientPrivilege:
                        pass
                    else:
                        raise AssertionError("M41290_APP_CAN_RESERVE")
        print("M41290_RESERVATION_ACL=PASS")

        tenant_a, tenant_b = uuid4(), uuid4()
        admin_id, member_id, admin_b_id = uuid4(), uuid4(), uuid4()
        owner.execute(
            "INSERT INTO m40650.users(id,status,is_master) VALUES (%s,'ACTIVE',false)",
            (admin_id,),
        )
        owner.execute(
            "INSERT INTO m40650.users(id,status,is_master) VALUES (%s,'ACTIVE',false)",
            (member_id,),
        )
        owner.execute(
            "INSERT INTO m40650.users(id,status,is_master) VALUES (%s,'ACTIVE',false)",
            (admin_b_id,),
        )
        for user_id, tenant_id, role in (
            (admin_id, tenant_a, "TENANT_ADMIN"),
            (member_id, tenant_a, "TENANT_MEMBER"),
            (admin_b_id, tenant_b, "TENANT_ADMIN"),
        ):
            owner.execute(
                "INSERT INTO m40650.memberships(user_id,tenant_id,role,status) "
                "VALUES (%s,%s,%s,'ATIVA')",
                (user_id, tenant_id, role),
            )

        _, admin_digest = fixture.create_session(
            owner, admin_id, "TENANT_ADMIN", tenant_a
        )
        _, member_digest = fixture.create_session(
            owner, member_id, "TENANT_MEMBER", tenant_a
        )

        _, admin_b_digest = fixture.create_session(
            owner, admin_b_id, "TENANT_ADMIN", tenant_b
        )

        _, admin_second_digest = fixture.create_session(
            owner, admin_id, "TENANT_ADMIN", tenant_a
        )

        def session_id_for(digest):
            return owner.execute(
                "SELECT id FROM m40650.sessions WHERE token_digest=%s", (digest,)
            ).fetchone()[0]

        admin_session_id = session_id_for(admin_digest)
        admin_second_session_id = session_id_for(admin_second_digest)
        admin_b_session_id = session_id_for(admin_b_digest)
        member_session_id = session_id_for(member_digest)
        assert admin_session_id != admin_second_session_id

        account_a_id, account_offset_id = uuid4(), uuid4()
        account_b_id, account_b_offset_id = uuid4(), uuid4()
        owner.execute("""
            CREATE TABLE public.ledger_accounts(
                id uuid PRIMARY KEY,
                tenant_id uuid NOT NULL,
                account_code text NOT NULL,
                account_name text NOT NULL,
                account_type text NOT NULL,
                balance_cents bigint NOT NULL
            )
        """)
        owner.execute(
            "ALTER TABLE public.ledger_accounts OWNER TO m40650_owner"
        )
        owner.execute("""
            INSERT INTO public.ledger_accounts(
                id,tenant_id,account_code,account_name,account_type,balance_cents
            ) VALUES
              (%s,%s,'A-CASH','Caixa A','ASSET',1250),
              (%s,%s,'A-OFFSET','Conta de contrapartida','LIABILITY',1250),
              (%s,%s,'B-CASH','Caixa B','ASSET',9900),
              (%s,%s,'B-OFFSET','Conta de contrapartida B','LIABILITY',9900)
        """, (
            account_a_id, tenant_a, account_offset_id, tenant_a,
            account_b_id, tenant_b, account_b_offset_id, tenant_b,
        ))
        owner.execute("""
            CREATE TABLE public.ledger_transactions(
                id uuid PRIMARY KEY,
                tenant_id uuid NOT NULL,
                transaction_date timestamptz NOT NULL,
                description text NOT NULL,
                reference_id text NOT NULL
            )
        """)
        owner.execute(
            "ALTER TABLE public.ledger_transactions OWNER TO m40650_owner"
        )
        owner.execute("""
            CREATE TABLE public.ledger_entries(
                id uuid PRIMARY KEY,
                tenant_id uuid NOT NULL,
                transaction_id uuid NOT NULL,
                account_id uuid NOT NULL,
                entry_type text NOT NULL,
                amount_cents bigint NOT NULL
            )
        """)
        owner.execute(
            "ALTER TABLE public.ledger_entries OWNER TO m40650_owner"
        )
        for table_name in (
            "ledger_accounts", "ledger_transactions", "ledger_entries",
        ):
            owner.execute(
                f"ALTER TABLE public.{table_name} ENABLE ROW LEVEL SECURITY"
            )
            owner.execute(
                f"ALTER TABLE public.{table_name} FORCE ROW LEVEL SECURITY"
            )
            owner.execute(f"""
                CREATE POLICY m41160_{table_name}_read
                ON public.{table_name}
                FOR SELECT TO m40650_app
                USING (
                  EXISTS (
                    SELECT 1 FROM m41050.current_claims_v4() AS claims
                     WHERE claims.scope_name='READ_ENTRIES'
                       AND claims.role_name='TENANT_ADMIN'
                       AND claims.tenant_id={table_name}.tenant_id
                  )
                )
            """)
            owner.execute(
                f"GRANT SELECT ON public.{table_name} TO m40650_app"
            )
        owner.execute(
            "GRANT EXECUTE ON FUNCTION m41050.current_claims() TO m40650_app"
        )

        def reserve_read(ticket, tenant, pid, vxid, started, challenge):
            with psycopg.connect(auth_dsn, autocommit=True) as auth:
                auth.execute("SET ROLE m40680_auth")
                return auth.execute(
                    "SELECT m40700.reserve_read_target(%s,%s,%s,%s,%s,%s)",
                    (ticket, tenant, pid, vxid, started, challenge),
                ).fetchone()[0] is True

        def bind_read(ticket, tenant, pid, vxid, started, *, challenge, proof=None):
            if proof is None:
                if not reserve_read(ticket, tenant, pid, vxid, started, challenge):
                    return None
                try:
                    proof = signer.sign(ticket, tenant, pid, vxid, started, challenge=challenge)
                except TargetProofDenied:
                    return None
            with psycopg.connect(app_dsn, autocommit=True) as app:
                app.execute("SET ROLE m40650_app")
                return app.execute(
                    "SELECT m41050.bind_read_transaction(%s,%s,%s,%s,%s,%s,%s)",
                    (ticket, tenant, pid, vxid, started, proof, challenge),
                ).fetchone()[0]

        async def set_app_role(connection):
            await connection.execute("SET ROLE m40650_app")

        # connection_dsns() returns a libpq keyword DSN for psycopg;
        # asyncpg needs discrete connection parameters.
        pool = await asyncpg.create_pool(
            host="127.0.0.1",
            port=PORT,
            database=DATABASE,
            user="m40650_ci_login",
            password=fixture.APP_PASSWORD,
            min_size=1,
            max_size=2,
            init=set_app_role,
            command_timeout=5,
        )
        async with pool.acquire() as probe_connection:
            pg_version = int(await probe_connection.fetchval("SHOW server_version_num"))
        if not 180000 <= pg_version < 190000:
            raise RuntimeError("M41150_EXPECTED_POSTGRES18")
        os.environ.setdefault("ENVIRONMENT", "development")

        now = datetime.now(timezone.utc)
        transaction_id, transaction_b_id = uuid4(), uuid4()
        owner.execute(
            "INSERT INTO public.ledger_transactions("
            "id,tenant_id,transaction_date,description,reference_id"
            ") VALUES (%s,%s,%s,%s,%s),(%s,%s,%s,%s,%s)",
            (
                transaction_id, tenant_a, now, "Lancamento teste M41160 A",
                "M41160-TEST-A",
                transaction_b_id, tenant_b, now, "Lancamento teste M41160 B",
                "M41160-TEST-B",
            ),
        )
        owner.execute(
            "INSERT INTO public.ledger_entries("
            "id,tenant_id,transaction_id,account_id,entry_type,amount_cents"
            ") VALUES "
            "(%s,%s,%s,%s,'DR',1250),(%s,%s,%s,%s,'CR',1250),"
            "(%s,%s,%s,%s,'DR',9900),(%s,%s,%s,%s,'CR',9900)",
            (
                uuid4(), tenant_a, transaction_id, account_a_id,
                uuid4(), tenant_a, transaction_id, account_offset_id,
                uuid4(), tenant_b, transaction_b_id, account_b_id,
                uuid4(), tenant_b, transaction_b_id, account_b_offset_id,
            ),
        )

        async with pool.acquire() as connection:
            async with connection.transaction():
                await connection.execute(
                    "SELECT pg_catalog.set_config('app.current_tenant_id',$1,true)",
                    str(tenant_a),
                )
                await connection.execute(
                    "SELECT pg_catalog.set_config('app.current_role',$1,true)",
                    "TENANT_ADMIN",
                )
                await connection.execute(
                    "SELECT pg_catalog.set_config('app.current_user_id',$1,true)",
                    str(admin_id),
                )
                for table_name in (
                    "ledger_accounts", "ledger_transactions", "ledger_entries",
                ):
                    forged = await connection.fetch(
                        f"SELECT id FROM public.{table_name} ORDER BY id"
                    )
                    if forged:
                        raise AssertionError(
                            f"M41160_LEGACY_GUC_FORGED_CONTEXT_VISIBLE_{table_name}"
                        )
        print("M41150_FORGED_LEGACY_GUC_DENIED=PASS")
        print("M41160_FORGED_LEGACY_GUC_DENIED=PASS")

        def make_session(user_id, role, tenant_id, *, session_id=None, verification_source=None):
            return AuthenticatedSession(
                user_id=str(user_id),
                role=role,
                tenant_id=str(tenant_id) if tenant_id is not None else None,
                email="ci@example.invalid",
                name="synthetic",
                is_master=(role == "MASTER"),
                verified_session_id=str(session_id or uuid4()),
                verified_session_at=now - timedelta(seconds=1),
                verified_session_expires_at=now + timedelta(minutes=10),
                verification_source=(
                    verification_source or "POSTGRES_TOKEN_HASH_REFRESH"
                ),
            )

        admin_session = make_session(
            admin_id, "TENANT_ADMIN", tenant_a, session_id=admin_session_id
        )
        admin_second_session = make_session(
            admin_id, "TENANT_ADMIN", tenant_a, session_id=admin_second_session_id
        )
        admin_b_session = make_session(
            admin_b_id, "TENANT_ADMIN", tenant_b, session_id=admin_b_session_id
        )
        member_session = make_session(
            member_id, "TENANT_MEMBER", tenant_a, session_id=member_session_id
        )
        master_session = make_session(uuid4(), "MASTER", None)
        unverified_session = make_session(
            admin_id, "TENANT_ADMIN", tenant_a,
            verification_source="LEGACY_NO_SESSION_BINDING",
        )
        sessions = {
            "Bearer m41150-admin": admin_session,
            "Bearer m41200-admin-second": admin_second_session,
            "Bearer m41648-admin-b": admin_b_session,
            "Bearer m41150-member": member_session,
            "Bearer m41150-master": master_session,
            "Bearer m41150-unverified": unverified_session,
        }

        class FixtureCapabilityProvider:
            def __init__(self):
                self.session_digests = {
                    (str(admin_session_id), str(admin_id), "TENANT_ADMIN", str(tenant_a)): admin_digest,
                    (str(admin_second_session_id), str(admin_id), "TENANT_ADMIN", str(tenant_a)): admin_second_digest,
                    (str(member_session_id), str(member_id), "TENANT_MEMBER", str(tenant_a)): member_digest,
                }
                self.last_ticket = None
                self.last_capability = None
                self.reuse_next = False
                self.override_capability = None
                self.replay_capability = None
                self.override_digest = None
                self.expire_next = False
                self.issue_calls = 0

            async def issue_ticket(self, session, *, scope, request_nonce):
                self.issue_calls += 1
                if scope != "READ_ENTRIES":
                    return None
                if self.reuse_next and self.last_ticket:
                    self.reuse_next = False
                    return self.last_ticket
                digest = self.session_digests.get(
                    (session.verified_session_id, session.user_id, session.role, session.tenant_id)
                )
                if self.override_digest is not None:
                    digest = self.override_digest
                    self.override_digest = None
                if digest is None:
                    return None
                ticket = fixture.issue_ticket(
                    owner, auth_dsn, key, digest, UUID(session.tenant_id),
                    scope=scope, nonce=request_nonce,
                )
                if ticket:
                    self.last_ticket = ticket
                return ticket

            async def bind_ticket(self, ticket, *, tenant_id, backend_pid,
                                  virtual_xid, transaction_started_at, target_challenge):
                capability = bind_read(ticket, tenant_id, backend_pid,
                                       virtual_xid, transaction_started_at, challenge=target_challenge)
                if capability:
                    self.last_capability = capability
                if self.expire_next and capability:
                    self.expire_next = False
                    updated = owner.execute(
                        "UPDATE m41050.session_caps SET expires_at=pg_catalog.clock_timestamp() "
                        "WHERE token_hash=pg_catalog.sha256(pg_catalog.convert_to(%s,'UTF8'))",
                        (capability,),
                    )
                    assert updated.rowcount == 1
                if self.replay_capability is not None:
                    return self.replay_capability
                if self.override_capability is not None:
                    override = self.override_capability
                    self.override_capability = None
                    return override
                return capability

        provider = FixtureCapabilityProvider()
        app = FastAPI()
        app.include_router(ledger.router, prefix="/api/v1")

        async def synthetic_current_session(request):
            raw = request.headers.get("authorization")
            session = sessions.get(raw)
            if session is None:
                raise HTTPException(status_code=401, detail="Unauthorized")
            return session

        # Request is imported locally after preflight; bind its runtime type
        # because postponed annotations cannot resolve exercise-local names.
        synthetic_current_session.__annotations__["request"] = Request

        app.dependency_overrides[get_current_session] = synthetic_current_session
        setattr(app.state, gateway.PROVIDER_STATE_ATTRIBUTE, provider)

        async def fixture_pool():
            return pool

        gateway.get_db_pool = fixture_pool

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://frfinance.test"
        ) as client:
            path_a = f"/api/v1/tenants/{tenant_a}/ledger/accounts/directory"
            accounts_path = f"/api/v1/tenants/{tenant_a}/ledger/accounts"
            transactions_path = f"/api/v1/tenants/{tenant_a}/ledger/transactions"
            integrity_path = f"/api/v1/tenants/{tenant_a}/ledger/integrity-preview"
            entries_path = (
                f"/api/v1/tenants/{tenant_a}/ledger/accounts/"
                f"{account_a_id}/entries"
            )
            keyset_path = entries_path + "/keyset"
            read_paths = [
                path_a, integrity_path, accounts_path, transactions_path,
                entries_path, keyset_path,
            ]

            # With no approved provider, all ledger reads must stop before a pool
            # borrow; a guarded pool makes any legacy GUC fallback fail this test.
            import backend.app.database as database_module

            no_provider_app = FastAPI()
            no_provider_app.include_router(ledger.router, prefix="/api/v1")
            no_provider_app.dependency_overrides[get_current_session] = (
                synthetic_current_session
            )
            database_get_pool = database_module.get_db_pool
            gateway_get_pool = gateway.get_db_pool
            pool_calls = 0

            async def forbidden_pool():
                nonlocal pool_calls
                pool_calls += 1
                raise AssertionError("M41170_DATABASE_POOL_OPENED_WITHOUT_PROVIDER")

            database_module.get_db_pool = forbidden_pool
            gateway.get_db_pool = forbidden_pool
            try:
                async with AsyncClient(
                    transport=ASGITransport(app=no_provider_app),
                    base_url="http://frfinance.test",
                ) as no_provider_client:
                    no_provider_responses = await asyncio.gather(*(
                        no_provider_client.get(
                            path, headers={"Authorization": "Bearer m41150-admin"}
                        )
                        for path in read_paths
                    ))
                if any(response.status_code != 503
                       for response in no_provider_responses):
                    raise AssertionError(
                        "M41170_PROVIDER_ABSENT_ROUTE_STATUS_"
                        + str([r.status_code for r in no_provider_responses])
                    )
            finally:
                database_module.get_db_pool = database_get_pool
                gateway.get_db_pool = gateway_get_pool
            if pool_calls != 0:
                raise AssertionError("M41170_DATABASE_POOL_CALLS_WITHOUT_PROVIDER")
            print("M41170_PROVIDER_ABSENT_FAIL_CLOSED=PASS")
            print("M41170_DATABASE_POOL_CALLS_WITHOUT_PROVIDER=0")

            admin_headers = {"Authorization": "Bearer m41150-admin"}
            responses = await asyncio.gather(*(
                client.get(path, headers=admin_headers) for path in read_paths
            ))
            if any(response.status_code != 200 for response in responses):
                codes = [response.status_code for response in responses]
                raise AssertionError(f"M41160_READ_ROUTE_HTTP_STATUS_{codes}")

            directory_payload = responses[0].json()
            if (len(directory_payload.get("accounts", [])) != 2
                    or [item["account_code"] for item in directory_payload["accounts"]]
                    != ["A-CASH", "A-OFFSET"]
                    or directory_payload.get("balance_values_hidden") is not True
                    or directory_payload.get("financial_closing_authorized") is not False):
                raise AssertionError("M41160_LEDGER_DIRECTORY_SCOPE_OR_SHAPE")
            if len(responses[2].json()) != 2:
                raise AssertionError("M41160_LEDGER_ACCOUNTS_SHAPE")
            tx_payload = responses[3].json()
            if len(tx_payload) != 1 or len(tx_payload[0].get("entries", [])) != 2:
                raise AssertionError("M41160_LEDGER_TRANSACTIONS_SHAPE")
            if len(responses[4].json().get("entries", [])) != 1:
                raise AssertionError("M41160_LEDGER_JOURNAL_PAGE_SHAPE")
            if len(responses[5].json().get("entries", [])) != 1:
                raise AssertionError("M41160_LEDGER_KEYSET_PAGE_SHAPE")
            active_capability = provider.last_capability
            if not active_capability:
                raise AssertionError("M41160_FIXTURE_CAPABILITY_MISSING")
            expected_tenant_rows = {
                "ledger_accounts": 2,
                "ledger_transactions": 1,
                "ledger_entries": 2,
            }
            async with pool.acquire() as connection:
                async with connection.transaction(readonly=True):
                    pid, vxid, started = await gateway._read_transaction_identity(connection)
                    ticket = fixture.issue_ticket(owner, auth_dsn, key, admin_digest, tenant_a)
                    assert ticket
                    challenge = await gateway._read_target_challenge(connection, ticket, tenant_a)
                    direct_cap = bind_read(ticket, tenant_a, pid, vxid, started, challenge=challenge)
                    assert direct_cap
                    await gateway.install_session_capability(connection, direct_cap)
                    for table_name, expected_count in expected_tenant_rows.items():
                        rows = await connection.fetch(
                            f"SELECT tenant_id FROM public.{table_name}"
                        )
                        if (len(rows) != expected_count
                                or any(row["tenant_id"] != tenant_a for row in rows)):
                            raise AssertionError(
                                f"M41160_RLS_TENANT_ISOLATION_{table_name}"
                            )
            # A valid bound capability must die at transaction end, even on
            # the same pooled physical connection or a different connection.
            async with pool.acquire() as first, pool.acquire() as second:
                async with first.transaction(readonly=True):
                    pid, vxid, started = await gateway._read_transaction_identity(first)
                    ticket = fixture.issue_ticket(owner, auth_dsn, key, admin_digest, tenant_a)
                    assert ticket
                    challenge = await gateway._read_target_challenge(first, ticket, tenant_a)
                    assert bind_read(ticket, tenant_a, pid, "0/0", started, challenge=challenge) is None
                    proof = signer.sign(ticket, tenant_a, pid, vxid, started, challenge=challenge)
                    assert bind_read(ticket, tenant_a, pid, vxid, started, challenge=challenge, proof=proof) is None
                    assert reserve_read(ticket, tenant_a, pid, vxid, started, challenge)
                    assert reserve_read(ticket, tenant_a, pid, vxid, started, challenge)
                    print("M41290_UNRESERVED_PROOF_DENIED=PASS")
                    issuer_proof = fixture.sign_read_transaction(key, ticket, tenant_a, pid, vxid, started, challenge=challenge)
                    # Disposable owner constructs a negative legacy-domain proof only.
                    legacy_key = owner.execute('SELECT key FROM m41050.target_verifier_secret WHERE singleton=true').fetchone()[0]
                    legacy_proof = fixture.sign_read_transaction(legacy_key, ticket, tenant_a, pid, vxid, started)
                    assert bind_read(ticket, tenant_a, pid, vxid, started, challenge=challenge, proof=legacy_proof) is None
                    wrong_challenge = '0' * 64 if challenge != '0' * 64 else '1' * 64
                    try:
                        signer.sign(ticket, tenant_a, pid, vxid, started, challenge=wrong_challenge)
                    except TargetProofDenied:
                        pass
                    else:
                        raise AssertionError("M41280_INVALID_CHALLENGE_SIGNED")
                    # Keep the SQL negative test independent of the worker denial.
                    wrong_proof = fixture.sign_read_transaction(legacy_key, ticket, tenant_a, pid, vxid, started, challenge=wrong_challenge)
                    del legacy_key
                    print("M41280_WORKER_AUTHENTICATES_SQL_CHALLENGE=PASS")
                    assert bind_read(ticket, tenant_a, pid, vxid, started, challenge=challenge, proof=wrong_proof) is None
                    assert bind_read(ticket, tenant_a, pid, vxid, started, challenge=wrong_challenge, proof=wrong_proof) is None
                    print('M41270_LEGACY_AND_MIXED_PROOFS_DENIED=PASS')
                    assert bind_read(ticket, tenant_a, pid, vxid, started, challenge=challenge, proof=issuer_proof) is None
                    print("M41240_ISSUER_KEY_CANNOT_BIND_TARGET=PASS")
                    for invalid_challenge in (None, "", "0" * 64, proof):
                        assert bind_read(ticket, tenant_a, pid, vxid, started,
                                         challenge=invalid_challenge, proof=proof) is None
                    # Even the authorized signer cannot invent a different SQL
                    # transaction timestamp without a matching SQL challenge.
                    changed = started + timedelta(microseconds=1)
                    assert bind_read(ticket, tenant_a, pid, vxid, changed,
                                     challenge=challenge) is None
                    assert bind_read(ticket, tenant_b, pid, vxid, started,
                                     challenge=challenge) is None
                    assert await first.fetchval(
                        "SELECT m41050.read_target_challenge($1,$2)", ticket, tenant_a
                    ) == challenge
                    assert bind_read(ticket, tenant_a, pid, vxid, started, challenge=challenge, proof="0" * 64) is None
                    assert bind_read(ticket, tenant_a, pid, vxid, started, challenge=challenge, proof="") is None
                    assert bind_read(ticket, tenant_a, pid, vxid,
                                     started + timedelta(microseconds=1), challenge=challenge, proof=proof) is None
                    other_ticket = fixture.issue_ticket(owner, auth_dsn, key, admin_digest, tenant_a)
                    assert other_ticket
                    assert bind_read(other_ticket, tenant_a, pid, vxid, started, challenge=challenge, proof=proof) is None
                    assert bind_read(ticket, tenant_b, pid, vxid, started, challenge=challenge, proof=proof) is None
                    async with second.transaction(readonly=True):
                        other_pid, other_vxid, other_started = await gateway._read_transaction_identity(second)
                        assert bind_read(ticket, tenant_a, other_pid, other_vxid,
                                         other_started, challenge=challenge, proof=proof) is None
                        # Correct signature for another live target is not enough.
                        assert bind_read(ticket, tenant_a, other_pid, other_vxid,
                                         other_started, challenge=challenge) is None
                        other_challenge = await gateway._read_target_challenge(second, ticket, tenant_a)
                        assert other_challenge != challenge
                        assert bind_read(ticket, tenant_a, other_pid, other_vxid,
                                         other_started, challenge=other_challenge) is None
                        # A valid proof from an independent verifier-key holder
                        # cannot bypass the committed authority reservation.
                        independent_key = owner.execute(
                            "SELECT key FROM m41050.target_verifier_secret WHERE singleton=true"
                        ).fetchone()[0]
                        alternate_proof = fixture.sign_read_transaction(
                            independent_key, ticket, tenant_a, other_pid, other_vxid,
                            other_started, challenge=other_challenge,
                        )
                        del independent_key
                        assert not reserve_read(ticket, tenant_a, other_pid, other_vxid,
                                                other_started, other_challenge)
                        assert bind_read(ticket, tenant_a, other_pid, other_vxid,
                                         other_started, challenge=other_challenge, proof=alternate_proof) is None
                        assert not await second.fetch("SELECT id FROM public.ledger_accounts")
                        print("M41290_ALTERNATE_VALID_PROOF_DENIED=PASS")
                        print("M41280_SECOND_AUTHENTIC_TARGET_DENIED=PASS")
                    print("M41260_SQL_CHALLENGE_TARGET_SUBSTITUTION_DENIED=PASS")
                    print("M41230_TICKET_ONLY_AND_TARGET_SUBSTITUTION_DENIED=PASS")
                    cap = bind_read(ticket, tenant_a, pid, vxid, started, challenge=challenge)
                    assert cap
                    await gateway.install_session_capability(first, cap)
                    assert len(await first.fetch("SELECT id FROM public.ledger_accounts")) == 2
                    async with second.transaction(readonly=True):
                        await gateway.install_session_capability(second, cap)
                        assert not await second.fetch("SELECT id FROM public.ledger_accounts")
                        assert not await second.fetch("SELECT * FROM m41050.current_claims_v4()")
                    assert len(await first.fetch("SELECT id FROM public.ledger_accounts")) == 2
                async with first.transaction(readonly=True):
                    assert await first.fetchval("SELECT pg_catalog.pg_backend_pid()") == pid
                    await gateway.install_session_capability(first, cap)
                    assert not await first.fetch("SELECT id FROM public.ledger_accounts")
                    assert not await first.fetch("SELECT * FROM m41050.current_claims_v3()")
                # Rollback does not restore the externally consumed ticket.
                tx = first.transaction(readonly=True)
                await tx.start()
                try:
                    pid, vxid, started = await gateway._read_transaction_identity(first)
                    ticket = fixture.issue_ticket(owner, auth_dsn, key, admin_digest, tenant_a)
                    assert ticket
                    challenge = await gateway._read_target_challenge(first, ticket, tenant_a)
                    rolled_cap = bind_read(ticket, tenant_a, pid, vxid, started, challenge=challenge)
                    assert rolled_cap
                    await gateway.install_session_capability(first, rolled_cap)
                    assert len(await first.fetch("SELECT id FROM public.ledger_accounts")) == 2
                finally:
                    await tx.rollback()
                async with first.transaction(readonly=True):
                    pid, vxid, started = await gateway._read_transaction_identity(first)
                    challenge = await gateway._read_target_challenge(first, ticket, tenant_a)
                    assert bind_read(ticket, tenant_a, pid, vxid, started, challenge=challenge) is None
                    await gateway.install_session_capability(first, rolled_cap)
                    assert not await first.fetch("SELECT id FROM public.ledger_accounts")
                # Old unbound issuance cannot access any ledger table.
                ticket = fixture.issue_ticket(owner, auth_dsn, key, admin_digest, tenant_a)
                assert ticket
                unbound = fixture.bind_ticket(app_dsn, ticket, tenant_a)
                assert unbound
                async with first.transaction(readonly=True):
                    await gateway.install_session_capability(first, unbound)
                    for name in expected_tenant_rows:
                        assert not await first.fetch(f"SELECT id FROM public.{name}")
            # Race two independently authenticated issuer connections for a
            # single ticket while both read transactions are live.
            async with pool.acquire() as first, pool.acquire() as second:
                async with first.transaction(readonly=True), second.transaction(readonly=True):
                    ticket = fixture.issue_ticket(owner, auth_dsn, key, admin_digest, tenant_a)
                    assert ticket
                    targets = [await gateway._read_transaction_identity(c) for c in (first, second)]
                    challenges = [await gateway._read_target_challenge(c, ticket, tenant_a)
                                  for c in (first, second)]
                    results = await asyncio.gather(*(
                        asyncio.to_thread(reserve_read, ticket, tenant_a, *target, challenge)
                        for target, challenge in zip(targets, challenges)
                    ))
                    assert sorted(results) == [False, True]
                    winner = results.index(True)
                    assert reserve_read(ticket, tenant_a, *targets[winner], challenges[winner])
                    assert not reserve_read(ticket, tenant_a, *targets[1-winner], challenges[1-winner])
                    cap = bind_read(ticket, tenant_a, *targets[winner], challenge=challenges[winner])
                    assert cap
                    assert not reserve_read(ticket, tenant_a, *targets[winner], challenges[winner])
                    connections = (first, second)
                    await gateway.install_session_capability(connections[winner], cap)
                    assert len(await connections[winner].fetch("SELECT id FROM public.ledger_accounts")) == 2
                    await gateway.install_session_capability(connections[1-winner], cap)
                    assert not await connections[1-winner].fetch("SELECT id FROM public.ledger_accounts")
            print("M41290_CONCURRENT_RESERVATIONS_ONE_WINNER=PASS")
            print("M41220_CROSS_BACKEND_AND_SAME_BACKEND_REPLAY_DENIED=PASS")
            print("M41220_ROLLBACK_AND_UNBOUND_LEDGER_REPLAY_DENIED=PASS")
            print("M41160_RLS_TENANT_ISOLATION=PASS")
            print("M41150_FASTAPI_LEDGER_DIRECTORY=PASS")
            print("M41160_FASTAPI_LEDGER_READ_ROUTES=6_OF_6_PASS")
            print("M41160_CONCURRENT_READS=PASS")

            # A valid opaque capability for another identity or tenant
            # must not turn into an empty successful read.
            for digest, tenant in ((member_digest, tenant_a),
                                   (admin_b_digest, tenant_b)):
                wrong_ticket = fixture.issue_ticket(
                    owner, auth_dsn, key, digest, tenant, scope="READ_ENTRIES",
                )
                assert wrong_ticket
                wrong_capability = fixture.bind_ticket(app_dsn, wrong_ticket, tenant)
                assert wrong_capability
                provider.override_capability = wrong_capability
                denied = await client.get(path_a, headers=admin_headers)
                assert denied.status_code == 401, denied.status_code
            provider.override_capability = "0" * 64
            unknown = await client.get(path_a, headers=admin_headers)
            assert unknown.status_code == 401, unknown.status_code
            async with pool.acquire() as first, pool.acquire() as second:
                for connection in (first, second):
                    assert not connection.is_in_transaction()
                    assert not await connection.fetch(
                        "SELECT user_id FROM m41050.current_claims()"
                    )
            recovered = await client.get(path_a, headers=admin_headers)
            assert recovered.status_code == 200
            assert len(recovered.json()["accounts"]) == 2
            print("M41190_WRONG_SQL_CLAIMS_AND_UNKNOWN_CAPABILITY_DENIED=PASS")
            print("M41190_POOL_RECOVERY_AFTER_DENIAL=PASS")

            # Same account, role and tenant, different database session UUID.
            second_headers = {"Authorization": "Bearer m41200-admin-second"}
            admin_b_headers = {"Authorization": "Bearer m41648-admin-b"}
            both = await asyncio.gather(*(
                client.get(path, headers=headers)
                for path in read_paths for headers in (admin_headers, second_headers)
            ))
            assert all(response.status_code == 200 for response in both)
            # Second direction first, so last_capability remains bound to admin A
            # before the existing replay and revocation checks.
            for digest, headers in ((admin_digest, second_headers),
                                    (admin_second_digest, admin_headers)):
                wrong_ticket = fixture.issue_ticket(
                    owner, auth_dsn, key, digest, tenant_a, scope="READ_ENTRIES",
                )
                assert wrong_ticket
                wrong_capability = fixture.bind_ticket(app_dsn, wrong_ticket, tenant_a)
                assert wrong_capability
                provider.override_capability = wrong_capability
                denied = await client.get(path_a, headers=headers)
                assert denied.status_code == 401, denied.status_code
            print("M41200_SAME_ACCOUNT_CROSS_SESSION_DENIED=PASS")
            print("M41200_TWO_SESSION_CONCURRENT_READS=PASS")

            # Preserve the M41200 isolation test with an otherwise correct nonce.
            for digest, headers in ((admin_second_digest, admin_headers),
                                    (admin_digest, second_headers)):
                provider.override_digest = digest
                denied = await client.get(path_a, headers=headers)
                assert denied.status_code == 401, denied.status_code
            print("M41210_CORRECT_NONCE_WRONG_SESSION_DENIED=PASS")

            fresh = await client.get(path_a, headers=admin_headers)
            assert fresh.status_code == 200
            used_capability = provider.last_capability
            assert used_capability
            # The same capability is now invalid in another SQL transaction.
            async with pool.acquire() as connection:
                async with connection.transaction(readonly=True):
                    await gateway.install_session_capability(connection, used_capability)
                    claims = await connection.fetch(
                        "SELECT session_id,request_nonce FROM m41050.current_claims_v3()"
                    )
                    assert not claims
                    assert not await connection.fetch("SELECT id FROM public.ledger_accounts")
            provider.replay_capability = used_capability
            try:
                denied = await client.get(path_a, headers=admin_headers)
                assert denied.status_code == 401
                replays = await asyncio.gather(*(
                    client.get(path, headers=admin_headers) for path in read_paths
                ))
                assert all(response.status_code == 401 for response in replays)
            finally:
                provider.replay_capability = None
            print("M41210_SAME_SESSION_SEQUENTIAL_AND_CONCURRENT_REPLAY_DENIED=PASS")

            provider.expire_next = True
            expired = await client.get(path_a, headers=admin_headers)
            assert expired.status_code == 401
            assert not provider.expire_next
            print("M41210_MATCHING_NONCE_EXPIRED_CAPABILITY_DENIED=PASS")

            recovered = await client.get(path_a, headers=admin_headers)
            assert recovered.status_code == 200
            assert len(recovered.json()["accounts"]) == 2
            print("M41210_FRESH_REQUEST_RECOVERY=PASS")

            provider.reuse_next = True
            replay = await client.get(path_a, headers=admin_headers)
            if replay.status_code != 401:
                raise AssertionError("M41150_REPLAYED_TICKET_ACCEPTED")
            print("M41150_TICKET_REPLAY_DENIED=PASS")

            for path in read_paths:
                member_response = await client.get(
                    path,
                    headers={
                        "Authorization": "Bearer m41150-member",
                        "X-Role": "TENANT_ADMIN",
                        "X-Tenant": str(tenant_a),
                    },
                )
                if member_response.status_code != 403:
                    raise AssertionError(
                        f"M41160_MEMBER_ROUTE_AUTH_{member_response.status_code}"
                    )
                cross_tenant = await client.get(
                    path.replace(str(tenant_a), str(tenant_b), 1),
                    headers=admin_headers,
                )
                if cross_tenant.status_code != 403:
                    raise AssertionError(
                        f"M41160_CROSS_TENANT_ROUTE_{cross_tenant.status_code}"
                    )
                master_response = await client.get(
                    path,
                    headers={"Authorization": "Bearer m41150-master"},
                )
                if master_response.status_code != 403:
                    raise AssertionError(
                        f"M41160_MASTER_ROUTE_AUTH_{master_response.status_code}"
                    )
                unverified = await client.get(
                    path,
                    headers={"Authorization": "Bearer m41150-unverified"},
                )
                if unverified.status_code != 401:
                    raise AssertionError(
                        f"M41160_UNVERIFIED_ROUTE_AUTH_{unverified.status_code}"
                    )
                no_session = await client.get(path)
                if no_session.status_code != 401:
                    raise AssertionError(
                        f"M41160_MISSING_SESSION_ROUTE_AUTH_{no_session.status_code}"
                    )
            print("M41160_TENANT_ROLE_NEGATIVE=PASS")

            issue_count = provider.issue_calls
            unverified = await client.get(
                path_a, headers={"Authorization": "Bearer m41150-unverified"}
            )
            if unverified.status_code != 401 or provider.issue_calls != issue_count:
                raise AssertionError("M41150_UNVERIFIED_SESSION_REACHED_ISSUER")
            stale_capability = provider.last_capability
            if not stale_capability:
                raise AssertionError("M41150_FIXTURE_CAPABILITY_MISSING")
            revoked = owner.execute(
                "UPDATE m40650.sessions SET revoked_at=pg_catalog.clock_timestamp() "
                "WHERE token_digest=%s",
                (admin_digest,),
            )
            if revoked.rowcount != 1:
                raise AssertionError("M41150_FIXTURE_SESSION_REVOCATION_MISSING")

            async with pool.acquire() as connection:
                async with connection.transaction(readonly=True):
                    await connection.execute(
                        "SELECT pg_catalog.set_config('app.session_capability',$1,true)",
                        stale_capability,
                    )
                    stale_rows = await connection.fetch(
                        "SELECT id FROM public.ledger_accounts "
                        "WHERE tenant_id=$1 ORDER BY account_code",
                        tenant_a,
                    )
            if stale_rows:
                raise AssertionError("M41150_REVOKED_CAPABILITY_RETAINED_RLS_ACCESS")

            denied_after_revoke = await client.get(
                path_a, headers={"Authorization": "Bearer m41150-admin"}
            )
            if denied_after_revoke.status_code != 401:
                raise AssertionError("M41150_REVOKED_SESSION_TICKET_ACCEPTED")
            print("M41150_REVOKED_CAPABILITY_DENIED=PASS")
            unaffected = await client.get(path_a, headers=second_headers)
            assert unaffected.status_code == 200
            async with pool.acquire() as connection:
                async with connection.transaction(readonly=True):
                    await gateway.install_session_capability(connection, stale_capability)
                    assert not await connection.fetch(
                        "SELECT session_id FROM m41050.current_claims_v2()"
                    )
            print("M41200_INDEPENDENT_SESSION_REVOCATION=PASS")
            from m41610_identity_authorization_disposable import exercise_dual_identity
            issue_authorized = await exercise_dual_identity(
                owner=owner, auth_dsn=auth_dsn, app_dsn=app_dsn, key=key, fixture=fixture,
                provider=provider, client=client, read_paths=read_paths, path_a=path_a,
                admin_headers=admin_headers, second_headers=second_headers,
                admin_id=admin_id, admin_digest=admin_digest, admin_session_id=admin_session_id,
                second_digest=admin_second_digest, second_session_id=admin_second_session_id,
                tenant_a=tenant_a, tenant_b=tenant_b,
            )
            from m41620_identity_commitment_disposable import exercise_commitment
            identity_authority, issue_authorized = await exercise_commitment(
                owner=owner, auth_dsn=auth_dsn, app_dsn=app_dsn, key=key, fixture=fixture,
                provider=provider, client=client, read_paths=read_paths, path_a=path_a,
                admin_headers=admin_headers, second_headers=second_headers,
                admin_id=admin_id, second_digest=admin_second_digest,
                second_session_id=admin_second_session_id, tenant_a=tenant_a, tenant_b=tenant_b,
            )
            # Remove only the disposable verifier, prove no fallback to issuer.
            async with pool.acquire() as connection:
                async with connection.transaction(readonly=True):
                    pid, vxid, started = await gateway._read_transaction_identity(connection)
                    ticket = issue_authorized(admin_second_digest,tenant_a,uuid4(),"READ_ENTRIES")
                    assert ticket
                    challenge = await gateway._read_target_challenge(connection, ticket, tenant_a)
                    proof = signer.sign(ticket, tenant_a, pid, vxid, started, challenge=challenge)
                    assert reserve_read(ticket, tenant_a, pid, vxid, started, challenge)
                    owner.execute("DELETE FROM m41050.target_verifier_secret")
                    assert bind_read(ticket, tenant_a, pid, vxid, started, challenge=challenge, proof=proof) is None
                    assert not await connection.fetch("SELECT id FROM public.ledger_accounts")
            print("M41240_MISSING_TARGET_KEY_FAILS_CLOSED=PASS")
            signer.close()
            unavailable = await client.get(path_a, headers=second_headers)
            assert unavailable.status_code == 503, unavailable.status_code
            assert "M41240" not in unavailable.text
            async with pool.acquire() as connection:
                assert not connection.is_in_transaction()
                assert not await connection.fetch("SELECT * FROM m41050.current_claims_v4()")
            print("M41240_SIGNER_UNAVAILABLE_HTTP503_POOL_CLEAN=PASS")
            identity_authority.close()
            count = owner.execute("SELECT count(*) FROM m40700.identity_commitments").fetchone()[0]
            unavailable = await client.get(path_a, headers=second_headers)
            assert unavailable.status_code == 503
            assert owner.execute("SELECT count(*) FROM m40700.identity_commitments").fetchone()[0] == count
            print("M41620_AUTHORITY_LOSS_NO_NEW_COMMITMENT=PASS")
            await exercise_m41630_target_commitment(
                owner=owner, auth_dsn=auth_dsn, pool=pool, fixture=fixture, gateway=gateway,
                bind_read=bind_read, key=key, second_digest=admin_second_digest,
                second_session_id=admin_second_session_id, admin_id=admin_id,
                admin_b_digest=admin_b_digest, admin_b_session_id=admin_b_session_id,
                admin_b_id=admin_b_id, admin_b_headers=admin_b_headers,
                tenant_a=tenant_a, tenant_b=tenant_b,
                account_a_id=account_a_id, account_b_id=account_b_id,
                app=app, client=client, read_paths=read_paths, second_headers=second_headers,
            )
        await pool.close()
    finally:
        if identity_authority is not None:
            identity_authority.close()
        if signer is not None:
            signer.close()
        owner.close()



async def exercise_m41630_target_commitment(*, owner, auth_dsn, pool, fixture, gateway,
                                            bind_read, key, second_digest, second_session_id,
                                            admin_id, admin_b_digest, admin_b_session_id,
                                            admin_b_id, admin_b_headers,
                                            tenant_a, tenant_b, account_a_id, account_b_id,
                                            app, client, read_paths, second_headers):
    """CP26-0061/CTM-07, CP26-0062/CTM-08, CP26-0257/TENANT_RLS; TEC-09/12.
    Disposable proof only: pre-ticket SQL challenge, authority commitment bound
    to target, and ticket reservation in one issuer transaction.
    The fixture owner still controls enrollment and can observe the released token.
    The real provider protocol is unchanged (issue before pool acquisition);
    staging custody, same-target theft/DoS and external acceptance remain NO-GO.
    Matrix 330/2310 unchanged. No original database, migrations or runtime reload.
    """
    import hashlib
    import hmac
    import time
    import psycopg
    from m41240_target_signer_disposable import allowed, TargetSigner
    from m41620_identity_commitment_disposable import (
        Authority, V4, commitment, target_enrollment, prepare_registered, release_registered,
    )
    if (not allowed() or owner.info.dbname != DATABASE or owner.info.port != PORT
            or owner.info.host != "127.0.0.1"):
        raise RuntimeError("M41630_DISPOSABLE_ONLY")
    reservation = "m40700.reserve_read_target(text,uuid,integer,text,timestamptz,text)"
    v5 = "m40700.issue_bound_v5(text,uuid,uuid,bigint,text,uuid,text,bigint,text,uuid,text,integer,text,timestamptz,text)"
    owner.execute("REVOKE EXECUTE ON FUNCTION " + V4 + " FROM m40680_auth")
    owner.execute("REVOKE EXECUTE ON FUNCTION " + reservation + " FROM m40680_auth")
    owner.execute("""
        CREATE FUNCTION m40700.issue_bound_v5(
          p_digest text,p_tenant uuid,p_nonce uuid,p_expiry bigint,p_scope text,
          p_user uuid,p_role text,p_generation bigint,p_proof text,p_session uuid,p_token text,
          p_pid integer,p_vxid text,p_started timestamptz,p_challenge text
        ) RETURNS text LANGUAGE plpgsql SECURITY DEFINER
        SET search_path=pg_catalog,pg_temp AS $body$
        DECLARE v_key bytea; v_target text; v_hash text; v_ticket text;
                v_seed text; v_payload text; v_ticket_challenge text;
        BEGIN
          IF session_user <> 'm40680_auth_login'
             OR p_digest IS NULL OR p_digest !~ '^[0-9a-f]{64}$'
             OR p_token IS NULL OR p_token !~ '^[0-9a-f]{64}$'
             OR p_tenant IS NULL OR p_nonce IS NULL OR p_session IS NULL OR p_user IS NULL
             OR p_role IS DISTINCT FROM 'TENANT_ADMIN'
             OR p_scope IS DISTINCT FROM 'READ_ENTRIES'
             OR p_generation IS NULL OR p_generation<0
             OR p_expiry IS NULL
             OR p_expiry<=pg_catalog.floor(pg_catalog.date_part('epoch',pg_catalog.clock_timestamp()))::bigint
             OR p_expiry>pg_catalog.floor(pg_catalog.date_part('epoch',pg_catalog.clock_timestamp()))::bigint+30
             OR p_pid IS NULL OR p_pid<=0 OR p_pid=pg_catalog.pg_backend_pid()
             OR p_vxid IS NULL OR p_vxid !~ '^[0-9]+/[0-9]+$'
             OR p_started IS NULL OR p_started>pg_catalog.clock_timestamp()
             OR p_started<pg_catalog.clock_timestamp()-interval '30 seconds'
             OR p_challenge IS NULL OR p_challenge !~ '^[0-9a-f]{64}$'
             OR NOT EXISTS (SELECT 1 FROM pg_catalog.pg_locks AS l
                 WHERE l.pid=p_pid AND l.locktype='virtualxid' AND l.virtualxid=p_vxid
                   AND l.virtualtransaction=p_vxid AND l.mode='ExclusiveLock' AND l.granted)
          THEN RETURN NULL; END IF;
          SELECT key INTO v_key FROM m41050.target_challenge_secret WHERE singleton=true;
          IF NOT FOUND THEN RETURN NULL; END IF;
          -- Reuse the read-only SQL challenge with a domain-separated, pre-ticket seed.
          v_seed:=pg_catalog.encode(pg_catalog.sha256(pg_catalog.convert_to(
               'FRF-M41630-SEED|v1|'||p_nonce::text,'UTF8')),'hex');
          v_payload:='|'||p_tenant::text||'|'||p_pid::text||'|'||p_vxid||'|'||
              (EXTRACT(EPOCH FROM p_started)*1000000)::bigint::text;
          IF p_challenge<>pg_catalog.encode(m40700.hmac(pg_catalog.convert_to(
              'FRF-M41260|v1|'||pg_catalog.encode(pg_catalog.sha256(
              pg_catalog.convert_to(v_seed,'UTF8')),'hex')||v_payload,'UTF8'),v_key,'sha256'),'hex')
          THEN RETURN NULL; END IF;
          v_target:=pg_catalog.encode(pg_catalog.sha256(pg_catalog.convert_to(
              'FRF-M41630|v1|'||p_digest||'|'||p_challenge,'UTF8')),'hex');
          v_hash:=pg_catalog.encode(pg_catalog.sha256(pg_catalog.convert_to(
              'FRF-M41620|v1|'||v_target||'|'||p_session::text||'|'||p_tenant::text||'|'||
              p_nonce::text||'|'||p_expiry::text||'|'||p_scope||'|'||p_user::text||'|'||
              p_role||'|'||p_generation::text||'|'||p_token,'UTF8')),'hex');
          PERFORM 1 FROM m40700.identity_commitments WHERE nonce=p_nonce
              AND commitment=v_hash AND expiry=p_expiry AND consumed_at IS NULL FOR UPDATE;
          IF NOT FOUND OR p_expiry<=pg_catalog.floor(pg_catalog.date_part('epoch',pg_catalog.clock_timestamp()))::bigint
          THEN RETURN NULL; END IF;
          PERFORM 1 FROM m40650.sessions AS s WHERE s.id=p_session AND s.token_digest=p_digest
              AND s.user_id=p_user AND s.active_role=p_role AND s.active_tenant_id=p_tenant
              AND s.context_generation=p_generation AND s.revoked_at IS NULL
              AND s.expires_at>pg_catalog.clock_timestamp() FOR SHARE OF s;
          IF NOT FOUND THEN RETURN NULL; END IF;
          v_ticket:=m40700.issue_bound_v2(p_digest,p_tenant,p_nonce,p_expiry,p_scope,
                                         p_user,p_role,p_generation,p_proof);
          IF v_ticket IS NULL THEN RETURN NULL; END IF;
          v_ticket_challenge:=pg_catalog.encode(m40700.hmac(pg_catalog.convert_to(
              'FRF-M41260|v1|'||pg_catalog.encode(pg_catalog.sha256(
              pg_catalog.convert_to(v_ticket,'UTF8')),'hex')||v_payload,'UTF8'),v_key,'sha256'),'hex');
          -- No unreserved ticket may escape, including on target termination.
          IF NOT m40700.reserve_read_target(v_ticket,p_tenant,p_pid,p_vxid,p_started,v_ticket_challenge)
          THEN RAISE EXCEPTION 'M41630_TARGET_RESERVATION_FAILED'; END IF;
          UPDATE m40700.identity_commitments SET consumed_at=pg_catalog.clock_timestamp()
             WHERE nonce=p_nonce;
          RETURN v_ticket;
        END
        $body$
    """)
    owner.execute("ALTER FUNCTION " + v5 + " OWNER TO m40650_owner")
    owner.execute("REVOKE ALL ON FUNCTION " + v5 + " FROM PUBLIC,m40650_app")
    owner.execute("GRANT EXECUTE ON FUNCTION " + v5 + " TO m40680_auth")
    ctx = fixture.fixture_context(owner, second_digest)
    assert ctx[:2] == (admin_id, "TENANT_ADMIN")
    def submit(p, token, target, challenge, *, proof=None, rollback=False,
               session_digest=second_digest, session_id=second_session_id, user_id=admin_id):
        signed = fixture.sign_context(key, session_digest, UUID(p["tenant"]), UUID(p["nonce"]),
                                    p["expiry"], p["scope"], (user_id, p["role"], p["generation"]))
        with psycopg.connect(auth_dsn, autocommit=True) as c:
            c.execute("SET ROLE m40680_auth")
            if rollback:
                c.execute("BEGIN")
            result = c.execute(
                "SELECT m40700.issue_bound_v5(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (session_digest, UUID(p["tenant"]), UUID(p["nonce"]), p["expiry"], p["scope"],
                 user_id, p["role"], p["generation"], signed if proof is None else proof,
                 session_id, token, *target, challenge)).fetchone()[0]
            if rollback:
                c.execute("ROLLBACK")
            return result
    with psycopg.connect(auth_dsn, autocommit=True) as c:
        c.execute("SET ROLE m40680_auth")
        for sig, permitted in ((V4, False), (reservation, False), (v5, True)):
            assert c.execute("SELECT has_function_privilege(current_user,%s,'EXECUTE')",
                             (sig,)).fetchone()[0] == permitted
    challenge_key = bytes(owner.execute(
        "SELECT key FROM m41050.target_challenge_secret WHERE singleton=true").fetchone()[0])
    new_signer = TargetSigner(challenge_key=challenge_key)
    try:
        target_key = new_signer.take_bootstrap_key()
        owner.execute("INSERT INTO m41050.target_verifier_secret(singleton,key) VALUES(true,%s)",
                      (target_key,))
        async with pool.acquire() as dest, pool.acquire() as other:
            async with dest.transaction(readonly=True), other.transaction(readonly=True):
                target = await gateway._read_transaction_identity(dest)
                wrong = await gateway._read_transaction_identity(other)
                nonce = uuid4()
                seed = hashlib.sha256(("FRF-M41630-SEED|v1|" + str(nonce)).encode("ascii")).hexdigest()
                challenge = await gateway._read_target_challenge(dest, seed, tenant_a)
                wrong_challenge = await gateway._read_target_challenge(other, seed, tenant_a)
                assert challenge != wrong_challenge
                frozen = dict(digest=hashlib.sha256(
                    ("FRF-M41630|v1|" + second_digest + "|" + challenge).encode("ascii")).hexdigest(),
                    session=str(second_session_id), tenant=str(tenant_a), scope="READ_ENTRIES",
                    user=str(admin_id), role="TENANT_ADMIN", generation=ctx[2])
                enrollment = target_enrollment(second_digest, target, challenge, challenge_key)
                p = dict(frozen, nonce=str(nonce), expiry=int(time.time())+25)
                # A fresh, authentic challenge for the other transaction must not
                # authorize this destination. Reject before any commitment exists.
                for changes in (
                    {"challenge": "0"*64}, {"challenge": wrong_challenge},
                    {"pid": wrong[0], "vxid": wrong[1]},
                    {"micros": enrollment["micros"]-31_000_000},
                    {"session_digest": "f"*64}, {"key": "0"*64},
                ):
                    denied_authority = Authority(frozen, target={**enrollment, **changes})
                    try:
                        assert denied_authority.request("prepare", p) is None
                        assert denied_authority.request("release", p) is None
                    finally:
                        denied_authority.close()
                authority = Authority(frozen, target=enrollment)
                try:
                    assert authority.request("prepare", {**p, "nonce": str(uuid4())}) is None
                    assert authority.request("prepare", {**p, "tenant": str(tenant_b)}) is None
                    print("M42530_AUTHORITY_AUTHENTICATES_PRETICKET_SQL_TARGET=PASS_DISPOSABLE_ONLY")
                    assert authority.request("release", p) is None
                    assert authority.request("prepare", {**p, "expiry": int(time.time())-1}) is None
                    assert authority.request("invalid", p) is None
                    digest = prepare_registered(owner, authority, p)
                    assert digest
                    token = release_registered(owner, authority, p, digest)
                    assert token and commitment(p, token) == digest
                    assert authority.request("release", p) is None
                    assert authority.request("prepare", p) is None
                    print("M42531_AUTHORITY_PHASE_EXPIRY_REPLAY=PASS_DISPOSABLE_ONLY")
                    # Captured token and valid alternate SQL challenge cannot redirect.
                    assert submit(p, token, wrong, wrong_challenge) is None
                    assert submit(p, token, wrong, challenge) is None
                    assert submit(p, token, target, challenge, proof="0"*64) is None
                    assert submit(p, digest, target, challenge) is None
                    owner.execute("UPDATE m40700.identity_commitments SET expiry=0 WHERE nonce=%s", (nonce,))
                    assert submit(p, token, target, challenge) is None
                    owner.execute("UPDATE m40700.identity_commitments SET expiry=%s WHERE nonce=%s", (p["expiry"],nonce))
                    # Rollback must undo issuance, reservation and consumption as a unit.
                    rolled = submit(p, token, target, challenge, rollback=True)
                    assert rolled
                    assert owner.execute("SELECT consumed_at FROM m40700.identity_commitments WHERE nonce=%s",
                                         (nonce,)).fetchone()[0] is None
                    assert not owner.execute("SELECT 1 FROM m41050.read_target_reservations WHERE ticket_digest=%s",
                                             (hashlib.sha256(rolled.encode("ascii")).hexdigest(),)).fetchone()
                    results = await asyncio.gather(*(asyncio.to_thread(
                        submit, p, token, target, challenge) for _ in range(2)))
                    assert sum(t is not None for t in results) == 1
                    ticket = next(t for t in results if t is not None)
                    assert submit(p, token, target, challenge) is None
                    # A fresh worker loses its in-memory seen set but cannot
                    # register or release another token for the consumed nonce.
                    restarted = Authority(frozen, target=enrollment)
                    try:
                        assert prepare_registered(owner, restarted, p) is None
                        assert restarted.channel.fileno() == -1
                        assert restarted.proc.poll() is not None
                        assert owner.execute(
                            "SELECT commitment,consumed_at IS NOT NULL FROM m40700.identity_commitments WHERE nonce=%s",
                            (nonce,)).fetchone() == (digest, True)
                    finally:
                        restarted.close()
                    print("M42532_CONSUMED_NONCE_RESTART_DENIED=PASS_DISPOSABLE_ONLY")
                    ticket_digest = hashlib.sha256(ticket.encode("ascii")).hexdigest()
                    assert owner.execute(
                        "SELECT backend_pid,virtual_xid,transaction_started_at FROM m41050.read_target_reservations WHERE ticket_digest=%s",
                        (ticket_digest,)).fetchone() == target
                    bad = await gateway._read_target_challenge(other, ticket, tenant_a)
                    # Authentic alternate-target proof using the fixture's bootstrap key;
                    # binder must deny even if the signer is compromised.
                    epoch = datetime(1970,1,1,tzinfo=timezone.utc)
                    delta = wrong[2]-epoch
                    micros = (delta.days*86400+delta.seconds)*1000000+delta.microseconds
                    payload = f"FRF-M41270|v1|{ticket_digest}|{tenant_a}|{wrong[0]}|{wrong[1]}|{micros}|{bad}"
                    bad_proof = hmac.new(target_key,payload.encode("ascii"),hashlib.sha256).hexdigest()
                    assert bind_read(ticket,tenant_a,*wrong,challenge=bad,proof=bad_proof) is None
                    good = await gateway._read_target_challenge(dest,ticket,tenant_a)
                    proof = new_signer.sign(ticket,tenant_a,*target,challenge=good)
                    cap = bind_read(ticket,tenant_a,*target,challenge=good,proof=proof)
                    assert cap
                    await gateway.install_session_capability(other,cap)
                    assert not await other.fetch("SELECT id FROM public.ledger_accounts")
                    await gateway.install_session_capability(dest,cap)
                    rows = await dest.fetch("SELECT tenant_id FROM public.ledger_accounts")
                    assert rows and all(row["tenant_id"] == tenant_a for row in rows)
                    assert not await dest.fetch("SELECT id FROM public.ledger_accounts WHERE tenant_id=$1",tenant_b)
                    print("M41630_TARGET_COMMITMENT_CAPTURE_ROLLBACK_RACE_RLS=PASS_DISPOSABLE_ONLY")
                    # Two independent worker processes and two owner connections
                    # compete for one new nonce in the existing disposable DB.
                    race_nonce = uuid4()
                    race_seed = hashlib.sha256(("FRF-M41630-SEED|v1|" + str(race_nonce)).encode("ascii")).hexdigest()
                    race_challenge = await gateway._read_target_challenge(dest, race_seed, tenant_a)
                    race_identity = {**frozen, "digest": hashlib.sha256(
                        ("FRF-M41630|v1|" + second_digest + "|" + race_challenge).encode("ascii")).hexdigest()}
                    race_enrollment = target_enrollment(second_digest,target,race_challenge,challenge_key)
                    race_request = dict(race_identity,nonce=str(race_nonce),expiry=int(time.time())+20)
                    workers = []
                    try:
                        workers.append(Authority(race_identity,target=race_enrollment))
                        workers.append(Authority(race_identity,target=race_enrollment))
                        with fixture.connect(require_disposable(),autocommit=True) as registry2:
                            registries = (owner, registry2)
                            proofs = await asyncio.gather(*(asyncio.to_thread(
                                prepare_registered, conn, worker, race_request)
                                for conn,worker in zip(registries,workers)))
                            assert sum(proof is not None for proof in proofs)==1
                            winner = next(i for i,proof in enumerate(proofs) if proof is not None)
                            assert workers[1-winner].channel.fileno()==-1
                            assert workers[1-winner].proc.poll() is not None
                            race_proof = proofs[winner]
                            # Simulate loss before release: no replacement worker may
                            # adopt the existing committed row or resurrect its token.
                            workers[winner].close()
                            workers.append(Authority(race_identity,target=race_enrollment))
                            assert prepare_registered(registry2,workers[-1],race_request) is None
                            assert workers[-1].channel.fileno()==-1
                            assert owner.execute(
                                "SELECT commitment,consumed_at FROM m40700.identity_commitments WHERE nonce=%s",
                                (race_nonce,)).fetchone()==(race_proof,None)
                        print("M42532_CONCURRENT_REGISTRATION_ABANDONED_NONCE_DENIED=PASS_DISPOSABLE_ONLY")
                    finally:
                        for worker in workers:
                            worker.close()
                finally:
                    authority.close()
            async with dest.transaction(readonly=True):
                await gateway.install_session_capability(dest,cap)
                assert not await dest.fetch("SELECT id FROM public.ledger_accounts")
        print("M41630_TRANSACTION_END_REPLAY_DENIED=PASS")

        # M41636: prove lifecycle invalidation at each boundary of v5, using
        # fresh commitments and transaction identities; never restore a revoked session.
        def commitment_for_target(identity, request_nonce, target_challenge, *,
                                  session_digest=second_digest, session_id=second_session_id,
                                  user_id=admin_id, tenant_id=tenant_a):
            generation = fixture.fixture_context(owner, session_digest)[2]
            identity_claim = dict(digest=hashlib.sha256(
                ("FRF-M41630|v1|" + session_digest + "|" + target_challenge).encode("ascii")).hexdigest(),
                session=str(session_id), tenant=str(tenant_id), scope="READ_ENTRIES",
                user=str(user_id), role="TENANT_ADMIN", generation=generation)
            authority = Authority(identity_claim, target=target_enrollment(
                session_digest, identity, target_challenge, challenge_key))
            try:
                request = dict(identity_claim, nonce=str(request_nonce), expiry=int(time.time())+25)
                digest = prepare_registered(owner, authority, request)
                if digest is None:
                    raise RuntimeError("M42532_REGISTRATION_DENIED")
                released = release_registered(owner, authority, request, digest)
                assert released and commitment(request, released) == digest
                assert authority.request("release", request) is None
                return request, released, identity, target_challenge
            finally:
                authority.close()

        async def fresh_commitment(connection):
            identity = await gateway._read_transaction_identity(connection)
            request_nonce = uuid4()
            seed = hashlib.sha256(("FRF-M41630-SEED|v1|" + str(request_nonce)).encode("ascii")).hexdigest()
            target_challenge = await gateway._read_target_challenge(connection, seed, tenant_a)
            return commitment_for_target(identity, request_nonce, target_challenge)

        # M41641: the actual six FastAPI GET handlers use v5 through an explicit
        # disposable provider. No production provider or key installation.
        class TargetFirstFixtureProvider:
            capability_protocol = gateway.TARGET_BOUND_PROTOCOL

            def __init__(self):
                self.issued = []
                self.bound = []
                self.unavailable = False

            async def issue_ticket(self, *args, **kwargs):
                raise AssertionError("M41641_LEGACY_ISSUANCE_FORBIDDEN")

            async def issue_target_ticket(self, session, *, scope, request_nonce, tenant_id,
                                          backend_pid, virtual_xid, transaction_started_at, target_challenge):
                if self.unavailable:
                    raise RuntimeError("M41641_FIXTURE_AUTHORITY_UNAVAILABLE")
                identities = {
                    (str(second_session_id), str(admin_id), "TENANT_ADMIN", str(tenant_a)):
                        (second_digest, second_session_id, admin_id, tenant_a),
                    (str(admin_b_session_id), str(admin_b_id), "TENANT_ADMIN", str(tenant_b)):
                        (admin_b_digest, admin_b_session_id, admin_b_id, tenant_b),
                }
                record = identities.get((
                    session.verified_session_id, session.user_id, session.role, session.tenant_id
                ))
                if record is None or scope != "READ_ENTRIES" or tenant_id != record[3]:
                    return None
                session_digest, session_id, user_id, identity_tenant = record
                target = (backend_pid, virtual_xid, transaction_started_at)
                prepared = commitment_for_target(
                    target, request_nonce, target_challenge,
                    session_digest=session_digest, session_id=session_id,
                    user_id=user_id, tenant_id=identity_tenant,
                )
                ticket = submit(*prepared, session_digest=session_digest,
                                session_id=session_id, user_id=user_id)
                if ticket:
                    self.issued.append((request_nonce, tenant_id, user_id))
                return ticket

            async def bind_ticket(self, ticket, *, tenant_id, backend_pid, virtual_xid,
                                  transaction_started_at, target_challenge):
                target = (backend_pid, virtual_xid, transaction_started_at)
                proof = new_signer.sign(ticket,tenant_id,*target,challenge=target_challenge)
                capability = bind_read(ticket,tenant_id,*target,challenge=target_challenge,proof=proof)
                if capability:
                    self.bound.append((tenant_id, backend_pid, virtual_xid, transaction_started_at))
                return capability

        previous_provider = getattr(app.state, gateway.PROVIDER_STATE_ATTRIBUTE)
        target_provider = TargetFirstFixtureProvider()
        setattr(app.state, gateway.PROVIDER_STATE_ATTRIBUTE, target_provider)
        try:
            assert len(read_paths) == 6
            sequential_responses = []
            for path in read_paths:
                response = await client.get(path, headers=second_headers)
                sequential_responses.append(response)
                assert response.status_code == 200, ("M41641_ROUTE_STATUS", response.status_code)
            assert len(target_provider.issued) == len(set(target_provider.issued)) == 6
            assert len(target_provider.bound) == 6

            # Concurrently exercise all six target-first reads for two different
            # admins and tenants. Each result must retain its own session and RLS scope.
            tenant_b_paths = [
                path.replace(str(tenant_a), str(tenant_b), 1).replace(
                    str(account_a_id), str(account_b_id), 1
                )
                for path in read_paths
            ]
            concurrent_requests = (
                [(path, second_headers) for path in read_paths]
                + [(path, admin_b_headers) for path in tenant_b_paths]
            )
            concurrent_responses = await asyncio.gather(*(
                client.get(path, headers=headers) for path, headers in concurrent_requests
            ))
            assert all(response.status_code == 200 for response in concurrent_responses), (
                "M41648_CROSS_TENANT_CONCURRENT_ROUTE_STATUS",
                [response.status_code for response in concurrent_responses],
            )
            assert len(target_provider.issued) == len({entry[0] for entry in target_provider.issued}) == 18
            assert len(target_provider.bound) == 18
            for request_nonce, expected_tenant, expected_user in target_provider.issued:
                assert owner.execute(
                    "SELECT consumed_at IS NOT NULL FROM m40700.identity_commitments WHERE nonce=%s",
                    (request_nonce,)).fetchone() == (True,)
                assert owner.execute(
                    "SELECT count(*) FROM m41050.read_target_reservations r "
                    "JOIN m40700.ticket_context c ON c.ticket_digest=r.ticket_digest WHERE c.request_nonce=%s",
                    (request_nonce,)).fetchone() == (1,)
            assert sorted(item["account_code"] for item in concurrent_responses[0].json()["accounts"]) == [
                "A-CASH", "A-OFFSET"
            ]
            assert sorted(item["account_code"] for item in concurrent_responses[6].json()["accounts"]) == [
                "B-CASH", "B-OFFSET"
            ]
            assert len(target_provider.issued) == len(target_provider.bound) == 18
            print("M41641_TARGET_FIRST_FASTAPI_SIX_READS=6_OF_6_PASS_DISPOSABLE_ONLY")
            print("M41648_CROSS_TENANT_FASTAPI_CONCURRENT_READS=12_OF_12_PASS_DISPOSABLE_ONLY")
            target_provider.unavailable = True
            response = await client.get(read_paths[0], headers=second_headers)
            assert response.status_code == 503 and "M41641" not in response.text
            assert len(target_provider.issued) == len(target_provider.bound) == 18
            async with pool.acquire() as probe:
                assert not probe.is_in_transaction()
                assert not await probe.fetch("SELECT * FROM m41050.current_claims_v4()")
            print("M41641_AUTHORITY_UNAVAILABLE_NO_DOWNGRADE_POOL_CLEAN=PASS_DISPOSABLE_ONLY")
        finally:
            setattr(app.state, gateway.PROVIDER_STATE_ATTRIBUTE, previous_provider)

        # M42537: candidate independent verifier in actual FastAPI routes.
        # Separate ephemeral key and state; the fixture still controls both.
        from backend.app.m42537_recovery_read_gate import RecoveryReadVerifier
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        recovery_key = Ed25519PrivateKey.generate()
        recovery_mode = ["valid"]
        recovery_calls = []
        async def evidence(payload):
            recovery_calls.append(payload)
            if recovery_mode[0] == "lost":
                raise RuntimeError("fixture authority lost")
            if recovery_mode[0] == "read_denied" and b"|READ|READ_ENTRIES|" in payload:
                return bytes(64)
            if recovery_mode[0] == "replay":
                return recovery_key.sign(recovery_calls[0])
            return recovery_key.sign(payload)

        recovery_provider = TargetFirstFixtureProvider()
        recovery_provider.capability_protocol = gateway.RECOVERY_PROTOCOL
        verifier = RecoveryReadVerifier(
            recovery_key.public_key(), uuid4(), 2, hashlib.sha256(b"fixture-tip").digest(),
            hashlib.sha256(b"fixture-state").digest(), evidence,
        )
        setattr(app.state, gateway.PROVIDER_STATE_ATTRIBUTE, recovery_provider)
        setattr(app.state, gateway.RECOVERY_STATE_ATTRIBUTE, verifier)
        try:
            a, b = await asyncio.gather(
                client.get(read_paths[0], headers=second_headers),
                client.get(tenant_b_paths[0], headers=admin_b_headers),
            )
            assert a.status_code == b.status_code == 200
            assert sorted(item["account_code"] for item in a.json()["accounts"]) == ["A-CASH", "A-OFFSET"]
            assert sorted(item["account_code"] for item in b.json()["accounts"]) == ["B-CASH", "B-OFFSET"]
            assert len(recovery_calls) == 4 and len(set(recovery_calls)) == 4
            assert len(recovery_provider.issued) == len(recovery_provider.bound) == 2
            for mode in ("lost", "replay"):
                recovery_mode[0] = mode
                response = await client.get(read_paths[0], headers=second_headers)
                assert response.status_code == 503
                assert len(recovery_provider.issued) == len(recovery_provider.bound) == 2
            recovery_mode[0] = "read_denied"
            response = await client.get(read_paths[0], headers=second_headers)
            assert response.status_code == 503
            assert len(recovery_provider.issued) == len(recovery_provider.bound) == 3
            recovery_provider.capability_protocol = gateway.TARGET_BOUND_PROTOCOL
            assert (await client.get(read_paths[0], headers=second_headers)).status_code == 503
            recovery_provider.capability_protocol = gateway.RECOVERY_PROTOCOL
            delattr(app.state, gateway.RECOVERY_STATE_ATTRIBUTE)
            assert (await client.get(read_paths[0], headers=second_headers)).status_code == 503
            assert len(recovery_provider.issued) == len(recovery_provider.bound) == 3
            async with pool.acquire() as probe:
                assert not probe.is_in_transaction()
                assert not await probe.fetch("SELECT * FROM m41050.current_claims_v4()")
            print("M42537_RECOVERY_BOUND_FASTAPI_TWO_TENANTS_FAIL_CLOSED=PASS_DISPOSABLE_ONLY")
        finally:
            if hasattr(app.state, gateway.RECOVERY_STATE_ATTRIBUTE):
                delattr(app.state, gateway.RECOVERY_STATE_ATTRIBUTE)
            setattr(app.state, gateway.PROVIDER_STATE_ATTRIBUTE, previous_provider)

        def assert_unissued(request):
            request_nonce = UUID(request["nonce"])
            assert owner.execute("SELECT consumed_at FROM m40700.identity_commitments WHERE nonce=%s",
                                 (request_nonce,)).fetchone() == (None,)
            assert not owner.execute("SELECT 1 FROM m40700.ticket_context WHERE request_nonce=%s",
                                     (request_nonce,)).fetchone()
            assert not owner.execute(
                "SELECT 1 FROM m41050.read_target_reservations r "
                "JOIN m40700.ticket_context c ON c.ticket_digest=r.ticket_digest WHERE c.request_nonce=%s",
                (request_nonce,)).fetchone()

        async with pool.acquire() as dest:
            async with dest.transaction(readonly=True):
                stale = await fresh_commitment(dest)
                generation = stale[0]["generation"]
                assert owner.execute(
                    "UPDATE m40650.sessions SET context_generation=context_generation+1 WHERE id=%s",
                    (second_session_id,)).rowcount == 1
                assert fixture.fixture_context(owner,second_digest)[2] == generation+1
                assert submit(*stale) is None
                assert_unissued(stale[0])
                assert not await dest.fetch("SELECT id FROM public.ledger_accounts")
                print("M41636_STALE_GENERATION_NO_ISSUANCE=PASS_DISPOSABLE_ONLY")

            async with dest.transaction(readonly=True):
                pending = await fresh_commitment(dest)
                issued = await fresh_commitment(dest)
                installed = await fresh_commitment(dest)
                unbound_ticket = submit(*issued)
                active_ticket = submit(*installed)
                assert unbound_ticket and active_ticket and unbound_ticket != active_ticket
                target = issued[2]
                assert target == pending[2] == installed[2]
                unbound_challenge = await gateway._read_target_challenge(dest,unbound_ticket,tenant_a)
                unbound_proof = new_signer.sign(unbound_ticket,tenant_a,*target,challenge=unbound_challenge)
                active_challenge = await gateway._read_target_challenge(dest,active_ticket,tenant_a)
                active_proof = new_signer.sign(active_ticket,tenant_a,*target,challenge=active_challenge)
                active_cap = bind_read(active_ticket,tenant_a,*target,challenge=active_challenge,proof=active_proof)
                assert active_cap
                await gateway.install_session_capability(dest,active_cap)
                assert await dest.fetch("SELECT id FROM public.ledger_accounts")
                assert owner.execute(
                    "UPDATE m40650.sessions SET revoked_at=pg_catalog.clock_timestamp() WHERE id=%s AND revoked_at IS NULL",
                    (second_session_id,)).rowcount == 1
                assert submit(*pending) is None
                assert_unissued(pending[0])
                assert bind_read(unbound_ticket,tenant_a,*target,
                                 challenge=unbound_challenge,proof=unbound_proof) is None
                assert not await dest.fetch("SELECT * FROM m41050.current_claims_v4()")
                assert not await dest.fetch("SELECT id FROM public.ledger_accounts")
                assert not owner.execute(
                    "SELECT 1 FROM m41050.session_caps WHERE request_nonce=%s",
                    (UUID(issued[0]["nonce"]),)).fetchone()
                assert owner.execute(
                    "SELECT revoked_at IS NOT NULL FROM m41050.session_caps WHERE request_nonce=%s",
                    (UUID(installed[0]["nonce"]),)).fetchone() == (True,)
                print("M41636_REVOKED_PENDING_RESERVED_AND_ACTIVE_DENIED=PASS_DISPOSABLE_ONLY")
            assert not dest.is_in_transaction()
            assert not await dest.fetch("SELECT * FROM m41050.current_claims_v4()")
            print("M41636_POST_REVOCATION_POOL_CLEAN=PASS_DISPOSABLE_ONLY")

        # M42533 (reconstructed): explicit recovery fence in the existing
        # quiesced disposable fixture, NOT a restore or a production command.
        # CP26-0061/0062/0063/0066/0257; CTM 13.1/13.4; matrix unchanged.
        # Preserve commitments, ticket context and reservations. Existing
        # session triggers invalidate installed capabilities transactionally.
        # This cannot detect restoration of the fence itself or concurrent
        # creation of new sessions outside this fixture. External custody,
        # stopping ingress, reconciliation and separate reopening remain NO-GO.
        from m41620_identity_commitment_disposable import require_registry

        def recovery_fence():
            require_registry(owner)
            result = owner.execute(
                "UPDATE m40650.sessions "
                "SET revoked_at=pg_catalog.clock_timestamp() "
                "WHERE revoked_at IS NULL"
            )
            require_registry(owner)
            return result.rowcount

        async with pool.acquire() as dest:
            async with dest.transaction(readonly=True):
                identity = await gateway._read_transaction_identity(dest)
                async def prior_b_commitment():
                    nonce = uuid4()
                    seed = hashlib.sha256(
                        ("FRF-M41630-SEED|v1|" + str(nonce)).encode("ascii")
                    ).hexdigest()
                    challenge = await gateway._read_target_challenge(dest, seed, tenant_b)
                    return commitment_for_target(
                        identity, nonce, challenge, session_digest=admin_b_digest,
                        session_id=admin_b_session_id, user_id=admin_b_id,
                        tenant_id=tenant_b,
                    )

                def submit_b(prepared):
                    return submit(*prepared, session_digest=admin_b_digest,
                                  session_id=admin_b_session_id, user_id=admin_b_id)

                pending_b = await prior_b_commitment()
                reserved_b = await prior_b_commitment()
                installed_b = await prior_b_commitment()
                ticket_b = submit_b(reserved_b)
                active_ticket_b = submit_b(installed_b)
                assert ticket_b and active_ticket_b and ticket_b != active_ticket_b
                reserved_challenge_b = await gateway._read_target_challenge(dest,ticket_b,tenant_b)
                reserved_proof_b = new_signer.sign(
                    ticket_b,tenant_b,*identity,challenge=reserved_challenge_b)
                active_challenge_b = await gateway._read_target_challenge(dest,active_ticket_b,tenant_b)
                active_proof_b = new_signer.sign(
                    active_ticket_b,tenant_b,*identity,challenge=active_challenge_b)
                active_cap_b = bind_read(
                    active_ticket_b,tenant_b,*identity,challenge=active_challenge_b,proof=active_proof_b)
                assert active_cap_b
                await gateway.install_session_capability(dest,active_cap_b)
                assert await dest.fetch("SELECT id FROM public.ledger_accounts")

                def history():
                    return (
                        owner.execute(
                            "SELECT nonce,commitment,expiry,consumed_at "
                            "FROM m40700.identity_commitments ORDER BY nonce"
                        ).fetchall(),
                        owner.execute(
                            "SELECT request_nonce FROM m40700.ticket_context ORDER BY request_nonce"
                        ).fetchall(),
                        owner.execute(
                            "SELECT id FROM m40650.sessions ORDER BY id"
                        ).fetchall(),
                        owner.execute(
                            "SELECT count(*) FROM m41050.read_target_reservations"
                        ).fetchone(),
                    )

                before = history()
                pre_fence_digest = m42534_state_digest(owner)
                live_count = owner.execute(
                    "SELECT count(*) FROM m40650.sessions WHERE revoked_at IS NULL"
                ).fetchone()[0]
                assert live_count >= 1
                # Refuse caller-owned transactions; no fence or success marker
                # may be reported from an uncommitted recovery transaction.
                with owner.transaction():
                    try:
                        recovery_fence()
                    except RuntimeError as exc:
                        assert str(exc) == "M42532_REGISTRY_NOT_ATTESTED"
                    else:
                        raise AssertionError("M42533_FENCE_ACCEPTED_OPEN_TRANSACTION")
                assert history() == before
                assert owner.execute(
                    "SELECT count(*) FROM m40650.sessions WHERE revoked_at IS NULL"
                ).fetchone()[0] == live_count
                assert recovery_fence() == live_count
                assert recovery_fence() == 0
                assert owner.execute(
                    "SELECT count(*) FROM m40650.sessions WHERE revoked_at IS NULL"
                ).fetchone() == (0,)
                # Two independent auth connections must both reject the same
                # formerly valid commitment after the fence commits.
                attempts = await asyncio.gather(
                    asyncio.to_thread(submit_b,pending_b),
                    asyncio.to_thread(submit_b,pending_b))
                assert attempts == [None,None]
                assert_unissued(pending_b[0])
                assert bind_read(
                    ticket_b,tenant_b,*identity,challenge=reserved_challenge_b,
                    proof=reserved_proof_b) is None
                assert not await dest.fetch("SELECT * FROM m41050.current_claims_v4()")
                assert not await dest.fetch("SELECT id FROM public.ledger_accounts")
                assert owner.execute(
                    "SELECT revoked_at IS NOT NULL FROM m41050.session_caps WHERE request_nonce=%s",
                    (UUID(installed_b[0]["nonce"]),)).fetchone() == (True,)
                assert history() == before
                print("M42533_RECOVERY_FENCE_IDEMPOTENT_HISTORY_PRESERVED=PASS_DISPOSABLE_ONLY")
                print("M42533_PENDING_RESERVED_ACTIVE_REPLAY_DENIED=PASS_DISPOSABLE_ONLY")
                post_fence_digest = m42534_state_digest(owner)
                assert post_fence_digest == m42534_state_digest(owner)
                exercise_m42534_evidence(pre_fence_digest, post_fence_digest)
                exercise_m42535_witness(pre_fence_digest, post_fence_digest)
                exercise_m42536_journal(pre_fence_digest, post_fence_digest)
                assert post_fence_digest == m42534_state_digest(owner)
            assert not dest.is_in_transaction()
            assert not await dest.fetch("SELECT * FROM m41050.current_claims_v4()")
        print("M42533_RESTORE_NOT_EXECUTED_EXTERNAL_CUSTODY_NOT_ATTESTED=NO_GO")
    finally:
        new_signer.close()
        owner.execute("DELETE FROM m41050.target_verifier_secret")
    print("M41630_REAL_PROVIDER=NOT_INTEGRATED")
    print("M41630_PRODUCTION=BLOCKED")


def main() -> int:
    try:
        dsn = require_disposable()
    except RuntimeError as exc:
        print("M41150_STATUS=BLOCKED_" + type(exc).__name__)
        print("M41150_DATABASE_CONNECTIONS=NONE")
        print("M41150_ORIGINAL_DATABASE=NOT_ACCESSED")
        return 2

    print("M41150_TARGET=POSTGRES18_DISPOSABLE_ONLY")
    asyncio.run(exercise(dsn))
    print("M41150_STATUS=PASS_FASTAPI_RLS_READ_ONLY_DISPOSABLE_ONLY")
    print("M41160_STATUS=PASS_READ_ONLY_DISPOSABLE_ONLY")
    print("M41170_STATUS=PASS_FAIL_CLOSED_DISPOSABLE_ONLY")
    print("M41170_LEGACY_GUC_FALLBACK=REMOVED")
    print("M41170_DATABASE_CONNECTIONS_WITHOUT_PROVIDER=NONE")
    print("M41160_AUTHENTICATION=OVERRIDDEN_SYNTHETIC")
    print("M41160_PROVIDER=CUSTODY_NOT_CONFIGURED")
    print("M41160_ORIGINAL_DATABASE=NOT_ACCESSED")
    print("M41160_MIGRATIONS=NONE")
    print("M41160_SERVICE_RESTARTS=NONE")
    print("M41160_RUNTIME=NOT_RELOADED_OR_ATTESTED")
    print("M41160_PIX_REAL=OFF")
    print("M41160_PAGAMENTOS_REAIS=OFF")
    print("M41160_ATIVACAO_REAL=OFF")
    print("M41160_PRODUCTION=BLOCKED")
    print("M41150_AUTHENTICATION=OVERRIDDEN_SYNTHETIC")
    print("M41150_PROVIDER=CUSTODY_NOT_CONFIGURED")
    print("M41150_ORIGINAL_DATABASE=NOT_ACCESSED")
    print("M41150_MIGRATIONS=NONE")
    print("M41150_SERVICE_RESTARTS=NONE")
    print("M41150_RUNTIME=NOT_RELOADED_OR_ATTESTED")
    print("M41150_PIX_REAL=OFF")
    print("M41150_PAGAMENTOS_REAIS=OFF")
    print("M41150_ATIVACAO_REAL=OFF")
    print("M41150_PRODUCTION=BLOCKED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
