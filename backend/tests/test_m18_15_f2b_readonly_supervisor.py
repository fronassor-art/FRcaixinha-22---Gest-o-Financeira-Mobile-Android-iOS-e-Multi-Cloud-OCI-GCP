import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f2b_readonly_supervisor as m


class F2BTests(unittest.TestCase):
    def dsn(self,role=m.ROLES[0],db=m.CI_DB,secret="synthetic-long-password"):
        return f"postgresql://{role}:{secret}@127.0.0.1:5433/{db}?sslmode=verify-full"

    def test_target(self):
        t=m.parse_target(self.dsn(),m.ROLES[0],ci=True)
        self.assertEqual(t.dsn(),self.dsn())
        self.assertNotIn("synthetic",repr(t))

    def test_encoded(self):
        t=m.parse_target(self.dsn(secret="synthetic-password%40long"),m.ROLES[0],ci=True)
        self.assertEqual(t.password,"synthetic-password@long")

    def test_wrong_target(self):
        for dsn in (self.dsn(db=m.ORACLE_DB),self.dsn().replace("127.0.0.1","localhost"),
                    self.dsn().replace("5433","5432"),self.dsn().replace("verify-full","require"),
                    self.dsn()+"&sslmode=disable",self.dsn()+"#x",
                    self.dsn().replace(m.ROLES[0],"postgres"),self.dsn(secret="short"),
                    self.dsn(secret="synthetic-password%00long")):
            with self.subTest():
                with self.assertRaises(m.Blocked):
                    m.parse_target(dsn,m.ROLES[0],ci=True)

    def test_oracle_target_shape_only(self):
        t=m.parse_target(self.dsn(db=m.ORACLE_DB),m.ROLES[0],ci=False)
        self.assertEqual(t.database,m.ORACLE_DB)
        with self.assertRaises(m.Blocked):
            m.parse_target(self.dsn(),m.ROLES[0],ci=False)

    def test_role_separation(self):
        values={r:self.dsn(role=r,secret="synthetic-password-"+str(i)) for i,r in enumerate(m.ROLES)}
        self.assertEqual(len(m.targets(values,ci=True)),3)
        values[m.ROLES[1]]=self.dsn(role=m.ROLES[1],secret="synthetic-password-0")
        with self.assertRaises(m.Blocked):
            m.targets(values,ci=True)
        del values[m.ROLES[2]]
        with self.assertRaises(m.Blocked):
            m.targets(values,ci=True)

    def pair(self,d):
        a,b=Path(d)/"original",Path(d)/"candidate"
        for p in (a,b):
            p.mkdir()
            (p/"PG_VERSION").write_text("18\n")
            (p/"pg_wal").mkdir()
            (p/"pg_tblspc").mkdir()
        return a,b

    def test_distinct_identity(self):
        with tempfile.TemporaryDirectory() as d:
            a,b=self.pair(d)
            self.assertNotEqual(*m.directory_identity(a,b))
            with self.assertRaises(m.Blocked):
                m.directory_identity(a,a)

    def test_symlink_candidate(self):
        with tempfile.TemporaryDirectory() as d:
            a,b=self.pair(d)
            q=Path(d)/"link"
            q.symlink_to(b,target_is_directory=True)
            with self.assertRaises(m.Blocked):
                m.directory_identity(a,q)

    def test_pid_and_version(self):
        with tempfile.TemporaryDirectory() as d:
            a,b=self.pair(d)
            (b/"postmaster.pid").write_text("123")
            with self.assertRaises(m.Blocked):
                m.directory_identity(a,b)
            (b/"postmaster.pid").unlink()
            (b/"PG_VERSION").write_text("17")
            with self.assertRaises(m.Blocked):
                m.directory_identity(a,b)

    def test_external_tablespace(self):
        with tempfile.TemporaryDirectory() as d:
            a,b=self.pair(d)
            (b/"pg_tblspc"/"1").symlink_to(a)
            with self.assertRaises(m.Blocked):
                m.directory_identity(a,b)

    def test_manifest_drift(self):
        with tempfile.TemporaryDirectory() as d:
            a,b=self.pair(d)
            before=m.manifest(a)
            (b/"file").write_text("candidate only")
            self.assertEqual(m.manifest(a),before)
            (a/"file").write_text("unexpected")
            self.assertNotEqual(m.manifest(a),before)

    def test_manifest_link_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            a,b=self.pair(d)
            (a/"link").symlink_to(b)
            with self.assertRaises(m.Blocked):
                m.manifest(a)

    def test_manifest_hardlink_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            a,b=self.pair(d)
            os.link(a/"PG_VERSION",b/"copy")
            with self.assertRaises(m.Blocked):
                m.manifest(a)




class IntegratedMountScopeTests(unittest.TestCase):
    def test_oracle_original_denied(self):
        with self.assertRaises(m.Blocked):
            m.integrated_mount_scope(m.ORIGINAL)

    def test_arbitrary_tmp_denied(self):
        with self.assertRaises(m.Blocked):
            m.integrated_mount_scope(Path("/tmp/arbitrary/original"))

    def test_candidate_denied(self):
        with self.assertRaises(m.Blocked):
            m.integrated_mount_scope(Path("/tmp/frfinance-f2b-integrated-ci-12345678/candidate"))


if __name__=="__main__":
    unittest.main()
