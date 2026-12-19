#!/usr/bin/env python3
"""R67 private E6 parent/worker. Not a native SSH dispatcher or receipt issuer.

Caller must own authenticated, approved, pinned staging and independent
capture evidence. Never alter the historical overlay marker allowlist.
"""
import contextlib
import os
from pathlib import Path
import platform
import re
import resource
import secrets
import shutil
import signal
import stat
import struct
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frfinance_m18_15_f3b4_backup as b
import frfinance_m18_15_f3b4_r5 as old
import frfinance_m18_15_f3b4_r65_transport_contract as c
import frfinance_m18_15_f3b4_r66_encrypted_session as session
import frfinance_m18_15_f3b3b_catalog_compare as overlay
import frfinance_m18_15_f3b3c_delivery as delivery

req = b.req
LOCK = Path("/run/frfinance-f3b3b-f3b4-lock")
MAGIC = b"FRFINANCE_R67_PRIVATE_WORKER_V1\n"
MARKER = "F3B4_R67_PRIVATE_COMPOSE=VERIFIED_NOT_PROMOTED"
# The pinned historical R8 mount_scope emits this before PG startup.
LOWER_MARKER = "R8_ORIGINAL_AND_CANDIDATE_LOWER_READONLY=PASS"
F1_DIAGNOSTIC = re.compile(rb"F1_SUBPROCESS=(?:IP|MOUNT|SS|SETPRIV) EXIT=-?[0-9]{1,3}")
RESULT = "E6_FRESH_PROTECTED_COMPOSE_VERIFIED_NOT_PROMOTED"


def pack(frames, expected):
    expected = c.checked_manifest(expected)
    req(type(frames) is dict and set(frames) == set(c.ROLES), "R67_FRAME_SCOPE")
    header = c.canonical(expected)
    req(0 < len(header) <= c.MAX_HEADER, "R67_HEADER")
    parts = [MAGIC, struct.pack(">I", len(header)), header]
    total = sum(map(len, parts))
    for role in c.ROLES:
        frame = frames[role]
        c.verify_frame(role, frame, expected)
        total += 4 + len(frame)
        req(total <= b.MAX_CIPHER, "R67_AGGREGATE_LIMIT")
        parts.extend((struct.pack(">I", len(frame)), frame))
    return b"".join(parts)


def unpack(raw, expected_digest):
    req(type(raw) is bytes and len(MAGIC) < len(raw) <= b.MAX_CIPHER
        and raw.startswith(MAGIC) and c.hexval(expected_digest, 64)
        and secrets.compare_digest(c.digest(raw), expected_digest), "R67_PRIVATE_BINDING")
    pos = len(MAGIC)

    def take(limit):
        nonlocal pos
        req(pos + 4 <= len(raw), "R67_LENGTH")
        n = struct.unpack(">I", raw[pos:pos+4])[0]
        pos += 4
        req(0 < n <= limit and pos+n <= len(raw), "R67_LENGTH")
        value = raw[pos:pos+n]
        pos += n
        return value

    header = take(c.MAX_HEADER)
    import json
    try:
        expected = c.checked_manifest(json.loads(header.decode("ascii"), object_pairs_hook=c.unique))
    except (UnicodeError, ValueError, RecursionError):
        raise b.Blocked("R67_MANIFEST") from None
    req(c.canonical(expected) == header, "R67_CANONICAL")
    frames = {role: take(b.MAX_FRAME) for role in c.ROLES}
    req(pos == len(raw), "R67_TRAILING")
    for role in c.ROLES:
        c.verify_frame(role, frames[role], expected)
    return frames, expected


FAILURE = b"F3B4_R67_WORKER_FAILURE="
PHASES = ("SCOPE", "UNPACK", "PREPARE", "NAMESPACE_INIT", "COMPOSE", "NAMESPACE_FINALIZE", "COMPLETE")
# Only fixed guard identifiers or classified exception types, never stderr,
# SQL, archive contents, paths or exception messages from external tools.
WORKER_CODE = re.compile(
    r"(?:R(?:1|2|3|4|5|8|9|10|12|13|14|15|16|19|20|21|63|65|66|67)_[A-Z0-9_]{1,44}"
    r"|PG_CONFIG_[A-Z0-9_]{1,30}|PG_STARTUP|PG_STOP_FAILED|PG_STOP_TIMEOUT"
    r"|PROCESS_TIMEOUT|PROCESS_INPUT_CLOSED|PROCESS_LIMIT|INPUT_LIMIT|OUTPUT_LIMIT"
    r"|NAMESPACE_INIT|NAMESPACE_IDENTITY|NAMESPACE_EXTERNAL_ROUTE|RESTORE_MODE|OPERATION_MARKER|OPERATION_SCOPE|TCP_LISTENER"
    r"|F2B_ORIGINAL_NOT_READONLY|F2B_ORIGINAL_SUBMOUNT|PG_SOCKET_DIRECTORY_CUSTODY|PG_SOCKET_CUSTODY"
    r"|COMMAND_FAILED_(?:IP|MOUNT|SS|SETPRIV)|COMMAND_OUTPUT_LIMIT"
    r"|CANDIDATE_LOWER_DRIFT|LISTENER_REMAINS|SOCKET_REMAINS|PG_CATALOG_QUERY"
    r"|WORKER_INTERRUPTED|WORKER_IMPORT|WORKER_PERMISSION|WORKER_OS_ERROR"
    r"|WORKER_TYPE|WORKER_ATTRIBUTE|WORKER_NAME|WORKER_KEY|WORKER_VALUE|WORKER_INTERNAL"
    r"|WORKER_SUBPROCESS_EXIT|WORKER_SUBPROCESS_TIMEOUT)"
)


