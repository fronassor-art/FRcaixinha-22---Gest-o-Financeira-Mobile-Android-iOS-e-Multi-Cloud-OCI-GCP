import json
from pathlib import Path
import struct
import sys
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import frfinance_m18_15_f3b4_r65_transport_contract as r


class TransportContract(unittest.TestCase):
    def setUp(self):
        self.frames = {k: ("fixture-" + k).encode() for k in r.ROLES}
        self.captures = dict(zip(r.ROLES, ("a" * 40, "b" * 40, "c" * 40)))
        self.hashes = {k: r.digest(v) for k, v in self.frames.items()}
        self.expected = r.manifest("d" * 40, "e" * 64, self.captures, self.hashes)
        def unframe(raw, head):
            role = next(k for k, v in self.frames.items() if v == raw)
            r.req(head == self.captures[role], "FIXTURE_CAPTURE")
            return b"archive", raw
        p = patch.object(r.b, "unframe", side_effect=unframe)
        p.start()
        self.addCleanup(p.stop)
        self.packets = [r.encode(k, self.frames[k], self.expected) for k in r.ROLES]

    def test_ordered_roundtrip_and_plan(self):
        with patch.object(r.r63, "plan", return_value=frozenset({"sessions"})) as plan:
            self.assertEqual(r.receive(self.packets, self.expected),
                             (self.frames, frozenset({"sessions"})))
            plan.assert_called_once_with(*(self.frames[k] for k in r.ROLES))

    def test_wrong_count_order_repeat_and_tamper(self):
        for bad in (self.packets[:2], self.packets + [self.packets[0]],
                    self.packets[::-1], [self.packets[0]] * 3,
                    self.packets[:2] + [self.packets[2] + b"x"]):
            with self.subTest(count=len(bad)), self.assertRaises(r.b.Blocked):
                r.receive(bad, self.expected)

    def test_challenge_and_capture_binding(self):
        for expected in ({**self.expected, "nonce": "f" * 64},
                         {**self.expected, "source_head": "f" * 40},
                         {**self.expected, "captures": {**self.captures, "fresh": "f" * 40}}):
            with self.assertRaises(r.b.Blocked):
                r.receive(self.packets, expected)

    def test_header_bounds(self):
        for bad in (b"wrong", r.MAGIC + b"\xff" * 4 + b"x",
                    r.MAGIC + struct.pack(">I", 0) + b"x",
                    self.packets[0][:-1]):
            with self.assertRaises(r.b.Blocked):
                r.decode(bad, "reference", self.expected)

    def test_duplicate_key_and_noncanonical(self):
        valid = {"manifest": self.expected, "role": "reference"}
        for header in (json.dumps(valid).encode(),
                       b'{"role":"reference","role":"reference","manifest":' +
                       r.canonical(self.expected) + b"}"):
            packet = r.MAGIC + struct.pack(">I", len(header)) + header + self.frames["reference"]
            with self.assertRaises(r.b.Blocked):
                r.decode(packet, "reference", self.expected)

    def test_invalid_pins_and_version(self):
        for v in ({**self.expected, "version": True},
                  {**self.expected, "nonce": "0" * 64},
                  {**self.expected, "frame_sha256": {k: "a" * 64 for k in r.ROLES}},
                  {**self.expected, "extra": "PASS"}):
            with self.assertRaises(r.b.Blocked):
                r.checked_manifest(v)

    def test_plan_failure_not_success(self):
        with patch.object(r.r63, "plan", side_effect=r.b.Blocked("R63_UNAPPROVED_DATA_DRIFT")):
            with self.assertRaisesRegex(r.b.Blocked, "R63_UNAPPROVED_DATA_DRIFT"):
                r.receive(self.packets, self.expected)


if __name__ == "__main__":
    unittest.main()
