"""M42300 proof-only Admin recovery enrollment. No runtime or grant issuance."""
from dataclasses import dataclass
import json
from uuid import UUID
from app.m42270_password_recovery_candidate import RecoveryDenied

PURPOSES=("POSSESSION","NEW_RECOVERY","REVIEW")

@dataclass(frozen=True,slots=True,repr=False)
class AdminEnrollment:
    actor: UUID
    tenant: UUID
    grant: UUID
    reviewer: UUID
    session: UUID
    challenge: UUID
    grant_version: int
    expires: int
    recovery: bytes


def message(c,purpose):
    if (type(c) is not AdminEnrollment or purpose not in PURPOSES
            or any(type(x) is not UUID or not x.int for x in
                   (c.actor,c.tenant,c.grant,c.reviewer,c.session,c.challenge))
            or c.actor==c.reviewer
            or any(type(x) is not int or not 0<=x<2**63-1 for x in
                   (c.grant_version,c.expires))
            or type(c.recovery) is not bytes or len(c.recovery)!=32):
        raise RecoveryDenied("M42300_COMMAND")
    return json.dumps(dict(version="FR_FINANCE_M42300_V1",operation="ADMIN_RECOVERY_ENROLLMENT",
        role="TENANT_ADMIN",purpose=purpose,actor=str(c.actor),tenant=str(c.tenant),
        grant=str(c.grant),reviewer=str(c.reviewer),session=str(c.session),
        challenge=str(c.challenge),grant_version=c.grant_version,expires=c.expires,
        recovery=c.recovery.hex()),sort_keys=True,separators=(",",":"),ensure_ascii=True).encode("ascii")
