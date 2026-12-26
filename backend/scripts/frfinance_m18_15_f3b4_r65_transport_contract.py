#!/usr/bin/env python3
"""R65 first increment: bounded, challenge-bound three-frame transport contract.

Pure codec only. These frames are plaintext in process memory and MUST be
inside authenticated, encrypted transport; no SSH, database or receipt here.
The expected capture heads and frame hashes must come from independently
verified local evidence and the nonce from the authenticated peer.
"""
import hashlib
import json
import re
import struct
import frfinance_m18_15_f3b4_backup as b
import frfinance_m18_15_f3b4_r63_fresh_compose as r63

ROLES = ("reference", "protected", "fresh")
MAGIC = b"FRFINANCE_R65_FRAME_V1\n"
MAX_HEADER = 4096
MAX_PACKET = len(MAGIC) + 4 + MAX_HEADER + b.MAX_FRAME
req = b.req


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def hexval(value, size):
    return type(value) is str and re.fullmatch("[0-9a-f]{%d}" % size, value) is not None and value != "0" * size


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def unique(pairs):
    result = {}
    for key, value in pairs:
        req(key not in result, "R65_DUPLICATE_KEY")
        result[key] = value
    return result


def manifest(head, nonce, captures, hashes):
    req(hexval(head, 40) and hexval(nonce, 64), "R65_CHALLENGE")
    req(type(captures) is dict and type(hashes) is dict
        and set(captures) == set(hashes) == set(ROLES), "R65_SCOPE")
    req(all(hexval(captures[k], 40) and hexval(hashes[k], 64) for k in ROLES),
        "R65_PINS")
    req(len(set(hashes.values())) == len(ROLES), "R65_REPEATED_FRAME")
    return {"version": 1, "source_head": head, "nonce": nonce,
            "captures": dict(captures), "frame_sha256": dict(hashes)}


def checked_manifest(value):
    req(type(value) is dict and set(value) == {
        "version", "source_head", "nonce", "captures", "frame_sha256"},
        "R65_MANIFEST")
    req(type(value["version"]) is int and value["version"] == 1, "R65_VERSION")
    return manifest(value["source_head"], value["nonce"],
                    value["captures"], value["frame_sha256"])


def verify_frame(role, frame, expected):
    req(role in ROLES and type(frame) is bytes and 0 < len(frame) <= b.MAX_FRAME
        and digest(frame) == expected["frame_sha256"][role], "R65_FRAME_PIN")
    return b.unframe(frame, expected["captures"][role])


def encode(role, frame, expected):
    expected = checked_manifest(expected)
    verify_frame(role, frame, expected)
    header = canonical({"manifest": expected, "role": role})
    req(0 < len(header) <= MAX_HEADER, "R65_HEADER_SIZE")
    return MAGIC + struct.pack(">I", len(header)) + header + frame


def decode(packet, role, expected):
    expected = checked_manifest(expected)
    offset = len(MAGIC) + 4
    req(type(packet) is bytes and offset < len(packet) <= MAX_PACKET
        and packet.startswith(MAGIC), "R65_PACKET")
    size = struct.unpack(">I", packet[len(MAGIC):offset])[0]
    req(0 < size <= MAX_HEADER and offset + size < len(packet), "R65_HEADER_SIZE")
    raw = packet[offset:offset + size]
    try:
        header = json.loads(raw.decode("ascii"), object_pairs_hook=unique)
    except (UnicodeError, ValueError, RecursionError):
        raise b.Blocked("R65_HEADER_JSON") from None
    req(type(header) is dict and set(header) == {"manifest", "role"}
        and canonical(header) == raw and header["role"] == role
        and checked_manifest(header["manifest"]) == expected, "R65_BINDING")
    frame = packet[offset + size:]
    verify_frame(role, frame, expected)
    return frame


def receive(packets, expected):
    """Accept exactly three ordered, already authenticated plaintext packets.

    The operational supervisor must supply the trusted expected manifest and
    consume the encrypted wire to EOF before calling this pure function.
    """
    expected = checked_manifest(expected)
    req(type(packets) in (tuple, list) and len(packets) == len(ROLES), "R65_PACKET_COUNT")
    frames = {role: decode(packet, role, expected) for role, packet in zip(ROLES, packets)}
    reports = {role: verify_frame(role, frames[role], expected)[1] for role in ROLES}
    changed = r63.plan(reports["reference"], reports["protected"], reports["fresh"])
    return frames, changed


if __name__ == "__main__":
    raise SystemExit("R65_NO_OPERATIONAL_CLI")
