#!/usr/bin/env python3
"""F2-B-R3: Oracle offline evidence collection, never a service starter.

No database connection, mount, network change, secret export, file creation
or restoration. Receipt discovery is bounded to FR Finance evidence paths.
Historical receipt hashes identify exact bytes, not semantic acceptance.
"""
import hashlib
import json
import os
from pathlib import Path
import platform
import pwd
import re
import resource
import stat
import sys

from frfinance_m18_15_f1_supervisor import command, host_snapshot, vm_identity
from frfinance_m18_15_f2b_readonly_supervisor import (
    Blocked, ORIGINAL, CANDIDATE, directory_identity, manifest, require, targets,
)
from frfinance_m18_15_f2b_mount_rollback import receipt_digest

PINS = {
    "E2_RECEIPT": "3e4dba95352dad76e2c2e1331f5d1ede52077cf0dd1a5c19f36ff10d744c6b64",
    "FGH_INTENT": "5674a6f9f31f64f44837d8e8798502e10b27a853bd2d4dbb707a7fbea898a21f",
    "FGH_RECEIPT": "fabbccac5909539d587efb58bc781fb9a4c60f096b2301cb389453e1165516bb",
}
CONTROL_PIN = "a121fb7752e2078fbd9b073b94dbcf1186111ae81c7fcf0cde0a803d07dd13cc"
FIREWALL_PIN = "04aae6c0dbf2a8c8260ea2477562b86a0248da7129bf975fff3100c0f47ac621"
PG_BIN = Path("/usr/lib/postgresql/18/bin")
CONFIG = Path("/etc/postgresql/18/frfinance/postgresql.conf")
RUNTIME = Path("/run/fr-finance/runtime.env")
OWN_ROOTS = (
    Path("/var/lib/fr-finance"), Path("/var/lib/frfinance"),
    Path("/var/backups/fr-finance"), Path("/var/backups/frfinance"),
    Path("/opt/fr-finance"), Path("/etc/fr-finance"), Path("/run/fr-finance"),
)
PARENT_ROOTS = (Path("/var/backups"), Path("/var/lib/postgresql/18"), Path("/root"))
RELEVANT = re.compile(r"(?:fr[-_]?finance|m18|e6)", re.I)
EVIDENCE = re.compile(r"(?:receipt|intent)", re.I)
SKIP = {".git", "venv", ".venv", "node_modules", "__pycache__", "current",
        "backend", "base", "global", "pg_wal", "pg_tblspc"}
SAFE_PATH = re.compile(r"/[A-Za-z0-9._/-]{1,350}")
MAX_FILE = 2 * 1024 * 1024
FLAGS = {
    "ENVIRONMENT": "staging", "PIX_REAL": "OFF", "PAGAMENTOS_REAIS": "OFF",
    "ATIVACAO_REAL": "OFF", "FRCAIXINHA_TERMUX_LOCAL_API": "0",
    "FRCAIXINHA_TEST_AUTH": "0", "FRCAIXINHA_CI_ISOLATED": "0",
    "AI_STUDIO_M2040_CI_EVIDENCE_READS": "0",
    "FR_FINANCE_ACCESS_MAIL_ENABLE": "OFF", "FR_FINANCE_ACCESS_MAIL_WORKER": "OFF",
    "FR_FINANCE_PIX_REAL": "0", "FR_FINANCE_REAL_PAYMENTS": "OFF",
    "FR_FINANCE_REAL_USER_ACTIVATION": "0", "FRC_MP_OCI_STAGING_ENABLED": "0",
    "FRC_MP_ACCEPT_LIVE_NOTIFICATIONS": "0", "FR_FINANCE_REAL_MAIL": "0",
}
DSNS = {
    "frc_ai_app": "DATABASE_URL", "frc_ai_auth": "AUTH_DATABASE_URL",
    "frc_ai_verifier": "AUTH_VERIFIER_DATABASE_URL",
}
MARKERS = ("FR_FINANCE_STAGING_AUTH_GATE", "FR_FINANCE_AUTH_PRODUCTION_GATE",
           "APP_URL", "SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD")


