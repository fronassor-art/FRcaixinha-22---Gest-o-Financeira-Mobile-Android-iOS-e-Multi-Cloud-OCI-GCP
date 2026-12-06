#!/usr/bin/env python3
"""F2-B: executable mount/rollback primitive, CI fixtures only.

A read-only SQL transaction cannot protect the original PGDATA from startup.
Protect the original via a read-only bind in a private mount namespace;
use the distinct E6 candidate directly, not a host rename or exchange.
This rehearsal never starts PostgreSQL, consumes real secrets or mounts
an Oracle path. Operational receipt/configuration binding remains required.
"""
import errno
import hashlib
import os
from pathlib import Path
import pwd
import re
import signal
import shutil
import stat
import subprocess
import sys
import tempfile

from frfinance_m18_15_f2b_readonly_supervisor import (
    Blocked, directory_identity, manifest, require,
)

ENV = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C"}
RECEIPT_SHA = "fabbccac5909539d587efb58bc781fb9a4c60f096b2301cb389453e1165516bb"


def receipt_digest(path, expected):
    """Check bytes/custody, not the historical receipt's semantic claims."""
    require(re.fullmatch(r"[0-9a-f]{64}", expected) is not None,
            "F2B_RECEIPT_EXPECTED")
    require(path.is_absolute() and path.resolve(strict=True) == path,
            "F2B_RECEIPT_PATH")
    for parent in path.parents:
        st = parent.lstat()
        require(stat.S_ISDIR(st.st_mode) and st.st_uid == 0
                and not st.st_mode & 0o022, "F2B_RECEIPT_PARENT")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        require(stat.S_ISREG(st.st_mode) and st.st_uid == 0
                and st.st_nlink == 1 and not st.st_mode & 0o022
                and 0 < st.st_size <= 2 * 1024 * 1024, "F2B_RECEIPT_CUSTODY")
        data = f.read(2 * 1024 * 1024 + 1)
        end = os.fstat(f.fileno())
        require(len(data) == st.st_size and
                (end.st_size, end.st_mtime_ns, end.st_ctime_ns) ==
                (st.st_size, st.st_mtime_ns, st.st_ctime_ns),
                "F2B_RECEIPT_RACE")
    require(hashlib.sha256(data).hexdigest() == expected, "F2B_RECEIPT_HASH")
    return expected


def mount_rows(raw):
    rows = []
    for line in raw.splitlines():
        fields = line.split()
        require("-" in fields and len(fields) >= 10, "F2B_MOUNTINFO")
        sep = fields.index("-")
        require(sep >= 6, "F2B_MOUNTINFO")
        path = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), fields[4])
        rows.append((path, set(fields[5].split(",")), fields[6:sep]))
    return rows


def private_mounts(raw):
    rows = mount_rows(raw)
    require(bool(rows) and not any(
        tag.startswith(("shared:", "master:", "propagate_from:"))
        for _, _, tags in rows for tag in tags), "F2B_MOUNT_PROPAGATION")
    return rows


def protected_mount(raw, original):
    rows = private_mounts(raw)
    matches = [opts for path, opts, _ in rows if path == str(original)]
    require(len(matches) == 1 and {"ro", "nosuid", "nodev", "noexec"} <= matches[0]
            and "rw" not in matches[0], "F2B_ORIGINAL_NOT_READONLY")
    require(not any(path.startswith(str(original) + "/")
                    for path, _, _ in rows), "F2B_ORIGINAL_SUBMOUNT")


def run_cmd(args, timeout=15):
    return subprocess.run([str(a) for a in args], env=ENV, check=True,
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, timeout=timeout).stdout


def fixture_pair(work):
    account = pwd.getpwnam("nobody")
    for name in ("original", "candidate"):
        root = work / name
        root.mkdir(mode=0o700)
        (root / "PG_VERSION").write_text("18\n")
        (root / "pg_wal").mkdir()
        (root / "pg_tblspc").mkdir()
        (root / "probe").write_text("baseline\n")
        for item in (root, *root.rglob("*")):
            os.chown(item, account.pw_uid, account.pw_gid)
    return work / "original", work / "candidate"


def fixture_scope(original, candidate):
    require(os.environ.get("GITHUB_ACTIONS") == "true", "F2B_MOUNT_CI_ONLY")
    require(original.parent == candidate.parent
            and original.parent.parent == Path("/tmp")
            and original.parent.name.startswith("frfinance-f2b-mount-ci-")
            and original.name == "original" and candidate.name == "candidate",
            "F2B_MOUNT_FIXTURE_ONLY")
    directory_identity(original, candidate)


def worker(original, candidate, mode):
    fixture_scope(original, candidate)
    account = pwd.getpwnam("nobody")
    require(os.geteuid() == account.pw_uid and os.getegid() == account.pw_gid
            and not os.getgroups(), "F2B_MOUNT_WORKER_UID")
    status = Path("/proc/self/status").read_text()
    for key in ("CapEff", "CapPrm", "CapBnd"):
        require(re.search(r"^" + key + r":\s+0+$", status, re.M),
                "F2B_MOUNT_WORKER_CAPS")
    require(re.search(r"^NoNewPrivs:\s+1$", status, re.M), "F2B_MOUNT_WORKER_NNP")
    protected_mount(Path("/proc/self/mountinfo").read_text(), original)
    require((original / "probe").read_text() == "baseline\n", "F2B_MOUNT_READ")
    for path in (original / "probe", original / "forbidden"):
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        except OSError as exc:
            require(exc.errno == errno.EROFS, "F2B_MOUNT_WRITE_ERRNO")
        else:
            os.close(fd)
            raise Blocked("F2B_MOUNT_WRITE_ALLOWED")
    (candidate / "probe").write_text("candidate only\n")
    print("F2B_MOUNT_ORIGINAL_WRITE_DENIED=PASS", flush=True)
    if mode == "failure":
        return 23
    if mode == "signal":
        os.kill(os.getpid(), signal.SIGKILL)
    return 0