def worker_failure(exc, phase):
    req(phase in PHASES, "R67_FAILURE_PHASE")
    value = str(exc) if isinstance(exc, RuntimeError) else ""
    if not WORKER_CODE.fullmatch(value):
        value = next((code for cls, code in (
            (KeyboardInterrupt, "WORKER_INTERRUPTED"), (ImportError, "WORKER_IMPORT"),
            (subprocess.CalledProcessError, "WORKER_SUBPROCESS_EXIT"),
            (subprocess.TimeoutExpired, "WORKER_SUBPROCESS_TIMEOUT"),
            (PermissionError, "WORKER_PERMISSION"), (OSError, "WORKER_OS_ERROR"),
            (TypeError, "WORKER_TYPE"), (AttributeError, "WORKER_ATTRIBUTE"),
            (NameError, "WORKER_NAME"), (KeyError, "WORKER_KEY"),
            (ValueError, "WORKER_VALUE")) if isinstance(exc, cls)), "WORKER_INTERNAL")
    return FAILURE + (phase + ":" + value).encode("ascii") + b"\n"


def worker_result(rc, out):
    req(type(rc) is int and type(out) is bytes and len(out) <= 65536, "R67_WORKER_OUTPUT")
    lower = LOWER_MARKER.encode("ascii")
    if rc != 0:
        # The historical mount_scope prints its lower-layer proof before
        # startup/compose. It is NOT a terminal frame or success receipt.
        # Accept only the known optional prefix and at most one fixed F1
        # subprocess diagnostic before a single sanitized terminal failure.
        if not out:
            raise b.Blocked("R67_WORKER_NO_FRAME")
        req(out.endswith(b"\n"), "R67_WORKER_BAD_FAILURE")
        lines = out[:-1].split(b"\n")
        mounted = lines[0] == lower
        if mounted:
            lines.pop(0)
        if lines and F1_DIAGNOSTIC.fullmatch(lines[0]):
            lines.pop(0)
        if not lines:
            raise b.Blocked("R67_WORKER_NO_FRAME_AFTER_LOWER" if mounted else "R67_WORKER_NO_FRAME")
        if len(lines) == 1 and lines[0].startswith(FAILURE):
            try:
                phase, sep, value = lines[0][len(FAILURE):].decode("ascii").partition(":")
            except UnicodeError:
                raise b.Blocked("R67_WORKER_BAD_FAILURE") from None
            if (sep and phase in PHASES and WORKER_CODE.fullmatch(value)
                    and (not mounted or phase in PHASES[3:])):
                reason = "R67_WORKER_" + phase + "_" + value
                req(len(reason) <= 84, "R67_WORKER_BAD_FAILURE")
                raise b.Blocked(reason)
        raise b.Blocked("R67_WORKER_BAD_FAILURE")
    # Success requires the exact historical lower-layer marker, rollback,
    # historical operation marker, and R67 compose marker, in that order.
    # Reject extra output, missing or duplicate markers, and nonzero exits.
    wanted = ("\n".join([LOWER_MARKER, *old.MARKERS, MARKER]) + "\n").encode("ascii")
    req(out == wanted, "R67_WORKER_MARKERS")


def no_mounts(work, r8):
    req(not r8.ORIGINAL.is_mount() and not overlay.CANDIDATE.is_mount(), "R67_HOST_MOUNT_LEAK")
    # mkdtemp path contains no whitespace. Reject ALL nested mount points.
    prefix = str(work)
    for line in Path("/proc/self/mountinfo").read_text().splitlines():
        target = line.split()[4]
        req(target != prefix and not target.startswith(prefix + "/"), "R67_WORK_MOUNT_LEAK")


