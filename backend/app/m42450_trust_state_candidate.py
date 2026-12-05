"""M42450 trust-state CAS protocol candidate. No operational storage adapter."""
from dataclasses import dataclass,replace
from hashlib import sha256
from threading import Lock
from time import monotonic_ns
from typing import Protocol

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from app.m42430_security_evidence_candidate import Scope,SignedAnchor,EvidenceDenied,_verified
from app.m42440_anchor_freshness_candidate import FreshnessVerifier,anchor_digest

DOMAIN=b"FR_FINANCE_M42450_TRUST_V1\x00"
MAX_KEYS=256


@dataclass(frozen=True,slots=True,repr=False)
class TrustState:
    scope: Scope
    revision: int
    anchor_key: bytes
    witness_key: bytes
    head: SignedAnchor
    used_keys: tuple


class TrustStore(Protocol):
    """Trusted external adapter: linearizable reads and atomic durable CAS.

    Must not be the protected database, or accept caller-controlled replacement
    outside this protocol. Durability, access and anti-rollback are deployment
    requirements; this module does not implement or attest them.
    """
    def read(self,scope:Scope)->TrustState: ...
    def compare_and_swap(self,scope:Scope,expected:bytes,new:TrustState)->bool: ...


def _key(key):
    if type(key) is not bytes or len(key)!=32:
        raise EvidenceDenied("M42450_KEY")
    return key


def state_digest(state):
    if (type(state) is not TrustState or type(state.revision) is not int
            or not 0<=state.revision<2**63 or type(state.used_keys) is not tuple
            or not 2<=len(state.used_keys)<=MAX_KEYS or len(state.used_keys)%2):
        raise EvidenceDenied("M42450_STATE")
    a,w=_key(state.anchor_key),_key(state.witness_key)
    keys=tuple(_key(k) for k in state.used_keys)
    if len(set(keys))!=len(keys) or keys[-2:]!=(a,w):
        raise EvidenceDenied("M42450_KEY_HISTORY")
    _verified(state.scope,state.head,a)
    return sha256(DOMAIN+b"STATE\x00"+state.revision.to_bytes(8,"big")
                  +anchor_digest(state.head)+a+w+len(keys).to_bytes(2,"big")
                  +b"".join(keys)).digest()


def _read(store,scope):
    try:
        state=store.read(scope)
    except Exception:
        raise EvidenceDenied("M42450_STORE_UNAVAILABLE") from None
    state_digest(state)
    if state.scope!=scope:
        raise EvidenceDenied("M42450_SCOPE")
    return state


def _commit(store,old,new):
    expected=state_digest(old)
    state_digest(new)
    try:
        accepted=store.compare_and_swap(old.scope,expected,new)
    except Exception:
        # Commit may have happened; do not report success or retry blindly.
        raise EvidenceDenied("M42450_COMMIT_UNCERTAIN") from None
    if accepted is False:
        raise EvidenceDenied("M42450_CONFLICT")
    if accepted is not True:
        raise EvidenceDenied("M42450_COMMIT_UNCERTAIN")
    observed=_read(store,old.scope)
    if state_digest(observed)!=state_digest(new):
        raise EvidenceDenied("M42450_COMMIT_UNCERTAIN")
    return observed


class Advance:
    """Single challenge tied to a store revision; no automatic retry."""
    def __init__(self,store,scope,*,clock=monotonic_ns):
        self._store=store
        self._old=_read(store,scope)
        self._verifier=FreshnessVerifier(scope,self._old.anchor_key,
            self._old.witness_key,self._old.head,clock=clock)
        self.challenge=self._verifier.begin()
        self._lock=Lock()
        self._used=False

    def accept(self,events,current,witness_signature):
        with self._lock:
            if self._used:
                raise EvidenceDenied("M42450_CONSUMED")
            self._used=True
            self._verifier.accept(self.challenge,events,current,witness_signature)
            new=replace(self._old,revision=self._old.revision+1,head=current)
            return _commit(self._store,self._old,new)


def rotation_message(old,new_anchor_key,new_witness_key,new_head):
    """Binds old state, fresh keys, same history and the next revision."""
    digest=state_digest(old)
    a,w=_key(new_anchor_key),_key(new_witness_key)
    if a==w or a in old.used_keys or w in old.used_keys or len(old.used_keys)+2>MAX_KEYS:
        raise EvidenceDenied("M42450_KEY_REUSE")
    candidate=_verified(old.scope,new_head,a)
    if candidate!=old.head.anchor:
        raise EvidenceDenied("M42450_ROTATION_HEAD")
    return DOMAIN+b"ROTATE\x00"+digest+a+w+anchor_digest(new_head)


def rotate(store,scope,expected,new_anchor_key,new_witness_key,new_head,proofs):
    """Planned rotation only: all four keys prove possession. No emergency bypass."""
    old=_read(store,scope)
    if type(expected) is not bytes or expected!=state_digest(old):
        raise EvidenceDenied("M42450_CONFLICT")
    message=rotation_message(old,new_anchor_key,new_witness_key,new_head)
    keys=(old.anchor_key,old.witness_key,new_anchor_key,new_witness_key)
    if type(proofs) is not tuple or len(proofs)!=4:
        raise EvidenceDenied("M42450_PROOF")
    for key,signature in zip(keys,proofs):
        if type(signature) is not bytes or len(signature)!=64:
            raise EvidenceDenied("M42450_PROOF")
        try:
            Ed25519PublicKey.from_public_bytes(key).verify(signature,message)
        except (InvalidSignature,ValueError):
            raise EvidenceDenied("M42450_PROOF") from None
    new=TrustState(scope,old.revision+1,new_anchor_key,new_witness_key,new_head,
                   old.used_keys+(new_anchor_key,new_witness_key))
    return _commit(store,old,new)
