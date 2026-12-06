#!/usr/bin/env python3
"""F2-B-R4: reconcile pinned E6 evidence and inspect existing runtime custody.

Offline/read-only. No replacement receipts, no chmod/chown, no service
startup, no SQL, no role or ACL change, no credential export.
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

import frfinance_m18_15_f2b_oracle_preflight as r3
from frfinance_m18_15_f2b_readonly_supervisor import (
    Blocked, ORIGINAL, CANDIDATE, directory_identity, manifest, require,
)

PINS = dict(r3.PINS, E3_INTENT="96bea51bf677e4a06596a829874dbbcd695e9bd5c2ac9bafed460f14ab63c354",
            E3_RECEIPT="4dacc5d0e319f83c803974fee6abcf0fc70b5b5eb95420a819f57bcd593ad0f7")
R3_MANIFESTS = {
    ORIGINAL: (1674, "a203d13ed7c224a0325f74e72f71a078801a81eeb75bafb8ed086fe046af4a8f"),
    CANDIDATE: (1674, "4a1eb5dc7553bfd03dce020927d77f98b81e0c9bb59b5ff380b54765015bbc22"),
}
E6_NAME = re.compile(r"^\.?(?:m18[_-]h3d[_-]e6|fr[-_]?finance[-_]?e6)(?:[._-]|$)", re.I)
EVIDENCE_SUFFIX = re.compile(r"\.(?:json|receipt|intent|manifest)$", re.I)
EVIDENCE_ROOTS = (Path("/root"), Path("/var/backups"), Path("/var/lib/postgresql/18"), *r3.OWN_ROOTS)
RUNTIME_ROOT = Path("/opt/fr-finance")
RUNTIME_FILES = {
    "SOURCE": RUNTIME_ROOT / "current/backend/app/main.py",
    "VENV_ENTRY": RUNTIME_ROOT / "venv/bin/uvicorn",
    "VENV_CONFIG": RUNTIME_ROOT / "venv/pyvenv.cfg",
}
MAX_INVENTORY = 128


def out(key, value):
    print("R4_" + key + "=" + str(value), flush=True)


def e6_paths(roots):
    """Include E6 *.json even when basename does not contain receipt/intent.

    Only descend into explicitly E6-named directories, never PGDATA,
    symlinks or unrelated projects. No arbitrary search of home directories.
    """
    seen = set()
    count = 0
    stack = [(p, 0, False) for p in roots if p.is_dir() and not p.is_symlink()]
    while stack:
        folder, depth, scoped = stack.pop()
        if folder in (ORIGINAL, CANDIDATE):
            continue
        require(folder.resolve(strict=True) == folder, "R4_SEARCH_PATH")
        st = folder.lstat()
        identity = (st.st_dev, st.st_ino)
        if identity in seen:
            continue
        seen.add(identity)
        with os.scandir(folder) as entries:
            for entry in entries:
                count += 1
                require(count <= 20000, "R4_SEARCH_LIMIT")
                path = Path(entry.path)
                if path in (ORIGINAL, CANDIDATE):
                    continue
                name_match = E6_NAME.search(entry.name) is not None
                if entry.is_dir(follow_symlinks=False):
                    if depth < 3 and (name_match or scoped) and entry.name not in r3.SKIP:
                        stack.append((path, depth + 1, True))
                elif (name_match or scoped) and EVIDENCE_SUFFIX.search(entry.name):
                    # Include a symlink as a rejected candidate, never read it.
                    yield path


def inventory(paths, read=r3.protected_bytes):
    found = {name: [] for name in PINS}
    inverse = {digest: name for name, digest in PINS.items()}
    rejected = []
    unmatched = []
    unique = sorted(set(paths))
    require(len(unique) <= MAX_INVENTORY, "R4_EVIDENCE_LIMIT")
    for path in unique:
        try:
            raw = read(path)
        except (OSError, Blocked):
            rejected.append(path)
            continue
        name = inverse.get(hashlib.sha256(raw).hexdigest())
        if name is None:
            unmatched.append(path)
        else:
            found[name].append(path)
    return found, rejected, unmatched


def metadata(path):
    require(r3.SAFE_PATH.fullmatch(str(path)) is not None, "R4_DISPLAY_PATH")
    st = path.lstat()
    kind = "DIR" if stat.S_ISDIR(st.st_mode) else "FILE" if stat.S_ISREG(st.st_mode) else "LINK" if stat.S_ISLNK(st.st_mode) else "OTHER"
    return f"{path}|{kind}|uid:{st.st_uid}|gid:{st.st_gid}|mode:{stat.S_IMODE(st.st_mode):04o}"


def fgh_intent_link(doc):
    require(doc.get("e3_receipt") == PINS["E3_RECEIPT"], "R4_FGH_E3_LINK")


def reconcile():
    scoped = set(e6_paths(EVIDENCE_ROOTS))
    # Preserve the previous bounded discovery too, for historical naming.
    paths = scoped | set(r3.evidence_paths(r3.OWN_ROOTS, r3.PARENT_ROOTS))
    found, rejected, unmatched = inventory(paths)
    out("EVIDENCE_CANDIDATES", len(paths))
    out("EVIDENCE_CUSTODY_REJECTED", len(rejected))
    out("EVIDENCE_UNMATCHED", len(unmatched))
    # Unknown files: only E6-scoped metadata; never dump contents or hashes.
    for path in rejected:
        if path in scoped:
            out("E6_REJECTED", metadata(path))
    for path in unmatched:
        if path in scoped:
            out("E6_UNMATCHED", metadata(path))
    docs = {}
    for label, files in found.items():
        if len(files) != 1:
            out(label, "MISSING_OR_UNREADABLE" if not files else "AMBIGUOUS")
            continue
        p = files[0]
        r3.receipt_digest(p, PINS[label])
        raw = r3.protected_bytes(p)
        require(hashlib.sha256(raw).hexdigest() == PINS[label], "R4_RECEIPT_CHANGED")
        docs[label] = r3.unique_json(raw)
        require(r3.SAFE_PATH.fullmatch(str(p)) is not None, "R4_RECEIPT_PATH")
        out(label, "PINNED")
        out(label + "_PATH", p)
        out(label + "_SCHEMA", r3.receipt_shape(docs[label]))
    if "FGH_INTENT" in docs:
        fgh_intent_link(docs["FGH_INTENT"])
        out("FGH_INTENT_E3_HASH_REFERENCE", "PASS")
        out("FGH_INTENT_E3_RECEIPT_BYTES", "PASS" if "E3_RECEIPT" in docs else "NOT_FOUND")
    out("PINNED_DOCUMENTS", f"{len(docs)}_OF_{len(PINS)}")
    # Do not interpret unknown receipt fields as acceptance. Even 5/5 is
    # only byte custody and one explicit link; historical manifest semantics
    # and the E2/E3/FGH transition chain still require review.
    out("HISTORICAL_MANIFEST_RECONCILIATION", "REVIEW_REQUIRED")
    require(len(docs) == len(PINS), "R4_PINNED_EVIDENCE_INCOMPLETE")


def path_chain(path):
    return list(reversed(path.parents)) + [path]


def runtime_paths(path):
    """Report lexical and resolved chains; don't trust a resolved path alone."""
    require(path.is_absolute() and path.is_relative_to(RUNTIME_ROOT), "R4_RUNTIME_SCOPE")
    resolved = path.resolve(strict=True)
    require(resolved.is_relative_to(RUNTIME_ROOT), "R4_RUNTIME_RESOLVED_SCOPE")
    return sorted(set(path_chain(path) + path_chain(resolved)), key=lambda p: (len(p.parts), str(p)))


