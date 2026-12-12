"""M42539: shared Master administrative approval evidence core.

Versions the M42240 signed wire format and retains transaction invariants. No routes,
credentials, SQL, grants or activation here. A trusted executor must supply
the locked authoritative row and approved password verifier, charge the
persistent attempt budget, enforce key ownership and commit CAS + audit
atomically. Verification is not itself approval or MFA attestation.
"""
from dataclasses import dataclass
from hashlib import sha256
import hmac
import json
import re
from uuid import UUID

from argon2.exceptions import VerificationError, InvalidHashError
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .admin_onboarding_workflow import EDGES


class ApprovalDenied(ValueError):
    pass


HEX = re.compile(r"[0-9a-f]{64}\Z")

@dataclass(frozen=True, slots=True, repr=False)
class Command:
    request: UUID
    session: UUID
    master: UUID
    reviewer: UUID
    candidate: UUID
    tenant: UUID
    document: UUID
    challenge: UUID
    revision: int
    expires: int
    document_hash: str
    recipient_digest: str
    previous_hash: str
    epochs: tuple[int, ...]
    authenticator_context: tuple[int, ...]


def valid_epochs(values):
    return (type(values) is tuple and len(values)==7
            and all(type(v) is int and 1<=v<2**63 for v in values))


def valid_authenticator_context(values):
    # Two ordered (epoch, generation) pairs: Master then reviewer.
    # (0,0) denotes never enrolled in the disposable experiment ONLY.
    if (type(values) is not tuple or len(values)!=4
            or any(type(v) is not int or not 0<=v<2**63 for v in values)):
        return False
    return all(epoch>0 or generation==0
               for epoch,generation in (values[:2],values[2:]))


def message(c, purpose):
    if type(c) is not Command or purpose not in ("MASTER_POSSESSION","INDEPENDENT_REVIEW"):
        raise ApprovalDenied("M42240_COMMAND")
    ids=(c.request,c.session,c.master,c.reviewer,c.candidate,c.tenant,c.document,c.challenge)
    if (any(type(v) is not UUID or v.int==0 for v in ids)
            or len({c.master,c.reviewer,c.candidate})!=3
            or not valid_epochs(c.epochs)
            or not valid_authenticator_context(c.authenticator_context)
            or any(type(v) is not int or not 0<=v<2**63-1 for v in (c.revision,c.expires))
            or any(type(v) is not str or not HEX.fullmatch(v)
                   for v in (c.document_hash,c.recipient_digest,c.previous_hash))):
        raise ApprovalDenied("M42240_COMMAND")
    return json.dumps({
        "version":"FR_FINANCE_M42240_V3","purpose":purpose,
        "operation":"ADMIN_ONBOARDING_APPROVAL",
        "from":"MASTER_REVIEW","to":"APPROVED","target_role":"TENANT_ADMIN",
        "request":str(c.request),"session":str(c.session),"master":str(c.master),
        "reviewer":str(c.reviewer),"candidate":str(c.candidate),"tenant":str(c.tenant),
        "document":str(c.document),"challenge":str(c.challenge),
        "revision":c.revision,"expires":c.expires,
        "document_hash":c.document_hash,"recipient_digest":c.recipient_digest,
        "previous_hash":c.previous_hash,
        "epochs":c.epochs,
        "authenticator_context":c.authenticator_context,
    },sort_keys=True,separators=(",",":"),ensure_ascii=True).encode("ascii")


def validate_proof_shape(c, bearer, password, possession, review):
    master_message = message(c, "MASTER_POSSESSION")
    review_message = message(c, "INDEPENDENT_REVIEW")
    if ("APPROVED" not in EDGES["MASTER_REVIEW"]
            or type(bearer) is not str or not HEX.fullmatch(bearer)
            or type(password) is not str or not 1 <= len(password) <= 256
            or any(type(x) is not bytes or len(x) != 64 for x in (possession, review))):
        raise ApprovalDenied("M42240_PROOF")
    try:
        password.encode("utf-8")
    except UnicodeError:
        raise ApprovalDenied("M42240_PROOF") from None
    return master_message, review_message


