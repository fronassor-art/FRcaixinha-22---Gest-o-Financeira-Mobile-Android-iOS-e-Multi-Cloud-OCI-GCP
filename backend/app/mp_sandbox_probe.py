"""R105C64 isolated synthetic Mercado Pago Pix Orders sandbox preparation.

This module builds and validates the official fixed Pix test profile using the
existing Orders API adapter and OCI Vault bridge. The local fixture runner has
no outbound transport. The append-only journal is a small local attempt lock,
not a database and never stores member, token, QR, or provider response data.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
from typing import Any, Mapping
from uuid import UUID

import httpx

from .mp_orders_api import OrdersPixCheckout, build_create_order_pix_request, parse_created_order_pix
from .mp_pix_execution import ProviderCredentials, ProviderRequestBlocked
from .oci_secret_bridge import (
    SecretValue, VaultUnavailable, build_instance_principal_secrets_client,
    get_current_secret,
)
from .pix_automation_contract import (
    ObligationKind, PaymentObligation, PixPaymentCommand, build_pix_command,
)

CONTRACT = "AI_STUDIO_R105C64_MP_ORDERS_SANDBOX_PREPARATION_V1"
MP_SANDBOX_APPLICATION_ID = "657608346117535"
MP_SANDBOX_AMOUNT_CENTS = 5000
MP_SANDBOX_PAYER_FIRST_NAME = "APRO"
MP_SANDBOX_PAYER_EMAIL = "test_payer@example.com"
MP_SANDBOX_TENANT = UUID("00000000-0000-4000-8000-00000000c641")
MP_SANDBOX_CYCLE = UUID("00000000-0000-4000-8000-00000000c642")
MP_SANDBOX_MEMBER = UUID("00000000-0000-4000-8000-00000000c643")
MP_SANDBOX_OBLIGATION = UUID("00000000-0000-4000-8000-00000000c644")
MP_SANDBOX_TERMS = "R105C64_SYNTHETIC_PIX_TEST_V1"
_ACCOUNT = re.compile(r"[0-9]{1,40}\Z")
_OCID = re.compile(r"ocid1\.vaultsecret\.[A-Za-z0-9._-]{8,512}\Z")
_REGION = re.compile(r"[a-z][a-z0-9-]{3,50}\Z")
PRIVATE_CONFIG_PATH = Path("/etc/fr-finance/mp-sandbox-test.conf")
# Hash of the owner-approved test seller ID. The raw ID lives in private config.
_APPROVED_RECEIVER_SHA256 = "9a8d0ad33481160b469d69cff95b6eb26b43219889e692dc37f0a8e1ef6a43fc"
_PRIVATE_KEYS = frozenset({
    "MP_SANDBOX_RECEIVER_ACCOUNT_ID", "MP_SANDBOX_APPLICATION_ID",
    "MP_TEST_ACCESS_TOKEN_SECRET_OCID", "OCI_REGION",
    "MP_SANDBOX_CREDENTIAL_ENVIRONMENT", "MP_SANDBOX_ATTEMPT_JOURNAL_PATH",
})
_MAX_CONFIG_BYTES = 4096



class SandboxProbeBlocked(RuntimeError):
    """Safe diagnostic; never includes tokens, response bodies, or PII."""


@dataclass(frozen=True, repr=False)
class SandboxServerConfig:
    """Allowlisted server-side configuration; never request/client supplied."""
    receiver_account_id: str
    application_id: str
    secret_ocid: str = field(repr=False)
    oci_region: str
    configured_credential_environment: str = "TEST"
    attempt_journal_path: str = field(default="", repr=False)

    def __post_init__(self):
        if (type(self.receiver_account_id) is not str or not _ACCOUNT.fullmatch(self.receiver_account_id)
                or self.application_id != MP_SANDBOX_APPLICATION_ID
                or type(self.secret_ocid) is not str or not _OCID.fullmatch(self.secret_ocid)
                or type(self.oci_region) is not str or not _REGION.fullmatch(self.oci_region)
                or self.configured_credential_environment != "TEST"
                or type(self.attempt_journal_path) is not str
                or not Path(self.attempt_journal_path).is_absolute()
                or ".." in Path(self.attempt_journal_path).parts):
            raise SandboxProbeBlocked("Sandbox server configuration incomplete")

    @classmethod
    def from_server_environment(
        cls, environment: Mapping[str, str] | None = None,
    ) -> "SandboxServerConfig":
        env = os.environ if environment is None else environment
        receiver = env.get("MP_SANDBOX_RECEIVER_ACCOUNT_ID", "")
        app_id = env.get("MP_SANDBOX_APPLICATION_ID", "")
        secret_ocid = env.get("MP_TEST_ACCESS_TOKEN_SECRET_OCID", "")
        region = env.get("OCI_REGION", "")
        credential_environment = env.get("MP_SANDBOX_CREDENTIAL_ENVIRONMENT", "")
        journal_path = env.get("MP_SANDBOX_ATTEMPT_JOURNAL_PATH", "")
        if (type(receiver) is not str or not _ACCOUNT.fullmatch(receiver)
                or app_id != MP_SANDBOX_APPLICATION_ID
                or type(secret_ocid) is not str or not _OCID.fullmatch(secret_ocid)
                or type(region) is not str or not _REGION.fullmatch(region)
                or credential_environment != "TEST"
                or type(journal_path) is not str or not Path(journal_path).is_absolute()
                or ".." in Path(journal_path).parts):
            raise SandboxProbeBlocked("Sandbox server configuration incomplete")
        return cls(receiver, app_id, secret_ocid, region, credential_environment, journal_path)

    def __repr__(self) -> str:
        return "SandboxServerConfig(redacted=True, receiver_configured=True)"


def parse_private_config(raw: bytes) -> dict[str, str]:
    """Parse inert KEY=VALUE data; never evaluate shell syntax."""
    if type(raw) is not bytes or not 0 < len(raw) <= _MAX_CONFIG_BYTES:
        raise SandboxProbeBlocked("Private configuration invalid")
    try:
        source = raw.decode("ascii")
    except UnicodeError:
        raise SandboxProbeBlocked("Private configuration invalid") from None
    if "\r" in source or "\x00" in source or not source.endswith("\n"):
        raise SandboxProbeBlocked("Private configuration invalid")
    values: dict[str, str] = {}
    for line in source.splitlines():
        if (not line or line.count("=") != 1 or line.startswith("#")):
            raise SandboxProbeBlocked("Private configuration invalid")
        key, value = line.split("=", 1)
        if (key not in _PRIVATE_KEYS or key in values or not value
                or any(ch.isspace() for ch in value)
                or any(ch in value for ch in "'\"`$;\\")):
            raise SandboxProbeBlocked("Private configuration invalid")
        values[key] = value
    if set(values) != _PRIVATE_KEYS:
        raise SandboxProbeBlocked("Private configuration incomplete")
    return values


def load_private_config(path: Path = PRIVATE_CONFIG_PATH) -> SandboxServerConfig:
    """Read root-owned private data, never a sourced shell file."""
    if not isinstance(path, Path) or not path.is_absolute():
        raise SandboxProbeBlocked("Private configuration path invalid")
    try:
        parent = path.parent.lstat()
        if (not stat.S_ISDIR(parent.st_mode) or parent.st_uid != 0
                or stat.S_IMODE(parent.st_mode) not in (0o700, 0o750)
                or path.parent.resolve(strict=True) != path.parent):
            raise SandboxProbeBlocked("Private configuration custody invalid")
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0))
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0
                    or info.st_nlink != 1
                    or stat.S_IMODE(info.st_mode) not in (0o600, 0o640)
                    or not 0 < info.st_size <= _MAX_CONFIG_BYTES
                    or (stat.S_IMODE(info.st_mode) == 0o640
                        and os.geteuid() != 0 and info.st_gid != os.getegid())):
                raise SandboxProbeBlocked("Private configuration custody invalid")
            raw = bytearray()
            while len(raw) <= _MAX_CONFIG_BYTES:
                part = os.read(fd, _MAX_CONFIG_BYTES + 1 - len(raw))
                if not part:
                    break
                raw.extend(part)
            if len(raw) != info.st_size:
                raise SandboxProbeBlocked("Private configuration changed during read")
        finally:
            os.close(fd)
    except SandboxProbeBlocked:
        raise
    except OSError:
        raise SandboxProbeBlocked("Private configuration unavailable") from None
    values = parse_private_config(bytes(raw))
    receiver = values["MP_SANDBOX_RECEIVER_ACCOUNT_ID"]
    if hashlib.sha256(receiver.encode("ascii")).hexdigest() != _APPROVED_RECEIVER_SHA256:
        raise SandboxProbeBlocked("Receiver not owner-approved")
    return SandboxServerConfig.from_server_environment(values)


def build_synthetic_pix_command(*, receiver_account_id: str) -> PixPaymentCommand:
    """One fixed synthetic obligation; deterministic IDs and attempt key."""
    if type(receiver_account_id) is not str or not _ACCOUNT.fullmatch(receiver_account_id):
        raise SandboxProbeBlocked("Sandbox receiver configuration invalid")
    obligation = PaymentObligation(
        tenant_id=MP_SANDBOX_TENANT, cycle_id=MP_SANDBOX_CYCLE,
        member_id=MP_SANDBOX_MEMBER, obligation_id=MP_SANDBOX_OBLIGATION,
        kind=ObligationKind.CONTRIBUTION,
        expected_cents=MP_SANDBOX_AMOUNT_CENTS, already_paid_cents=0,
        due_date=date(2099, 12, 31), terms_version=MP_SANDBOX_TERMS,
        provider_account_id=receiver_account_id, environment="HOMOLOGACAO",
    )
    return build_pix_command(obligation, attempt=1)


def build_synthetic_order_request(
    *, config: SandboxServerConfig, token: SecretValue,
) -> tuple[PixPaymentCommand, httpx.Request]:
    """Add APRO only to the fixed synthetic attempt, outside the shared builder."""
    if type(config) is not SandboxServerConfig:
        raise SandboxProbeBlocked("Sandbox server configuration required")
    if type(token) is not SecretValue or not token.secret:
        raise VaultUnavailable("OCI secret unavailable")
    command = build_synthetic_pix_command(receiver_account_id=config.receiver_account_id)
    credentials = ProviderCredentials(
        account_id=config.receiver_account_id, access_token=token.secret,
        environment="HOMOLOGACAO", account_binding_verified=True,
        capability_in=True, capability_out=False,
        provider_profile_verified=False, server_approved_for_real_network=False,
    )
    request = build_create_order_pix_request(
        command=command, credentials=credentials, payer_email=MP_SANDBOX_PAYER_EMAIL,
    )
    body = json.loads(request.content)
    if (command.obligation.tenant_id != MP_SANDBOX_TENANT
            or command.obligation.cycle_id != MP_SANDBOX_CYCLE
            or command.obligation.member_id != MP_SANDBOX_MEMBER
            or command.obligation.obligation_id != MP_SANDBOX_OBLIGATION
            or command.obligation.terms_version != MP_SANDBOX_TERMS
            or command.amount_cents != MP_SANDBOX_AMOUNT_CENTS
            or body.get("payer") != {"email": MP_SANDBOX_PAYER_EMAIL}):
        raise SandboxProbeBlocked("Synthetic profile mismatch")
    body["payer"]["first_name"] = MP_SANDBOX_PAYER_FIRST_NAME
    return command, httpx.Request(
        request.method, request.url, headers=request.headers,
        content=json.dumps(body, ensure_ascii=True, separators=(",", ":")).encode(),
    )


def build_users_me_request(*, token: SecretValue) -> httpx.Request:
    """Prepare GET /users/me identity request; this function performs no I/O."""
    if type(token) is not SecretValue or not token.secret:
        raise VaultUnavailable("OCI secret unavailable")
    return httpx.Request(
        "GET", "https://api.mercadolibre.com/users/me",
        headers={"Authorization": "Bearer " + token.secret, "Accept": "application/json"},
    )


def validate_users_me_identity(
    *, response_data: dict[str, Any], config: SandboxServerConfig,
) -> dict[str, bool]:
    """Validates receiver identity only; never claims app or test-mode proof."""
    if (type(response_data) is not dict
            or str(response_data.get("id", "")) != config.receiver_account_id):
        raise SandboxProbeBlocked("Mercado Pago receiver identity mismatch")
    return {
        "receiver_identity_validated": True,
        "application_binding_validated": False,
        "sandbox_environment_validated": False,
    }


def vault_test_token_in_memory(
    *, config: SandboxServerConfig, secrets_client=None,
) -> SecretValue:
    """Use Instance Principal and CURRENT secret; token is never persisted."""
    if not isinstance(config, SandboxServerConfig):
        raise SandboxProbeBlocked("Sandbox server configuration required")
    client = secrets_client
    if client is None:
        client = build_instance_principal_secrets_client(
            region=config.oci_region, enabled=True,
        )
    return get_current_secret(secret_ocid=config.secret_ocid, client=client)


@dataclass(frozen=True, repr=False)
class SandboxProbeResult:
    checkout: OrdersPixCheckout = field(repr=False)
    fixture_contract_validated: bool
    external_sandbox_homologation: bool = False

    def __repr__(self) -> str:
        return "SandboxProbeResult(redacted=True, fixture_contract_validated=True, external_sandbox_homologation=False)"


def _validate_sandbox_order_response(
    *, payload: dict[str, Any], config: SandboxServerConfig,
) -> None:
    if type(payload) is not dict:
        raise SandboxProbeBlocked("Sandbox fixture invalid")
    # Omission is permitted by Orders examples, but is never sandbox proof.
    if "live_mode" in payload and payload["live_mode"] is not False:
        raise SandboxProbeBlocked("Production-mode Order rejected")
    user_id = payload.get("user_id")
    integration = payload.get("integration_data")
    app_id = integration.get("application_id") if type(integration) is dict else None
    if (str(user_id or "") != config.receiver_account_id
            or str(app_id or "") != config.application_id):
        raise SandboxProbeBlocked("Order receiver/application mismatch")


async def run_fixture_contract(
    *, config: SandboxServerConfig, token: SecretValue,
    mock_provider_response: dict[str, Any],
) -> SandboxProbeResult:
    """Local contract exercise only; no injectable transport or external call."""
    if type(config) is not SandboxServerConfig:
        raise SandboxProbeBlocked("Sandbox server configuration required")
    if type(token) is not SecretValue or not token.secret:
        raise VaultUnavailable("OCI secret unavailable")
    try:
        fixture = json.loads(json.dumps(mock_provider_response, allow_nan=False))
    except (TypeError, ValueError):
        raise SandboxProbeBlocked("Sandbox fixture invalid") from None
    _validate_sandbox_order_response(payload=fixture, config=config)

    async def fixed_fixture(request: httpx.Request) -> httpx.Response:
        if (request.method != "POST" or request.url.scheme != "https"
                or request.url.host != "api.mercadopago.com"
                or request.url.path != "/v1/orders"):
            raise SandboxProbeBlocked("Unexpected simulated request")
        return httpx.Response(201, json=fixture)

    command, request = build_synthetic_order_request(config=config, token=token)
    credentials = ProviderCredentials(
        account_id=config.receiver_account_id, access_token=token.secret,
        environment="HOMOLOGACAO", account_binding_verified=True,
        capability_in=True, capability_out=False,
        provider_profile_verified=False, server_approved_for_real_network=False,
    )
    response = await httpx.MockTransport(fixed_fixture).handle_async_request(request)
    from .mp_pix_execution import _read_json
    checkout = parse_created_order_pix(
        data=_read_json(response), command=command, credentials=credentials,
    )
    return SandboxProbeResult(checkout, fixture_contract_validated=True)


class SandboxAttemptJournal:
    """Durable local one-attempt fence; hashes detect corruption, not forgery."""
    _STATES = {"RESERVED", "DISPATCHING", "ACKNOWLEDGED", "UNCERTAIN"}
    _TRANSITIONS = {
        "RESERVED": {"DISPATCHING"},
        "DISPATCHING": {"ACKNOWLEDGED", "UNCERTAIN"},
        "ACKNOWLEDGED": set(), "UNCERTAIN": set(),
    }
    _FIRST = {"state", "operation_id", "external_reference", "idempotency_key",
              "seq", "prev_hash", "hash"}
    _NEXT = {"state", "seq", "prev_hash", "hash"}
    _REFERENCE = re.compile(r"[A-Za-z0-9_-]{1,128}\Z")
    _HASH = re.compile(r"[0-9a-f]{64}\Z")
    _MAX_BYTES = 65536

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.lock_path = self.path.with_name(self.path.name + ".lock")
        if not self.path.is_absolute() or not self.path.name:
            raise SandboxProbeBlocked("Sandbox journal path invalid")
        self._check_parent()

    def _check_parent(self):
        try:
            parent = self.path.parent.lstat()
            if (not stat.S_ISDIR(parent.st_mode)
                    or parent.st_uid != os.geteuid()
                    or stat.S_IMODE(parent.st_mode) != 0o700
                    or self.path.parent.resolve(strict=True) != self.path.parent):
                raise SandboxProbeBlocked("Sandbox journal directory custody invalid")
        except OSError:
            raise SandboxProbeBlocked("Sandbox journal directory unavailable") from None

    def _sync_parent(self):
        flags = os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_DIRECTORY", 0)
        fd = os.open(self.path.parent, flags)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    @staticmethod
    def _check_file(fd):
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600):
            raise SandboxProbeBlocked("Sandbox journal file custody invalid")
        return info.st_ino

    def _locked(self):
        self._check_parent()
        flags = os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
        try:
            fd = os.open(self.lock_path, flags, 0o600)
            try:
                self._check_file(fd)
                fcntl.flock(fd, fcntl.LOCK_EX)
                self._check_file(fd)
                self._sync_parent()
                return fd
            except Exception:
                os.close(fd)
                raise
        except OSError:
            raise SandboxProbeBlocked("Sandbox journal lock unavailable") from None

    @staticmethod
    def _event_hash(event: dict[str, Any]) -> str:
        material = {k: v for k, v in event.items() if k != "hash"}
        return hashlib.sha256(json.dumps(
            material, sort_keys=True, separators=(",", ":"),
        ).encode("utf-8")).hexdigest()

    @staticmethod
    def _unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate field")
            result[key] = value
        return result

    def _read_verified(self) -> tuple[list[dict[str, Any]], int] | None:
        """Read only; None means absent, an existing empty/partial file is corrupt."""
        self._check_parent()
        try:
            fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW)
        except FileNotFoundError:
            return None
        except OSError:
            raise SandboxProbeBlocked("Sandbox journal unavailable") from None
        try:
            inode = self._check_file(fd)
            raw = bytearray()
            while len(raw) <= self._MAX_BYTES:
                part = os.read(fd, min(8192, self._MAX_BYTES + 1 - len(raw)))
                if not part:
                    break
                raw.extend(part)
        except OSError:
            raise SandboxProbeBlocked("Sandbox journal unavailable") from None
        finally:
            os.close(fd)
        if not raw or len(raw) > self._MAX_BYTES or not raw.endswith(b"\n"):
            raise SandboxProbeBlocked("Sandbox journal corrupt")
        try:
            lines = raw.splitlines()
            if not 1 <= len(lines) <= 4:
                raise ValueError("event count")
            events = []
            previous = "0" * 64
            for index, line in enumerate(lines):
                event = json.loads(line, object_pairs_hook=self._unique_object)
                required = self._FIRST if index == 0 else self._NEXT
                if (type(event) is not dict or set(event) != required
                        or type(event["seq"]) is not int or event["seq"] != index + 1
                        or type(event["state"]) is not str
                        or event["prev_hash"] != previous
                        or type(event["hash"]) is not str
                        or not self._HASH.fullmatch(event["hash"])
                        or event["hash"] != self._event_hash(event)):
                    raise ValueError("event schema")
                if index == 0:
                    if event["state"] != "RESERVED" or any(
                        type(event[key]) is not str
                        or not self._REFERENCE.fullmatch(event[key])
                        for key in ("operation_id", "external_reference", "idempotency_key")
                    ):
                        raise ValueError("initial event")
                elif event["state"] not in self._TRANSITIONS[events[-1]["state"]]:
                    raise ValueError("transition")
                previous = event["hash"]
                events.append(event)
            return events, inode
        except (UnicodeError, ValueError, TypeError, KeyError, json.JSONDecodeError):
            raise SandboxProbeBlocked("Sandbox journal corrupt") from None

    def _append(self, event: dict[str, Any], previous: list[dict[str, Any]],
                *, create: bool, expected_inode: int | None = None):
        event["seq"] = len(previous) + 1
        event["prev_hash"] = previous[-1]["hash"] if previous else "0" * 64
        event["hash"] = self._event_hash(event)
        raw = (json.dumps(event, sort_keys=True, separators=(",", ":")) + "\n").encode()
        flags = os.O_WRONLY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
        flags |= (os.O_CREAT | os.O_EXCL) if create else os.O_APPEND
        try:
            fd = os.open(self.path, flags, 0o600)
            try:
                inode = self._check_file(fd)
                if not create and inode != expected_inode:
                    raise SandboxProbeBlocked("Sandbox journal changed during append")
                offset = 0
                while offset < len(raw):
                    written = os.write(fd, raw[offset:])
                    if written <= 0:
                        raise OSError("short write")
                    offset += written
                os.fsync(fd)
            finally:
                os.close(fd)
            self._sync_parent()
        except FileExistsError:
            raise SandboxProbeBlocked("Sandbox attempt replay blocked") from None
        except OSError:
            # A partial line remains as a fail-closed corruption marker.
            raise SandboxProbeBlocked("Sandbox journal I/O failure") from None

    def reserve_once(self, command: PixPaymentCommand) -> str:
        if type(command) is not PixPaymentCommand:
            raise SandboxProbeBlocked("Synthetic command required")
        expected = build_synthetic_pix_command(receiver_account_id=command.obligation.provider_account_id)
        if command != expected:
            raise SandboxProbeBlocked("Only the fixed synthetic attempt may be reserved")
        fd = self._locked()
        try:
            observed = self._read_verified()
            if observed is not None:
                first = observed[0][0]
                if (first["operation_id"] != command.operation_id
                        or first["external_reference"] != command.external_reference
                        or first["idempotency_key"] != command.idempotency_key):
                    raise SandboxProbeBlocked("Different attempt already reserved")
                raise SandboxProbeBlocked("Sandbox attempt replay blocked")
            self._append({
                "state": "RESERVED", "operation_id": command.operation_id,
                "external_reference": command.external_reference,
                "idempotency_key": command.idempotency_key,
            }, [], create=True)
            return "RESERVED"
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)

    def transition(self, state: str) -> str:
        if type(state) is not str or state not in self._STATES:
            raise SandboxProbeBlocked("Invalid sandbox journal transition")
        fd = self._locked()
        try:
            observed = self._read_verified()
            if observed is None:
                raise SandboxProbeBlocked("Sandbox attempt not reserved")
            events, inode = observed
            if state not in self._TRANSITIONS[events[-1]["state"]]:
                raise SandboxProbeBlocked("Sandbox attempt replay or duplicate blocked")
            self._append({"state": state}, events, create=False, expected_inode=inode)
            return state
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)

    def inspect_readonly(self) -> dict[str, str]:
        """Never creates a lock or file; a concurrent partial record blocks."""
        observed = self._read_verified()
        if observed is None:
            raise SandboxProbeBlocked("Sandbox journal absent")
        events, _ = observed
        return {"state": events[-1]["state"],
                "external_reference": events[0]["external_reference"]}


@dataclass(frozen=True)
class SandboxRecoveryPlan:
    external_reference: str
    start_date: str
    end_date: str
    journal_state: str
    provider_lookup: str = "AUTHENTICATED_READ_ONLY_BY_REFERENCE_AND_DATE"
    post_allowed: bool = False
    financial_effect: bool = False


def prepare_sandbox_recovery_plan(
    *, config: SandboxServerConfig, journal: SandboxAttemptJournal,
    external_reference: str, start_date: str, end_date: str,
) -> SandboxRecoveryPlan:
    """Local plan only; no GET, POST, Vault read, or journal write."""
    if (type(config) is not SandboxServerConfig
            or type(journal) is not SandboxAttemptJournal
            or journal.path != Path(config.attempt_journal_path)):
        raise SandboxProbeBlocked("Sandbox recovery context invalid")
    command = build_synthetic_pix_command(receiver_account_id=config.receiver_account_id)
    if type(external_reference) is not str or external_reference != command.external_reference:
        raise SandboxProbeBlocked("Sandbox recovery reference mismatch")
    try:
        start = date.fromisoformat(start_date)
        end = date.fromisoformat(end_date)
        if (type(start_date) is not str or type(end_date) is not str
                or start.isoformat() != start_date or end.isoformat() != end_date
                or end < start or (end - start).days > 31):
            raise ValueError("date window")
    except (TypeError, ValueError):
        raise SandboxProbeBlocked("Sandbox recovery date window invalid") from None
    status = journal.inspect_readonly()
    if status["external_reference"] != external_reference:
        raise SandboxProbeBlocked("Sandbox recovery journal mismatch")
    return SandboxRecoveryPlan(external_reference, start_date, end_date, status["state"])


@dataclass(frozen=True, repr=False)
class SandboxAdminPlan:
    receiver_account_id: str
    application_id: str
    amount_cents: int
    external_reference: str
    idempotency_key: str
    journal_path: str = field(repr=False)
    ordered_steps: tuple[str, ...] = (
        "GET api.mercadolibre.com/users/me; require expected receiver id",
        "POST api.mercadopago.com/v1/orders once; fixed R$50/APRO synthetic profile",
        "GET api.mercadopago.com/v1/orders/{returned_order_id}; validate receiver and application",
    )
    outbound_enabled: bool = False
    requires_owner_test_credential_attestation: bool = True
    retry_post_on_uncertain_result: bool = False

    def __repr__(self) -> str:
        return "SandboxAdminPlan(outbound_enabled=False, secret_redacted=True)"


def prepare_sandbox_admin_plan(*, config: SandboxServerConfig) -> SandboxAdminPlan:
    """Return reviewable future steps; never sends HTTP or creates an Order."""
    if type(config) is not SandboxServerConfig:
        raise SandboxProbeBlocked("Sandbox server configuration required")
    command = build_synthetic_pix_command(receiver_account_id=config.receiver_account_id)
    return SandboxAdminPlan(
        receiver_account_id=config.receiver_account_id,
        application_id=config.application_id,
        amount_cents=MP_SANDBOX_AMOUNT_CENTS,
        external_reference=command.external_reference,
        idempotency_key=command.idempotency_key,
        journal_path=config.attempt_journal_path,
    )