def strict_component(st, leaf=False):
    if st.st_uid != 0:
        return False
    if stat.S_ISLNK(st.st_mode):
        return not leaf
    if leaf:
        return stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and not st.st_mode & 0o022
    return stat.S_ISDIR(st.st_mode) and not st.st_mode & 0o022


ACCESS_CODE = """import json, os, sys
paths = json.loads(sys.argv[1])
print(json.dumps([[os.access(p, os.R_OK), os.access(p, os.W_OK), os.access(p, os.X_OK)] for p in paths]))
"""


def access_as_runtime(paths):
    raw = r3.command(["/usr/sbin/runuser", "-u", "frfinance", "--",
                      "/usr/bin/python3", "-I", "-B", "-c", ACCESS_CODE,
                      json.dumps([str(p) for p in paths])])
    values = json.loads(raw)
    require(type(values) is list and len(values) == len(paths)
            and all(type(row) is list and len(row) == 3
                    and all(type(v) is bool for v in row) for row in values),
            "R4_ACCESS_FORMAT")
    return dict(zip(paths, values))


def runtime_custody():
    account = pwd.getpwnam("frfinance")
    require(account.pw_uid > 0 and account.pw_gid > 0
            and set(os.getgrouplist(account.pw_name, account.pw_gid)) == {account.pw_gid}
            and account.pw_shell in ("/usr/sbin/nologin", "/sbin/nologin", "/bin/false"),
            "R4_RUNTIME_IDENTITY")
    raw = r3.protected_bytes(r3.RUNTIME, runtime=True)
    _, flags, roles = r3.parse_runtime(raw)
    require(r3.protected_bytes(r3.RUNTIME, runtime=True) == raw, "R4_RUNTIME_ENV_CHANGED")
    out("RUNTIME_ENV_AND_ROLE_SCOPE", f"{flags}_FLAGS_{roles}_DSNS_PASS")
    ok = True
    for label, path in RUNTIME_FILES.items():
        try:
            chain = runtime_paths(path)
            access = access_as_runtime(chain)
            resolved = path.resolve(strict=True)
            before = [(p, p.lstat()) for p in chain]
            bad = []
            for p, st in before:
                leaf = p == path or p == resolved
                readable, writable, executable = access[p]
                # Require read/traversal for runtime and no effective write.
                # Leaf uvicorn also needs execute; pyvenv.cfg and main.py read.
                accessible = readable and (executable if not leaf or label == "VENV_ENTRY" else True)
                link_ok = True
                if stat.S_ISLNK(st.st_mode):
                    target = Path(os.readlink(p))
                    direct = Path(os.path.abspath(p.parent / target))
                    link_ok = (p == RUNTIME_ROOT / "current"
                               and direct.is_relative_to(RUNTIME_ROOT)
                               and direct.resolve(strict=True) == direct
                               and direct.is_dir())
                if (not strict_component(st, leaf=leaf) or not link_ok or writable or not accessible):
                    bad.append(p)
                    out(label + "_CUSTODY_FAILURE",
                        metadata(p) + "|runtime:" + "".join(c if v else "-" for c, v in zip("rwx", access[p])))
            require(path.resolve(strict=True) == resolved and all(
                (old.st_dev, old.st_ino, old.st_mode, old.st_uid, old.st_gid, old.st_ctime_ns) ==
                (new.st_dev, new.st_ino, new.st_mode, new.st_uid, new.st_gid, new.st_ctime_ns)
                for p, old in before for new in [p.lstat()]), "R4_RUNTIME_PATH_DRIFT")
            if bad:
                out(label, "CUSTODY_BLOCKED")
                ok = False
            else:
                out(label, "PATH_CUSTODY_PASS_NOT_FULL_TREE_ATTESTATION")
        except (OSError, Blocked, RuntimeError, ValueError) as exc:
            out(label, "BLOCKED_" + type(exc).__name__)
            ok = False
    out("RUNTIME_FULL_SOURCE_AND_VENV_SHA", "NOT_ATTESTED")
    require(ok, "R4_RUNTIME_CUSTODY_INCOMPLETE")


