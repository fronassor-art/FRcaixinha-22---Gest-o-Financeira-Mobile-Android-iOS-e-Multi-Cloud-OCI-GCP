"""R105C353: independent, root-custodied, time-limited manual receipt permit.

No permit is created by the application. The operator must install/revoke it
under the exclusive maintenance lock after separate approval. This is a
cooperative host maintenance barrier, not protection against a malicious root
or DBA who ignores the protocol. It does not authorize PSP or other writes.
"""
from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import json
import os
import socket
import stat
import time
from uuid import UUID

_PARENT = "/etc"
_DIR = "frfinance-manual-receipts"
_LOCK = "maintenance.lock"
_PERMIT = "authorization.json"
_HOST = "fr-finance-a1-always-free"
_RELEASE = "R105C353"
_ACTIONS = frozenset(("RECORD", "CONFIRM", "CONTEST", "REVERSE"))
_MAX_SECONDS = 7200
_MAX_BYTES = 4096


class ManualReleaseDenied(RuntimeError):
    """Constant failure reason; never expose permit data or credentials."""


def _need(ok):
    if not ok:
        raise ManualReleaseDenied("MANUAL_RELEASE_DENIED")


def _uuid_text(value):
    _need(type(value) is str)
    obj = UUID(value)
    _need(obj.int != 0 and str(obj) == value)
    return obj


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        _need(key not in result)
        result[key] = value
    return result


@dataclass(frozen=True)
class ManualPermit:
    permit_id: UUID
    tenant_id: UUID
    actions: frozenset
    not_before: int
    expires_at: int

    def require_scope(self, tenant, action):
        _need(isinstance(tenant, UUID) and tenant == self.tenant_id
              and type(action) is str and action in self.actions)


def parse_permit(data, *, now):
    """Exact non-secret document; validity cannot be extended by request data."""
    try:
        _need(type(data) is bytes and 0 < len(data) <= _MAX_BYTES)
        obj = json.loads(data.decode("ascii"), object_pairs_hook=_unique_object)
        _need(type(obj) is dict and set(obj) == {
            "release", "host", "scope", "permit_id", "tenant_id",
            "actions", "not_before", "expires_at",
        })
        _need(obj["release"] == _RELEASE and obj["host"] == _HOST
              and obj["scope"] == "MANUAL_HOMOLOGATION_ONLY")
        start, end = obj["not_before"], obj["expires_at"]
        _need(type(start) is int and type(end) is int
              and 0 < end-start <= _MAX_SECONDS and start <= now < end)
        actions = obj["actions"]
        _need(type(actions) is list and 0 < len(actions) <= len(_ACTIONS)
              and all(type(a) is str and a in _ACTIONS for a in actions)
              and len(set(actions)) == len(actions))
        return ManualPermit(_uuid_text(obj["permit_id"]), _uuid_text(obj["tenant_id"]),
                            frozenset(actions), start, end)
    except (ValueError, TypeError, KeyError, UnicodeError, RecursionError):
        raise ManualReleaseDenied("MANUAL_RELEASE_DENIED") from None


def _environment(env):
    from .member_readonly_pilot import pilot_configured
    from .runtime_role_boundary import scope, RuntimeRoleBlocked
    _need(os.geteuid() != 0 and socket.gethostname().split(".")[0] == _HOST
          and env.get("ENVIRONMENT") == "staging"
          and env.get("FRFINANCE_V23_READ_EXECUTE_PROFILE") == "R105C342_SUCCESSOR"
          and env.get("GITHUB_ACTIONS") != "true"
          and env.get("FRCAIXINHA_CI_ISOLATED") != "1"
          and env.get("FRCAIXINHA_TERMUX_LOCAL_API") != "1"
          and pilot_configured(env))
    try:
        scope(env.get("DATABASE_URL"), "frc_ai_app", env)
    except RuntimeRoleBlocked:
        raise ManualReleaseDenied("MANUAL_RELEASE_DENIED") from None


def _trusted_metadata(st, *, directory):
    _need(st.st_uid == 0 and not (st.st_mode & 0o022))
    if directory:
        _need(stat.S_ISDIR(st.st_mode))
    else:
        _need(stat.S_ISREG(st.st_mode) and st.st_nlink == 1
              and stat.S_IMODE(st.st_mode) in (0o444, 0o644))


def _same_entry(fd, parent, name, *, directory):
    actual = os.fstat(fd)
    entry = os.stat(name, dir_fd=parent, follow_symlinks=False)
    _trusted_metadata(actual, directory=directory)
    _trusted_metadata(entry, directory=directory)
    _need((actual.st_dev, actual.st_ino) == (entry.st_dev, entry.st_ino))


def _open_entry(parent, name, *, directory):
    flags = os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK
    if directory:
        flags |= os.O_DIRECTORY
    fd = os.open(name, flags, dir_fd=parent)
    try:
        _same_entry(fd, parent, name, directory=directory)
        return fd
    except BaseException:
        os.close(fd)
        raise


class _Lease:
    def __init__(self, parent, directory, lock):
        self.parent, self.directory, self.lock = parent, directory, lock
        self.permit = None

    def _read(self):
        _same_entry(self.directory, self.parent, _DIR, directory=True)
        _same_entry(self.lock, self.directory, _LOCK, directory=False)
        fd = _open_entry(self.directory, _PERMIT, directory=False)
        try:
            before = os.fstat(fd)
            _need(0 < before.st_size <= _MAX_BYTES)
            data = os.read(fd, _MAX_BYTES+1)
            after = os.fstat(fd)
            _need((before.st_size,before.st_mtime_ns,before.st_ctime_ns)
                  == (after.st_size,after.st_mtime_ns,after.st_ctime_ns)
                  and len(data) == before.st_size)
            _same_entry(fd, self.directory, _PERMIT, directory=False)
            return parse_permit(data, now=time.time())
        finally:
            os.close(fd)

    def recheck(self, env, tenant, action):
        try:
            _environment(env)
            current = self._read()
            _need(current == self.permit)
            current.require_scope(tenant, action)
        except (OSError, ValueError, TypeError, AttributeError):
            raise ManualReleaseDenied("MANUAL_RELEASE_DENIED") from None


@contextmanager
def hold_manual_release(env, *, tenant=None, action=None, expected=None):
    """Hold shared host lock through the transaction/commit or fail closed."""
    parent = directory = lock = None
    try:
        _environment(env)
        parent = os.open(_PARENT, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        _trusted_metadata(os.fstat(parent), directory=True)
        directory = _open_entry(parent, _DIR, directory=True)
        lock = _open_entry(directory, _LOCK, directory=False)
        _need(os.fstat(lock).st_size == 0)
        fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        lease = _Lease(parent, directory, lock)
        lease.permit = lease._read()
        if expected is not None:
            _need(lease.permit == expected)
        if tenant is not None or action is not None:
            lease.permit.require_scope(tenant, action)
    except (OSError, ValueError, TypeError, AttributeError, ManualReleaseDenied):
        for fd in (lock, directory, parent):
            if fd is not None:
                os.close(fd)
        raise ManualReleaseDenied("MANUAL_RELEASE_DENIED") from None
    try:
        yield lease
    finally:
        for fd in (lock, directory, parent):
            os.close(fd)


def peek_manual_release(env):
    with hold_manual_release(env) as lease:
        return lease.permit


def manual_http_allowed(env, tenant, action):
    try:
        with hold_manual_release(env, tenant=UUID(tenant), action=action):
            return True
    except (ValueError, ManualReleaseDenied):
        return False