def decision_message(c,purpose,decision):
    payload=message(c,purpose)
    if decision=="APPROVED":
        return payload
    if decision!="REVOKED" or "REVOKED" not in EDGES["MASTER_REVIEW"]:
        raise ApprovalDenied("M42620_DECISION")
    return b"FR_FINANCE_M42620_REVOKE_V1|" + payload


def decision_evidence(c,decision):
    digest=sha256(decision_message(c,"MASTER_POSSESSION",decision)).hexdigest()
    domain="FR_FINANCE_M42240_AUDIT_V1" if decision=="APPROVED" else "FR_FINANCE_M42620_REVOKE_AUDIT_V1"
    event_hash=sha256((domain+"|"+c.previous_hash+"|"+digest+"|"+str(c.revision+1)).encode("ascii")).hexdigest()
    return digest,event_hash


def verify_locked_approval(c, row, *, now, bearer, password, possession, review,
                           verify_password, decision="APPROVED"):
    """Check a snapshot locked by the caller; never obtain or persist one."""
    validate_proof_shape(c,bearer,password,possession,review)
    master_message=decision_message(c,"MASTER_POSSESSION",decision)
    review_message=decision_message(c,"INDEPENDENT_REVIEW",decision)
    if (type(row) is not tuple or len(row) != 16
            or row[:9] != (c.tenant, c.candidate, c.document, c.challenge, c.revision,
                           c.expires, c.document_hash, c.recipient_digest, c.previous_hash)
            or type(row[4]) is not int or type(row[5]) is not int):
        raise ApprovalDenied("M42240_CONTEXT")
    if not valid_epochs(row[14]) or row[14] != c.epochs:
        raise ApprovalDenied("M42580_CONTEXT_EPOCH")
    if (not valid_authenticator_context(row[15])
            or row[15]!=c.authenticator_context):
        raise ApprovalDenied("M42590_AUTHENTICATOR_CONTEXT")
    if (type(now) is not int or now < 0 or type(row[10]) is not int
            or not now < c.expires <= now + 120 or row[10] <= now):
        raise ApprovalDenied("M42240_EXPIRY")
    if (type(row[9]) is not str or not HEX.fullmatch(row[9])
            or not hmac.compare_digest(row[9], sha256(bearer.encode("ascii")).hexdigest())
            or type(row[11]) is not str or not row[11].startswith("$argon2id$")
            or any(type(k) is not bytes or len(k) != 32 for k in row[12:14])
            or hmac.compare_digest(row[12], row[13])
            or not callable(verify_password)):
        raise ApprovalDenied("M42240_CREDENTIALS")
    try:
        if verify_password(row[11], password) is not True:
            raise ApprovalDenied("M42240_CREDENTIALS")
        Ed25519PublicKey.from_public_bytes(row[12]).verify(possession, master_message)
        Ed25519PublicKey.from_public_bytes(row[13]).verify(review, review_message)
    except (VerificationError, InvalidHashError, InvalidSignature, ValueError, TypeError):
        raise ApprovalDenied("M42240_CREDENTIALS") from None
    # Bind audit to the same canonical command. This is not a signed receipt
    # or external anchor; persistence and revision CAS remain in the executor.
    return decision_evidence(c,decision)


def require_current_deadline(c, session_expiry, now, *, not_before=0):
    if (type(now) is not int or now < 0 or type(session_expiry) is not int
            or type(not_before) is not int or not_before < 0
            or now < not_before or now >= min(c.expires, session_expiry)):
        raise ApprovalDenied("M42240_EXPIRY")


