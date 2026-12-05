"""M42480 isolated HTTP trust fence. In-process synthetic coordination ONLY."""
from dataclasses import dataclass, replace
from hashlib import sha256
from threading import RLock
from uuid import UUID

from app.m42270_password_recovery_candidate import RecoveryDenied
from app.m42370_session_context_candidate import canonical
from app.m42390_http_session_candidate import gate, exact_hex, ACTIONS
from app.m42400_http_admission_candidate import create_bounded_ci_app
from app.m42430_security_evidence_candidate import Scope, EvidenceDenied, _scope
from app.m42460_trust_journal_candidate import JournaledTrustStore

MAX_BINDINGS = 1024
MAX_STREAMS = 4096
DOMAIN = b"FR_FINANCE_M42480_ADMISSION_V1\x00"


class SyntheticFence:
    """One shared process lock, not a distributed transaction or real lock service.

    All journal writers MUST use this exact fence; raw backend access, other
    processes, and real database writes are not coordinated by this candidate.
    """
    def __init__(self):
        self.lock = RLock()
        self.active = False

    def run(self, callback):
        with self.lock:
            if self.active:
                raise RecoveryDenied("M42480_REENTRANT")
            self.active = True
            try:
                gate()
                return callback()
            finally:
                self.active = False


class FencedBackend:
    """Internal wrapper for the existing M42460 synthetic journal backend."""
    def __init__(self, fence, backend):
        if type(fence) is not SyntheticFence:
            raise EvidenceDenied("M42480_FENCE")
        self.fence, self.backend = fence, backend

    def read(self, scope):
        with self.fence.lock:
            return self.backend.read(scope)

    def compare_and_swap(self, scope, expected, new):
        with self.fence.lock:
            if self.fence.active:
                raise EvidenceDenied("M42480_ADMISSION_ACTIVE")
            return self.backend.compare_and_swap(scope, expected, new)


@dataclass(frozen=True, slots=True, repr=False)
class Pin:
    intent: bytes
    streams: tuple
    bearer: bytes | None = None


def _id(value):
    if type(value) is not UUID or not value.int:
        raise RecoveryDenied("M42480_SCOPE")
    return value


def _intent(c):
    return sha256(DOMAIN + b"INTENT\x00" + canonical(c)).digest()


def _bearer(value):
    exact_hex(value, 64)
    return sha256(DOMAIN + b"BEARER\x00" + value.encode("ascii")).digest()


