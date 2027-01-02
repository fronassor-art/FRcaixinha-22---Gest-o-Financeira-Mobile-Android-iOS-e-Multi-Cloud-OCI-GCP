import hashlib
from pathlib import Path
import stat
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import frfinance_m18_15_f2b_oracle_reconcile as m


class ReconcileTests(unittest.TestCase):
    def test_name_variants(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            a = root / "M18_H3D_E6_FGH_a121fb7752e2078f.json"
            b = root / "M18_H3D_E6_E2_a121fb7752e2078f.receipt"
            c = root / "unrelated.json"
            for p in (a, b, c):
                p.write_text("{}")
            self.assertEqual(set(m.e6_paths((root,))), {a, b})

    def test_scoped_nested_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scoped = root / "M18_H3D_E6_E3"
            unrelated = root / "other-project"
            scoped.mkdir()
            unrelated.mkdir()
            p = scoped / "result.json"
            p.write_text("{}")
            (unrelated / "M18_H3D_E6_FGH.json").write_text("{}")
            self.assertEqual(list(m.e6_paths((root,))), [p])

    def test_link_not_descended(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            other = root / "elsewhere"
            other.mkdir()
            (other / "secret.json").write_text("{}")
            (root / "M18_H3D_E6_E2").symlink_to(other)
            self.assertEqual(list(m.e6_paths((root,))), [])

    def test_exact_pin_and_unmatched(self):
        a, b = Path("/root/a"), Path("/root/b")
        with patch.object(m, "PINS", {"E2": hashlib.sha256(b"a").hexdigest()}):
            found, rejected, unknown = m.inventory([a, b], lambda p: p.name.encode())
        self.assertEqual(found, {"E2": [a]})
        self.assertEqual(rejected, [])
        self.assertEqual(unknown, [b])

    def test_unreadable_separate(self):
        def reject(p):
            raise m.Blocked("CUSTODY")
        a = Path("/root/a")
        found, rejected, unknown = m.inventory([a], reject)
        self.assertEqual(rejected, [a])
        self.assertEqual(unknown, [])
        self.assertTrue(all(not files for files in found.values()))

    def test_duplicate_pin_not_collapsed(self):
        a, b = Path("/root/a"), Path("/root/b")
        with patch.object(m, "PINS", {"E2": hashlib.sha256(b"a").hexdigest()}):
            found, _, _ = m.inventory([a, a, b], lambda p: b"a")
        self.assertEqual(found["E2"], [a, b])

    def test_inventory_bound(self):
        with self.assertRaises(m.Blocked):
            m.inventory([Path("/root") / str(i) for i in range(m.MAX_INVENTORY + 1)])

    def test_fgh_exact_link(self):
        m.fgh_intent_link({"e3_receipt": m.PINS["E3_RECEIPT"]})
        for value in ({}, {"e3_receipt": "a" * 64}, {"e3_receipt": [m.PINS["E3_RECEIPT"]]}):
            with self.assertRaises(m.Blocked):
                m.fgh_intent_link(value)

    def st(self, mode, uid=0, links=1):
        return SimpleNamespace(st_mode=mode, st_uid=uid, st_nlink=links)

    def test_strict_root_directory(self):
        self.assertTrue(m.strict_component(self.st(stat.S_IFDIR | 0o755)))
        for s in (self.st(stat.S_IFDIR | 0o775),
                  self.st(stat.S_IFDIR | 0o755, uid=1000),
                  self.st(stat.S_IFREG | 0o644)):
            self.assertFalse(m.strict_component(s))

    def test_strict_file(self):
        self.assertTrue(m.strict_component(self.st(stat.S_IFREG | 0o644), True))
        for s in (self.st(stat.S_IFREG | 0o664),
                  self.st(stat.S_IFREG | 0o644, uid=1000),
                  self.st(stat.S_IFREG | 0o644, links=2),
                  self.st(stat.S_IFLNK | 0o777)):
            self.assertFalse(m.strict_component(s, True))

    def test_root_symlink_parent_only(self):
        self.assertTrue(m.strict_component(self.st(stat.S_IFLNK | 0o777)))
        self.assertFalse(m.strict_component(self.st(stat.S_IFLNK | 0o777, uid=1000)))

    def test_lexical_and_resolved_ancestors(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dest = root / "release"
            dest.mkdir()
            (dest / "main.py").write_text("pass")
            link = root / "current"
            link.symlink_to(dest)
            with patch.object(m, "RUNTIME_ROOT", root):
                chain = m.runtime_paths(link / "main.py")
                self.assertIn(link, chain)
                self.assertIn(dest / "main.py", chain)

    def test_resolved_outside_scope_denied(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            allowed = root / "allowed"
            allowed.mkdir()
            outside = root / "main.py"
            outside.write_text("pass")
            path = allowed / "main.py"
            path.symlink_to(outside)
            with patch.object(m, "RUNTIME_ROOT", allowed), self.assertRaises(m.Blocked):
                m.runtime_paths(path)

    def test_start_mode_denied(self):
        with patch.object(sys, "argv", ["script", "--oracle-start"]), self.assertRaises(m.Blocked):
            m.main()

    def test_r3_manifest_drift_denied(self):
        with patch.object(m, "directory_identity", return_value=(1, 2)), \
             patch.object(m, "manifest", return_value=(1674, "x")), self.assertRaises(m.Blocked):
            m.verify_r3_manifests()

    def test_r3_manifest_match(self):
        with patch.object(m, "directory_identity", return_value=(1, 2)), \
             patch.object(m, "manifest", side_effect=lambda p: m.R3_MANIFESTS[p]):
            self.assertEqual(m.verify_r3_manifests(), (1, 2))


if __name__ == "__main__":
    unittest.main()
