import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import frfinance_m18_15_f2b_oracle_preflight as m


class PreflightTests(unittest.TestCase):
    def values(self):
        result = dict(m.FLAGS)
        result.update({
            "DATABASE_URL": "postgresql://frc_ai_app:synthetic-app-password@127.0.0.1:5433/frcaixinha_aistudio_dev?sslmode=verify-full",
            "AUTH_DATABASE_URL": "postgresql://frc_ai_auth:synthetic-auth-password@127.0.0.1:5433/frcaixinha_aistudio_dev?sslmode=verify-full",
            "AUTH_VERIFIER_DATABASE_URL": "postgresql://frc_ai_verifier:synthetic-verifier-password@127.0.0.1:5433/frcaixinha_aistudio_dev?sslmode=verify-full",
            "AUTH_SECRET": "synthetic-signing-key-" * 3,
            "AUTH_RATE_LIMIT_HMAC_KEY": "synthetic-rate-key-" * 3,
            "AI_STUDIO_IN_APP_NOTIFICATIONS": "NO",
        })
        return result

    def encode(self, v):
        return "".join(k + "='" + x + "'\n" for k, x in v.items()).encode()

    def test_runtime_safe(self):
        self.assertEqual(m.parse_runtime(self.encode(self.values()))[1:], (len(m.FLAGS), 3))

    def test_flags_fail_closed(self):
        for key in m.FLAGS:
            v = self.values()
            v[key] = "ON"
            with self.subTest(key=key), self.assertRaises(m.Blocked):
                m.parse_runtime(self.encode(v))

    def test_marker_or_mail_denied(self):
        for key in m.MARKERS:
            v = self.values()
            v[key] = "unexpected"
            with self.subTest(key=key), self.assertRaises(m.Blocked):
                m.parse_runtime(self.encode(v))

    def test_duplicate_variable(self):
        with self.assertRaises(m.Blocked):
            m.parse_runtime(self.encode(self.values()) + b"PIX_REAL='OFF'\n")

    def test_shell_not_interpreted(self):
        with self.assertRaises(m.Blocked):
            m.parse_runtime(self.encode(self.values()) + b"export X=$(id)\n")

    def test_dsn_scope(self):
        v = self.values()
        v["DATABASE_URL"] = v["DATABASE_URL"].replace("127.0.0.1", "example.invalid")
        with self.assertRaises(m.Blocked):
            m.parse_runtime(self.encode(v))

    def test_secret_reuse(self):
        v = self.values()
        v["AUTH_RATE_LIMIT_HMAC_KEY"] = v["AUTH_SECRET"]
        with self.assertRaises(m.Blocked):
            m.parse_runtime(self.encode(v))

    def test_notifications(self):
        v = self.values()
        v["AI_STUDIO_IN_APP_NOTIFICATIONS"] = "YES"
        with self.assertRaises(m.Blocked):
            m.parse_runtime(self.encode(v))

    def test_receipt_shape_redacts(self):
        raw = {"original_manifest_sha256": "a" * 64, "candidate_path": "/private/path",
               "AUTH_SECRET": "private-token", "original": {"secret": "private-token"}}
        shape = m.receipt_shape(raw)
        self.assertIn("original_manifest_sha256_DIGEST:" + "a" * 64, shape)
        self.assertIn("candidate_path:str", shape)
        self.assertNotIn("private-token", shape)
        self.assertNotIn("/private/path", shape)
        self.assertNotIn("AUTH_SECRET", shape)

    def test_duplicate_json_key(self):
        with self.assertRaises(m.Blocked):
            m.unique_json(b'{"status":1,"status":2}')

    def test_control_offline(self):
        self.assertEqual(m.control_fields("Database cluster state: shut down\n"
                                        "Database system identifier: 123\n"
                                        "Data page checksum version: 1\n"), "123")

    def test_control_online_or_unchecked(self):
        for state, checksum in (("in production", "1"), ("shut down", "0")):
            with self.assertRaises(m.Blocked):
                m.control_fields("Database cluster state: " + state +
                                 "\nDatabase system identifier: 123\n"
                                 "Data page checksum version: " + checksum + "\n")

    def test_discovery_scope(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fr = root / "frfinance-e6"
            fr.mkdir()
            receipt = fr / "receipt.json"
            receipt.write_text("{}")
            unrelated = root / "other-project"
            unrelated.mkdir()
            (unrelated / "receipt.json").write_text("{}")
            (fr / "link-intent.json").symlink_to(receipt)
            (fr / "secret.env").write_text("secret")
            self.assertEqual(list(m.evidence_paths((), (root,))), [receipt])

    def test_discovery_exact_digest_and_duplicate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("receipt.json", "receipt-copy.json"):
                (root / name).write_bytes(b"{}")
            with patch.object(m, "PINS", {"RECEIPT": hashlib.sha256(b"{}").hexdigest()}), \
                 patch.object(m, "protected_bytes", side_effect=lambda p: p.read_bytes()):
                result = m.discover((root,), ())
            self.assertEqual(len(result["RECEIPT"]), 2)

    def test_mode_denies_start(self):
        with patch.object(sys, "argv", ["script", "--oracle-start"]):
            with self.assertRaises(m.Blocked):
                m.main()


if __name__ == "__main__":
    unittest.main()
