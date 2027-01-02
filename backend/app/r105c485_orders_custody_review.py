"""R105C485 — review-only Orders socket and credential custody boundary.

No HTTP, PSP request, database, credential-file read, or route registration.
Attest a fixed Unix peer by connecting and closing without writing bytes.
A custody review never constructs ProviderCredentials or releases money.
"""
from __future__ import annotations
from dataclasses import dataclass
from hashlib import sha256
from hmac import compare_digest
import os
from pathlib import Path
import re
import socket
import stat
import struct
from uuid import UUID

from .m40840_financial_sql_release_no_go import require_nonproduction_financial_sql
from .mp_provider_account_contract import (
    AccountPurpose, MercadoPagoAccountBinding, review_provider_account_access,
)
from .pix_automation_contract import PixPaymentCommand, build_pix_command
from .r105c382_systemd_mp import PreparedCredential, CREDENTIAL_DIR, _TOKEN
from .r105c386_mp_identity import SOCKET_DIR, _peer_is_caddy
from .r105c484_private_orders_hop import PRIVATE_SOCKET

ORDERS_SOCKET = Path(PRIVATE_SOCKET)
HEX = re.compile(r"[0-9a-f]{64}\Z")


class OrdersCustodyBlocked(RuntimeError):
    pass


def _blocked():
    return OrdersCustodyBlocked("R105C485_ORDERS_CUSTODY_BLOCKED")


@dataclass(frozen=True)
class SocketReview:
    unix_peer_verified: bool = True
    request_sent: bool = False
    financial_authorization: bool = False


@dataclass(frozen=True)
class CredentialScopeReview:
    account_scope_verified: bool = True
    credential_format_verified: bool = True
    financial_authorization: bool = False
    network_authorized: bool = False


def _review_environment():
    env = os.environ
    require_nonproduction_financial_sql(env)
    if (env.get("PRODUCTION") != "BLOCKED"
            or not (env.get("ENVIRONMENT") == "staging"
                    or (env.get("ENVIRONMENT") == "ci"
                        and env.get("FRCAIXINHA_CI_ISOLATED") == "1"))):
        raise _blocked()


def review_credential_scope(*, credential, command, official_tenant_id,
                            binding, registry, expected_account_fingerprint):
    """Review only already-custodied memory and server-resolved metadata.

    The fingerprint and official tenant must come from independent operator
    evidence; the registry must be authoritative. This function does not
    read a secret, authenticate a session, or prove completeness of registry.
    """
    try:
        _review_environment()
        if (type(credential) is not PreparedCredential
                or type(command) is not PixPaymentCommand
                or type(official_tenant_id) is not UUID
                or type(binding) is not MercadoPagoAccountBinding
                or type(registry) is not tuple or not registry
                or credential.tenant_id != official_tenant_id
                or binding.tenant_id != official_tenant_id
                or command.obligation.tenant_id != official_tenant_id
                or credential.provider_account_id != binding.provider_account_id
                or command.obligation.provider_account_id != binding.provider_account_id
                or command.obligation.environment != "PRODUCAO"
                or type(credential._access_token) is not str
                or not _TOKEN.fullmatch(credential._access_token)
                or type(expected_account_fingerprint) is not str
                or not HEX.fullmatch(expected_account_fingerprint)
                or build_pix_command(command.obligation,
                    requested_cents=command.amount_cents,attempt=command.attempt)!=command):
            raise _blocked()
        review_provider_account_access(binding=binding,current_role="TENANT_ADMIN",
            active_tenant_id=official_tenant_id,
            requested_purpose=AccountPurpose.TENANT_FINANCIAL,
            requested_environment="PRODUCAO",registry=registry)
        if not compare_digest(sha256(binding.provider_account_id.encode("ascii")).hexdigest(),
                              expected_account_fingerprint):
            raise _blocked()
        return CredentialScopeReview()
    except Exception:
        raise _blocked() from None


def _precheck():
    # The existing Caddy DynamicUser service owns the directory and socket.
    # No caller-supplied paths, UID overrides or permissive ACL alternatives.
    parent = SOCKET_DIR.parent.lstat()
    directory = SOCKET_DIR.lstat()
    endpoint = ORDERS_SOCKET.lstat()
    owner = directory.st_uid
    if (ORDERS_SOCKET.parent != SOCKET_DIR
            or not stat.S_ISDIR(parent.st_mode) or parent.st_uid != 0
            or parent.st_mode & 0o022
            or not stat.S_ISDIR(directory.st_mode) or owner in (0,os.geteuid())
            or directory.st_gid != os.getegid() or stat.S_IMODE(directory.st_mode)!=0o750
            or not stat.S_ISSOCK(endpoint.st_mode) or endpoint.st_uid != owner
            or endpoint.st_gid != os.getegid() or stat.S_IMODE(endpoint.st_mode)!=0o660):
        raise _blocked()
    for path in (SOCKET_DIR, ORDERS_SOCKET):
        if {"system.posix_acl_access","system.posix_acl_default"} & set(
                os.listxattr(path,follow_symlinks=False)):
            raise _blocked()
    return (owner,directory.st_dev,directory.st_ino,endpoint.st_dev,endpoint.st_ino)


def attest_orders_socket():
    """For later operator invocation inside the existing dedicated service.

    Connect then close, without HTTP or token. Not installed as an API route.
    A successful attestation is point-in-time evidence only; a future live
    adapter must repeat checks on its own connected descriptor before writing.
    """
    sock = None
    try:
        _review_environment()
        if (os.environ.get("ENVIRONMENT") != "staging"
                or os.environ.get("CREDENTIALS_DIRECTORY") != CREDENTIAL_DIR
                or os.environ.get("FR_FINANCE_REAL_PAYMENTS") != "OFF"
                or os.environ.get("FR_FINANCE_PIX_REAL") != "0"
                or os.environ.get("FR_FINANCE_REAL_USER_ACTIVATION") != "0"
                or os.environ.get("FRCAIXINHA_TEST_AUTH") not in (None,"","0","OFF")
                or os.geteuid() == 0):
            raise _blocked()
        endpoint = _precheck()
        sock = socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
        sock.settimeout(5)
        sock.connect(str(ORDERS_SOCKET))
        pid,uid,_ = struct.unpack("3i",sock.getsockopt(
            socket.SOL_SOCKET,socket.SO_PEERCRED,struct.calcsize("3i")))
        if not _peer_is_caddy(pid,uid,endpoint) or _precheck()!=endpoint:
            raise _blocked()
        return SocketReview()
    except Exception:
        raise _blocked() from None
    finally:
        if sock is not None:
            sock.close()