def out(key, value):
    print(key + "=" + str(value), flush=True)


def protected_bytes(path, *, runtime=False):
    require(path.is_absolute() and path.resolve(strict=True) == path, "R3_FILE_PATH")
    for parent in path.parents:
        st = parent.lstat()
        require(stat.S_ISDIR(st.st_mode) and st.st_uid == 0
                and not st.st_mode & 0o022, "R3_PARENT_CUSTODY")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        require(stat.S_ISREG(st.st_mode) and st.st_uid == 0 and st.st_nlink == 1
                and not st.st_mode & 0o022 and 0 < st.st_size <= MAX_FILE,
                "R3_FILE_CUSTODY")
        if runtime:
            require(st.st_gid == 0 and stat.S_IMODE(st.st_mode) == 0o600,
                    "R3_RUNTIME_MODE")
        data = f.read(MAX_FILE + 1)
        end = os.fstat(f.fileno())
        require(len(data) == st.st_size and
                (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns) ==
                (end.st_dev, end.st_ino, end.st_size, end.st_mtime_ns, end.st_ctime_ns),
                "R3_FILE_CHANGED")
    return data


def parse_runtime(raw):
    require(len(raw) <= 128 * 1024, "R3_RUNTIME_SIZE")
    try:
        lines = raw.decode("utf-8", "strict").splitlines()
    except UnicodeError:
        raise Blocked("R3_RUNTIME_ENCODING") from None
    values = {}
    for line in lines:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = re.fullmatch(r"([A-Z][A-Z0-9_]*)='([^'\x00-\x1f\x7f]*)'", line)
        require(m is not None and m[1] not in values, "R3_RUNTIME_GRAMMAR")
        values[m[1]] = m[2]
    require(all(values.get(k) == v for k, v in FLAGS.items()), "R3_RUNTIME_FLAGS")
    require(values.get("AI_STUDIO_IN_APP_NOTIFICATIONS", "") in ("", "0", "NO", "OFF"),
            "R3_RUNTIME_NOTIFICATION")
    require(not any(values.get(k) for k in MARKERS), "R3_RUNTIME_MARKER_OR_MAIL")
    creds = targets({role: values.get(key) for role, key in DSNS.items()}, ci=False)
    signing = values.get("AUTH_SECRET", "")
    rate = values.get("AUTH_RATE_LIMIT_HMAC_KEY", "")
    require(all(len(k.encode("utf-8")) >= 32 and k.strip() for k in (signing, rate)),
            "R3_RUNTIME_KEY_LENGTH")
    require(len(set([t.password for t in creds] + [signing, rate])) == 5,
            "R3_RUNTIME_KEY_REUSE")
    # Extra keys are NOT inherited by any future worker. No values returned.
    return len(values), len(FLAGS), len(creds)


def evidence_paths(own_roots, parent_roots):
    seen = set()
    inspected = 0
    stack = []
    for root in own_roots:
        if root.is_dir() and not root.is_symlink():
            stack.append((root, 0, True))
    for root in parent_roots:
        if root.is_dir() and not root.is_symlink():
            stack.append((root, 0, False))
    while stack:
        folder, depth, inside = stack.pop()
        st = folder.lstat()
        require(stat.S_ISDIR(st.st_mode) and folder.resolve(strict=True) == folder,
                "R3_SEARCH_DIR")
        key = (st.st_dev, st.st_ino)
        if key in seen:
            continue
        seen.add(key)
        with os.scandir(folder) as entries:
            for entry in entries:
                inspected += 1
                require(inspected <= 20000, "R3_SEARCH_LIMIT")
                p = Path(entry.path)
                if p in (ORIGINAL, CANDIDATE) or entry.name in SKIP:
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if depth < 5 and (inside or RELEVANT.search(entry.name)):
                        stack.append((p, depth + 1, True))
                    continue
                if (entry.is_file(follow_symlinks=False)
                        and (inside or RELEVANT.search(entry.name))
                        and EVIDENCE.search(entry.name)
                        and entry.name.lower().endswith(".json")):
                    yield p


