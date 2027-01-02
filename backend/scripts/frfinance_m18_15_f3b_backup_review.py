#!/usr/bin/env python3
"""F3B1: verify existing M17A encrypted evidence, never access PostgreSQL.

This is a custody and comparison tool, not a backup/restore/cutover tool.
Only historical ciphertext pins are authoritative for byte identity.
A matching bundle does not prove current database state, freshness, restore
success, or equivalence of E6 physical and M17A logical contents.
"""
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import stat
import sys

BUNDLE = "M17A_20261204T000551Z_cXeE0RwL"
NAMES = ("database.dump.age", "globals.sql.age", "inventory.txt")
PINS = {
    "database.dump.age": (754433, "a6140a70887c0b23c6e6ab1b48c46e04bb8f47ea4ee936bfbb65883a63836c3c"),
    "globals.sql.age": (2582, "2b75d3f8fe0f7b3a0d908b9a537a76161219d88395e8de85228fceb9deb63611"),
}
AGE_HEADER = b"age-encryption.org/v1\n"
MAX = 4 * 1024 * 1024
RECEIPT_KEYS = {"schema", "bundle", "manifest_sha256", "inventory_sha256",
                "database_sha256", "globals_sha256", "result", "authority",
                "freshness", "semantic_equivalence", "deployment"}
class Blocked(RuntimeError):
    pass

def req(value, reason):
    if not value:
        raise Blocked(reason)

def digest(data):
    return hashlib.sha256(data).hexdigest()

def identity(st):
    return (st.st_dev, st.st_ino, st.st_uid, st.st_gid, st.st_mode,
            st.st_nlink, st.st_size, st.st_mtime_ns, st.st_ctime_ns)

def directory(path, owner, private=False):
    st = path.lstat()
    req(stat.S_ISDIR(st.st_mode) and st.st_uid == owner and
        not st.st_mode & (0o077 if private else 0o022), "DIRECTORY_CUSTODY")
    return st

def read_pinned_dir(fd, name, owner, maximum=MAX):
    req(name in (*NAMES, "SHA256SUMS"), "FILE_NAME")
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(name, flags, dir_fd=fd), "rb") as f:
        st = os.fstat(f.fileno())
        req(stat.S_ISREG(st.st_mode) and st.st_uid == owner and
            st.st_nlink == 1 and not st.st_mode & 0o077 and
            0 < st.st_size <= maximum, "FILE_CUSTODY")
        raw = f.read(maximum + 1)
        req(len(raw) == st.st_size and identity(os.fstat(f.fileno())) == identity(st),
            "FILE_DRIFT")
        return raw, identity(st)

def parse_manifest(raw):
    req(0 < len(raw) <= 4096, "MANIFEST_SIZE")
    try:
        lines = raw.decode("ascii").splitlines()
    except UnicodeError:
        raise Blocked("MANIFEST_ENCODING") from None
    result = {}
    for line in lines:
        m = re.fullmatch(r"([0-9a-f]{64}) [ *](database\.dump\.age|globals\.sql\.age|inventory\.txt)", line)
        req(m is not None and m[2] not in result, "MANIFEST_GRAMMAR")
        result[m[2]] = m[1]
    req(set(result) == set(NAMES), "MANIFEST_SCOPE")
    return result

def inspect_bundle(path, owner, anchor):
    # The pinned OS home is the trust boundary, not Android's system-owned
    # /data ancestors. Resolve its OS-provided alias once; no links below it.
    req(path.is_absolute() and path.name == BUNDLE and anchor.is_absolute()
        and path.is_relative_to(anchor) and path != anchor, "BUNDLE_PATH")
    relative = path.relative_to(anchor)
    req(".." not in relative.parts, "BUNDLE_PATH")
    anchor = anchor.resolve(strict=True)
    directory(anchor, owner)
    path = anchor / relative
    req(path.resolve(strict=True) == path, "BUNDLE_PATH")
    for p in path.parents:
        if p == anchor:
            break
        st = p.lstat()
        req(stat.S_ISDIR(st.st_mode) and st.st_uid == owner and
            not st.st_mode & 0o022, "PARENT_CUSTODY")
    start = directory(path, owner, private=True)
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        req(identity(os.fstat(fd)) == identity(start), "DIRECTORY_DRIFT")
        expected = set((*NAMES, "SHA256SUMS"))
        req(set(os.listdir(fd)) == expected, "BUNDLE_FILE_SET")
        manifest, ms = read_pinned_dir(fd, "SHA256SUMS", owner, 4096)
        sums = parse_manifest(manifest)
        observed = {"SHA256SUMS": ms}
        digests = {}
        for name in NAMES:
            raw, st = read_pinned_dir(fd, name, owner)
            h = digest(raw)
            req(h == sums[name], "MANIFEST_HASH")
            if name in PINS:
                size, pin = PINS[name]
                req(len(raw) == size and h == pin and raw.startswith(AGE_HEADER),
                    "CIPHERTEXT_PIN")
            observed[name] = st
            digests[name] = h
        req(set(os.listdir(fd)) == expected, "BUNDLE_FILE_SET_DRIFT")
        for name, st in observed.items():
            req(identity(os.stat(name, dir_fd=fd, follow_symlinks=False)) == st,
                "FILE_DRIFT")
        req(identity(os.fstat(fd)) == identity(start) and
            identity(path.lstat()) == identity(start), "DIRECTORY_DRIFT")
    finally:
        os.close(fd)
    return {
        "schema": "FR_FINANCE_F3B1_V1", "bundle": BUNDLE,
        "manifest_sha256": digest(manifest),
        "inventory_sha256": digests["inventory.txt"],
        "database_sha256": digests["database.dump.age"],
        "globals_sha256": digests["globals.sql.age"],
        "result": "HISTORICAL_CIPHERTEXT_PASS_REVIEW_REQUIRED",
        "authority": "TERMUX_UNCHANGED", "freshness": "NOT_ATTESTED",
        "semantic_equivalence": "NOT_ATTESTED", "deployment": "NOT_AUTHORIZED",
    }

