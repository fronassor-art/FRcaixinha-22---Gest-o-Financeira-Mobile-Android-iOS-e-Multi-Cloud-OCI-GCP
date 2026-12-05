"""M42270: proof-only password reset and recovery-key renewal candidate.
No router, issuance, storage, operational authority or external communication.
All expected context and keys must originate in locked authoritative records.
"""
from dataclasses import dataclass
from hashlib import sha256
import json
import re
from uuid import UUID

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey


class RecoveryDenied(ValueError):
    pass


@dataclass(frozen=True, slots=True, repr=False)
class Reset:
    actor: UUID
    reviewer: UUID
    challenge: UUID
    generation: int
    expires: int
    password_digest: str
    new_recovery: bytes


PURPOSES = ("POSSESSION", "RECOVERY", "NEW_RECOVERY", "REVIEW")


def payload(c, purpose):
    if (type(c) is not Reset or purpose not in PURPOSES
            or any(type(v) is not UUID or not v.int for v in
                   (c.actor, c.reviewer, c.challenge))
            or c.actor == c.reviewer
            or any(type(v) is not int or not 0 <= v < 2**63-1
                   for v in (c.generation, c.expires))
            or type(c.password_digest) is not str
            or not re.fullmatch(r"[0-9a-f]{64}", c.password_digest)
            or type(c.new_recovery) is not bytes or len(c.new_recovery) != 32):
        raise RecoveryDenied("M42270_COMMAND")
    return json.dumps(dict(version="FR_FINANCE_M42270_V1",
        operation="RESET_PASSWORD_AND_RENEW_RECOVERY", role="MASTER",
        purpose=purpose, actor=str(c.actor), reviewer=str(c.reviewer),
        challenge=str(c.challenge), generation=c.generation, expires=c.expires,
        password_digest=c.password_digest, new_recovery=c.new_recovery.hex()),
        sort_keys=True, separators=(",",":"), ensure_ascii=True).encode("ascii")


def verify_one(c, purpose, key, signature):
    data = payload(c, purpose)
    if (type(key) is not bytes or len(key) != 32
            or type(signature) is not bytes or len(signature) != 64):
        raise RecoveryDenied("M42270_SIGNATURE")
    try:
        Ed25519PublicKey.from_public_bytes(key).verify(signature, data)
    except (InvalidSignature, ValueError):
        raise RecoveryDenied("M42270_SIGNATURE") from None


def verify_reset(c, *, expected, current, recovery, reviewer, signatures, now):
    if (payload(c, "POSSESSION") != payload(expected, "POSSESSION")
            or type(now) is not int or not 0 <= now < c.expires <= now+120
            or any(type(k) is not bytes or len(k)!=32 for k in
                   (current,recovery,reviewer,c.new_recovery))
            or len({current,recovery,reviewer,c.new_recovery}) != 4
            or type(signatures) is not tuple or len(signatures)!=4):
        raise RecoveryDenied("M42270_CONTEXT")
    for purpose,key,signature in zip(PURPOSES,
            (current,recovery,c.new_recovery,reviewer),signatures):
        verify_one(c,purpose,key,signature)
    return "RESET_PROOF_CANDIDATE_ONLY"


def hash_digest(encoded):
    if type(encoded) is not str or not encoded.startswith("$argon2id$"):
        raise RecoveryDenied("M42270_HASH")
    return sha256(encoded.encode("ascii")).hexdigest()
