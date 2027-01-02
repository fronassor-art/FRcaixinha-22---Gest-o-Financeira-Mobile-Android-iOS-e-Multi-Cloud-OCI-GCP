import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3b4_backup as b
import frfinance_m18_15_f3b4_r3 as r
from test_m18_15_f3b4_backup import fixture
from test_m18_15_f3b4_r2 import changed

class Protection(unittest.TestCase):
    def test_equal(self):r.protection_preflight(fixture(),fixture())
    def test_force_rls_downgrade(self):
        source=fixture().replace(b'"forced_rls_tables":1',b'"forced_rls_tables":0')
        with self.assertRaisesRegex(b.Blocked,"R3_RLS_DOWNGRADE"):
            r.protection_preflight(source,fixture())
    def test_rls_downgrade(self):
        source=fixture().replace(b'"forced_rls_tables":1',b'"forced_rls_tables":0').replace(b'"rls_tables":1',b'"rls_tables":0')
        with self.assertRaisesRegex(b.Blocked,"R3_RLS_DOWNGRADE"):
            r.protection_preflight(source,fixture())
    def test_protection_drift(self):
        for key in ("acl","policies","default_acl","relations"):
            with self.subTest(key=key), self.assertRaisesRegex(b.Blocked,"R3_SECURITY_"):
                r.protection_preflight(fixture(),changed(fixture(),key))
    def test_no_write_on_drift(self):
        write=Mock()
        with self.assertRaises(b.Blocked):
            r.execute(b"PGDMPfixture",fixture(),lambda:changed(fixture(),"policies"),write)
        write.assert_not_called()
    def test_write_once(self):
        write=Mock();read=Mock(side_effect=[fixture(),fixture()])
        self.assertEqual(r.execute(b"PGDMPfixture",fixture(),read,write),fixture())
        write.assert_called_once_with(b"PGDMPfixture")
        self.assertEqual(read.call_count,2)
    def test_verify_failure(self):
        write=Mock();read=Mock(side_effect=[fixture(),changed(fixture(),"fixture")])
        with self.assertRaisesRegex(b.Blocked,"R2_POST_RESTORE_MISMATCH"):
            r.execute(b"PGDMPfixture",fixture(),read,write)
        write.assert_called_once()
    def test_restore_failure(self):
        write=Mock(side_effect=b.Blocked("RESTORE_FAILED"));read=Mock(return_value=fixture())
        with self.assertRaisesRegex(b.Blocked,"RESTORE_FAILED"):
            r.execute(b"PGDMPfixture",fixture(),read,write)
        self.assertEqual(read.call_count,1)
        write.assert_called_once()
    def test_reject_unscoped_socket(self):
        with self.assertRaises(b.Blocked):r.restore_args(Mock(),Path("/run/postgresql"))
    def test_restore_flags(self):
        helper=Mock();helper.r3.PG_BIN=Path("/usr/lib/postgresql/18/bin")
        helper.unprivileged.side_effect=lambda *args:list(map(str,args))
        argv=r.restore_args(helper,Path("/tmp/frfinance-f2b-r8-f3b3b-fixture/sock"))
        self.assertIn("--dbname="+b.SOURCE,argv)
        self.assertIn("--username=frc_ai_owner",argv)
        self.assertIn("--single-transaction",argv)
        self.assertFalse(set(argv)&{"--disable-triggers","--no-owner","--no-acl","--create"})
    def test_namespace_guard(self):
        from unittest.mock import patch
        with patch.object(r.os,"getpid",return_value=2), self.assertRaisesRegex(b.Blocked,"R3_NAMESPACE"):
            r.assert_overlay(Mock(),Path("/tmp"),Path("/tmp/lower"),Path("/tmp/sock"),"parent")

if __name__=="__main__":unittest.main()