def next_attempt_budget(used, *, now, limit, window):
    """Calculate the next locked budget row without storage or clock I/O.

    Only the trusted executor may load and persist this tuple. A malformed
    persisted window never becomes a fresh allowance. No production policy
    is implied by the caller's synthetic limit or window.
    """
    if (type(now) is not int or not 0 <= now < 2**63
            or type(limit) is not int or not 0 < limit < 2**31
            or type(window) is not int or not 0 < window < 2**63):
        raise ApprovalDenied("M42250_BUDGET_STATE")
    if used is None:
        return now, 1, now
    if type(used) is not tuple or len(used) != 3 or any(type(x) is not int for x in used):
        raise ApprovalDenied("M42250_BUDGET_STATE")
    start, attempts, last = used
    if now < last:
        raise ApprovalDenied("M42250_CLOCK")
    if not (0 <= start <= last < start + window and 1 <= attempts <= limit):
        raise ApprovalDenied("M42250_BUDGET_STATE")
    if now >= start + window:
        return now, 1, now
    if attempts >= limit:
        raise ApprovalDenied("M42250_RATE_LIMIT")
    return start, attempts + 1, now


@dataclass(frozen=True, slots=True, repr=False)
class IssueIntent:
    request: UUID
    session: UUID
    master: UUID
    reviewer: UUID
    candidate: UUID
    nonce: UUID
    expires: int
    epochs: tuple[int, ...]
    authenticator_context: tuple[int, ...]


def issuance_message(intent, bearer):
    if (type(intent) is not IssueIntent or type(bearer) is not str or not HEX.fullmatch(bearer)
            or any(type(v) is not UUID or not v.int for v in
                   (intent.request,intent.session,intent.master,intent.reviewer,intent.candidate,intent.nonce))
            or len({intent.master,intent.reviewer,intent.candidate})!=3
            or type(intent.expires) is not int or not 0<intent.expires<2**63-1
            or not valid_epochs(intent.epochs)
            or not valid_authenticator_context(intent.authenticator_context)
            or not intent.authenticator_context[0] or not intent.authenticator_context[2]):
        raise ApprovalDenied("M42600_ISSUE_INTENT")
    return json.dumps({
        "version":"FR_FINANCE_M42600_ISSUE_V1","operation":"ISSUE_MASTER_APPROVAL_CHALLENGE",
        "request":str(intent.request),"session":str(intent.session),"master":str(intent.master),
        "reviewer":str(intent.reviewer),"candidate":str(intent.candidate),"nonce":str(intent.nonce),
        "expires":intent.expires,"epochs":intent.epochs,"authenticator_context":intent.authenticator_context,
        "bearer_digest":sha256(bearer.encode("ascii")).hexdigest()
    },sort_keys=True,separators=(",",":"),ensure_ascii=True).encode("ascii")


def verify_issuance(intent, row, *, now, bearer, password, signature, verify_password):
    payload=issuance_message(intent,bearer)
    if (type(row) is not tuple or len(row)!=16 or row[1]!=intent.candidate
            or row[14]!=intent.epochs or row[15]!=intent.authenticator_context
            or not valid_epochs(row[14]) or not valid_authenticator_context(row[15])):
        raise ApprovalDenied("M42600_CONTEXT")
    if (type(now) is not int or now<0 or type(row[5]) is not int or type(row[10]) is not int
            or not now<intent.expires<=now+120 or now>=min(row[5],row[10])):
        raise ApprovalDenied("M42600_EXPIRY")
    return verify_master_factors(payload,row,bearer=bearer,password=password,signature=signature,
                                 verify_password=verify_password)


def verify_master_factors(payload,row,*,bearer,password,signature,verify_password):
    # Called only with a validated canonical payload and locked row.
    if (type(payload) is not bytes or type(row) is not tuple or len(row)!=16
            or type(bearer) is not str or not HEX.fullmatch(bearer)
            or type(password) is not str or not 1<=len(password)<=256
            or type(signature) is not bytes or len(signature)!=64
            or type(row[9]) is not str or not HEX.fullmatch(row[9])
            or not hmac.compare_digest(row[9],sha256(bearer.encode("ascii")).hexdigest())
            or type(row[11]) is not str or not row[11].startswith("$argon2id$")
            or any(type(k) is not bytes or len(k)!=32 for k in row[12:14])
            or hmac.compare_digest(row[12],row[13]) or not callable(verify_password)):
        raise ApprovalDenied("M42600_CREDENTIALS")
    try:
        password.encode("utf-8")
        if verify_password(row[11],password) is not True:
            raise ApprovalDenied("M42600_CREDENTIALS")
        Ed25519PublicKey.from_public_bytes(row[12]).verify(signature,payload)
    except (VerificationError,InvalidHashError,InvalidSignature,ValueError,TypeError):
        raise ApprovalDenied("M42600_CREDENTIALS") from None
    return sha256(payload).hexdigest()


