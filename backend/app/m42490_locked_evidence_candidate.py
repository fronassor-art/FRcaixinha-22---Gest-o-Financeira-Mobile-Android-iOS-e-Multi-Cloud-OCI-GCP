"""M42490 candidate: verify independently pinned journal against locked PG history.

No database connection, credentials, signing keys, router or operational adapter.
Caller MUST hold all authoritative context/session row locks until commit.
External witness is not transactionally coordinated with PostgreSQL here.
"""
from dataclasses import dataclass
from hashlib import sha256
from uuid import UUID

from app.m42390_http_session_candidate import gate, session_proof
from app.m42430_security_evidence_candidate import Scope, EvidenceDenied, _scope, snapshot
from app.m42460_trust_journal_candidate import JournaledTrustStore, _bytes32

DOMAIN = b"FR_FINANCE_M42490_LOCKED_EVIDENCE_V1\x00"


@dataclass(frozen=True, slots=True, repr=False)
class Binding:
    scope: Scope
    digest: bytes


@dataclass(frozen=True, slots=True, repr=False)
class LockedPin:
    deployment: UUID
    session: UUID
    bindings: tuple


def pin_digest(pin):
    if (type(pin) is not LockedPin or type(pin.deployment) is not UUID or not pin.deployment.int
            or type(pin.session) is not UUID or not pin.session.int
            or type(pin.bindings) is not tuple or not 3 <= len(pin.bindings) <= 7):
        raise EvidenceDenied("M42490_PIN")
    encoded = []
    for b in pin.bindings:
        if type(b) is not Binding:
            raise EvidenceDenied("M42490_PIN")
        key = _scope(b.scope)
        if b.scope.deployment != pin.deployment:
            raise EvidenceDenied("M42490_SCOPE")
        encoded.append((key, _bytes32(b.digest)))
    keys = tuple(k for k, _ in encoded)
    if keys != tuple(sorted(set(keys))):
        raise EvidenceDenied("M42490_SCOPE")
    if tuple(b.scope.object_id for b in pin.bindings if b.scope.kind=="session_revocation") != (pin.session,):
        raise EvidenceDenied("M42490_SESSION")
    return sha256(DOMAIN+b"PIN\x00"+pin.deployment.bytes+pin.session.bytes
                  +bytes((len(keys),))+b"".join(k+d for k,d in encoded)).digest()


def receipt_digest(pin, c, sid, bearer, nonce, action, signature):
    if sid != pin.session or type(signature) is not bytes or len(signature) != 64:
        raise EvidenceDenied("M42490_PROOF")
    return sha256(DOMAIN+b"RECEIPT\x00"+pin_digest(pin)
                  +session_proof(c,sid,bearer,nonce,action)+signature).digest()


class LockedEvidence:
    """Trusted fixture registry; only verifies, never updates/pins from HTTP."""
    def __init__(self, stores, pin):
        gate()
        pin_digest(pin)
        if type(stores) is not dict or set(stores) != {b.scope for b in pin.bindings}:
            raise EvidenceDenied("M42490_REGISTRY")
        for scope, store in stores.items():
            if type(store) is not JournaledTrustStore or store._scope != scope:
                raise EvidenceDenied("M42490_REGISTRY")
        self._stores = dict(stores)
        self.pin = pin

    def verify(self, keys, sid, export, *, logout_post=False):
        gate()
        if sid != self.pin.session or type(keys) is not tuple or type(logout_post) is not bool:
            raise EvidenceDenied("M42490_SESSION")
        scopes = tuple(sorted(tuple(Scope(self.pin.deployment,k,o) for k,o in keys)
                              +(Scope(self.pin.deployment,"session_revocation",sid),),key=_scope))
        if scopes != tuple(b.scope for b in self.pin.bindings):
            raise EvidenceDenied("M42490_SCOPE")
        for binding in self.pin.bindings:
            scope = binding.scope
            store = self._stores[scope]
            record = store.inspect(scope)
            if record.pending is not None or record.quarantine is not None:
                raise EvidenceDenied("M42490_BLOCKED")
            if store._digest(record) != binding.digest:
                raise EvidenceDenied("M42490_CHANGED")
            rows = export(scope)
            actual = snapshot(scope,rows)
            expected = record.state.head.anchor
            if scope.kind == "session_revocation":
                if expected.count != 0 or expected != snapshot(scope,()):
                    raise EvidenceDenied("M42490_REVOKED")
                if logout_post:
                    # One new local revocation event is the only permitted
                    # divergence. External publication remains a separate duty.
                    if actual.count != 1:
                        raise EvidenceDenied("M42490_LOGOUT_HISTORY")
                    continue
            if actual != expected:
                raise EvidenceDenied("M42490_HISTORY")
        return pin_digest(self.pin)


class MasterOriginRegistry:
    """M42670 CI registry: register a session origin once, never from HTTP.

    Pins and adapter identities are captured at provisioning. This in-process
    registry is not durable independent storage or a boundary against code
    execution in the same process. The SQL receipt and fresh witness must
    still be checked by the trusted executor under its transaction locks.
    """
    def __init__(self):
        from threading import RLock
        gate()
        self._lock = RLock()
        self._entries = {}
        self._publications = {}

    @staticmethod
    def _capture(evidence):
        if type(evidence) is not LockedEvidence:
            raise EvidenceDenied("M42670_REGISTRY_TYPE")
        digest = pin_digest(evidence.pin)
        if set(evidence._stores) != {b.scope for b in evidence.pin.bindings}:
            raise EvidenceDenied("M42670_REGISTRY_SCOPE")
        adapters = []
        for binding in evidence.pin.bindings:
            store = evidence._stores[binding.scope]
            if type(store) is not JournaledTrustStore or store._scope != binding.scope:
                raise EvidenceDenied("M42670_REGISTRY_STORE")
            adapters.append((binding.scope, id(store), store._genesis,
                             id(store._backend), id(store._witness),
                             store._witness_key, id(store._clock)))
        return digest, tuple(adapters)

    def __setitem__(self, session, evidence):
        gate()
        captured = self._capture(evidence)
        if type(session) is not UUID or session != evidence.pin.session:
            raise EvidenceDenied("M42670_REGISTRY_SESSION")
        with self._lock:
            if session in self._entries:
                raise EvidenceDenied("M42670_REGISTRY_ALREADY_PINNED")
            self._entries[session] = (evidence, captured)

    def get(self, session):
        gate()
        with self._lock:
            entry = self._entries.get(session)
            if entry is None:
                return None
            evidence, captured = entry
            if self._capture(evidence) != captured:
                raise EvidenceDenied("M42670_REGISTRY_CHANGED")
            return evidence


    def retain_publication(self, session, plan, events):
        """Trusted CI provisioning only; never invoked by an HTTP request.

        Retain the exact independently signed plan, not merely a SQL digest.
        The caller must first persist the plan against the committed outbox.
        Re-registration is idempotent only for the identical plan.
        """
        from app.m42510_publication_candidate import plan_digest
        gate()
        with self._lock:
            evidence = self.get(session)
            if evidence is None:
                raise EvidenceDenied("M42680_ORIGIN_REQUIRED")
            digest = plan_digest(evidence, plan, events)
            previous = self._publications.get(session)
            if previous is not None and previous != (plan, digest):
                raise EvidenceDenied("M42680_PLAN_CONFLICT")
            if previous is None:
                self._publications[session] = (plan, digest)
            return digest

    def publication(self, session):
        gate()
        with self._lock:
            if self.get(session) is None:
                raise EvidenceDenied("M42680_ORIGIN_REQUIRED")
            return self._publications.get(session)
