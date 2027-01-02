"""Original onboarding API execution boundary; no CI credentials or provider."""
from fastapi import HTTPException, Request
from datetime import date
from hashlib import sha256
import re
from uuid import UUID
from threading import Lock

OPERATIONS = frozenset((
    "INVITE_ADMIN",
    "REGISTER_ADMIN",
    "CHECKOUT",
    "ACCEPT_B",
    "INVITE_MEMBER",
    "REGISTER_MEMBER",
    "MASTER_DOCUMENT",
    "INVITATION_TERMS",
    "ADMIN_DOCUMENT",
    "OFFERS",
    "CHECKOUT_STATUS",
    "PRELIMINARY_LOGIN",
    "PRELIMINARY_JOURNEY",
    "PRELIMINARY_LOGOUT",
    "ADMIN_REAUTHENTICATE",
    "ADMIN_READINESS",
    "ADMIN_LOGOUT",
    "MEMBER_REAUTHENTICATE",
    "MEMBER_LOGOUT",
    "RENEWAL_OVERVIEW",
    "RENEWAL_PREPARE",
    "PLAN_CHANGE_PREVIEW",
    "PLAN_CHANGE_QUOTE",
    "PLAN_CHANGE_ACCEPT",
    "SUBSCRIPTION_CANCEL",
))
PUBLIC_PROOF_OPERATIONS = frozenset((
    "REGISTER_ADMIN", "REGISTER_MEMBER", "INVITATION_TERMS",
    "PRELIMINARY_LOGIN", "ADMIN_REAUTHENTICATE", "MEMBER_REAUTHENTICATE",
))


# R93: validate the existing invite/registration response contract. This is
# a response fence, not a transaction commit or a proof of real admission.
_RECEIPTS = {
    "INVITE_ADMIN": ("invitation_id",),
    "INVITE_MEMBER": ("invitation_id",),
    "REGISTER_ADMIN": ("user_id", "tenant_id", "acceptance_id"),
    "REGISTER_MEMBER": ("user_id", "membership_id", "consent_id"),
}
_PROOF_OPERATIONS = frozenset(("REGISTER_ADMIN", "REGISTER_MEMBER", "INVITATION_TERMS"))
_PROOF = re.compile(r"[A-Za-z0-9_-]{32,512}", re.ASCII)
_HASH = re.compile(r"[0-9a-f]{64}", re.ASCII)


def _unconfirmed():
    return HTTPException(503, "Resultado de contratação não confirmado.")


def _uuid(value):
    return type(value) is UUID and value.int != 0


def _exact(value, fields):
    return type(value) is dict and value.keys() == set(fields)


def _valid_proofs(payload):
    first = payload.get("invitation_token")
    second = payload.get("verification_token")
    return (type(first) is str and type(second) is str
            and first != second and _PROOF.fullmatch(first) is not None
            and _PROOF.fullmatch(second) is not None)


def _invitation_readback(result):
    if not _exact(result, ("invitation_id", "role", "document", "terms")):
        raise _unconfirmed()
    role, document, terms = result["role"], result["document"], result["terms"]
    if (not _uuid(result["invitation_id"]) or type(role) is not str
            or role not in ("TENANT_ADMIN", "TENANT_MEMBER")
            or not _exact(document, ("document_id", "kind", "version",
                                     "document_hash", "text", "ci_only"))):
        raise _unconfirmed()
    kind = "PLATFORM_LICENSE" if role == "TENANT_ADMIN" else "TENANT_MEMBERSHIP"
    version, digest, text = document["version"], document["document_hash"], document["text"]
    if (not _uuid(document["document_id"]) or document["kind"] != kind
            or document["ci_only"] is not True
            or type(version) is not str or not 1 <= len(version) <= 60
            or type(digest) is not str or not _HASH.fullmatch(digest)
            or type(text) is not str or not 1 <= len(text) <= 100000):
        raise _unconfirmed()
    try:
        actual = sha256(text.encode("utf-8")).hexdigest()
    except UnicodeError:
        raise _unconfirmed() from None
    if actual != digest:
        raise _unconfirmed()
    if role == "TENANT_ADMIN":
        if terms is not None:
            raise _unconfirmed()
    else:
        if (not _exact(terms, ("cycle", "policy_hash", "joined", "quotas"))
                or not _uuid(terms["cycle"])
                or type(terms["policy_hash"]) is not str
                or not _HASH.fullmatch(terms["policy_hash"])
                or type(terms["joined"]) is not date
                or type(terms["quotas"]) is not int or not 1 <= terms["quotas"] <= 400):
            raise _unconfirmed()
    return {**result, "document": dict(document),
            "terms": None if terms is None else dict(terms)}


