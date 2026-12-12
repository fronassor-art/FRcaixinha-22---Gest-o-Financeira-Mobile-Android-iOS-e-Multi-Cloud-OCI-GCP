"""M42260 candidate: domain-separated proof of authenticator replacement.

No runtime binding, credential issuance, key custody, network or database access.
The caller MUST obtain current keys and command context from authoritative
locked records, not client input. Proof verification alone grants no operation.
"""
from dataclasses import dataclass
import json
from uuid import UUID

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey


class LifecycleProofDenied(ValueError):
    pass


@dataclass(frozen=True, slots=True, repr=False)
class Replacement:
    actor: UUID
    reviewer: UUID
    challenge: UUID
    generation: int
    expires: int
    operation: str
    old_key: bytes
    new_key: bytes


def canonical(c, purpose):
    if (type(c) is not Replacement
            or purpose not in ("CURRENT_OR_RECOVERY", "NEW_POSSESSION", "INDEPENDENT_REVIEW")
            or c.operation not in ("ROTATE", "RECOVER_AUTHENTICATOR")
            or any(type(x) is not UUID or not x.int for x in (c.actor,c.reviewer,c.challenge))
            or c.actor == c.reviewer
            or any(type(x) is not int or not 0 <= x < 2**63-1 for x in (c.generation,c.expires))
            or any(type(k) is not bytes or len(k)!=32 for k in (c.old_key,c.new_key))
            or c.old_key == c.new_key):
        raise LifecycleProofDenied("M42260_COMMAND")
    return json.dumps(dict(version="FR_FINANCE_M42260_V1",purpose=purpose,
        role="MASTER",actor=str(c.actor),reviewer=str(c.reviewer),
        challenge=str(c.challenge),generation=c.generation,expires=c.expires,
        operation=c.operation,old_key=c.old_key.hex(),new_key=c.new_key.hex()),
        sort_keys=True,separators=(",",":"),ensure_ascii=True).encode("ascii")


def verify_replacement(c, *, expected, current_or_recovery_key, reviewer_key,
                       authority_signature, new_signature, reviewer_signature, now):
    """Return a proof-only result, never a session or operational permission."""
    a=canonical(c,"CURRENT_OR_RECOVERY")
    b=canonical(c,"NEW_POSSESSION")
    d=canonical(c,"INDEPENDENT_REVIEW")
    if (canonical(expected,"CURRENT_OR_RECOVERY")!=a
            or type(now) is not int or not 0<=now<c.expires<=now+120
            or any(type(k) is not bytes or len(k)!=32
                   for k in (current_or_recovery_key,reviewer_key))
            or len({current_or_recovery_key,c.new_key,reviewer_key})!=3
            or (c.operation=="ROTATE" and current_or_recovery_key!=c.old_key)
            or (c.operation=="RECOVER_AUTHENTICATOR" and current_or_recovery_key==c.old_key)
            or any(type(sig) is not bytes or len(sig)!=64
                   for sig in (authority_signature,new_signature,reviewer_signature))):
        raise LifecycleProofDenied("M42260_PROOF")
    try:
        for key,signature,payload in ((current_or_recovery_key,authority_signature,a),
                                      (c.new_key,new_signature,b),(reviewer_key,reviewer_signature,d)):
            Ed25519PublicKey.from_public_bytes(key).verify(signature,payload)
    except (InvalidSignature,ValueError):
        raise LifecycleProofDenied("M42260_SIGNATURE") from None
    return "REPLACEMENT_PROOF_CANDIDATE_ONLY"