def namespace(original, candidate, parent, mode):
    fixture_scope(original, candidate)
    require(os.geteuid() == 0 and os.getpid() == 1
            and os.readlink("/proc/self/ns/mnt") != parent,
            "F2B_MOUNT_NAMESPACE_IDENTITY")
    before = Path("/proc/self/mountinfo").read_text()
    rows = private_mounts(before)
    require(not any(path == str(original) or path.startswith(str(original)+"/")
                    for path, _, _ in rows), "F2B_MOUNT_ALREADY_PRESENT")
    run_cmd(["mount", "--bind", original, original])
    try:
        run_cmd(["mount", "-o", "remount,bind,ro,nosuid,nodev,noexec", original])
        protected_mount(Path("/proc/self/mountinfo").read_text(), original)
        account = pwd.getpwnam("nobody")
        p = subprocess.run([
            "/usr/bin/setpriv", "--reuid=" + str(account.pw_uid),
            "--regid=" + str(account.pw_gid), "--clear-groups",
            "--bounding-set=-all", "--inh-caps=-all", "--ambient-caps=-all",
            "--no-new-privs", sys.executable, "-B", str(Path(__file__).resolve()),
            "--worker", str(original), str(candidate), mode],
            env=dict(ENV, GITHUB_ACTIONS="true"), stdin=subprocess.DEVNULL,
            timeout=15)
        expected = {"success": 0, "failure": 23, "signal": -signal.SIGKILL}[mode]
        require(p.returncode == expected, "F2B_MOUNT_WORKER_EXIT")
    finally:
        run_cmd(["umount", original])
    require(not any(path == str(original) for path, _, _ in
                    private_mounts(Path("/proc/self/mountinfo").read_text())),
            "F2B_MOUNT_REMAINED")
    print("F2B_MOUNT_NAMESPACE_CLEANUP=PASS", flush=True)


def rehearsal():
    require(os.environ.get("GITHUB_ACTIONS") == "true" and os.geteuid() == 0,
            "F2B_MOUNT_CI_ROOT")
    host = os.readlink("/proc/self/ns/mnt")
    for mode in ("success", "failure", "signal"):
        with tempfile.TemporaryDirectory(prefix="frfinance-f2b-mount-ci-", dir="/tmp") as tmp:
            work = Path(tmp)
            work.chmod(0o711)
            # Stage only reviewed code, root-owned and readable by the
            # unprivileged worker, independent of runner checkout permissions.
            staged = work / "code"
            staged.mkdir(mode=0o755)
            for filename in (Path(__file__).name,
                             "frfinance_m18_15_f2b_readonly_supervisor.py",
                             "frfinance_m18_15_f2_fastapi_transport_ci.py",
                             "frfinance_m18_15_private_https_ci.py"):
                dest = staged / filename
                shutil.copyfile(Path(__file__).resolve().parent / filename, dest)
                dest.chmod(0o444)
            original, candidate = fixture_pair(work)
            baseline = manifest(original)
            ident = directory_identity(original, candidate)
            proc = subprocess.Popen([
                "unshare", "--mount", "--pid", "--net", "--fork",
                "--kill-child=SIGKILL", "--mount-proc", "--propagation", "private",
                sys.executable, "-B", str(staged / Path(__file__).name),
                "--namespace", str(original), str(candidate), host, mode],
                env=dict(ENV, GITHUB_ACTIONS="true"), stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
            try:
                out, _ = proc.communicate(timeout=45)
            except BaseException:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.communicate(timeout=10)
                raise
            finally:
                require(os.readlink("/proc/self/ns/mnt") == host and
                        directory_identity(original, candidate) == ident and
                        manifest(original) == baseline, "F2B_MOUNT_HOST_DRIFT")
                require(not any(path == str(original) for path, _, _ in
                        mount_rows(Path("/proc/self/mountinfo").read_text())),
                        "F2B_MOUNT_HOST_LEAK")
            require(proc.returncode == 0, "F2B_MOUNT_NAMESPACE_EXIT")
            lines = out.decode().splitlines()
            require("F2B_MOUNT_ORIGINAL_WRITE_DENIED=PASS" in lines and
                    "F2B_MOUNT_NAMESPACE_CLEANUP=PASS" in lines and
                    (candidate / "probe").read_text() == "candidate only\n",
                    "F2B_MOUNT_EVIDENCE")
            print("F2B_MOUNT_" + mode.upper() + "=PASS", flush=True)
    print("F2B_MOUNT_ROLLBACK_CI=3_OF_3_PASS", flush=True)
    print("F2B_ORACLE_START=NOT_IMPLEMENTED PRODUCTION=BLOCKED", flush=True)


if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["--ci"]:
            rehearsal()
        elif len(sys.argv) == 6 and sys.argv[1] == "--namespace":
            namespace(Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4], sys.argv[5])
        elif len(sys.argv) == 5 and sys.argv[1] == "--worker":
            sys.exit(worker(Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4]))
        else:
            raise Blocked("F2B_MOUNT_MODE")
    except Exception as exc:
        print("F2B_MOUNT_BLOCKED=" + type(exc).__name__, flush=True)
        if isinstance(exc, Blocked):
            print("F2B_MOUNT_REASON=" + str(exc), flush=True)
        sys.exit(1)
