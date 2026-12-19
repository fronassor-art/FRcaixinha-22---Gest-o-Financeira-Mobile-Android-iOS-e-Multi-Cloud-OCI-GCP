#!/usr/bin/env python3
"""R66: three-frame encrypted session and existing E6 operation adapter.

No native/remote CLI. The caller must authenticate SSH, verify immutable
code and capture pins, own the exclusive host lock, ephemeral age identity,
namespace lifecycle and preservation checks. A session result is NOT a receipt.
"""
import hashlib
import os
from pathlib import Path
import select
import struct
import threading
import time
import frfinance_m18_15_f3b4_backup as b
import frfinance_m18_15_f3b4_r1 as r1
import frfinance_m18_15_f3b4_r2 as r2
import frfinance_m18_15_f3b4_r3 as r3
import frfinance_m18_15_f3b4_r5 as wire
import frfinance_m18_15_f3b4_r15 as data
import frfinance_m18_15_f3b4_r19 as typed
import frfinance_m18_15_f3b4_r63_fresh_compose as compose
import frfinance_m18_15_f3b4_r65_transport_contract as contract
import frfinance_m18_15_f3b3b_catalog_compare as overlay

req = b.req
MAGIC = b"FRFINANCE_R66_RECIPIENT_V1\n"


def prefix(role, expected, recipient):
    req(role in contract.ROLES, "R66_ROLE")
    return MAGIC + r1.binding(expected["captures"][role],
        expected["source_head"], expected["nonce"], recipient)


def seal(age, role, frame, expected, recipient, env):
    expected = contract.checked_manifest(expected)
    raw = prefix(role, expected, recipient) + contract.encode(role, frame, expected)
    # Use the historical age bounds without relaxing any existing limits.
    req(len(raw) <= b.MAX_FRAME, "R66_FRAME_LIMIT")
    return wire.request(b.encrypt(age, raw, ["--recipient", recipient], env))


def read_packets(fd, timeout=300):
    """Read exactly three bounded encrypted records and require EOF."""
    req(type(timeout) in (int, float) and 0 < timeout <= 300, "R66_TIMEOUT")
    end = time.monotonic() + timeout
    records = []
    for _ in contract.ROLES:
        header = wire.read_exact(fd, len(wire.REQUEST) + 36, end)
        req(header.startswith(wire.REQUEST), "R66_WIRE_HEADER")
        size = struct.unpack(">I", header[len(wire.REQUEST):len(wire.REQUEST)+4])[0]
        req(0 < size <= b.MAX_CIPHER, "R66_WIRE_SIZE")
        record = header + wire.read_exact(fd, size, end)
        wire.decode_request(record)
        records.append(record)
    left = end - time.monotonic()
    req(left > 0 and bool(select.select([fd], [], [], left)[0]), "R66_EOF_TIMEOUT")
    req(os.read(fd, 1) == b"", "R66_EXTRA_INPUT")
    return tuple(records)


class Session:
    """One-shot receiver. Even malformed or interrupted input consumes it.

    expected is supplied by the authenticated supervisor, NOT inferred from
    ciphertext. age alone does not authenticate the sender. The supervisor
    must supply a new challenge and recipient for every operational session.
    """
    def __init__(self, expected, recipient):
        self._expected = contract.checked_manifest(expected)
        prefix(contract.ROLES[0], self._expected, recipient)
        self._recipient = recipient
        self._lock = threading.Lock()
        self._used = False

    def receive(self, age, fd, identity, env, *, timeout=300):
        with self._lock:
            req(not self._used, "R66_SESSION_CONSUMED")
            self._used = True
        req(isinstance(identity, Path) and identity.is_absolute(), "R66_IDENTITY")
        records = read_packets(fd, timeout)
        packets = []
        for role, record in zip(contract.ROLES, records):
            cipher, _ = wire.decode_request(record)
            raw = b.decrypt(age, cipher, ["--identity", str(identity)], env)
            binding = prefix(role, self._expected, self._recipient)
            req(raw.startswith(binding) and len(raw) > len(binding), "R66_RECIPIENT_BINDING")
            packets.append(raw[len(binding):])
        return contract.receive(packets, self._expected)


def operation(frames, expected, work, parent_mount):
    """Adapter for the existing E6 namespace callback; never launches it.

    Only the protected archive supplies SQL. Fresh data is extracted through
    R15, composed by R63 and restored in one transaction on the private socket.
    The outer supervisor must still confirm rollback and host preservation.
    """
    expected = contract.checked_manifest(expected)
    req(type(frames) is dict and set(frames) == set(contract.ROLES), "R66_FRAME_SCOPE")
    reference = contract.verify_frame("reference", frames["reference"], expected)[1]
    protected_archive, protected = contract.verify_frame("protected", frames["protected"], expected)
    fresh_archive, fresh = contract.verify_frame("fresh", frames["fresh"], expected)
    compose.plan(reference, protected, fresh)

    def run(r8, lower, sock, _psql):
        def guard():
            r3.assert_overlay(r8, work, lower, sock, parent_mount)

        guard()
        psql = r8.unprivileged("postgres", r8.r3.PG_BIN / "psql",
            "-X", "-w", "-qAt", "-v", "ON_ERROR_STOP=1",
            "-h", str(sock), "-p", "5433", "-U", "frc_ai_owner",
            "-d", b.SOURCE, "-f", "-")
        restore_tool = r8.unprivileged("postgres", r8.r3.PG_BIN / "pg_restore")

        def report():
            guard()
            raw = b.checked(psql, payload=r2.oracle_capture_sql().encode(),
                env=overlay.ENV, limit=b.MAX_REPORT, timeout=180, reason="R66_REPORT")
            b.parse(raw)
            return raw

        def read_metadata():
            guard()
            raw=b.checked(psql,payload=typed.meta.sql("oracle").encode(),
                env=overlay.ENV,limit=typed.meta.LIMIT,timeout=120,reason="R66_TYPED_METADATA")
            return typed.meta.parse(raw)

        def typed_query(sql):
            guard()
            return b.checked(psql,payload=sql,env=overlay.ENV,
                limit=b.MAX_REPORT,timeout=180,reason="R66_TYPED_QUERY")

        def extract(archive):
            guard()
            return data.extract(restore_tool, archive, overlay.ENV)

        def render(archive):
            guard()
            req(archive == protected_archive, "R66_PROTECTED_TEMPLATE_ONLY")
            return b.checked([*restore_tool, "--clean", "--if-exists", "--file=-"],
                payload=archive, env=overlay.ENV, limit=b.MAX_DUMP,
                timeout=300, reason="R66_RENDER")

        def restore(script):
            guard()
            env = dict(overlay.ENV)
            env["PGOPTIONS"] = "-c default_transaction_read_only=off -c statement_timeout=120000 -c lock_timeout=2000"
            b.checked([*psql, "--single-transaction"], payload=script,
                env=env, limit=b.MAX_REPORT, timeout=300, reason="R66_RESTORE")
            guard()

        result = compose.rehearse(reference, protected, fresh,
            protected_archive, fresh_archive, extract, render, report, restore, guard,
            read_metadata=read_metadata,typed_query=typed_query)
        req(result["protected_catalog"] == "EXACT" and result["current_content"] == "EXACT"
            and result["production"] == "BLOCKED", "R66_POSTCONDITION")
        guard()
        # No external success marker or receipt at this inner boundary.
    return run


if __name__ == "__main__":
    raise SystemExit("R66_NO_OPERATIONAL_CLI")
