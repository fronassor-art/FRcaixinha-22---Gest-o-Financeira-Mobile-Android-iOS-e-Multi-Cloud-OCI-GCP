import copy
import datetime as dt
import hashlib
import os
from pathlib import Path
import tempfile
import unittest

from backend.scripts import frfinance_r105c360_fixture_plan as p
from backend.scripts import frfinance_r105c366_provisioning_preflight as c


class ProvisioningPreflight(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.folder.chmod(0o700)
        self.draft = p.proposed("11111111-1111-4111-8111-111111111111", 2027)
        self.inventory = dict(identity="PASS", draft_sha256=p.digest(self.draft),
            tenant_count=1, official_count=1, candidate_count=0, collisions=0,
            execute=sorted(p.EXPECTED_EXECUTE),
            official_fingerprints={t: dict(rows=int(t=="tenants"), sha256="a"*64)
                                   for t in p.TABLES})
        self.manifest = dict(checkpoint="R105C365", source_head=c.SOURCE_HEAD,
            captured_at_utc=dt.datetime.now(dt.timezone.utc).isoformat(),
            draft_sha256=p.digest(self.draft), inventory_sha256=p.digest(self.inventory),
            official_fingerprint_tables=14, scope="READ_ONLY_BASELINE")
        self.values = {"draft.json":self.draft, "inventory.json":self.inventory,
                       "review.json":p.review(self.draft,self.inventory),
                       "manifest.json":self.manifest}
        self.write_bundle()

    def write_bundle(self):
        for name,value in self.values.items():
            f=self.folder/name
            if f.exists(): f.chmod(0o600)
            f.write_text(p.canonical(value))
            f.chmod(0o400)
        self.checksums()

    def checksums(self):
        f=self.folder/"SHA256SUMS"
        if f.exists(): f.chmod(0o600)
        f.write_text("".join(hashlib.sha256((self.folder/n).read_bytes()).hexdigest()
                             +"  "+n+"\n" for n in c.FILES))
        f.chmod(0o400)

    def test_operator_bundle_and_fresh_match(self):
        draft, baseline, manifest=c.load_baseline(self.folder)
        self.assertEqual(manifest,self.manifest)
        result=c.review_candidate(draft,baseline,copy.deepcopy(baseline))
        self.assertEqual(result["status"],"PREFLIGHT_REVIEW_READY")
        self.assertEqual(result["provisioning"],"BLOCKED")
        self.assertEqual(result["authorization"],"NONE")
        self.assertEqual(result["runtime_executor"],"ABSENT")
        self.assertEqual(result["test_license_path"],"NOT_APPROVED")
        self.assertNotIn("CHECKOUT", [s["operation"] for s in result["candidate_steps"]])

    def test_changed_file_without_checksum(self):
        f=self.folder/"draft.json"
        f.chmod(0o600)
        f.write_text("{}")
        with self.assertRaisesRegex(p.Blocked,"BASELINE_CHECKSUM"):
            c.load_baseline(self.folder)

    def test_rehashed_manifest_drift(self):
        self.manifest["source_head"]="0"*40
        self.write_bundle()
        with self.assertRaisesRegex(p.Blocked,"BASELINE_MANIFEST_SCOPE"):
            c.load_baseline(self.folder)

    def test_rehashed_review_cannot_claim_authority(self):
        self.values["review.json"]["authorization"]="GRANTED"
        self.write_bundle()
        with self.assertRaisesRegex(p.Blocked,"BASELINE_REVIEW_BINDING"):
            c.load_baseline(self.folder)

    def test_rehashed_manifest_binding(self):
        self.manifest["draft_sha256"]="b"*64
        self.write_bundle()
        with self.assertRaisesRegex(p.Blocked,"BASELINE_MANIFEST_BINDING"):
            c.load_baseline(self.folder)

    def test_directory_permissions(self):
        self.folder.chmod(0o755)
        with self.assertRaisesRegex(p.Blocked,"BASELINE_PRIVATE_DIRECTORY"):
            c.load_baseline(self.folder)

    def test_private_file_permissions(self):
        (self.folder/"inventory.json").chmod(0o644)
        with self.assertRaisesRegex(p.Blocked,"BASELINE_PRIVATE_FILE"):
            c.load_baseline(self.folder)

    def test_symlink_denied(self):
        f=self.folder/"draft.json"
        f.rename(self.folder/"other.json")
        f.symlink_to(self.folder/"other.json")
        with self.assertRaises(OSError):
            c.load_baseline(self.folder)

    def test_duplicate_checksum_entry(self):
        f=self.folder/"SHA256SUMS"
        f.chmod(0o600)
        f.write_text(f.read_text()+f.read_text().splitlines()[0]+"\n")
        with self.assertRaisesRegex(p.Blocked,"CHECKSUM_FILE_SET"):
            c.load_baseline(self.folder)

    def test_each_official_hash_change_blocks(self):
        for t in p.TABLES:
            fresh=copy.deepcopy(self.inventory)
            fresh["official_fingerprints"][t]["sha256"]="b"*64
            with self.subTest(table=t), self.assertRaisesRegex(p.Blocked,"OFFICIAL_FINGERPRINT_CHANGED"):
                c.review_candidate(self.draft,self.inventory,fresh)

    def test_fresh_scope_and_execute_drift(self):
        for k,v in (("tenant_count",2),("collisions",1),("official_count",0),
                    ("candidate_count",1),("execute",sorted(p.EXPECTED_EXECUTE)[:-1]),
                    ("draft_sha256","d"*64)):
            with self.subTest(key=k), self.assertRaises(p.Blocked):
                c.review_candidate(self.draft,self.inventory,dict(self.inventory,**{k:v}))

    def test_no_fresh_input_does_not_authorize(self):
        from contextlib import redirect_stdout
        import io
        output=io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(c.main(["--baseline",str(self.folder)]),0)
        self.assertIn("FRESH_INVENTORY=NOT_ATTESTED",output.getvalue())
        self.assertIn("PROVISIONING=BLOCKED",output.getvalue())


if __name__=="__main__":
    unittest.main()
