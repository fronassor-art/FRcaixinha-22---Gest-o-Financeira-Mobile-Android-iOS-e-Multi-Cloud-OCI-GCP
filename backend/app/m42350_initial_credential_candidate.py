"""M42350: initial credential proof candidate, no network or production route."""
from dataclasses import dataclass
import json
import re
from uuid import UUID
from app.m42270_password_recovery_candidate import RecoveryDenied
from app.m42280_recovery_issuance_candidate import verify_proofs

PURPOSES=("MASTER_AUTHORITY","INDEPENDENT_REVIEW","NEW_POSSESSION","NEW_RECOVERY")
HEX=re.compile(r"[0-9a-f]{64}\Z")


@dataclass(frozen=True,slots=True,repr=False)
class InitialCredential:
    request: UUID
    candidate: UUID
    tenant: UUID
    master: UUID
    reviewer: UUID
    session: UUID
    document: UUID
    challenge: UUID
    revision: int
    expires: int
    document_digest: str
    recipient_digest: str
    approval_hash: str
    token_digest: str
    password_digest: str
    primary: bytes
    recovery: bytes


def message(c,purpose):
    if (type(c) is not InitialCredential or purpose not in PURPOSES
            or any(type(v) is not UUID or not v.int for v in
                   (c.request,c.candidate,c.tenant,c.master,c.reviewer,c.session,c.document,c.challenge))
            or len({c.candidate,c.master,c.reviewer})!=3
            or any(type(v) is not int or not 0<=v<2**63-1 for v in (c.revision,c.expires))
            or any(type(v) is not str or not HEX.fullmatch(v) for v in
                   (c.document_digest,c.recipient_digest,c.approval_hash,c.token_digest,c.password_digest))
            or any(type(k) is not bytes or len(k)!=32 for k in (c.primary,c.recovery))
            or c.primary==c.recovery):
        raise RecoveryDenied("M42350_COMMAND")
    return json.dumps(dict(version="FR_FINANCE_M42350_V1",operation="INITIAL_CREDENTIAL",
        scope="PRELIMINARY_IDENTITY_ONLY",purpose=purpose,request=str(c.request),
        candidate=str(c.candidate),tenant=str(c.tenant),master=str(c.master),
        reviewer=str(c.reviewer),session=str(c.session),document=str(c.document),
        challenge=str(c.challenge),revision=c.revision,expires=c.expires,
        document_digest=c.document_digest,recipient_digest=c.recipient_digest,
        approval_hash=c.approval_hash,token_digest=c.token_digest,
        password_digest=c.password_digest,primary=c.primary.hex(),recovery=c.recovery.hex()),
        sort_keys=True,separators=(",",":"),ensure_ascii=True).encode("ascii")


def verify(c,expected,master_key,reviewer_key,signatures,now):
    message(c,PURPOSES[0])
    if type(expected) is not InitialCredential or c!=expected:
        raise RecoveryDenied("M42350_CONTEXT")
    verify_proofs(c,message,PURPOSES,(master_key,reviewer_key,c.primary,c.recovery),signatures,now)
