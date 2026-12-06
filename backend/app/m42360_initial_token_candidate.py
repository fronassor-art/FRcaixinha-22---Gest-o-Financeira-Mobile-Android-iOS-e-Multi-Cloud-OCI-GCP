"""M42360 signed initial-token command. No token transport or production route."""
from dataclasses import dataclass
import json
from uuid import UUID
from app.m42350_initial_credential_candidate import HEX
from app.m42270_password_recovery_candidate import RecoveryDenied
from app.m42280_recovery_issuance_candidate import verify_proofs

PURPOSES=("MASTER_ISSUER","INDEPENDENT_REVIEW")


@dataclass(frozen=True,slots=True,repr=False)
class TokenCommand:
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
    operation: str


def message(c,purpose):
    if (type(c) is not TokenCommand or purpose not in PURPOSES
            or type(c.operation) is not str or c.operation not in ("ISSUE","REVOKE")
            or any(type(x) is not UUID or not x.int for x in
                   (c.request,c.candidate,c.tenant,c.master,c.reviewer,c.session,c.document,c.challenge))
            or len({c.candidate,c.master,c.reviewer})!=3
            or any(type(x) is not int or not 0<=x<2**63-1 for x in (c.revision,c.expires))
            or any(type(x) is not str or not HEX.fullmatch(x) for x in
                   (c.document_digest,c.recipient_digest,c.approval_hash))):
        raise RecoveryDenied("M42360_COMMAND")
    return json.dumps(dict(version="FR_FINANCE_M42360_V1",scope="PRELIMINARY_IDENTITY_ONLY",
        operation=c.operation,purpose=purpose,request=str(c.request),candidate=str(c.candidate),
        tenant=str(c.tenant),master=str(c.master),reviewer=str(c.reviewer),session=str(c.session),
        document=str(c.document),challenge=str(c.challenge),revision=c.revision,expires=c.expires,
        document_digest=c.document_digest,recipient_digest=c.recipient_digest,
        approval_hash=c.approval_hash),sort_keys=True,separators=(",",":"),ensure_ascii=True).encode("ascii")


def verify(c,keys,signatures,now):
    message(c,PURPOSES[0])
    verify_proofs(c,message,PURPOSES,keys,signatures,now)
