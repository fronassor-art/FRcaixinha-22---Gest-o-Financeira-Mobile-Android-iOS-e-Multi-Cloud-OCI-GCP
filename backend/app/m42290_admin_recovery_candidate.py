"""M42290 proof-only Admin credential recovery; never a grant or activation."""
from dataclasses import dataclass
import json
import re
from uuid import UUID
from app.m42270_password_recovery_candidate import RecoveryDenied
from app.m42280_recovery_issuance_candidate import verify_proofs

PURPOSES=("POSSESSION","RECOVERY","NEW_RECOVERY","REVIEW")

@dataclass(frozen=True,slots=True,repr=False)
class AdminReset:
    actor: UUID
    tenant: UUID
    grant: UUID
    reviewer: UUID
    challenge: UUID
    grant_version: int
    generation: int
    expires: int
    password_digest: str
    new_recovery: bytes


def message(c,phase,purpose):
    if (type(c) is not AdminReset or phase not in ("ISSUE","EXECUTE")
            or purpose not in PURPOSES
            or any(type(x) is not UUID or not x.int for x in
                   (c.actor,c.tenant,c.grant,c.reviewer,c.challenge))
            or c.actor==c.reviewer
            or any(type(x) is not int or not 0<=x<2**63-1 for x in
                   (c.grant_version,c.generation,c.expires))
            or type(c.password_digest) is not str
            or not re.fullmatch(r"[0-9a-f]{64}",c.password_digest)
            or type(c.new_recovery) is not bytes or len(c.new_recovery)!=32):
        raise RecoveryDenied("M42290_COMMAND")
    return json.dumps(dict(version="FR_FINANCE_M42290_V1",
        operation="IDENTITY_PASSWORD_RESET",role="TENANT_ADMIN",phase=phase,purpose=purpose,
        actor=str(c.actor),tenant=str(c.tenant),grant=str(c.grant),reviewer=str(c.reviewer),
        challenge=str(c.challenge),grant_version=c.grant_version,generation=c.generation,
        expires=c.expires,password_digest=c.password_digest,new_recovery=c.new_recovery.hex()),
        sort_keys=True,separators=(",",":"),ensure_ascii=True).encode("ascii")


def verify(c,phase,keys,signatures,now):
    verify_proofs(c,lambda command,purpose:message(command,phase,purpose),
                  PURPOSES,keys,signatures,now)