@dataclass(frozen=True, slots=True, repr=False)
class ContextIntent:
    request: UUID
    session: UUID
    master: UUID
    reviewer: UUID
    candidate: UUID
    nonce: UUID
    expires: int


def context_message(intent,bearer):
    if (type(intent) is not ContextIntent or type(bearer) is not str or not HEX.fullmatch(bearer)
            or any(type(v) is not UUID or not v.int for v in
                   (intent.request,intent.session,intent.master,intent.reviewer,intent.candidate,intent.nonce))
            or len({intent.master,intent.reviewer,intent.candidate})!=3
            or type(intent.expires) is not int or not 0<intent.expires<2**63-1):
        raise ApprovalDenied("M42610_CONTEXT_INTENT")
    return json.dumps({
        "version":"FR_FINANCE_M42610_CONTEXT_V1","operation":"READ_MASTER_APPROVAL_CONTEXT",
        "request":str(intent.request),"session":str(intent.session),"master":str(intent.master),
        "reviewer":str(intent.reviewer),"candidate":str(intent.candidate),"nonce":str(intent.nonce),
        "expires":intent.expires,"bearer_digest":sha256(bearer.encode("ascii")).hexdigest()
    },sort_keys=True,separators=(",",":"),ensure_ascii=True).encode("ascii")


def verify_context(intent,row,*,now,bearer,password,signature,verify_password):
    payload=context_message(intent,bearer)
    if (type(row) is not tuple or len(row)!=16 or row[1]!=intent.candidate
            or not valid_epochs(row[14]) or not valid_authenticator_context(row[15])
            or not row[15][0] or not row[15][2]):
        raise ApprovalDenied("M42610_CONTEXT")
    if (type(now) is not int or now<0 or type(row[5]) is not int or type(row[10]) is not int
            or not now<intent.expires<=now+120 or now>=min(row[5],row[10])):
        raise ApprovalDenied("M42610_EXPIRY")
    return verify_master_factors(payload,row,bearer=bearer,password=password,
                                 signature=signature,verify_password=verify_password)


def receipt_message(c,nonce,expires,bearer):
    canonical=message(c,"MASTER_POSSESSION")
    if (type(nonce) is not UUID or not nonce.int or type(expires) is not int
            or not 0<expires<2**63-1 or type(bearer) is not str or not HEX.fullmatch(bearer)):
        raise ApprovalDenied("M42620_RECEIPT_INTENT")
    return json.dumps({
        "version":"FR_FINANCE_M42620_RECEIPT_V1","operation":"READ_COMMITTED_DECISION",
        "command_digest":sha256(canonical).hexdigest(),"nonce":str(nonce),"expires":expires,
        "bearer_digest":sha256(bearer.encode("ascii")).hexdigest()
    },sort_keys=True,separators=(",",":"),ensure_ascii=True).encode("ascii")


