"""Offline R78 review tests. Synthetic receipts are never operational proof."""
import copy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend/scripts"))
import frfinance_m18_15_f3b4_r78_deploy_review as r


class Review(unittest.TestCase):
    def setUp(self):
        self.receipt = {**r.FIXED, **{k: "a" * 64 for k in r.DIGESTS},
                        "candidate_entries": 1671}
        self.raw = r.canonical(self.receipt)
        self.assets = {p: (p + "\n").encode() for p in (*r.TEMPLATE_PINS, r.R77_EXECUTOR)}
        self.pins = {p: r.blob(self.assets[p]) for p in r.TEMPLATE_PINS}
        self.head = "b" * 40

    def fixture(self):
        # Only synthetic input and pins, not an operational acceptance.
        return patch.multiple(r, R77_RECEIPT_SHA=r.sha(self.raw),
                              TEMPLATE_PINS=self.pins,
                              R77_EXECUTOR_SHA=r.sha(self.assets[r.R77_EXECUTOR]))

    def test_exact_repo_assets(self):
        assets = {p: (ROOT / p).read_bytes() for p in (*r.TEMPLATE_PINS, r.R77_EXECUTOR)}
        r.verify_assets(assets)

    def test_unpinned_synthetic_rejected(self):
        with self.assertRaisesRegex(r.Blocked, "R78_RECEIPT_HASH"):
            r.verify_receipt(self.raw)

    def test_plan_deterministic_and_no_permissions(self):
        with self.fixture():
            plan = r.build_plan(self.raw, self.head, self.assets)
            raw_plan = r.canonical(plan)
            r.verify_plan(raw_plan, self.raw, self.head, self.assets)
            self.assertEqual(plan["decision"], "PLAN_ONLY_NO_APPLY")
            self.assertEqual(plan["live_oci_evidence"], "NOT_COLLECTED_BY_R78")
            self.assertEqual(plan["authority"], "TERMUX_UNCHANGED")
            self.assertEqual(plan["production"], "BLOCKED")
            self.assertTrue(all(v is False for k, v in plan.items() if k.endswith("_authorized")))
            self.assertEqual([x["id"] for x in plan["steps"]], ["R78-A", "R78-B", "R78-C", "R78-D"])
            self.assertEqual(raw_plan, r.canonical(r.build_plan(self.raw, self.head, self.assets)))

    def test_mutated_receipt_even_with_valid_format(self):
        with self.fixture():
            changed = dict(self.receipt, caddy_binary_sha256="b" * 64)
            with self.assertRaisesRegex(r.Blocked, "R78_RECEIPT_HASH"):
                r.verify_receipt(r.canonical(changed))

    def test_unsafe_receipt_states(self):
        for key in ("authority", "production", "public_listener", "real_sessions",
                    "persistent_db_writes", "service_installations", "source_head"):
            with self.subTest(key=key), self.assertRaisesRegex(r.Blocked, "R78_RECEIPT_STATE"):
                r.verify_receipt(r.canonical(dict(self.receipt, **{key: "UNSAFE"})))

    def test_receipt_extra_missing_wrong_type(self):
        for obj in (dict(self.receipt, extra="secret"), {k: v for k, v in self.receipt.items()
                    if k != "result"}, dict(self.receipt, candidate_entries="1671")):
            with self.subTest(obj_type=type(obj)), self.assertRaises(r.Blocked):
                r.verify_receipt(r.canonical(obj))

    def test_parser_noncanonical_duplicates_and_limits(self):
        for raw in (b'{"x":1,"x":1}', b' {"x":1}', b'[]', b'',
                    b' ' * (r.LIMIT + 1), b'{"x":NaN}', b'\xff'):
            with self.subTest(size=len(raw)), self.assertRaises(r.Blocked):
                r.parse(raw)

    def test_asset_drift_and_extra(self):
        with self.fixture():
            for path in self.assets:
                with self.subTest(path=path), self.assertRaisesRegex(r.Blocked, "R78_ASSET_DRIFT"):
                    r.build_plan(self.raw, self.head, dict(self.assets, **{path: b"changed"}))
            with self.assertRaisesRegex(r.Blocked, "R78_ASSET_SCOPE"):
                r.verify_assets(dict(self.assets, extra=b"no"))

    def test_plan_permission_path_and_order_tampering(self):
        with self.fixture():
            plan = r.build_plan(self.raw, self.head, self.assets)
            for key, value in (("start_authorized", True), ("authority", "OCI"),
                               ("bind", "0.0.0.0"), ("steps", list(reversed(plan["steps"]))),
                               ("production", "READY"), ("unknown", "field")):
                with self.subTest(key=key), self.assertRaisesRegex(r.Blocked, "R78_PLAN_DRIFT"):
                    r.verify_plan(r.canonical(dict(plan, **{key: value})),
                                  self.raw, self.head, self.assets)

    def test_prerequisite_deletion(self):
        with self.fixture():
            plan = copy.deepcopy(r.build_plan(self.raw, self.head, self.assets))
            plan["steps"][1]["requires"].remove("MAINTAIN_MASKS_AND_SUPPRESS_PACKAGE_AUTOSTART")
            with self.assertRaisesRegex(r.Blocked, "R78_PLAN_DRIFT"):
                r.verify_plan(r.canonical(plan), self.raw, self.head, self.assets)

    def test_bad_head(self):
        with self.fixture(), self.assertRaisesRegex(r.Blocked, "R78_HEAD"):
            r.build_plan(self.raw, "0" * 40, self.assets)


if __name__ == "__main__":
    unittest.main()