def discover(own_roots=OWN_ROOTS, parent_roots=PARENT_ROOTS):
    found = {label: [] for label in PINS}
    inverse = {v: k for k, v in PINS.items()}
    for path in evidence_paths(own_roots, parent_roots):
        try:
            raw = protected_bytes(path)
        except (OSError, Blocked):
            continue
        label = inverse.get(hashlib.sha256(raw).hexdigest())
        if label:
            found[label].append(path)
    return found


def unique_json(raw):
    def pairs(items):
        result = {}
        for k, v in items:
            require(k not in result, "R3_RECEIPT_DUPLICATE_KEY")
            result[k] = v
        return result
    try:
        value = json.loads(raw, object_pairs_hook=pairs)
    except (ValueError, UnicodeError):
        raise Blocked("R3_RECEIPT_JSON") from None
    require(type(value) is dict, "R3_RECEIPT_OBJECT")
    return value


def receipt_shape(value):
    """Only known structural field-name families, type and manifest digests."""
    result = []
    for k, v in sorted(value.items()):
        if re.search("secret|password|token|credential|dsn|private_key", k, re.I):
            continue
        if not (re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", k)
                and re.search(r"original|candidate|manifest|intent|receipt|"
                              r"checkpoint|status|result|sha256|rollback|entries|"
                              r"control|backup|before|after|path|version|state",
                              k, re.I)):
            continue
        kind = {str: "str", int: "int", bool: "bool", list: "list",
                dict: "dict", type(None): "null"}.get(type(v), "other")
        result.append(k + ":" + kind)
        if (type(v) is str and re.fullmatch(r"[a-f0-9]{64}", v)
                and re.search("manifest|control|receipt|intent", k, re.I)
                and not re.search("secret|password|token|key|dsn|credential", k, re.I)):
            result.append(k + "_DIGEST:" + v)
    return ",".join(result) or "NO_ALLOWLISTED_FIELDS"


def receipts():
    found = discover()
    good = True
    for label, paths in found.items():
        if len(paths) != 1:
            out("R3_" + label, "MISSING" if not paths else "AMBIGUOUS")
            good = False
            continue
        path = paths[0]
        require(SAFE_PATH.fullmatch(str(path)) is not None, "R3_RECEIPT_PATH_DISPLAY")
        receipt_digest(path, PINS[label])
        raw = protected_bytes(path)
        require(hashlib.sha256(raw).hexdigest() == PINS[label], "R3_RECEIPT_RACE")
        out("R3_" + label + "_PATH", path)
        out("R3_" + label + "_SHA256", PINS[label])
        out("R3_" + label + "_SCHEMA", receipt_shape(unique_json(raw)))
    require(good, "R3_PINNED_RECEIPTS_INCOMPLETE")


def pg_command(binary, *args, limit=30):
    return command(["/usr/sbin/runuser", "-u", "postgres", "--",
                    PG_BIN / binary, *args], limit=limit)


def control_fields(raw):
    fields = {}
    for line in raw.splitlines():
        if ":" in line:
            key, value = line.split(":", 1)
            fields[key.strip()] = value.strip()
    require(fields.get("Database cluster state") == "shut down", "R3_PG_NOT_CLEAN")
    ident = fields.get("Database system identifier", "")
    require(re.fullmatch(r"[0-9]{1,20}", ident) is not None, "R3_PG_SYSTEM_ID")
    require(fields.get("Data page checksum version") == "1", "R3_PG_CHECKSUMS_DISABLED")
    return ident


