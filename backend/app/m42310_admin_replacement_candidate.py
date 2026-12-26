"""M42310: Admin primary authenticator replacement proof candidate; no runtime binding."""
from dataclasses import dataclass
import json
from uuid import UUID
from app.m42270_password_recovery_candidate import RecoveryDenied
from app.m42280_recovery_issuance_candidate import verify_proofs

PURPOSES=("AUTHORITY","NEW_POSSESSION","REVIEW")

@dataclass(frozen=True,slots=True,repr=False)
class AdminReplacement:
    actor: UUID
    tenant: UUID
    grant: UUID
    reviewer: UUID
    challenge: UUID
    grant_version: int
    generation: int
    expires: int
    operation: str
    old_key: bytes
    new_key: bytes


def message(c,phase,purpose):
    if (type(c) is not AdminReplacement or phase not in ("ISSUE","EXECUTE")
            or purpose not in PURPOSES or c.operation not in ("ROTATE","RECOVER")
            or any(type(x) is not UUID or not x.int for x in
                   (c.actor,c.tenant,c.grant,c.reviewer,c.challenge))
            or c.actor==c.reviewer
            or any(type(x) is not int or not 0<=x<2**63-1 for x in
                   (c.grant_version,c.generation,c.expires))
            or any(type(k) is not bytes or len(k)!=32 for k in (c.old_key,c.new_key))
            or c.old_key==c.new_key):
        raise RecoveryDenied("M42310_COMMAND")
    return json.dumps(dict(version="FR_FINANCE_M42310_V1",role="TENANT_ADMIN",
        operation=c.operation,phase=phase,purpose=purpose,actor=str(c.actor),
        tenant=str(c.tenant),grant=str(c.grant),reviewer=str(c.reviewer),
        challenge=str(c.challenge),grant_version=c.grant_version,generation=c.generation,
        expires=c.expires,old_key=c.old_key.hex(),new_key=c.new_key.hex()),
        sort_keys=True,separators=(",",":"),ensure_ascii=True).encode("ascii")


def authority(c,primary,recovery,reviewer):
    if (c.old_key!=primary or len({primary,recovery,reviewer,c.new_key})!=4
            or any(type(k) is not bytes or len(k)!=32 for k in (primary,recovery,reviewer,c.new_key))):
        raise RecoveryDenied("M42310_KEYS")
    return primary if c.operation=="ROTATE" else recovery


def verify(c,phase,primary,recovery,reviewer,proofs,now):
    key=authority(c,primary,recovery,reviewer)
    verify_proofs(c,lambda x,p:message(x,phase,p),PURPOSES,(key,c.new_key,reviewer),proofs,now)