def run_overlay(frames, expected, lock, progress=lambda _:None):
    req(lock == LOCK, "R67_LOCK")
    raw = pack(frames, expected)
    delivery.prior_absent(owned=lock)
    r8 = overlay.helpers()
    state = old.baseline(r8)
    try:
        work = Path(tempfile.mkdtemp(prefix="frfinance-f2b-r8-f3b3b-", dir="/tmp"))
        try:
            work.chmod(0o711)
            argv = ["unshare", "--net", "--mount", "--pid", "--fork",
                "--kill-child=SIGKILL", "--mount-proc", "--propagation", "private",
                "/usr/bin/python3", "-I", "-B", "-S", str(Path(__file__).resolve()),
                "--namespace-worker", c.digest(raw), str(work),
                os.readlink("/proc/self/ns/net"), os.readlink("/proc/self/ns/mnt")]
            progress("WORKER_START")
            rc, out = b.run(argv, payload=raw, env=r8.ENV, limit=65536, timeout=600)
            progress("WORKER_RETURNED")
            worker_result(rc, out)
        finally:
            no_mounts(work, r8)
            shutil.rmtree(work)
            req(not work.exists(), "R67_WORK_CLEANUP")
    finally:
        old.preservation(r8, state)
        delivery.prior_absent(owned=lock)
    progress("OVERLAY_CLEANED")
    return RESULT


def stage_guard(lock):
    req(os.geteuid() == 0 and platform.machine() == "aarch64"
        and "VERSION_CODENAME=noble" in Path("/etc/os-release").read_text().splitlines()
        and lock == LOCK, "R67_REMOTE_ENV")
    for p in (lock, lock/"code"):
        st = p.lstat()
        req(p.resolve(strict=True) == p and stat.S_ISDIR(st.st_mode)
            and st.st_uid == 0 and stat.S_IMODE(st.st_mode) == 0o700, "R67_STAGE_CUSTODY")
    req(Path(__file__).resolve().parent == lock/"code", "R67_STAGE_SCOPE")
    delivery.custody(Path(__file__).resolve(), {0o400})
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    os.umask(0o077)
    delivery.vm_identity()
    delivery.prior_absent(owned=lock)
    old.tool_custody(old.AGE)
    old.tool_custody(old.KEYGEN)


def serve(head, captures, hashes, lock, fd, write_offer, progress=lambda _:None):
    """Invoked once by future pinned, authenticated outer delivery.

    No receipt: outer staging and lock removal must still be verified.
    """
    stage_guard(lock)
    expected = c.manifest(head, secrets.token_hex(32), captures, hashes)
    env = {"PATH": "/usr/bin:/bin", "LC_ALL": "C"}
    with tempfile.TemporaryDirectory(prefix="identity-", dir=lock) as tmp:
        identity = Path(tmp)/"age.key"
        b.checked([old.KEYGEN, "-o", str(identity)], env=env, limit=4096, reason="R67_KEYGEN")
        delivery.custody(identity, {0o600})
        recipient = b.checked([old.KEYGEN, "-y", str(identity)], env=env,
            limit=256, reason="R67_RECIPIENT").decode("ascii").strip()
        receiver = session.Session(expected, recipient)
        write_offer(old.offer(captures["reference"], head, expected["nonce"], recipient))
        frames, changed = receiver.receive(old.AGE, fd, identity, env)
        req(bool(changed), "R67_CHANGE_SCOPE")
        progress("RECEIVED")
    req(not Path(tmp).exists(), "R67_IDENTITY_CLEANUP")
    progress("IDENTITY_CLEANED")
    with contextlib.redirect_stdout(sys.stderr):
        result = run_overlay(frames, expected, lock, progress)
    delivery.prior_absent(owned=lock)
    req(result == RESULT, "R67_SUPERVISOR_RESULT")
    return result


def internal_worker(args, phase=None):
    phase = ["SCOPE"] if phase is None else phase
    req(len(args) == 5 and args[0] == "--namespace-worker", "R67_INTERNAL_MODE")
    _, digest, path, net, mount = args
    req(os.geteuid() == 0 and os.getpid() == 1 and not sys.stdin.isatty()
        and not sys.stdout.isatty() and os.readlink("/proc/self/ns/net") != net
        and os.readlink("/proc/self/ns/mnt") != mount, "R67_INTERNAL_SCOPE")
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    os.umask(0o077)
    def interrupted(signum, frame):
        raise KeyboardInterrupt("R67_INTERRUPTED")
    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(sig, interrupted)
    phase[0] = "UNPACK"
    raw = sys.stdin.buffer.read(b.MAX_CIPHER+1)
    frames, expected = unpack(raw, digest)
    work = Path(path)
    phase[0] = "PREPARE"
    callback = session.operation(frames, expected, work, mount)
    def tracked(*args):
        phase[0] = "COMPOSE"
        callback(*args)
        phase[0] = "NAMESPACE_FINALIZE"
    phase[0] = "NAMESPACE_INIT"
    overlay.namespace(work, net, mount, restore_operation=tracked)
    phase[0] = "COMPLETE"
    # Only after existing namespace controlled stop and lower-manifest checks.
    print(MARKER, flush=True)


if __name__ == "__main__":
    phase = ["SCOPE"]
    try:
        internal_worker(sys.argv[1:], phase)
    except BaseException as exc:
        sys.stdout.buffer.write(worker_failure(exc, phase[0]))
        sys.stdout.buffer.flush()
        sys.exit(1)
