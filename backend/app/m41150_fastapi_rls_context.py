"""M41150/M41160/M41170: FastAPI capability path for six read-only ledger routes.

The capability provider is deliberately absent from the default application.
No legacy GUC-based database fallback is allowed. When the optional provider is
absent, the ledger routes fail closed with HTTP 503. A provider must independently
validate the server session, issue a one-use signed ticket, and bind it to a
short-lived capability.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime
import asyncio
import hashlib
import inspect
import os
import re
from time import monotonic
from typing import AsyncGenerator, Protocol
from uuid import UUID, uuid4

from fastapi import Depends, HTTPException, Request, status

from .database import get_db_pool
from .dependencies import AuthenticatedSession, get_current_session
from .m40610_verified_rls_session import (
    UnverifiedRLSSession,
    require_verified_rls_session,
)
from .m40840_financial_sql_release_no_go import (
    FinancialSQLReleaseBlocked,
    require_nonproduction_financial_sql,
)
from .m41050_session_context_seal_prototype import (
    InvalidSessionCapability,
    install_session_capability,
    validate_session_capability,
)

from .m42537_recovery_read_gate import (
    RECOVERY_PROTOCOL, RECOVERY_STATE_ATTRIBUTE, RecoveryReadVerifier,
)

READ_SCOPE = "READ_ENTRIES"
TARGET_BOUND_PROTOCOL = "FRF-M41630-v1"
PROVIDER_STATE_ATTRIBUTE = "frfinance_session_capability_provider"
_TICKET_PATTERN = re.compile(r"[0-9a-f]{64}\Z")


class SessionCapabilityProvider(Protocol):
    """Runtime-supplied issuer/binder; no signing key is held by this module.

    M41230: binding requires issuer authorization of the exact target transaction.
    M41270: the disposable signer authenticates the exact SQL challenge as part
    of the target proof. M41280 disposable worker verifies the SQL challenge and
    pins the first valid target per ticket; the initial target and bootstrap are
    still trusted fixture inputs. M41290 reserves the exact read target via the
    disposable issuer SQL identity before signing and rechecks the committed
    reservation before ticket consumption. Real custody is pending; no provider
    is enabled.
    """

    async def issue_ticket(
        self, session: AuthenticatedSession, *, scope: str, request_nonce: UUID
    ) -> object: ...

    async def bind_ticket(
        self, ticket: str, *, tenant_id: UUID, backend_pid: int,
        virtual_xid: str, transaction_started_at: datetime, target_challenge: str,
    ) -> object: ...


class TargetBoundSessionCapabilityProvider(Protocol):
    """Explicit opt-in contract; no default provider or real custody is installed.

    The issuer must authenticate the server session and pre-ticket challenge,
    then commit issuance and reservation atomically. The binder must not
    create or replace a reservation. A failure cannot downgrade to legacy.
    """
    capability_protocol: str

    async def issue_target_ticket(
        self, session: AuthenticatedSession, *, scope: str, request_nonce: UUID,
        tenant_id: UUID, backend_pid: int, virtual_xid: str,
        transaction_started_at: datetime, target_challenge: str,
    ) -> object: ...

    async def bind_ticket(
        self, ticket: str, *, tenant_id: UUID, backend_pid: int,
        virtual_xid: str, transaction_started_at: datetime, target_challenge: str,
    ) -> object: ...


class InvalidSessionTicket(ValueError):
    """Constant error that never exposes a ticket."""


def validate_signed_session_ticket(value: object) -> str:
    """Accept only the opaque lowercase 256-bit ticket form."""
    if type(value) is not str or _TICKET_PATTERN.fullmatch(value) is None:
        raise InvalidSessionTicket("M41150_INVALID_SESSION_TICKET")
    return value


async def _provider_call(provider: object, method_name: str, *args, **kwargs):
    try:
        method = getattr(provider, method_name, None)
        if not callable(method):
            raise TypeError("M41150_PROVIDER_METHOD_MISSING")
        deadline = monotonic() + 4
        result = method(*args, **kwargs)
        if not inspect.isawaitable(result):
            raise TypeError("M41150_PROVIDER_MUST_BE_ASYNC")
        value = await asyncio.wait_for(result, timeout=4)
        # Cancellation is cooperative; never accept an authorization returned
        # after the original deadline, even if the provider swallowed it.
        if monotonic() >= deadline:
            raise TimeoutError("M42560_PROVIDER_DEADLINE")
        return value
    except Exception:
        # Do not disclose ticket, capability, key, DSN, or issuer errors.
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Autorização financeira indisponível.",
        ) from None


def _ledger_tenant(request: Request, session: AuthenticatedSession) -> UUID:
    if getattr(session, "role", None) != "TENANT_ADMIN":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Livro-razão exclusivo do administrador.",
        )
    value = getattr(session, "tenant_id", None)
    target = request.path_params.get("tenant_id")
    try:
        tenant = UUID(value) if isinstance(value, str) else None
    except (ValueError, TypeError, AttributeError):
        tenant = None
    if (tenant is None or tenant.int == 0 or str(tenant) != value
            or target != value):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Caixinha fora do escopo da sessão.",
        )
    return tenant


async def _require_bound_read_claims(connection: object, expected: tuple) -> None:
    """Compare SQL's verified claims, not the opaque token's shape.

    The fixed SQL interface is the existing disposable prototype contract.
    Missing function/privilege or malformed results never fall back.
    """
    try:
        rows = await connection.fetch(
            "SELECT user_id, role_name, tenant_id, scope_name, session_id, request_nonce "
            "FROM m41050.current_claims_v4()"
        )
        if not isinstance(rows, list):
            raise TypeError("M41190_INVALID_SQL_CLAIMS")
        if len(rows) != 1:
            matches = False
        else:
            row = rows[0]
            matches = (
                row["user_id"], row["role_name"],
                row["tenant_id"], row["scope_name"], row["session_id"],
                row["request_nonce"],
            ) == expected
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Autorização financeira indisponível.",
        ) from None
    if not matches:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Sessão financeira inválida.",
        )


async def _read_transaction_identity(connection: object) -> tuple[int, str, datetime]:
    """Read server-owned identity of the current top-level transaction."""
    try:
        row = await connection.fetchrow(
            "SELECT pg_catalog.pg_backend_pid() AS backend_pid, "
            "l.virtualxid AS virtual_xid, "
            "pg_catalog.transaction_timestamp() AS transaction_started_at "
            "FROM pg_catalog.pg_locks AS l "
            "WHERE l.pid=pg_catalog.pg_backend_pid() "
            "AND l.locktype='virtualxid' AND l.mode='ExclusiveLock' "
            "AND l.granted AND l.virtualxid=l.virtualtransaction"
        )
        pid, vxid, started = row["backend_pid"], row["virtual_xid"], row["transaction_started_at"]
        if (type(pid) is not int or pid <= 0 or type(vxid) is not str
                or re.fullmatch(r"[0-9]+/[0-9]+", vxid) is None
                or not isinstance(started, datetime) or started.utcoffset() is None):
            raise ValueError("M41220_INVALID_TRANSACTION_IDENTITY")
        return pid, vxid, started
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Autorização financeira indisponível.",
        ) from None


async def _read_target_challenge(connection: object, ticket: str, tenant: UUID) -> str:
    """Require a transaction-local SQL proof; never synthesize or fall back."""
    try:
        value = await connection.fetchval(
            "SELECT m41050.read_target_challenge($1,$2)", ticket, tenant
        )
        return validate_signed_session_ticket(value)
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Autorização financeira indisponível.",
        ) from None


def _require_issued_ticket(ticket_value: object) -> str:
    if ticket_value is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Sessão ausente, revogada ou fora do escopo.",
        )
    try:
        return validate_signed_session_ticket(ticket_value)
    except InvalidSessionTicket:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Sessão financeira inválida.",
        ) from None



def _recheck_session(session: AuthenticatedSession) -> None:
    try:
        require_verified_rls_session(session)
    except UnverifiedRLSSession:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Sessão financeira não verificada ou expirada.",
        ) from None


@asynccontextmanager
async def _capability_db_connection(
    request: Request,
    session: AuthenticatedSession,
    provider: SessionCapabilityProvider | TargetBoundSessionCapabilityProvider,
    tenant: UUID,
) -> AsyncGenerator:
    try:
        require_verified_rls_session(session)
    except UnverifiedRLSSession:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Sessão financeira não verificada ou expirada.",
        ) from None

    # Fresh server nonce, never supplied by a header, body or query parameter.
    # The issuer signs this nonce and SQL copies it from the consumed ticket.
    request_nonce = uuid4()
    expected_claims = (
        UUID(session.user_id), session.role, tenant, READ_SCOPE,
        UUID(session.verified_session_id), request_nonce,
    )

    # M40840 stays authoritative: provider presence never enables production.
    try:
        require_nonproduction_financial_sql(os.environ)
    except FinancialSQLReleaseBlocked:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Acesso financeiro bloqueado até revisão da fronteira SQL.",
        ) from None

    # Legacy is retained only for existing nonproduction fixtures. A declared
    # new protocol is strict: unsupported version or missing methods fail closed.
    try:
        protocol = getattr(provider, "capability_protocol", None)
        recovery = getattr(request.app.state, RECOVERY_STATE_ATTRIBUTE, None)
        recovery_bound = protocol == RECOVERY_PROTOCOL
        target_bound = protocol in (TARGET_BOUND_PROTOCOL, RECOVERY_PROTOCOL)
        if recovery_bound != (type(recovery) is RecoveryReadVerifier):
            raise ValueError("M42537_RECOVERY_PROTOCOL_REQUIRED")
        if recovery is not None and not recovery_bound:
            raise ValueError("M42537_RECOVERY_DOWNGRADE_DENIED")
        if protocol is not None and not target_bound:
            raise ValueError("M41639_UNSUPPORTED_PROTOCOL")
        if target_bound and (not callable(getattr(provider, "issue_target_ticket", None))
                             or not callable(getattr(provider, "bind_ticket", None))):
            raise ValueError("M41639_INCOMPLETE_PROVIDER")
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Autorização financeira indisponível.",
        ) from None

    def require_recovery_configuration():
        if not recovery_bound:
            return
        try:
            if (getattr(request.app.state, RECOVERY_STATE_ATTRIBUTE, None) is not recovery
                    or getattr(request.app.state, PROVIDER_STATE_ATTRIBUTE, None) is not provider
                    or getattr(provider, "capability_protocol", None) != RECOVERY_PROTOCOL):
                raise ValueError("M42538_RECOVERY_CONFIGURATION_CHANGED")
            if (session.role != "TENANT_ADMIN"
                    or (session.user_id, session.verified_session_id, session.tenant_id)
                    != (str(expected_claims[0]), str(expected_claims[4]), str(tenant))):
                raise ValueError("M42538_SESSION_SCOPE_CHANGED")
            require_nonproduction_financial_sql(os.environ)
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Autorização financeira indisponível.",
            ) from None

    async def require_recovery(phase, ticket_or_seed, target_challenge, identity):
        if not recovery_bound:
            return
        require_recovery_configuration()
        try:
            await recovery.authorize(
                phase=phase, ticket_or_seed=ticket_or_seed, target=target_challenge,
                nonce=request_nonce, user=expected_claims[0], tenant=tenant,
                role=expected_claims[1], session=expected_claims[4], pid=identity[0], vxid=identity[1],
                started=identity[2],
            )
            require_recovery_configuration()
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Autorização financeira indisponível.",
            ) from None

    if not target_bound:
        ticket = _require_issued_ticket(await _provider_call(
            provider, "issue_ticket", session, scope=READ_SCOPE,
            request_nonce=request_nonce,
        ))
        _recheck_session(session)

    try:
        pool = await get_db_pool()
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Acesso financeiro indisponível.",
        ) from None

    async with pool.acquire() as connection:
        try:
            # Only the opaque capability is installed. No caller-supplied
            # tenant, role, or user GUC participates in this route's RLS.
            async with connection.transaction(readonly=True):
                backend_pid, virtual_xid, transaction_started_at = await _read_transaction_identity(connection)
                if target_bound:
                    # Domain separation must match the disposable SQL v5 contract.
                    seed = hashlib.sha256(
                        ("FRF-M41630-SEED|v1|" + str(request_nonce)).encode("ascii")
                    ).hexdigest()
                    pre_ticket_challenge = await _read_target_challenge(connection, seed, tenant)
                    await require_recovery("ISSUE", seed, pre_ticket_challenge,
                                           (backend_pid, virtual_xid, transaction_started_at))
                    _recheck_session(session)
                    ticket = _require_issued_ticket(await _provider_call(
                        provider, "issue_target_ticket", session, scope=READ_SCOPE,
                        request_nonce=request_nonce, tenant_id=tenant,
                        backend_pid=backend_pid, virtual_xid=virtual_xid,
                        transaction_started_at=transaction_started_at,
                        target_challenge=pre_ticket_challenge,
                    ))
                    _recheck_session(session)
                    require_recovery_configuration()
                target_challenge = await _read_target_challenge(connection, ticket, tenant)
                require_recovery_configuration()
                capability_value = await _provider_call(
                    provider, "bind_ticket", ticket, tenant_id=tenant,
                    backend_pid=backend_pid, virtual_xid=virtual_xid,
                    transaction_started_at=transaction_started_at,
                    target_challenge=target_challenge,
                )
                require_recovery_configuration()
                if capability_value is None:
                    raise HTTPException(
                        status_code=status.HTTP_401_UNAUTHORIZED,
                        detail="Sessão ausente, revogada ou fora do escopo.",
                    )
                try:
                    capability = validate_session_capability(capability_value)
                except InvalidSessionCapability:
                    raise HTTPException(
                        status_code=status.HTTP_401_UNAUTHORIZED,
                        detail="Sessão financeira inválida.",
                    ) from None
                try:
                    await install_session_capability(connection, capability)
                except InvalidSessionCapability:
                    raise HTTPException(
                        status_code=status.HTTP_401_UNAUTHORIZED,
                        detail="Sessão financeira inválida.",
                    ) from None
                await _require_bound_read_claims(connection, expected_claims)
                if recovery_bound:
                    await require_recovery("READ", ticket, target_challenge,
                                           (backend_pid, virtual_xid, transaction_started_at))
                    # SQL can revoke during the external round trip.
                    await _require_bound_read_claims(connection, expected_claims)
                    require_recovery_configuration()
                try:
                    require_verified_rls_session(session)
                except UnverifiedRLSSession:
                    raise HTTPException(
                        status_code=status.HTTP_401_UNAUTHORIZED,
                        detail="Sessão financeira não verificada ou expirada.",
                    ) from None
                yield connection
        finally:
            try:
                await connection.execute("RESET ALL; DISCARD TEMP;")
            except BaseException as exc:
                # Cancellation during reset is also an unknown session state.
                connection.terminate()
                if not isinstance(exc, Exception):
                    raise
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Conexão financeira indisponível.",
                ) from None


async def get_ledger_readonly_db_connection(
    request: Request,
    session: AuthenticatedSession = Depends(get_current_session),
) -> AsyncGenerator:
    """Capability path for ledger reads; absent provider fails closed (M41170)."""
    provider = getattr(request.app.state, PROVIDER_STATE_ATTRIBUTE, None)
    if provider is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Acesso ao livro-razão indisponível.",
        )

    try:
        require_verified_rls_session(session)
    except UnverifiedRLSSession:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Sessão financeira não verificada ou expirada.",
        ) from None
    tenant = _ledger_tenant(request, session)
    # Propagate the consumer's exception into the transaction before release.
    async with _capability_db_connection(
        request, session, provider, tenant
    ) as connection:
        yield connection
