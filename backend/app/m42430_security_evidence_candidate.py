"""M42430: pure offline security-history evidence verifier; no operational gate."""
from dataclasses import dataclass
from hashlib import sha256
from hmac import compare_digest
from uuid import UUID

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

MAX_EVENTS=4096
KINDS=("identity","authenticator_state","tenant","admin_role_grant","request",
       "document","initial_credential_challenge","session_revocation")
DOMAIN=b"FR_FINANCE_M42430_EVIDENCE_V1\x00"


class EvidenceDenied(ValueError):
    """Generic denial; never expose credentials or evidence payloads."""


@dataclass(frozen=True,slots=True,repr=False)
class Scope:
    deployment: UUID
    kind: str
    object_id: UUID


@dataclass(frozen=True,slots=True,repr=False)
class Event:
    sequence: int
    recorded_us: int


@dataclass(frozen=True,slots=True,repr=False)
class Anchor:
    scope: Scope
    count: int
    root: bytes


@dataclass(frozen=True,slots=True,repr=False)
class SignedAnchor:
    anchor: Anchor
    signature: bytes


def _u64(value):
    if type(value) is not int or not 0<=value<2**63:
        raise EvidenceDenied("M42430_INVALID")
    return value.to_bytes(8,"big")


def _scope(scope):
    if (type(scope) is not Scope or type(scope.deployment) is not UUID
            or not scope.deployment.int or type(scope.object_id) is not UUID
            or not scope.object_id.int or type(scope.kind) is not str
            or scope.kind not in KINDS):
        raise EvidenceDenied("M42430_INVALID")
    return scope.deployment.bytes+bytes((KINDS.index(scope.kind),))+scope.object_id.bytes


def _count(scope,count):
    if type(count) is not int or not 0<=count<=MAX_EVENTS:
        raise EvidenceDenied("M42430_INVALID")
    if scope.kind=="session_revocation" and count>1:
        raise EvidenceDenied("M42430_INVALID")
    return _u64(count)


def roots(scope,events):
    """Return ordered prefix roots including empty genesis, bounded by MAX_EVENTS."""
    scope_bytes=_scope(scope)
    if type(events) is not tuple:
        raise EvidenceDenied("M42430_INVALID")
    _count(scope,len(events))
    result=[sha256(DOMAIN+b"GENESIS\x00"+scope_bytes).digest()]
    for i,event in enumerate(events,1):
        if type(event) is not Event or type(event.sequence) is not int or event.sequence!=i:
            raise EvidenceDenied("M42430_INVALID")
        result.append(sha256(DOMAIN+b"EVENT\x00"+scope_bytes+result[-1]
                             +_u64(event.sequence)+_u64(event.recorded_us)).digest())
    return tuple(result)


def snapshot(scope,events):
    """Build unsigned evidence for a caller-controlled independent signer."""
    chain=roots(scope,events)
    return Anchor(scope,len(events),chain[-1])


def anchor_message(anchor):
    if type(anchor) is not Anchor:
        raise EvidenceDenied("M42430_INVALID")
    scope_bytes=_scope(anchor.scope)
    if type(anchor.root) is not bytes or len(anchor.root)!=32:
        raise EvidenceDenied("M42430_INVALID")
    return DOMAIN+b"ANCHOR\x00"+scope_bytes+_count(anchor.scope,anchor.count)+anchor.root


def _verified(scope,signed,public_key):
    if (type(signed) is not SignedAnchor or type(signed.signature) is not bytes
            or len(signed.signature)!=64 or type(public_key) is not bytes
            or len(public_key)!=32):
        raise EvidenceDenied("M42430_INVALID")
    message=anchor_message(signed.anchor)
    if signed.anchor.scope!=scope:
        raise EvidenceDenied("M42430_SCOPE")
    try:
        Ed25519PublicKey.from_public_bytes(public_key).verify(signed.signature,message)
    except (InvalidSignature,ValueError):
        raise EvidenceDenied("M42430_SIGNATURE") from None
    return signed.anchor


def verify_continuity(scope,events,previous,current,public_key):
    """Verify both externally signed anchors and exact current history.

    The caller must independently pin deployment, public key and expected anchors.
    This does not obtain freshness, custody, or authorize any application action.
    """
    _scope(scope)
    old=_verified(scope,previous,public_key)
    new=_verified(scope,current,public_key)
    if old.count>new.count:
        raise EvidenceDenied("M42430_ROLLBACK")
    chain=roots(scope,events)
    if new.count!=len(events):
        raise EvidenceDenied("M42430_LENGTH")
    if not compare_digest(old.root,chain[old.count]):
        raise EvidenceDenied("M42430_PREFIX")
    if not compare_digest(new.root,chain[-1]):
        raise EvidenceDenied("M42430_ROOT")
    return new
