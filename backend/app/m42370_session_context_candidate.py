"""M42370: signed session context candidate. No router or financial authorization."""
from dataclasses import dataclass
import json
from uuid import UUID
from app.m42270_password_recovery_candidate import RecoveryDenied

ROLES=("PRELIMINARY","MASTER","TENANT_ADMIN","TENANT_MEMBER")


@dataclass(frozen=True,slots=True,repr=False)
class SessionIntent:
    actor: UUID
    nonce: UUID
    role: str
    tenant: UUID | None
    grant: UUID | None
    request: UUID | None
    revision: int
    generation: int
    expires: int


def canonical(c):
    if (type(c) is not SessionIntent or type(c.role) is not str or c.role not in ROLES
            or any(type(x) is not UUID or not x.int for x in (c.actor,c.nonce))
            or any(x is not None and (type(x) is not UUID or not x.int)
                   for x in (c.tenant,c.grant,c.request))
            or any(type(x) is not int or not 0<=x<2**63-1 for x in
                   (c.revision,c.generation,c.expires))):
        raise RecoveryDenied("M42370_COMMAND")
    if c.role=="MASTER":
        valid=c.tenant is None and c.grant is None and c.request is None and c.revision==0
    elif c.role=="PRELIMINARY":
        valid=c.tenant is not None and c.request is not None and c.grant is None
    else:
        valid=c.tenant is not None and c.grant is not None and c.request is None
    if not valid:
        raise RecoveryDenied("M42370_SCOPE")
    return json.dumps(dict(version="FR_FINANCE_M42370_V1",purpose="SESSION_POSSESSION",
        actor=str(c.actor),nonce=str(c.nonce),role=c.role,
        tenant=str(c.tenant) if c.tenant is not None else None,
        grant=str(c.grant) if c.grant is not None else None,
        request=str(c.request) if c.request is not None else None,
        revision=c.revision,generation=c.generation,expires=c.expires),
        sort_keys=True,separators=(",",":"),ensure_ascii=True).encode("ascii")


def challenge_request_message(c):
    """Separate the challenge request proof from session possession."""
    return b"FR_FINANCE_M42380_CHALLENGE_REQUEST_V1\x00"+canonical(c)