def validate_receipt(report):
    req(type(report) is dict and set(report) == RECEIPT_KEYS, "RECEIPT_SCOPE")
    req(report["schema"] == "FR_FINANCE_F3B1_V1" and report["bundle"] == BUNDLE
        and report["result"] == "HISTORICAL_CIPHERTEXT_PASS_REVIEW_REQUIRED"
        and report["authority"] == "TERMUX_UNCHANGED"
        and report["freshness"] == report["semantic_equivalence"] == "NOT_ATTESTED"
        and report["deployment"] == "NOT_AUTHORIZED", "RECEIPT_STATUS")
    for key in ("manifest_sha256","inventory_sha256","database_sha256","globals_sha256"):
        req(type(report[key]) is str and re.fullmatch("[0-9a-f]{64}",report[key]),
            "RECEIPT_HASH")
    req(report["database_sha256"] == PINS["database.dump.age"][1] and
        report["globals_sha256"] == PINS["globals.sql.age"][1], "RECEIPT_PIN")

def compare(local, oracle):
    validate_receipt(local)
    validate_receipt(oracle)
    req(local == oracle, "BUNDLE_RECEIPTS_DIFFER")
    return "HISTORICAL_ENCRYPTED_BUNDLE_MATCH_REVIEW_REQUIRED"

def main(argv):
    if argv == ["--review"]:
        req(all(re.fullmatch("[0-9a-f]{64}", h) and 0 < n <= MAX
                for n,h in PINS.values()), "PIN_SCHEMA")
        print("F3B1_PIN_SCHEMA=PASS")
        print("F3B1_M17A_HISTORICAL_REFERENCE=PRESENT")
        print("F3B1_F1_E6_SEMANTIC_LINEAGE=REVIEW_REQUIRED")
    elif argv == ["--termux-readonly"]:
        req(os.environ.get("PREFIX") == "/data/data/com.termux/files/usr" and
            Path.home() == Path("/data/data/com.termux/files/home")
            and os.geteuid() != 0, "NATIVE_TERMUX")
        path=Path.home()/".local/share/fr-finance/dev-backups"/BUNDLE
        report=inspect_bundle(path,os.geteuid(),Path.home())
        validate_receipt(report)
        print("F3B1_RECEIPT="+json.dumps(report,sort_keys=True,separators=(",",":")))
    elif argv == ["--oracle-readonly"]:
        # Delivered only with verified VM identity and exact Git blobs;
        # never invoke from an unverified checkout.
        import pwd
        req(os.geteuid()==0 and platform.machine()=="aarch64" and
            "VERSION_CODENAME=noble" in Path("/etc/os-release").read_text().splitlines(),
            "ORACLE_MODE")
        sys.path.insert(0,str(Path(__file__).resolve().parent))
        import frfinance_m18_15_f1_supervisor as f1
        import frfinance_m18_15_f2b_oracle_preflight as r3
        import frfinance_m18_15_f2b_oracle_reconcile as r4
        import frfinance_m18_15_f2b_oracle_trial as r8
        f1.vm_identity()
        before=f1.host_snapshot()
        req(before[0]==r3.FIREWALL_PIN and before[1][-1]==r3.CONTROL_PIN,"HOST_BASELINE")
        ident=r4.verify_r3_manifests()
        r8.history_check(ident)
        owner=pwd.getpwnam("ubuntu")
        req(owner.pw_dir=="/home/ubuntu","ORACLE_OWNER")
        path=Path(owner.pw_dir)/".local/share/fr-finance/restore-backups"/BUNDLE
        report=inspect_bundle(path,owner.pw_uid,Path(owner.pw_dir))
        validate_receipt(report)
        req(f1.host_snapshot()==before and r4.verify_r3_manifests()==ident,"HOST_OR_PGDATA_DRIFT")
        print("F3B1_ORACLE_OFFLINE_PRESERVED=PASS")
        print("F3B1_RECEIPT="+json.dumps(report,sort_keys=True,separators=(",",":")))
    else:
        raise Blocked("MODE")
    print("F3B1_DB_CONNECTIONS=NONE")
    print("F3B1_DB_WRITES=NONE")
    print("F3B1_AUTHORITY=TERMUX_UNCHANGED")
    print("F3B1_FRESHNESS=NOT_ATTESTED")
    print("F3B1_RESTORE_AUTHORIZED=NO")
    print("F3B1_CUTOVER_AUTHORIZED=NO")
    print("F3B1_PRODUCTION=BLOCKED")
    return 0

if __name__=="__main__":
    try:
        rc=main(sys.argv[1:])
    except Exception as exc:
        print("F3B1_BLOCKED="+type(exc).__name__)
        if isinstance(exc,Blocked) and re.fullmatch("[A-Z0-9_]{1,80}",str(exc)):
            print("F3B1_REASON="+str(exc))
        print("F3B1_PRODUCTION=BLOCKED")
        rc=1
    sys.exit(rc)