def assemble_invitation_readback(metadata, load_text):
    """Build the existing CI wire contract from scoped SQL metadata.

    Resolve text only after checking the exact shape and canonical references.
    The resolver is server-owned; this is not an authorization or SQL executor.
    """
    fields=("invitation_id","role","document_id","kind","version","document_hash",
            "source_reference","cycle","policy_hash","joined","quotas")
    if not _exact(metadata, fields):
        raise _unconfirmed()
    m=dict(metadata)
    role=m["role"]
    if (not _uuid(m["invitation_id"]) or not _uuid(m["document_id"])
            or type(role) is not str or role not in ("TENANT_ADMIN","TENANT_MEMBER")
            or m["kind"] != ("PLATFORM_LICENSE" if role=="TENANT_ADMIN" else "TENANT_MEMBERSHIP")
            or type(m["version"]) is not str or not 1<=len(m["version"])<=60
            or type(m["document_hash"]) is not str or not _HASH.fullmatch(m["document_hash"])
            or type(m["source_reference"]) is not str or not 1<=len(m["source_reference"])<=255):
        raise _unconfirmed()
    terms={k:m[k] for k in ("cycle","policy_hash","joined","quotas")}
    if role=="TENANT_ADMIN":
        if any(v is not None for v in terms.values()):
            raise _unconfirmed()
        terms=None
    elif (not _uuid(terms["cycle"]) or type(terms["policy_hash"]) is not str
          or not _HASH.fullmatch(terms["policy_hash"]) or type(terms["joined"]) is not date
          or type(terms["quotas"]) is not int or not 1<=terms["quotas"]<=400):
        raise _unconfirmed()
    text=load_text(m["document_id"],m["document_hash"],m["source_reference"])
    return _invitation_readback(dict(invitation_id=m["invitation_id"],role=role,
        document=dict(document_id=m["document_id"],kind=m["kind"],version=m["version"],
                      document_hash=m["document_hash"],text=text,ci_only=True),terms=terms))


def validate_onboarding_result(operation, result):
    """Shared receipt validation; call inside the transaction before commit.

    The HTTP boundary repeats it after execution as defense in depth. This
    validator does not authorize SQL or establish that commit succeeded.
    """
    if type(operation) is not str or operation not in OPERATIONS or type(result) is not dict:
        raise _unconfirmed()
    if operation in _RECEIPTS:
        fields = _RECEIPTS[operation]
        if not _exact(result, fields) or not all(_uuid(result[k]) for k in fields):
            raise _unconfirmed()
        return dict(result)
    if operation == "INVITATION_TERMS":
        return _invitation_readback(result)
    return result


def require_onboarding_executor(request: Request):
    """No runtime authority until a reviewed least-privilege executor exists.

    Never select the CI owner, fixture or an environment-based bypass.
    An in-process CI test may override this dependency, not the routes.
    """
    raise HTTPException(503, "Contratação V2.3 bloqueada.")


class OnboardingExecution:
    """One operation per request, with server-selected operation identifier."""

    def __init__(self, executor):
        if not callable(executor):
            raise HTTPException(503, "Contratação V2.3 bloqueada.")
        self._executor = executor
        self._used = False
        self._lock = Lock()

    def __call__(self, operation, token, payload):
        with self._lock:
            if self._used:
                raise HTTPException(503, "Resultado de contratação não confirmado.")
            self._used = True
        if (type(operation) is not str or operation not in OPERATIONS
                or type(payload) is not dict
                or (operation in PUBLIC_PROOF_OPERATIONS and token is not None)
                or (operation not in PUBLIC_PROOF_OPERATIONS and
                    (type(token) is not str or not 32 <= len(token) <= 512))):
            raise HTTPException(403, "Contratação fora do escopo.")
        if operation in _PROOF_OPERATIONS and not _valid_proofs(payload):
            raise HTTPException(403, "Contratação fora do escopo.")
        # Transaction/commit, evidence verification, session custody and
        # authorization belong to the reviewed executor, not this wrapper.
        try:
            result = self._executor(operation, token, payload)
        except HTTPException:
            raise
        except (OSError, TimeoutError):
            raise HTTPException(503, "Resultado de contratação não confirmado.") from None
        # An executor may already have committed. Do not retry or claim
        # rollback solely on the basis of a malformed response.
        return validate_onboarding_result(operation, result)