def pgdata():
    identity = directory_identity(ORIGINAL, CANDIDATE)
    original = manifest(ORIGINAL)
    candidate = manifest(CANDIDATE)
    ids = []
    for path in (ORIGINAL, CANDIDATE):
        ids.append(control_fields(pg_command("pg_controldata", path)))
        pg_command("pg_checksums", "--check", "-D", path, limit=240)
    require(ids[0] == ids[1], "R3_RECOVERY_SYSTEM_ID_MISMATCH")
    require(directory_identity(ORIGINAL, CANDIDATE) == identity
            and manifest(ORIGINAL) == original and manifest(CANDIDATE) == candidate,
            "R3_PGDATA_CHANGED")
    out("R3_PG18_OFFLINE_CHECKSUMS", "2_OF_2_PASS")
    out("R3_RECOVERY_SYSTEM_ID_MATCH", "PASS")
    for label, data in (("ORIGINAL", original), ("CANDIDATE", candidate)):
        out("R3_" + label + "_ENTRIES", data[0])
        out("R3_" + label + "_CURRENT_MANIFEST", data[1])
    out("R3_MANIFEST_FORMAT", "F2B_CURRENT_NOT_HISTORICAL")


def settings():
    # postgres -C reads configuration and exits; never starts a postmaster.
    # An explicit candidate data_directory prevents the original from being
    # selected by the existing host configuration. No config writes.
    keys = ("data_directory", "config_file", "hba_file", "ident_file",
            "ssl", "ssl_cert_file", "ssl_key_file", "ssl_ca_file",
            "ssl_min_protocol_version", "port", "listen_addresses",
            "unix_socket_directories", "external_pid_file", "log_directory",
            "logging_collector", "archive_mode", "archive_command",
            "restore_command", "primary_conninfo", "primary_slot_name",
            "shared_preload_libraries", "session_preload_libraries",
            "local_preload_libraries", "default_transaction_read_only")
    values = {}
    for key in keys:
        values[key] = pg_command("postgres", "-D", CANDIDATE,
                                 "-c", "config_file=" + str(CONFIG),
                                 "-c", "data_directory=" + str(CANDIDATE),
                                 "-C", key).strip()
    require(values["data_directory"] == str(CANDIDATE)
            and values["config_file"] == str(CONFIG), "R3_CONFIG_DATA_PATH")
    for key in ("hba_file", "ident_file", "ssl_cert_file", "ssl_key_file",
                "ssl_ca_file", "unix_socket_directories", "external_pid_file",
                "log_directory"):
        value = values[key]
        # These are path settings, not contents. Refuse arbitrary raw values.
        if not value:
            out("R3_CONFIG_" + key.upper(), "EMPTY")
        elif (re.fullmatch(r"[A-Za-z0-9._/-]{1,350}", value)
              and ".." not in Path(value).parts):
            out("R3_CONFIG_" + key.upper(), value)
        else:
            out("R3_CONFIG_" + key.upper(), "REVIEW_REQUIRED")
    for key, expected in (("ssl", "on"), ("port", "5433"),
                          ("listen_addresses", "127.0.0.1"),
                          ("default_transaction_read_only", "on"),
                          ("archive_mode", "off"), ("logging_collector", "off")):
        out("R3_CONFIG_" + key.upper(), "EXPECTED" if values[key] == expected
            else "REVIEW_REQUIRED")
    for key in ("archive_command", "restore_command", "primary_conninfo",
                "primary_slot_name", "shared_preload_libraries",
                "session_preload_libraries", "local_preload_libraries"):
        out("R3_CONFIG_" + key.upper(), "PRESENT_REVIEW" if values[key] else "EMPTY")
    out("R3_CONFIG_TLS_MINIMUM", "TLS12_OR_13" if values["ssl_min_protocol_version"]
        in ("TLSv1.2", "TLSv1.3") else "REVIEW_REQUIRED")
    out("R3_CONFIG_CANDIDATE_READBACK", "COLLECTED_NOT_START_APPROVAL")


