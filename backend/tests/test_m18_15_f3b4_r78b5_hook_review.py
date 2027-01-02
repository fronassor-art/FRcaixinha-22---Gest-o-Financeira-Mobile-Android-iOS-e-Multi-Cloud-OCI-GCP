import copy
import hashlib
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import frfinance_m18_15_f3b4_r78b5_hook_review as p

class TestP5(unittest.TestCase):
    def test_exact_matches_and_unresolved(self):
        rows = p.classify(p.P4_HOOKS)
        self.assertEqual(len(rows), 14)
        labels = [r["classification"] for r in rows]
        self.assertEqual(labels.count("EMPTY_CONTAINER"), 4)
        self.assertEqual(labels.count("UNRESOLVED"), 2)
        self.assertIn("DIRECT_SYSTEMD_START", labels)
        self.assertIn("NEEDRESTART_UBUNTU_MODE", labels)
        self.assertIn("DEBCONF_PRECONFIGURE", labels)

    def test_candidate_matches_observed_hashes(self):
        for key, command, label in p.CANDIDATES:
            with self.subTest(label=label):
                self.assertIn(p.line_hash(key, command), p.P4_HOOKS[key])

    def test_apt_digest_drift_fails_closed(self):
        for mutated in ({}, {"extra": ["a"*64]}, None):
            with self.subTest(mutated=mutated), self.assertRaises(p.Blocked):
                p.classify(mutated)
        changed = copy.deepcopy(p.P4_HOOKS)
        changed["DPkg::Post-Invoke::"][0] = "a"*64
        with self.assertRaisesRegex(p.Blocked, "P4_HOOK_DRIFT"):
            p.classify(changed)

    def test_no_raw_command_export(self):
        rows = p.classify(p.P4_HOOKS)
        for _, command, _ in p.CANDIDATES:
            self.assertNotIn(command, str(rows))

    def test_known_command_change_not_classified(self):
        key, command, label = p.CANDIDATES[0]
        with patch.object(p, "CANDIDATES", ((key, command+" ", label),)+p.CANDIDATES[1:]):
            self.assertEqual(sum(r["classification"] == "UNRESOLVED" for r in p.classify(p.P4_HOOKS)), 3)

    def fixture(self):
        # Synthetic handler only; never a historical receipt.
        return {**p.PRESERVATION, "source_head":p.P4_HEAD, "executor_sha256":p.P4_EXECUTOR,
                "result":"EXACT_P3_TRIGGER_DIVERSION_HOOK_REVIEW_NO_INSTALL",
                "host_witness_sha256":p.P4_WITNESS,
                "p4":{"p3_metadata_sha256":p.P4_METADATA, "pending_status_trigger_fields":0,
                      "dpkg_config":copy.deepcopy(p.P4_CONFIG), "man_db_postinst":"fixture",
                      "apt_hook_hashes":copy.deepcopy(p.P4_HOOKS)},
                "b2_preinstall":{"dpkg_status_sha256":p.P4_STATUS},
                "conflicts":{"package_maintenance_observed_active":list(p.MAINTENANCE),
                             "application_units_not_inactive":[], "existing_caddy_account":False,
                             "preexisting_paths":[]}}

    def test_review_only_and_gates(self):
        with patch.object(p, "P4_HANDLER", hashlib.sha256(b"fixture").hexdigest()):
            result = p.review(self.fixture())
        self.assertEqual(result["unresolved"], 2)
        self.assertEqual(result["installation"], "NOT_AUTHORIZED")
        self.assertEqual(result["production"], "BLOCKED")
        self.assertEqual(result["backup"], "NOT_CREATED_OR_RESTORED")
        self.assertIn("NOT_FULL_RECEIPT", result["scope"])
        self.assertIn("PROVE_RESTORE_WITHOUT_AUTHORITY_TRANSFER", result["required_next"])

    def test_preservation_negatives(self):
        for key in p.PRESERVATION:
            with self.subTest(key=key):
                report = self.fixture()
                report[key] = "PASS"
                with self.assertRaisesRegex(p.Blocked, "P4_PRESERVATION"):
                    p.review(report)

    def test_lineage_and_trigger_negatives(self):
        report = self.fixture()
        report["source_head"] = "0"*40
        with self.assertRaisesRegex(p.Blocked, "P4_LINEAGE"):
            p.review(report)
        for value in (1, False, "0"):
            report = self.fixture()
            report["p4"]["pending_status_trigger_fields"] = value
            with self.assertRaisesRegex(p.Blocked, "P4_PENDING_TRIGGERS"):
                p.review(report)

    def test_dpkg_and_handler_negatives(self):
        report = self.fixture()
        report["p4"]["dpkg_config"]["/etc/dpkg/dpkg.cfg"]["hook_lines"] = 1
        with self.assertRaisesRegex(p.Blocked, "P4_DPKG_CONFIG_DRIFT"):
            p.review(report)
        with self.assertRaisesRegex(p.Blocked, "P4_HANDLER_DRIFT"):
            p.review(self.fixture())

    def test_maintenance_conflict_negatives(self):
        with patch.object(p, "P4_HANDLER", hashlib.sha256(b"fixture").hexdigest()):
            for key, value in (("package_maintenance_observed_active", []),
                               ("existing_caddy_account", True), ("preexisting_paths", ["/etc/caddy"])):
                report = self.fixture()
                report["conflicts"][key] = value
                with self.assertRaises(p.Blocked):
                    p.review(report)

if __name__ == "__main__":
    unittest.main()