def verify_receipt(c,row,event,issuance,*,decision,nonce,expires,now,bearer,signature):
    """Read-only decision evidence, not a server-signed or external receipt."""
    payload=receipt_message(c,nonce,expires,bearer)
    digest,event_hash=decision_evidence(c,decision)
    original=sha256(message(c,"MASTER_POSSESSION")).hexdigest()
    if (type(row) is not tuple or len(row)!=16
            or row[:9]!=(c.tenant,c.candidate,c.document,c.challenge,c.revision+1,c.expires,
                        c.document_hash,c.recipient_digest,event_hash)
            or not valid_epochs(row[14]) or row[14]!=(*c.epochs[:6],c.epochs[6]+1)
            or not valid_authenticator_context(row[15]) or row[15]!=c.authenticator_context
            or not row[15][0] or not row[15][2]
            or event!=(c.revision+1,c.challenge,c.master,c.reviewer,digest,c.previous_hash,event_hash)
            or issuance!=(c.challenge,c.master,original,c.expires)):
        raise ApprovalDenied("M42620_RECEIPT_CONTEXT")
    if (type(now) is not int or now<0 or type(row[10]) is not int
            or not now<expires<=now+120 or now>=row[10]
            or type(row[9]) is not str or not HEX.fullmatch(row[9])
            or not hmac.compare_digest(row[9],sha256(bearer.encode("ascii")).hexdigest())
            or type(row[12]) is not bytes or len(row[12])!=32
            or type(row[13]) is not bytes or len(row[13])!=32
            or hmac.compare_digest(row[12],row[13])
            or type(signature) is not bytes or len(signature)!=64):
        raise ApprovalDenied("M42620_RECEIPT_PROOF")
    try:
        Ed25519PublicKey.from_public_bytes(row[12]).verify(signature,payload)
    except (InvalidSignature,ValueError,TypeError):
        raise ApprovalDenied("M42620_RECEIPT_PROOF") from None
    return {"request":str(c.request),"challenge":str(c.challenge),"decision":decision,
            "revision":c.revision+1,"command_digest":digest,"event_hash":event_hash}


def recovery_message(intent,nonce,expires,bearer):
    """Distinct proof to read an existing context or challenge, never issue."""
    if type(intent) is ContextIntent:
        original=context_message(intent,bearer)
        operation="RECOVER_CONTEXT"
    elif type(intent) is IssueIntent:
        original=issuance_message(intent,bearer)
        operation="RECOVER_ISSUANCE"
    else:
        raise ApprovalDenied("M42630_RECOVERY_INTENT")
    if (type(nonce) is not UUID or not nonce.int or nonce==intent.nonce
            or type(expires) is not int or not 0<expires<2**63-1):
        raise ApprovalDenied("M42630_RECOVERY_INTENT")
    return json.dumps({
        "version":"FR_FINANCE_M42630_RECOVERY_V1","operation":operation,
        "original_digest":sha256(original).hexdigest(),"nonce":str(nonce),"expires":expires,
        "bearer_digest":sha256(bearer.encode("ascii")).hexdigest()
    },sort_keys=True,separators=(",",":"),ensure_ascii=True).encode("ascii")


def verify_recovery(intent,row,*,nonce,expires,now,bearer,signature):
    payload=recovery_message(intent,nonce,expires,bearer)
    if (type(row) is not tuple or len(row)!=16 or row[1]!=intent.candidate
            or not valid_epochs(row[14]) or not valid_authenticator_context(row[15])
            or not row[15][0] or not row[15][2]
            or type(now) is not int or now<0 or type(row[5]) is not int or type(row[10]) is not int
            or not now<expires<=now+120 or now>=min(intent.expires,row[5],row[10])
            or type(row[9]) is not str or not HEX.fullmatch(row[9])
            or not hmac.compare_digest(row[9],sha256(bearer.encode("ascii")).hexdigest())
            or any(type(k) is not bytes or len(k)!=32 for k in row[12:14])
            or hmac.compare_digest(row[12],row[13])
            or type(signature) is not bytes or len(signature)!=64):
        raise ApprovalDenied("M42630_RECOVERY_PROOF")
    try:
        Ed25519PublicKey.from_public_bytes(row[12]).verify(signature,payload)
    except (InvalidSignature,ValueError,TypeError):
        raise ApprovalDenied("M42630_RECOVERY_PROOF") from None
    return sha256(payload).hexdigest()


def recovered_context(intent,row,claim,*,now,bearer):
    """Reconstruct only if the immutable original digest still matches."""
    if (type(claim) is not tuple or len(claim)!=6
            or claim[0]!=intent.request or claim[2]!=sha256(context_message(intent,bearer)).hexdigest()
            or type(claim[4]) is not int or type(claim[5]) is not int
            or not claim[4]<=now<claim[5]<=min(intent.expires,row[5],row[10])):
        raise ApprovalDenied("M42630_CONTEXT_CLAIM")
    result=IssueIntent(intent.request,intent.session,intent.master,intent.reviewer,
                       intent.candidate,claim[1],claim[5],row[14],row[15])
    if claim[3]!=sha256(issuance_message(result,bearer)).hexdigest():
        raise ApprovalDenied("M42630_CONTEXT_STALE")
    return result


