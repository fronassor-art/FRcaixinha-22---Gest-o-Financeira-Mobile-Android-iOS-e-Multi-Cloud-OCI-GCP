"""M42510: exact pinned journal prefix and publication reconciliation, CI only.

No signer, operational publisher, storage adapter or automatic retry.
The independent original journal and signed candidate must be retained by
a trusted caller. A SQL plan digest is not a substitute for that evidence.
"""
from dataclasses import dataclass, replace
from hashlib import sha256

from app.m42390_http_session_candidate import gate
from app.m42430_security_evidence_candidate import EvidenceDenied, Scope, SignedAnchor, _scope, verify_continuity, snapshot
from app.m42450_trust_state_candidate import state_digest
from app.m42460_trust_journal_candidate import Journal, JournaledTrustStore
from app.m42490_locked_evidence_candidate import LockedEvidence, pin_digest

DOMAIN = b"FR_FINANCE_M42510_V1\x00"


@dataclass(frozen=True, slots=True, repr=False)
class PublicationPlan:
    original: Journal
    candidate: SignedAnchor


def _validated(evidence, plan, events):
    gate()
    if type(evidence) is not LockedEvidence or type(plan) is not PublicationPlan:
        raise EvidenceDenied("M42510_PLAN")
    pin = pin_digest(evidence.pin)
    binding = next(b for b in evidence.pin.bindings if b.scope.kind == "session_revocation")
    scope = binding.scope
    store = evidence._stores[scope]
    if type(store) is not JournaledTrustStore or store._scope != scope:
        raise EvidenceDenied("M42510_REGISTRY")
    old = plan.original
    if (type(old) is not Journal or old.pending is not None or old.quarantine is not None
            or store._digest(old) != binding.digest
            or old.state.head.anchor != snapshot(scope,())):
        raise EvidenceDenied("M42510_ORIGIN")
    if type(events) is not tuple or len(events) != 1:
        raise EvidenceDenied("M42510_EVENT")
    # No rotation or repinning inside this publication operation. Historical
    # signature and exact one-event extension are independently checked.
    verify_continuity(scope,events,old.state.head,plan.candidate,old.state.anchor_key)
    candidate = replace(old.state,revision=old.state.revision+1,head=plan.candidate)
    before, after = state_digest(old.state), state_digest(candidate)
    digest = sha256(DOMAIN+b"PLAN\x00"+_scope(scope)+pin+binding.digest+before+after).digest()
    return store,scope,old,candidate,digest


def plan_digest(evidence,plan,events):
    return _validated(evidence,plan,events)[4]


def prepare(evidence,plan,events):
    store,scope,old,_,digest = _validated(evidence,plan,events)
    if store._digest(store.inspect(scope)) != store._digest(old):
        raise EvidenceDenied("M42510_CHANGED_BEFORE_PLAN")
    return digest


def observe(evidence,plan,events):
    """Return (status, evidence digest or None); never modify either authority.

    A fresh witnessed current record must include the entire pinned receipt
    prefix and exactly the intended committed transition. An aborted attempt
    is not permission to retry. Unrelated transitions require manual review.
    """
    store,scope,old,candidate,digest = _validated(evidence,plan,events)
    current = store.inspect(scope)
    if current.quarantine is not None:
        raise EvidenceDenied("M42510_QUARANTINED")
    n = len(old.receipts)
    if current.receipts[:n] != old.receipts:
        raise EvidenceDenied("M42510_PREFIX")
    before,after = state_digest(old.state),state_digest(candidate)
    suffix = current.receipts[n:]
    if any(r.expected != before or r.intended != after for r in suffix):
        raise EvidenceDenied("M42510_DIVERGENT_RECEIPT")
    committed = tuple(r for r in suffix if r.committed)
    if current.pending is not None:
        if (committed or state_digest(current.state)!=before
                or current.pending.expected!=before
                or state_digest(current.pending.candidate)!=after):
            raise EvidenceDenied("M42510_DIVERGENT_PENDING")
        return "PENDING_RECONCILIATION",None
    if not committed:
        if state_digest(current.state)!=before:
            raise EvidenceDenied("M42510_STATE")
        return ("ABORTED_EVIDENCE_ONLY" if suffix else "UNKNOWN"),None
    if len(committed)!=1 or suffix[-1]!=committed[0] or state_digest(current.state)!=after:
        raise EvidenceDenied("M42510_STATE")
    # Stable for repeated reads of the same exact witnessed journal.
    proof=sha256(DOMAIN+b"ACK\x00"+digest+committed[0].operation+store._digest(current)).digest()
    return "COMMITTED_EVIDENCE_ONLY",proof


def verify_published_history(evidence, plan, events, *, keys, session, export,
                             retained_digest, persisted_plan, persisted_receipt):
    """M42680: historical read evidence only, never live session authority.

    Keep the original identity/authenticator pins unchanged. Only the
    session-revocation scope may advance, through the exact committed M42510
    transition and a matching persisted acknowledgement. A fresh witnessed
    journal is mandatory even if a local receipt already exists.
    """
    gate()
    if (type(evidence) is not LockedEvidence or session != evidence.pin.session
            or type(keys) is not tuple):
        raise EvidenceDenied("M42680_SCOPE")
    pin_digest(evidence.pin)
    expected = tuple(sorted(tuple(Scope(evidence.pin.deployment,k,o) for k,o in keys)
                            +(Scope(evidence.pin.deployment,"session_revocation",session),),key=_scope))
    if expected != tuple(b.scope for b in evidence.pin.bindings):
        raise EvidenceDenied("M42680_SCOPE")
    if (type(retained_digest) is not bytes or len(retained_digest)!=32
            or persisted_plan != retained_digest
            or type(persisted_receipt) is not bytes or len(persisted_receipt)!=32
            or plan_digest(evidence,plan,events)!=retained_digest):
        raise EvidenceDenied("M42680_PLAN_RECEIPT")
    for binding in evidence.pin.bindings:
        scope = binding.scope
        if scope.kind == "session_revocation":
            if export(scope) != events:
                raise EvidenceDenied("M42680_EVENT")
            continue
        store = evidence._stores[scope]
        record = store.inspect(scope)
        if (record.pending is not None or record.quarantine is not None
                or store._digest(record)!=binding.digest
                or record.state.head.anchor!=snapshot(scope,export(scope))):
            raise EvidenceDenied("M42680_HISTORY")
    status, proof = observe(evidence,plan,events)
    if status != "COMMITTED_EVIDENCE_ONLY" or proof != persisted_receipt:
        raise EvidenceDenied("M42680_PUBLICATION_NOT_PROVEN")
    return "HISTORICAL_EVIDENCE_ONLY"