def verify_r3_manifests():
    identity = directory_identity(ORIGINAL, CANDIDATE)
    for p, expected in R3_MANIFESTS.items():
        require(manifest(p) == expected, "R4_R3_MANIFEST_DRIFT")
    require(directory_identity(ORIGINAL, CANDIDATE) == identity, "R4_PG_IDENTITY_DRIFT")
    return identity


def collect(label, fn):
    try:
        fn()
    except Exception as exc:
        out(label, "BLOCKED_" + type(exc).__name__)
        if isinstance(exc, (Blocked, RuntimeError)) and re.fullmatch(r"[A-Z0-9_]{1,100}", str(exc)):
            out(label + "_REASON", str(exc))
        return False
    out(label, "COLLECTED")
    return True


def main():
    require(sys.argv[1:] == ["--oracle-offline-reconcile"], "R4_MODE")
    require(os.geteuid() == 0 and platform.machine() == "aarch64", "R4_ORACLE_ROOT_ARM64")
    require("VERSION_CODENAME=noble" in Path("/etc/os-release").read_text().splitlines(), "R4_OS")
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    r3.vm_identity()
    baseline = r3.host_snapshot()
    require(baseline[0] == r3.FIREWALL_PIN and baseline[1][-1] == r3.CONTROL_PIN, "R4_HOST_BASELINE_DRIFT")
    identity = verify_r3_manifests()
    out("R3_CURRENT_PGDATA_MANIFESTS_BEFORE", "2_OF_2_PASS")
    try:
        evidence = collect("EVIDENCE", reconcile)
        custody = collect("RUNTIME", runtime_custody)
    finally:
        require(verify_r3_manifests() == identity, "R4_PGDATA_DRIFT")
        require(r3.host_snapshot() == baseline, "R4_FINAL_HOST_DRIFT")
        out("R3_CURRENT_PGDATA_MANIFESTS_AFTER", "2_OF_2_PASS")
        out("HOST_BASELINE_AFTER", "PASS")
    out("STATUS", "COLLECTED_REVIEW_REQUIRED" if evidence and custody else "INCOMPLETE_REVIEW_REQUIRED")
    out("ORACLE_START", "NOT_EXECUTED")
    out("DB_CONNECTIONS", "NONE")
    out("DB_WRITES", "NONE")
    out("PRODUCTION", "BLOCKED")
    return 0 if evidence and custody else 2


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        out("BLOCKED", type(exc).__name__)
        if isinstance(exc, (Blocked, RuntimeError)) and re.fullmatch(r"[A-Z0-9_]{1,100}", str(exc)):
            out("REASON", str(exc))
        sys.exit(1)
