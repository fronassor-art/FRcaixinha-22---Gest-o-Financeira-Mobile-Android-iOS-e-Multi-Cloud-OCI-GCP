#!/usr/bin/env python3
"""F3B4-R1: private backup reuse and recipient-bound encrypted transport core.

No network, database, subprocess restore or operational CLI here. The future
E6 supervisor must authenticate SSH, pin both heads, own a one-shot challenge,
keep the ephemeral age identity private and discard it after the overlay.
"""
import hashlib
import os
import re
import stat
import struct
from pathlib import Path
import frfinance_m18_15_f3b4_backup as backup

MAGIC = b"FRFINANCE_F3B4_R1\n"
NAME = re.compile(r"F3B4_backup_[0-9a-f]{32}\.age")
RECIPIENT = re.compile(r"age1[qpzry9x8gf2tvdw0s3jn54khce6mua7l]{58}")
HEX40 = re.compile(r"[0-9a-f]{40}")
HEX64 = re.compile(r"[0-9a-f]{64}")
req = backup.req


def private_cipher(directory, name, *, protected=False):
    """Only the explicitly selected F3B4 file; never scan/delete old backups."""
    pattern=re.compile(r"F3B4_protected_backup_[0-9a-f]{32}\.age") if protected else NAME
    req(type(name) is str and pattern.fullmatch(name), "R1_BACKUP_NAME")
    root = backup.cap.private_dir(directory, os.geteuid())
    dfd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        d = os.fstat(dfd)
        req((d.st_dev, d.st_ino) == (root.st_dev, root.st_ino), "R1_DIRECTORY_DRIFT")
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dfd)
        with os.fdopen(fd, "rb") as stream:
            st = os.fstat(stream.fileno())
            req(stat.S_ISREG(st.st_mode) and st.st_uid == os.geteuid()
                and stat.S_IMODE(st.st_mode) == 0o600 and st.st_nlink == 1
                and 24 < st.st_size <= backup.MAX_CIPHER, "R1_BACKUP_CUSTODY")
            value = stream.read(backup.MAX_CIPHER + 1)
            after = os.fstat(stream.fileno())
        current = os.stat(name, dir_fd=dfd, follow_symlinks=False)
        def identity(x):
            return (x.st_dev, x.st_ino, x.st_uid, x.st_mode, x.st_nlink,
                    x.st_size, x.st_mtime_ns, x.st_ctime_ns)
        req(identity(st) == identity(after) == identity(current)
            and len(value) == st.st_size, "R1_BACKUP_DRIFT")
        final = directory.lstat()
        req((final.st_dev, final.st_ino) == (d.st_dev, d.st_ino), "R1_DIRECTORY_DRIFT")
        req(value.startswith(b"age-encryption.org/v1\n"), "R1_AGE_HEADER")
        return value
    finally:
        os.close(dfd)


def reuse_differences(plain, capture_head, current_report):
    """Exact private report comparison; not a write freeze or proof of freshness later."""
    _, archived = backup.unframe(plain, capture_head)
    return backup.compare(archived, current_report)


def binding(capture_head, delivery_head, challenge, recipient):
    req(type(capture_head) is str and HEX40.fullmatch(capture_head)
        and type(delivery_head) is str and HEX40.fullmatch(delivery_head), "R1_HEAD")
    req(type(challenge) is str and HEX64.fullmatch(challenge)
        and challenge != "0" * 64, "R1_CHALLENGE")
    req(type(recipient) is str and RECIPIENT.fullmatch(recipient), "R1_RECIPIENT")
    return (bytes.fromhex(capture_head) + bytes.fromhex(delivery_head)
            + bytes.fromhex(challenge) + hashlib.sha256(recipient.encode("ascii")).digest())


def pack(plain, capture_head, delivery_head, challenge, recipient):
    backup.unframe(plain, capture_head)
    header = binding(capture_head, delivery_head, challenge, recipient)
    result = MAGIC + header + struct.pack(">I", len(plain)) + plain
    req(len(result) <= backup.MAX_FRAME, "R1_FRAME_LIMIT")
    return result


def unpack(value, capture_head, delivery_head, challenge, recipient):
    header = MAGIC + binding(capture_head, delivery_head, challenge, recipient)
    req(type(value) is bytes and len(header) + 4 < len(value) <= backup.MAX_FRAME
        and value.startswith(header), "R1_BINDING")
    offset = len(header)
    size = struct.unpack(">I", value[offset:offset+4])[0]
    plain = value[offset+4:]
    req(size == len(plain), "R1_LENGTH")
    backup.unframe(plain, capture_head)
    return plain


def seal(age, plain, capture_head, delivery_head, challenge, recipient, env):
    packet = pack(plain, capture_head, delivery_head, challenge, recipient)
    return backup.encrypt(age, packet, ["--recipient", recipient], env)


def open_sealed(age, cipher, identity, capture_head, delivery_head, challenge, recipient, env):
    # Identity custody and SSH authentication are mandatory caller checks,
    # not implied by the age public-key encryption or the binding.
    req(isinstance(identity, Path) and identity.is_absolute(), "R1_IDENTITY")
    packet = backup.decrypt(age, cipher, ["--identity", str(identity)], env)
    return unpack(packet, capture_head, delivery_head, challenge, recipient)
