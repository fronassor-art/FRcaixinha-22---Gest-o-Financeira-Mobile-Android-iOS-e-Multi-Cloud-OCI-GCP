"""R105C382-C: candidate custody boundary; deliberately not wired to routers.

A systemd credential is not financial permission. No live network, route,
database, OCI SDK, environment token fallback or automatic activation here.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
import re
import stat
import struct
import errno
from uuid import UUID

import httpx

from .mp_provider_account_contract import (
    AccountPurpose, AccountScopeRejected, MercadoPagoAccountBinding,
    review_provider_account_access,
)
from .m40840_financial_sql_release_no_go import (
    FinancialSQLReleaseBlocked, require_nonproduction_financial_sql,
)

CREDENTIAL_ID = "frfinance-mp-official-tenant-v1"
IDENTITY_PERMIT_ID = "frfinance-mp-identity-permit-v1"
CREDENTIAL_DIR = "/run/credentials/fr-finance-staging-api.service"
IDENTITY_URL = "https://api.mercadolibre.com/users/me"
_MAX_CREDENTIAL = 8192
_MAX_RESPONSE = 65536
_TOKEN = re.compile(r"APP_USR-[A-Za-z0-9_-]{16,1024}\Z")
_FIELDS = frozenset(("version", "purpose", "tenant_id", "provider_account_id",
                     "access_token"))


class CredentialBoundaryBlocked(RuntimeError):
    """Never include account, response, file content, token, or environment."""


def _blocked():
    return CredentialBoundaryBlocked("R105C382_C_CREDENTIAL_BOUNDARY_BLOCKED")


def _unique(items):
    obj = {}
    for key, value in items:
        if key in obj:
            raise ValueError("duplicate")
        obj[key] = value
    return obj


def _mode_ok(info, uid, *, directory):
    valid_type = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)
    return (valid_type and info.st_uid in (0, uid)
            and not info.st_mode & 0o077
            and (directory or (info.st_nlink == 1 and not info.st_mode & 0o200)))


def _systemd_acl_ok(fd, info, uid, *, directory):
    """Accept only the exact root-owned, read-only ACL observed in R105C393-D.

    Linux's group mode bits are the ACL mask, not the group object's
    permissions. The sole named user is the running service UID.
    """
    rights = 5 if directory else 4
    mode = 0o550 if directory else 0o440
    valid_type = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)
    if (uid <= 0 or uid != os.geteuid() or not valid_type
            or (info.st_uid, info.st_gid) != (0, 0)
            or stat.S_IMODE(info.st_mode) != mode
            or (not directory and info.st_nlink != 1)):
        return False
    undefined = 0xffffffff
    expected = struct.pack("<I", 2) + b"".join(
        struct.pack("<HHI", tag, perm, ident) for tag, perm, ident in (
            (1, rights, undefined), (2, rights, uid), (4, 0, undefined),
            (16, rights, undefined), (32, 0, undefined),
        )
    )
    try:
        if not os.fstatvfs(fd).f_flag & os.ST_RDONLY:
            return False
        if os.getxattr(fd, "system.posix_acl_access") != expected:
            return False
        if directory:
            try:
                os.getxattr(fd, "system.posix_acl_default")
            except OSError as error:
                if error.errno != errno.ENODATA:
                    return False
            else:
                return False
        return True
    except (OSError, ValueError, OverflowError):
        return False


def _access_ok(fd, info, uid, *, directory, systemd_path):
    # Preserve the original owner-only policy. The ACL form is allowed
    # only for the fixed service credential directory, never arbitrary files.
    return (_mode_ok(info, uid, directory=directory)
            or (systemd_path and _systemd_acl_ok(fd, info, uid, directory=directory)))


def _read_credential(directory, uid, *, name=CREDENTIAL_ID):
    """Descriptor-relative access; only owner-only or exact systemd UID ACL."""
    if name not in (CREDENTIAL_ID, IDENTITY_PERMIT_ID):
        raise _blocked()
    dfd = fd = None
    systemd_path = os.fspath(directory) == CREDENTIAL_DIR
    try:
        dfd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        dir_before = os.fstat(dfd)
        if not _access_ok(dfd, dir_before, uid, directory=True, systemd_path=systemd_path):
            raise _blocked()
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC
                     | os.O_NONBLOCK, dir_fd=dfd)
        before = os.fstat(fd)
        if (not _access_ok(fd, before, uid, directory=False, systemd_path=systemd_path)
                or not 0 < before.st_size <= _MAX_CREDENTIAL):
            raise _blocked()
        with os.fdopen(fd, "rb", closefd=False) as stream:
            content = stream.read(_MAX_CREDENTIAL + 1)
        after = os.fstat(fd)
        dir_after = os.fstat(dfd)
        if (not _access_ok(fd, after, uid, directory=False, systemd_path=systemd_path)
                or not _access_ok(dfd, dir_after, uid, directory=True, systemd_path=systemd_path)
                or dir_before.st_ctime_ns != dir_after.st_ctime_ns
                or len(content) != before.st_size
                or (before.st_size, before.st_mtime_ns, before.st_ctime_ns)
                != (after.st_size, after.st_mtime_ns, after.st_ctime_ns)):
            raise _blocked()
        return content
    except (OSError, ValueError, CredentialBoundaryBlocked):
        raise _blocked() from None
    finally:
        if fd is not None:
            os.close(fd)
        if dfd is not None:
            os.close(dfd)


@dataclass(frozen=True, repr=False)
class PreparedCredential:
    tenant_id: UUID
    provider_account_id: str
    _access_token: str = field(repr=False)

    def __repr__(self):
        return "PreparedCredential(redacted=True)"


def _decode(raw, *, official_tenant_id, binding):
    try:
        doc = json.loads(raw, object_pairs_hook=_unique)
        if (type(doc) is not dict or set(doc) != _FIELDS
                or type(doc["version"]) is not int or doc["version"] != 1
                or doc["purpose"] != AccountPurpose.TENANT_FINANCIAL.value
                or type(doc["tenant_id"]) is not str
                or doc["tenant_id"] != str(official_tenant_id)
                or type(doc["provider_account_id"]) is not str
                or doc["provider_account_id"] != binding.provider_account_id
                or type(doc["access_token"]) is not str
                or not _TOKEN.fullmatch(doc["access_token"])):
            raise _blocked()
        return PreparedCredential(official_tenant_id, binding.provider_account_id, doc["access_token"])
    except (TypeError, ValueError, KeyError, UnicodeError, CredentialBoundaryBlocked):
        raise _blocked() from None


def prepare_credential(*, official_tenant_id: UUID,
                       binding: MercadoPagoAccountBinding,
                       registry: tuple[MercadoPagoAccountBinding, ...],
                       current_role: str, active_tenant_id: UUID) -> PreparedCredential:
    """For later server-side wiring only: no binding or consent is created here.

    official_tenant_id and registry must come from verified server custody,
    never from request payloads. The caller must attest the actual platform
    trust boundary independently. Production remains blocked.
    """
    env = os.environ
    try:
        require_nonproduction_financial_sql(env)
        if (env.get("ENVIRONMENT") != "staging"
                or env.get("PRODUCTION") != "BLOCKED"
                or env.get("FR_FINANCE_REAL_PAYMENTS") != "OFF"
                or env.get("FR_FINANCE_PIX_REAL") != "0"
                or env.get("FR_FINANCE_REAL_USER_ACTIVATION") != "0"
                or env.get("FRCAIXINHA_TEST_AUTH") not in (None, "", "0", "OFF")
                or env.get("CREDENTIALS_DIRECTORY") != CREDENTIAL_DIR
                or os.geteuid() == 0
                or type(official_tenant_id) is not UUID
                or type(active_tenant_id) is not UUID
                or official_tenant_id != active_tenant_id
                or type(binding) is not MercadoPagoAccountBinding
                or binding.tenant_id != official_tenant_id):
            raise _blocked()
        review_provider_account_access(
            binding=binding, current_role=current_role,
            active_tenant_id=active_tenant_id,
            requested_purpose=AccountPurpose.TENANT_FINANCIAL,
            requested_environment="PRODUCAO", registry=registry,
        )
        return _decode(_read_credential(CREDENTIAL_DIR, os.geteuid()),
                       official_tenant_id=official_tenant_id, binding=binding)
    except (FinancialSQLReleaseBlocked, AccountScopeRejected, CredentialBoundaryBlocked):
        raise _blocked() from None


async def verify_identity_simulated(*, credential: PreparedCredential,
                                    transport: httpx.MockTransport) -> bool:
    """Candidate identity-only protocol; exact MockTransport, no actual I/O.

    Only trusted test handlers may be supplied. Future live adapter requires
    separate approval and runtime egress custody.
    Does not issue ProviderCredentials, persist evidence or approve payments.
    """
    if (type(credential) is not PreparedCredential
            or type(credential._access_token) is not str
            or not _TOKEN.fullmatch(credential._access_token)
            or type(transport) is not httpx.MockTransport):
        raise _blocked()
    try:
        async with httpx.AsyncClient(transport=transport, trust_env=False,
                                     follow_redirects=False, timeout=5.0) as client:
            async with client.stream("GET", IDENTITY_URL, headers={
                "Authorization": "Bearer " + credential._access_token,
                "Accept": "application/json",
            }) as response:
                if response.status_code != 200:
                    raise _blocked()
                raw = bytearray()
                async for chunk in response.aiter_bytes():
                    raw.extend(chunk)
                    if len(raw) > _MAX_RESPONSE:
                        raise _blocked()
                data = json.loads(raw, object_pairs_hook=_unique)
                if (type(data) is not dict or type(data.get("id")) not in (str, int)
                        or str(data["id"]) != credential.provider_account_id
                        or data.get("site_id") != "MLB"):
                    raise _blocked()
        return True
    except Exception:
        raise _blocked() from None
