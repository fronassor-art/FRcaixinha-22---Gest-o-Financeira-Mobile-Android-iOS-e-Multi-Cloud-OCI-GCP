"""Original onboarding API execution boundary; no CI credentials or provider."""
from fastapi import HTTPException, Request
from collections.abc import Callable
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
        # Transaction/commit, evidence verification, session custody and
        # authorization belong to the reviewed executor, not this wrapper.
        try:
            result = self._executor(operation, token, payload)
        except HTTPException:
            raise
        except (OSError, TimeoutError):
            raise HTTPException(503, "Resultado de contratação não confirmado.") from None
        if type(result) is not dict:
            raise HTTPException(503, "Resultado de contratação não confirmado.")
        return result
