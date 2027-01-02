"""M42280: proof-only initial recovery-key enrollment and reset issuance.
No router, network, database connection, identity grant or production policy.
"""
from dataclasses import dataclass
import json
from uuid import UUID
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from app.m42270_password_recovery_candidate import Reset, payload, RecoveryDenied


@dataclass(frozen=True, slots=True, repr=False)
class Enrollment:
    actor: UUID
    reviewer: UUID
    session: UUID
    challenge: UUID
    expires: int
    recovery: bytes


def enrollment_message(c, purpose):
    if (type(c) is not Enrollment or purpose not in ("POSSESSION","NEW_RECOVERY","REVIEW")
            or any(type(x) is not UUID or not x.int for x in
                   (c.actor,c.reviewer,c.session,c.challenge))
            or c.actor == c.reviewer
            or type(c.expires) is not int or not 0 <= c.expires < 2**63-1
            or type(c.recovery) is not bytes or len(c.recovery)!=32):
        raise RecoveryDenied("M42280_ENROLLMENT")
    return json.dumps(dict(version="FR_FINANCE_M42280_V1",role="MASTER",
        operation="INITIAL_RECOVERY_ENROLLMENT",purpose=purpose,
        actor=str(c.actor),reviewer=str(c.reviewer),session=str(c.session),
        challenge=str(c.challenge),expires=c.expires,recovery=c.recovery.hex()),
        sort_keys=True,separators=(",",":"),ensure_ascii=True).encode("ascii")


def issuance_message(c, purpose):
    if type(c) is not Reset or purpose not in ("POSSESSION","RECOVERY","NEW_RECOVERY","REVIEW"):
        raise RecoveryDenied("M42280_ISSUANCE")
    return b"FR_FINANCE_M42280_ISSUE_RESET_V1|" + payload(c,purpose)


def verify_proofs(c, message, purposes, keys, signatures, now):
    if (type(now) is not int or not 0 <= now < c.expires <= now+120
            or type(keys) is not tuple or type(signatures) is not tuple
            or len(keys)!=len(purposes) or len(signatures)!=len(purposes)
            or any(type(k) is not bytes or len(k)!=32 for k in keys)
            or len(set(keys))!=len(keys)
            or any(type(sig) is not bytes or len(sig)!=64 for sig in signatures)):
        raise RecoveryDenied("M42280_PROOF")
    try:
        for p,k,s in zip(purposes,keys,signatures):
            Ed25519PublicKey.from_public_bytes(k).verify(s,message(c,p))
    except (InvalidSignature,ValueError):
        raise RecoveryDenied("M42280_SIGNATURE") from None
