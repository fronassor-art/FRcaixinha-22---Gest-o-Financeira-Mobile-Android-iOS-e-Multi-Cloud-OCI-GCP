import copy
import json
import re
import tempfile
import unittest
from pathlib import Path
from backend.scripts import frfinance_r105c360_fixture_plan as p


class FixturePlan(unittest.TestCase):
    def setUp(self):
        self.draft = p.proposed("11111111-1111-4111-8111-111111111111", 2027)
        self.snapshot = dict(identity="PASS", draft_sha256=p.digest(self.draft),
                             tenant_count=1, official_count=1, candidate_count=0,
                             collisions=0, execute=sorted(p.EXPECTED_EXECUTE),
                             official_fingerprints={t: dict(rows=int(t=="tenants"),
                                                           sha256="a"*64)
                                                    for t in p.TABLES})

    def test_plan_never_authorizes(self):
        result = p.review(self.draft, self.snapshot)
        self.assertEqual(result["status"], "PLAN_REVIEW_READY")
        self.assertEqual(result["provisioning"], "BLOCKED")
        self.assertEqual(result["authorization"], "NONE")
        self.assertEqual(result["real_payments"], "OFF")
        self.assertEqual(result["production"], "BLOCKED")
        self.assertEqual(len(p.EXPECTED_EXECUTE), 24)

    def test_all_candidate_ids_cannot_equal_official(self):
        for field in p.IDS:
            with self.subTest(field=field):
                bad = copy.deepcopy(self.draft)
                bad["ids"][field] = bad["official"]
                with self.assertRaisesRegex(p.Blocked, "OFFICIAL_COLLISION"):
                    p.validate_draft(bad)

    def test_cross_role_collision(self):
        bad = copy.deepcopy(self.draft)
        bad["ids"]["member"] = bad["ids"]["admin"]
        with self.assertRaisesRegex(p.Blocked, "CANDIDATE_COLLISION"):
            p.validate_draft(bad)

    def test_sql_injection_and_noncanonical_uuid_denied(self):
        for value in ("x'; SELECT 1; --", "0"*32, "00000000-0000-0000-0000-000000000000",
                      "AAAAAAAA-AAAA-4AAA-8AAA-AAAAAAAAAAAA"):
            with self.subTest(value=value), self.assertRaises(p.Blocked):
                p.proposed(value, 2027)

    def test_policy_and_calendar_tampering(self):
        for key, value in (("real_payments", 0), ("quota_cents", 14999),
                           ("mode", "HYBRID"), ("admin_bps", 1600)):
            bad = copy.deepcopy(self.draft)
            bad["policy"][key] = value
            with self.subTest(key=key), self.assertRaises(p.Blocked):
                p.validate_draft(bad)
        bad = copy.deepcopy(self.draft)
        bad["calendar"]["closing"] = "2027-01-10"
        with self.assertRaises(p.Blocked):
            p.validate_draft(bad)

    def test_exact_fields(self):
        for key in ("password", "authorization"):
            bad = dict(self.draft, **{key:"not permitted"})
            with self.assertRaises(p.Blocked):
                p.validate_draft(bad)

    def test_inventory_fail_closed(self):
        for key,value in (("identity","FAIL"),("draft_sha256","0"*64),
                          ("tenant_count",2),("official_count",0),
                          ("candidate_count",1),("collisions",1),("collisions",False)):
            with self.subTest(key=key,value=value), self.assertRaises(p.Blocked):
                p.review(self.draft,dict(self.snapshot,**{key:value}))

    def test_execute_drift_and_duplicate(self):
        signatures = self.snapshot["execute"]
        for bad in (signatures[:-1], signatures[:-1]+[signatures[0]],
                    signatures+["fr_v23_cycle(text)"], signatures[:-1]+["ra_drift"]):
            with self.assertRaisesRegex(p.Blocked, "EXECUTE_PROFILE"):
                p.review(self.draft,dict(self.snapshot,execute=bad))

    def test_missing_fingerprint_and_invalid_digest(self):
        for key in p.TABLES:
            bad = copy.deepcopy(self.snapshot)
            del bad["official_fingerprints"][key]
            with self.assertRaises(p.Blocked):
                p.review(self.draft,bad)
        bad = copy.deepcopy(self.snapshot)
        bad["official_fingerprints"]["contributions"]["sha256"] = "bad"
        with self.assertRaises(p.Blocked):
            p.review(self.draft,bad)

    def test_compare_detects_official_change(self):
        before = self.snapshot["official_fingerprints"]
        self.assertEqual(p.compare_official(before,copy.deepcopy(before)),
                         "OFFICIAL_SCOPED_FINGERPRINTS_MATCH")
        for table in p.TABLES:
            after = copy.deepcopy(before)
            after[table]["sha256"]="b"*64
            with self.assertRaisesRegex(p.Blocked,"OFFICIAL_FINGERPRINT_CHANGED"):
                p.compare_official(before,after)

    def test_sql_text_readonly_and_bound(self):
        sql = p.inventory_sql(self.draft)
        self.assertIn("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;",sql)
        self.assertIn("ROLLBACK;",sql)
        self.assertIn("inet_server_addr() IS NULL",sql)
        self.assertIn(p.digest(self.draft),sql)
        self.assertIn(self.draft["official"],sql)
        self.assertIn("JOIN public.cycles c ON c.id=t.cycle_id",sql)
        self.assertIsNone(re.search(r"\b(INSERT|UPDATE|DELETE|TRUNCATE|GRANT|REVOKE|CREATE|ALTER|DROP|COMMIT|COPY|CALL)\b",sql,re.I))
        for field in p.IDS:
            self.assertIn(self.draft["ids"][field],sql)
        for table in p.TABLES:
            self.assertIn("public."+table,sql)

    def test_json_duplicate_keys_and_size(self):
        with tempfile.TemporaryDirectory() as folder:
            file=Path(folder)/"input.json"
            file.write_text('{"x":1,"x":2}')
            with self.assertRaisesRegex(p.Blocked,"DUPLICATE_JSON_KEY"):
                p.read_json(file)
            file.write_bytes(b" "*262145)
            with self.assertRaisesRegex(p.Blocked,"INPUT_SIZE"):
                p.read_json(file)

    def test_no_apply_cli(self):
        with self.assertRaises(SystemExit) as exc:
            p.main(["apply"])
        self.assertEqual(exc.exception.code,2)


if __name__ == "__main__":
    unittest.main()