def recovered_issuance(intent,row,claim,*,now,bearer):
    original=sha256(issuance_message(intent,bearer)).hexdigest()
    if (type(claim) is not tuple or len(claim)!=7
            or claim[:3]!=(row[3],intent.master,intent.nonce) or claim[4]!=original
            or type(claim[5]) is not int or type(claim[6]) is not int
            or not claim[5]<=now<claim[6]==row[5] or claim[6]>min(intent.expires,row[10])
            or row[14]!=(*intent.epochs[:6],intent.epochs[6]+1)
            or row[15]!=intent.authenticator_context):
        raise ApprovalDenied("M42630_ISSUANCE_STALE")
    result=Command(intent.request,intent.session,intent.master,intent.reviewer,intent.candidate,
                   row[0],row[2],row[3],row[4],row[5],row[6],row[7],row[8],row[14],row[15])
    if claim[3]!=sha256(message(result,"MASTER_POSSESSION")).hexdigest():
        raise ApprovalDenied("M42630_ISSUANCE_DIGEST")
    return result


def historical_receipt_message(c,session,nonce,expires,bearer):
    """Read a terminal decision in a new session; never rebind the command."""
    original=sha256(message(c,"MASTER_POSSESSION")).hexdigest()
    if (type(session) is not UUID or not session.int or session==c.session
            or type(nonce) is not UUID or not nonce.int
            or type(expires) is not int or not 0<expires<2**63-1
            or type(bearer) is not str or not HEX.fullmatch(bearer)):
        raise ApprovalDenied("M42640_HISTORY_INTENT")
    return json.dumps({
        "version":"FR_FINANCE_M42640_HISTORY_V1","operation":"READ_TERMINAL_DECISION_ONLY",
        "original_digest":original,"session":str(session),"nonce":str(nonce),
        "expires":expires,"bearer_digest":sha256(bearer.encode("ascii")).hexdigest()
    },sort_keys=True,separators=(",",":"),ensure_ascii=True).encode("ascii")


def verify_historical_receipt(c,row,event,issuance,*,decision,session,nonce,expires,
                              now,bearer,password,signature,verify_password):
    """Caller must lock and check both sessions, identities and nonce ledger.

    Only the session epoch may differ. All business and credential epochs
    must still match the original decision. No pending capability returned.
    """
    payload=historical_receipt_message(c,session,nonce,expires,bearer)
    digest,event_hash=decision_evidence(c,decision)
    original=sha256(message(c,"MASTER_POSSESSION")).hexdigest()
    if (type(row) is not tuple or len(row)!=16
            or row[:9]!=(c.tenant,c.candidate,c.document,c.challenge,c.revision+1,c.expires,
                         c.document_hash,c.recipient_digest,event_hash)
            or not valid_epochs(row[14])
            or row[14][:3]!=c.epochs[:3]
            or row[14][4:]!=(*c.epochs[4:6],c.epochs[6]+1)
            or not valid_authenticator_context(row[15])
            or row[15]!=c.authenticator_context or not row[15][0] or not row[15][2]
            or event!=(c.revision+1,c.challenge,c.master,c.reviewer,digest,c.previous_hash,event_hash)
            or issuance!=(c.challenge,c.master,original,c.expires)):
        raise ApprovalDenied("M42640_HISTORY_CONTEXT")
    if (type(now) is not int or now<0 or type(row[10]) is not int
            or not now<expires<=now+120 or now>=row[10]):
        raise ApprovalDenied("M42640_HISTORY_EXPIRY")
    proof=verify_master_factors(payload,row,bearer=bearer,password=password,
                                signature=signature,verify_password=verify_password)
    return ({"request":str(c.request),"challenge":str(c.challenge),"decision":decision,
             "revision":c.revision+1,"command_digest":digest,"event_hash":event_hash},proof)
