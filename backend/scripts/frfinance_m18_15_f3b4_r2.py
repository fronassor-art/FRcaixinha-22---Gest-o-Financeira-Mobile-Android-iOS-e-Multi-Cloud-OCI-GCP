#!/usr/bin/env python3
"""F3B4-R2: one-shot authenticated-delivery protocol and restore engine.

The engine is exercised against the existing disposable PG18 CI. This module
does not open SSH, start PostgreSQL, change roles, or offer a restore CLI.
The E6 supervisor must own the session and the isolated overlay lifecycle;
a failed or interrupted session is never retried or promoted.
"""
import hashlib
import secrets
import threading
from pathlib import Path
import frfinance_m18_15_f3b4_backup as b
import frfinance_m18_15_f3b4_r1 as r1

REQ_GLOBAL = frozenset(("roles", "memberships", "extensions", "user_schemas"))
req = b.req


class Session:
    """In-memory capability owned by a single authenticated transport session.

    The expected ciphertext digest is obtained from the authenticated sender,
    not from the received packet. SHA256 alone is not sender authentication.
    No method returns archive content outside the trusted receiver.
    """
    def __init__(self, capture_head, delivery_head, recipient, *, challenge=None):
        self.challenge = secrets.token_hex(32) if challenge is None else challenge
        r1.binding(capture_head, delivery_head, self.challenge, recipient)
        self._binding = (capture_head, delivery_head, self.challenge, recipient)
        self._lock = threading.Lock()
        self._used = False

    def receive(self, age, cipher, identity, expected_digest, env):
        with self._lock:
            req(not self._used, "R2_SESSION_CONSUMED")
            self._used = True
        req(type(expected_digest) is str and r1.HEX64.fullmatch(expected_digest)
            and type(cipher) is bytes and 0 < len(cipher) <= b.MAX_CIPHER
            and secrets.compare_digest(hashlib.sha256(cipher).hexdigest(), expected_digest),
            "R2_TRANSPORT_DIGEST")
        return r1.open_sealed(age, cipher, identity, *self._binding, env)


def preflight(source, target):
    """Cluster prerequisites pg_dump/pg_restore do not safely reconcile.

    Do not create/alter roles, change memberships, install extensions or
    automatically normalize differences. Other catalog/data drift is expected
    for a restore, but the final report must be exactly equal.
    """
    a, z = b.parse(source), b.parse(target)
    req(REQ_GLOBAL <= set(a["catalog"]) and REQ_GLOBAL <= set(z["catalog"]),
        "R2_GLOBAL_COVERAGE")
    for key in sorted(REQ_GLOBAL):
        req(a["catalog"][key] == z["catalog"][key], "R2_GLOBAL_" + key.upper())
    for key in ("wal_level", "archive_mode", "archive_configured"):
        req(a["context"][key] == z["context"][key], "R2_CONTEXT_" + key.upper())


def verify(source, actual):
    delta = b.compare(source, actual)
    req(not any(delta.values()), "R2_POST_RESTORE_MISMATCH")
    return delta


def execute_ci(plain, head, read_report, restore):
    """Existing CI fixture only. Caller has already verified Docker isolation.

    No retry. Failures propagate; the owner of the fixture must destroy it.
    Restore callbacks must execute a single transaction, preserve owner/ACL
    and never use --disable-triggers or --create.
    """
    import os
    req(os.environ.get("GITHUB_ACTIONS") == "true", "R2_CI_ONLY")
    archive, source = b.unframe(plain, head)
    preflight(source, read_report())
    restore(archive)
    return verify(source, read_report())


def oracle_capture_sql():
    """Exact query for the existing peer-mapped E6 overlay, not a connection."""
    import frfinance_m18_15_f3b3b_catalog_compare as overlay
    old = b.cap.sql("termux")
    new = overlay.oracle_sql()
    suffix = "ROLLBACK;\n"
    req(old.endswith(suffix) and new.endswith(suffix), "R2_SQL_BOUNDARY")
    prefix = old[:-len(suffix)]
    query = b.capture_sql("termux")
    req(query.startswith(prefix), "R2_SQL_ANCHOR")
    return new[:-len(suffix)] + query[len(prefix):]
