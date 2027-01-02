"""M42020: offline OCI process correlation, never live attestation."""
from dataclasses import dataclass
import re
from .oci_staging_unit_evidence import UNIT, review_unit_snapshot

REF = frozenset("host_fingerprint boot_id source_sha release_digest exe_digest exe_path uid gid argv0".split())
SAMPLE = REF | frozenset("pid main_pid start_ticks uid_set gid_set groups cwd cgroup argv netns no_new_privs cap_effective cap_permitted cap_ambient listeners".split())
SOCKET = frozenset("protocol address port pid inode netns".split())
ARGV = ["/opt/fr-finance/venv/bin/uvicorn", "app.main:app", "--host",
        "127.0.0.1", "--port", "8000", "--workers", "1"]


class ProcessEvidenceBlocked(ValueError):
    """Fixed reason codes; no submitted values."""


@dataclass(frozen=True)
class ProcessEvidenceReview:
    sample_count: int = 2
    snapshot_consistent: bool = True
    live_attested: bool = False
    deployment_authorized: bool = False
    production_authorized: bool = False


def require(ok, reason):
    if not ok:
        raise ProcessEvidenceBlocked("PROCESS_" + reason)


def match(value, pattern):
    return type(value) is str and re.fullmatch(pattern, value) is not None


def positive(value, limit=2**63):
    return type(value) is int and 0 < value < limit


def fields(value, expected):
    require(type(value) is dict and value.keys() == expected, "FIELDS")


def review_process_observations(*, reference, before, after, unit_snapshot, unit_fragment):
    """Compare normalized observations with a separately reviewed reference.

    Inputs are not authenticated. Hashes are claims until measured by a
    trusted collector; equality cannot exclude changes between samples.
    Only process-owned TCP listeners, not the whole host, are represented.
    """
    fields(reference, REF)
    for key in ("host_fingerprint", "release_digest", "exe_digest"):
        require(match(reference[key], r"[0-9a-f]{64}"), "DIGEST")
    require(match(reference["source_sha"], r"[0-9a-f]{40}"), "SHA")
    require(match(reference["boot_id"], r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"), "BOOT")
    require(all(positive(reference[k], 2**32-1) for k in ("uid", "gid")), "PRIVILEGED_ID")
    require(match(reference["exe_path"], r"/usr/bin/python3(?:\.[0-9]+)?"), "INTERPRETER")
    require(type(reference["argv0"]) is str and reference["argv0"] in (
        "/opt/fr-finance/venv/bin/python", "/opt/fr-finance/venv/bin/python3",
        "/opt/fr-finance/venv/bin/python3.12"), "ARGV0")
    review_unit_snapshot(unit_snapshot, unit_fragment)
    line = next(s for s in unit_snapshot.splitlines() if s.startswith("ExecStart="))
    pid_match = re.search(r" ; pid=([0-9]{1,19}) ; code=", line)
    require(pid_match is not None, "UNIT_PID_FORMAT")
    pid = int(pid_match.group(1))
    require(positive(pid), "UNIT_NOT_RUNNING")
    for sample in (before, after):
        fields(sample, SAMPLE)
        require(all(type(sample[k]) is type(reference[k]) and sample[k] == reference[k]
                    for k in REF), "REFERENCE_MISMATCH")
        require(all(positive(sample[k]) for k in ("pid", "main_pid", "start_ticks", "netns")), "ID")
        require(sample["pid"] == sample["main_pid"] == pid, "PID_MISMATCH")
        for key, expected in (("uid_set", reference["uid"]), ("gid_set", reference["gid"])):
            v = sample[key]
            require(type(v) is list and len(v) == 4 and
                    all(type(x) is int and x == expected for x in v), "EFFECTIVE_ID")
        groups = sample["groups"]
        require(type(groups) is list and len(groups) <= 1 and
                all(type(x) is int and x == reference["gid"] for x in groups), "GROUPS")
        require(sample["cwd"] == "/opt/fr-finance/current/backend" and
                sample["cgroup"] == "/system.slice/" + UNIT, "PATH_CGROUP")
        require(type(sample["argv"]) is list and sample["argv"] == [reference["argv0"], *ARGV], "ARGV")
        require(sample["no_new_privs"] is True, "NO_NEW_PRIVS")
        require(all(type(sample[k]) is int and sample[k] == 0 for k in
                    ("cap_effective", "cap_permitted", "cap_ambient")), "CAPABILITIES")
        sockets = sample["listeners"]
        require(type(sockets) is list and len(sockets) == 1, "LISTENER_COUNT")
        sock = sockets[0]
        fields(sock, SOCKET)
        require(sock["protocol"] == "tcp" and sock["address"] == "127.0.0.1" and
                type(sock["port"]) is int and sock["port"] == 8000, "BIND")
        require(all(positive(sock[k]) for k in ("pid", "inode", "netns")) and
                sock["pid"] == pid and sock["netns"] == sample["netns"], "LISTENER_OWNER")
    require(before == after, "OBSERVATION_CHANGED")
    return ProcessEvidenceReview()
