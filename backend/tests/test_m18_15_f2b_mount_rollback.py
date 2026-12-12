import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import frfinance_m18_15_f2b_mount_rollback as m


def row(path="/original", options="ro,nosuid,nodev,noexec", tags=""):
    return f"11 10 8:1 / {path} {options} {tags} - ext4 /dev/test rw\n"


class MountTests(unittest.TestCase):
    def test_readonly(self):
        m.protected_mount(row(), Path("/original"))

    def test_writable(self):
        with self.assertRaises(m.Blocked):
            m.protected_mount(row(options="rw,nosuid,nodev,noexec"), Path("/original"))

    def test_missing_restrictions(self):
        for options in ("ro", "ro,nodev,noexec", "ro,nosuid,nodev"):
            with self.assertRaises(m.Blocked):
                m.protected_mount(row(options=options), Path("/original"))

    def test_propagation(self):
        for tag in ("shared:1", "master:2", "propagate_from:3"):
            with self.assertRaises(m.Blocked):
                m.protected_mount(row(tags=tag), Path("/original"))

    def test_nested_mount(self):
        with self.assertRaises(m.Blocked):
            m.protected_mount(row() + row("/original/pg_wal"), Path("/original"))

    def test_duplicate_mount(self):
        with self.assertRaises(m.Blocked):
            m.protected_mount(row() + row(), Path("/original"))

    def test_missing_mount(self):
        with self.assertRaises(m.Blocked):
            m.protected_mount(row("/candidate"), Path("/original"))

    def test_escaped_path(self):
        m.protected_mount(row(r"/original\040copy"), Path("/original copy"))

    def test_invalid_mountinfo(self):
        with self.assertRaises(m.Blocked):
            m.mount_rows("invalid")

    def test_refuses_real_pgdata(self):
        with self.assertRaises(m.Blocked):
            m.fixture_scope(Path("/var/lib/postgresql/18/frfinance"),
                            Path("/var/lib/postgresql/18/.frfinance-e6"))

    def test_invalid_receipt_hash(self):
        with self.assertRaises(m.Blocked):
            m.receipt_digest(Path("/missing"), "not-a-hash")


if __name__ == "__main__":
    unittest.main()
