#!/usr/bin/env python3
"""F3B4-R3: restore operation inside the existing R8/E6 private overlay.

No public CLI, SSH dispatch, role creation or permanent write. The caller
must own the authenticated R2 session, the R8 host preservation checks and
the private namespace lifecycle. No success can authorize promotion.
"""
import os
from pathlib import Path
import frfinance_m18_15_f3b4_backup as b
import frfinance_m18_15_f3b4_r2 as gate
import frfinance_m18_15_f3b3b_catalog_compare as overlay

req = b.req


def protection_preflight(source, target):
    """Fail closed on security drift; aggregate equality alone is insufficient.

    Exact policy, ACL and default ACL digests prevent silently substituting
    a weaker policy. Equality of relation catalog is intentionally required
    until the object-level RLS delta is reviewed. No DDL auto-reconciliation.
    """
    a, z = b.parse(source), b.parse(target)
    for key in ("rls_tables", "forced_rls_tables"):
        req(a["context"][key] >= z["context"][key], "R3_RLS_DOWNGRADE")
    for key in ("policies", "acl", "default_acl", "relations"):
        req(a["catalog"][key] == z["catalog"][key], "R3_SECURITY_" + key.upper())
    gate.preflight(source, target)


def execute(archive, source, read_report, restore):
    protection_preflight(source, read_report())
    restore(archive)
    actual = read_report()
    gate.verify(source, actual)
    return actual


def assert_overlay(r8, work, lower, sock, parent_mount):
    req(os.geteuid() == 0 and os.getpid() == 1
        and os.readlink("/proc/self/ns/mnt") != parent_mount, "R3_NAMESPACE")
    req(work.parent == Path("/tmp") and work.name.startswith("frfinance-f2b-r8-f3b3b-")
        and lower == work / "lower" and sock == work / "sock"
        and work.resolve(strict=True) == work, "R3_WORK_SCOPE")
    raw = Path("/proc/self/mountinfo").read_text()
    r8.protected_mount(raw, r8.ORIGINAL)
    r8.protected_mount(raw, lower)
    mount = [line for line in raw.splitlines() if line.split()[4] == str(overlay.CANDIDATE)]
    req(len(mount) == 1, "R3_OVERLAY_MOUNT")
    fields = mount[0].split(" - ")
    req(len(fields) == 2 and fields[1].split()[0] == "overlay", "R3_OVERLAY_TYPE")
    options = set(fields[0].split()[5].split(","))
    req({"rw", "nosuid", "nodev", "noexec"} <= options and "ro" not in options,
        "R3_OVERLAY_OPTIONS")
    superopts = set(fields[1].split()[2].split(","))
    req({"lowerdir="+str(lower), "upperdir="+str(work/"upper"),
         "workdir="+str(work/"overlay-work")} <= superopts, "R3_OVERLAY_LAYERS")
    import pwd
    account = pwd.getpwnam("postgres")
    overlay.socket_custody(sock, account.pw_uid, account.pw_gid)
    req(not r8.f1.command(["ss", "-ltnH"]).strip()
        and not r8.f1.command(["ss", "-lunH"]).strip(), "R3_NETWORK_LISTENER")


def restore_args(r8, sock):
    req(sock.parent.parent == Path("/tmp") and sock.name == "sock"
        and sock.parent.name.startswith("frfinance-f2b-r8-f3b3b-"), "R3_SOCKET_SCOPE")
    return r8.unprivileged("postgres", r8.r3.PG_BIN/"pg_restore",
        "-w", "--host="+str(sock), "--port=5433", "--username=frc_ai_owner",
        "--dbname="+b.SOURCE, "--clean", "--if-exists", "--single-transaction",
        "--exit-on-error")


def worker(plain, head, work, parent_net, parent_mount, *, exact_initial=False,
           marker="F3B4_R3_PRIVATE_OVERLAY_RESTORE=VERIFIED_NOT_PROMOTED"):
    """Called only by the future authenticated supervisor within PID1.

    Archive and fingerprints are private bytes, never written to disk or
    returned on stdout. Existing namespace owns start/stop and lower manifest.
    """
    archive, source = b.unframe(plain, head)
    def operation(r8, lower, sock, psql):
        def check():
            assert_overlay(r8, work, lower, sock, parent_mount)
        def report():
            check()
            raw = b.checked(psql, payload=gate.oracle_capture_sql().encode(),
                env=overlay.ENV, limit=b.MAX_REPORT, timeout=180, reason="R3_OVERLAY_REPORT")
            b.parse(raw)
            return raw
        def restore(raw):
            check()
            # Explicit write transaction only on the proven private copy-on-
            # write target. No ALTER SYSTEM, role grants or RLS bypass.
            env = dict(overlay.ENV)
            env["PGOPTIONS"] = ("-c default_transaction_read_only=off "
                "-c statement_timeout=120000 -c lock_timeout=2000")
            b.checked(restore_args(r8, sock), payload=raw, env=env,
                limit=b.MAX_REPORT, timeout=300, reason="R3_OVERLAY_RESTORE")
            check()
        if exact_initial:gate.verify(source,report())
        execute(archive, source, report, restore)
    overlay.namespace(work, parent_net, parent_mount, restore_operation=operation,operation_marker=marker)