class TrustAdmission:
    """Wrap existing authenticated callbacks; not an authentication substitute.

    Only synthetic callbacks are supported. They still verify credential
    possession, current role/context, expiry, nonce and replay. Never mount
    this in the real app. A callback failure can consume an attempt; an
    uncertain synthetic outcome never releases credentials. Process restart
    loses pins and denies old sessions; no recovery from client-supplied pins.
    """
    def __init__(self, deployment, fence, stores, preliminary_links, *, issue, redeem, session_action):
        gate()
        self.deployment = _id(deployment)
        if type(fence) is not SyntheticFence or type(stores) is not dict or not 1 <= len(stores) <= MAX_STREAMS:
            raise EvidenceDenied("M42480_CONFIGURATION")
        self.fence = fence
        self.stores = dict(stores)
        for scope, store in self.stores.items():
            _scope(scope)
            if (scope.deployment != deployment or type(store) is not JournaledTrustStore
                    or store._scope != scope or type(store._backend) is not FencedBackend
                    or store._backend.fence is not fence):
                raise EvidenceDenied("M42480_CONFIGURATION")
        self.links = preliminary_links
        self.issue_callback, self.redeem_callback, self.action_callback = issue, redeem, session_action
        self.challenges, self.sessions = {}, {}

    def _scope(self, kind, obj):
        return Scope(self.deployment, kind, _id(obj))

    def _streams(self, c, sid=None):
        canonical(c)
        scopes = [self._scope("identity", c.actor), self._scope("authenticator_state", c.actor)]
        if c.role != "MASTER":
            scopes.append(self._scope("tenant", c.tenant))
            if c.role == "PRELIMINARY":
                # Trusted internal lookup, not caller-provided wire fields.
                links = self.links(c)
                if type(links) is not tuple or len(links) != 2:
                    raise RecoveryDenied("M42480_SCOPE")
                scopes.extend((self._scope("request", c.request), self._scope("document", links[0]),
                               self._scope("initial_credential_challenge", links[1])))
            else:
                # Existing M42370 fixture uses this stream for both tenant roles.
                scopes.append(self._scope("admin_role_grant", c.grant))
        if sid is not None:
            scopes.append(self._scope("session_revocation", sid))
        result = []
        for scope in sorted(scopes, key=_scope):
            store = self.stores.get(scope)
            if store is None:
                raise RecoveryDenied("M42480_MISSING_EVIDENCE")
            record = store.inspect(scope)
            if record.quarantine is not None or record.pending is not None:
                raise RecoveryDenied("M42480_BLOCKED")
            if scope.kind == "session_revocation" and record.state.head.anchor.count != 0:
                raise RecoveryDenied("M42480_REVOKED")
            result.append((scope, store._digest(record)))
        return tuple(result)

    def _guard(self, fn):
        try:
            return self.fence.run(fn)
        except EvidenceDenied:
            # Unavailable or invalid authority never becomes an admission.
            raise RecoveryDenied("M42480_TRUST_DENIED") from None

    def issue(self, c, signature):
        def work():
            if len(self.challenges) >= MAX_BINDINGS:
                raise RecoveryDenied("M42480_CAPACITY")
            before = self._streams(c)
            issued = self.issue_callback(c, signature)
            # Only the server nonce and a reduced expiry may change.
            if (issued.nonce == c.nonce or issued.expires > c.expires
                    or replace(issued, nonce=c.nonce, expires=c.expires) != c):
                raise RecoveryDenied("M42480_ISSUANCE")
            digest = _intent(issued)
            if digest in self.challenges or self._streams(issued) != before:
                raise RecoveryDenied("M42480_CHANGED")
            self.challenges[digest] = Pin(digest, before)
            return issued
        return self._guard(work)

    def redeem(self, c, password, signature):
        def work():
            if len(self.sessions) >= MAX_BINDINGS:
                raise RecoveryDenied("M42480_CAPACITY")
            digest = _intent(c)
            # Consume on attempt, including wrong proof or uncertain callback.
            pin = self.challenges.pop(digest, None)
            if pin is None or self._streams(c) != pin.streams:
                raise RecoveryDenied("M42480_CHANGED")
            sid, bearer = self.redeem_callback(c, password, signature)
            _id(sid)
            if sid in self.sessions or self._streams(c) != pin.streams:
                raise RecoveryDenied("M42480_CHANGED")
            # Session genesis must already be independently available; no
            # bootstrap from client or minting of missing evidence here.
            streams = self._streams(c, sid)
            if tuple(item for item in streams if item[0].kind != "session_revocation") != pin.streams:
                raise RecoveryDenied("M42480_CHANGED")
            self.sessions[sid] = Pin(digest, streams, _bearer(bearer))
            return sid, bearer
        return self._guard(work)

    def session_action(self, c, sid, bearer, nonce, action, signature):
        def work():
            _id(sid)
            _id(nonce)
            pin = self.sessions.get(sid)
            if (action not in ACTIONS or pin is None or pin.intent != _intent(c)
                    or pin.bearer != _bearer(bearer)):
                raise RecoveryDenied("M42480_SESSION")
            if self._streams(c, sid) != pin.streams:
                raise RecoveryDenied("M42480_CHANGED")
            if action == "LOGOUT":
                # Drop local pin even if the underlying logout outcome is uncertain.
                del self.sessions[sid]
            result = self.action_callback(c, sid, bearer, nonce, action, signature)
            if self._streams(c, sid) != pin.streams:
                self.sessions.pop(sid, None)
                raise RecoveryDenied("M42480_CHANGED")
            return result
        return self._guard(work)


def create_trust_ci_app(admission):
    gate()
    if type(admission) is not TrustAdmission:
        raise EvidenceDenied("M42480_CONFIGURATION")
    return create_bounded_ci_app(issue=admission.issue, redeem=admission.redeem,
                                 session_action=admission.session_action)