def runtime():
    raw = protected_bytes(RUNTIME, runtime=True)
    count, flags, roles = parse_runtime(raw)
    require(protected_bytes(RUNTIME, runtime=True) == raw, "R3_RUNTIME_CHANGED")
    out("R3_RUNTIME_ENV_CUSTODY", "PASS")
    out("R3_RUNTIME_FLAGS", str(flags) + "_PASS_PLUS_NOTIFICATION_GUARD")
    out("R3_RUNTIME_DSN_SCOPE", str(roles) + "_OF_3_PASS")
    out("R3_RUNTIME_KEY_SEGREGATION", "5_OF_5_PASS")
    out("R3_RUNTIME_VARIABLE_COUNT", count)
    # No env hash, passwords, DSNs, values or CA contents emitted.
    account = pwd.getpwnam("frfinance")
    require(account.pw_uid > 0 and account.pw_gid > 0
            and set(os.getgrouplist(account.pw_name, account.pw_gid)) == {account.pw_gid}
            and account.pw_shell in ("/usr/sbin/nologin", "/sbin/nologin", "/bin/false"),
            "R3_RUNTIME_IDENTITY")
    out("R3_RUNTIME_OS_IDENTITY", "PASS")
    for label, p in (
        ("SOURCE", Path("/opt/fr-finance/current/backend/app/main.py")),
        ("VENV", Path("/opt/fr-finance/venv/bin/uvicorn")),
    ):
        resolved = p.resolve(strict=True)
        require(resolved.is_relative_to("/opt/fr-finance")
                and resolved.is_file(), "R3_RUNTIME_FILE_SCOPE")
        for parent in resolved.parents:
            st = parent.lstat()
            require(st.st_uid == 0 and not st.st_mode & 0o022, "R3_RUNTIME_SOURCE_CUSTODY")
        st = resolved.stat()
        require(st.st_uid == 0 and not st.st_mode & 0o022, "R3_RUNTIME_SOURCE_CUSTODY")
        out("R3_RUNTIME_" + label + "_PATH", "PRESENT_PROTECTED")
        out("R3_RUNTIME_" + label + "_SHA256",
            hashlib.sha256(resolved.read_bytes()).hexdigest())
    out("R3_RUNTIME_FULL_SHA", "NOT_ATTESTED")


def check(label, function):
    try:
        function()
    except Exception as exc:
        out("R3_" + label, "BLOCKED_" + type(exc).__name__)
        if isinstance(exc, (Blocked, RuntimeError)) and re.fullmatch(r"[A-Z0-9_]{1,100}", str(exc)):
            out("R3_" + label + "_REASON", str(exc))
        return False
    out("R3_" + label, "COLLECTED")
    return True


def main():
    require(sys.argv[1:] == ["--oracle-offline-readonly"], "R3_MODE")
    require(os.geteuid() == 0 and platform.machine() == "aarch64", "R3_ORACLE_ROOT_ARM64")
    require("VERSION_CODENAME=noble" in Path("/etc/os-release").read_text().splitlines(),
            "R3_ORACLE_OS")
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    vm_identity()
    baseline = host_snapshot()
    require(baseline[0] == FIREWALL_PIN and baseline[1][-1] == CONTROL_PIN,
            "R3_HOST_BASELINE_DRIFT")
    out("R3_VM_AND_OFFLINE_BASELINE", "PASS")
    results = []
    try:
        for label, fn in (("RECEIPTS", receipts), ("PGDATA", pgdata),
                          ("SETTINGS", settings), ("RUNTIME", runtime)):
            results.append(check(label, fn))
    finally:
        require(host_snapshot() == baseline, "R3_FINAL_HOST_DRIFT")
        out("R3_HOST_BASELINE_AFTER", "PASS")
    out("R3_PREFLIGHT", "COLLECTED_REVIEW_REQUIRED" if all(results) else "INCOMPLETE_REVIEW_REQUIRED")
    out("R3_ORACLE_START", "NOT_EXECUTED")
    out("R3_DB_CONNECTIONS", "NONE")
    out("R3_DB_WRITES", "NONE")
    out("PRODUCTION", "BLOCKED")
    return 0 if all(results) else 2


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        out("R3_BLOCKED", type(exc).__name__)
        if isinstance(exc, (Blocked, RuntimeError)) and re.fullmatch(r"[A-Z0-9_]{1,100}", str(exc)):
            out("R3_REASON", str(exc))
        sys.exit(1)
