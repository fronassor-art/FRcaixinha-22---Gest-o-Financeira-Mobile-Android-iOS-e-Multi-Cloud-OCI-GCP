"""M42500: CI-only issuance binding and committed revocation evidence verification.

No keys, database connection, network, signer, operational endpoint or recovery
of plaintext bearer. An independent registry must preallocate session genesis.
"""
from hashlib import sha256
from uuid import UUID

from app.m42390_http_session_candidate import gate
from app.m42370_session_context_candidate import canonical
from app.m42430_security_evidence_candidate import EvidenceDenied, Scope, snapshot
from app.m42490_locked_evidence_candidate import LockedEvidence, pin_digest
from app.m42460_trust_journal_candidate import JournaledTrustStore, _bytes32

DOMAIN = b"FR_FINANCE_M42500_V1\x00"


def issuance_digest(evidence,c):
    gate()
    if type(evidence) is not LockedEvidence:
        raise EvidenceDenied("M42500_EVIDENCE")
    return sha256(DOMAIN+b"ISSUE\x00"+pin_digest(evidence.pin)+canonical(c)).digest()


def verify_publication(store, scope, events, original_digest):
    """Observe latest independently witnessed terminal revocation state.

    Acknowledgment is evidence, not an authorization or a publisher. It cannot
    prove atomicity of external publication and local commit. Caller must read
    the committed local revocation event, never an uncommitted transaction.
    """
    gate()
    if (type(store) is not JournaledTrustStore or type(scope) is not Scope
            or scope.kind!="session_revocation" or store._scope!=scope):
        raise EvidenceDenied("M42500_SCOPE")
    _bytes32(original_digest)
    if type(events) is not tuple or len(events)!=1:
        raise EvidenceDenied("M42500_EVENT")
    record=store.inspect(scope)
    digest=store._digest(record)
    if record.pending is not None or record.quarantine is not None:
        raise EvidenceDenied("M42500_BLOCKED")
    if digest==original_digest or record.state.head.anchor!=snapshot(scope,events):
        raise EvidenceDenied("M42500_PUBLICATION")
    # Pin must be a prior independently verified journal digest; prove state
    # continuity using the original signed empty anchor and M42450 separately.
    return sha256(DOMAIN+b"ACK\x00"+scope.deployment.bytes+scope.object_id.bytes
                  +original_digest+digest+record.state.head.anchor.root).digest()
