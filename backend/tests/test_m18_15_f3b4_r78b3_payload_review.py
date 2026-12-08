import contextlib
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3b4_r78b3_payload_review as p
import frfinance_m18_15_f3b4_r78b_package_review as old

def row(kind,path):
    return kind+"rwxr-xr-x root/root 0 2026-01-01 00:00 "+path+"\n"

class TestP3(unittest.TestCase):
    def test_historical_p1_immutable(self):
        self.assertEqual(p.sha(Path(old.__file__).read_bytes()),"6eb8ed336d8e563eb0787d3798343a900a661f279b75df18c23afa0c94025aaa")
        self.assertEqual(p.P3_OBSERVATION,"1dd33793611c484f5ed58483ec1c28f021f1194eb9bd5074e9fd0b3ca7119170")
        self.assertNotEqual(p.approval_token("a"*40,"b"*64),old.approval_token("a"*40,"b"*64))
        self.assertIn(p.P3_OBSERVATION,p.approval_token("a"*40,"b"*64"))

    def test_archive_manifest_normalizes_usrmerge_and_links(self):
        rows=p.p3_manifest(row("d","./")+row("d","./lib/")+row("-","./lib/a")+row("l","./usr/bin/link -> ../lib/a"))
        self.assertEqual(rows["/usr/lib/a"]["archive_path"],"/lib/a")
        self.assertEqual(rows["/usr/bin/link"]["kind"],"SYMLINK")

    def test_path_traversal_duplicate_ambiguous_and_special(self):
        for bad in (row("-","./../etc/a"),row("-","./x//y"),row("-","./lib/a")+row("-","./usr/lib/a"),
                    row("h","./x link to ./y"),row("l","./x -> y -> z"),row("-","./x")+row("-","./x/y"),
                    row("-","./has space"),row("d","./only/")):
            with self.subTest(bad=bad),self.assertRaises(p.Blocked):p.p3_manifest(bad)

    def test_collision_absent_and_shared_directory(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);(root/"usr/bin").mkdir(parents=True)
            rows=p.p3_manifest(row("d","./usr/")+row("d","./usr/bin/")+row("-","./usr/bin/caddy"))
            self.assertEqual(p.p3_collision(root,rows,expected_uid=os.getuid()),{})
            (root/"usr/bin/caddy").symlink_to("/missing")
            self.assertEqual(p.p3_collision(root,rows,expected_uid=os.getuid()),{"/usr/bin/caddy":"EXISTING_TARGET"})
    def test_untrusted_parent_no_follow(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);(root/"usr").mkdir();(root/"usr/bin").symlink_to("/does-not-exist")
            rows=p.p3_manifest(row("-","./usr/bin/caddy"))
            self.assertEqual(p.p3_collision(root,rows,expected_uid=os.getuid()),{"/usr/bin/caddy":"UNTRUSTED_PARENT"})
    def test_trigger_prefix_exact_and_alias(self):
        matches=p.p3_trigger_matches(b"/lib/systemd systemd/noawait\n/usr/share/man man-db/noawait\n/usr/share/ma other\n",
            {"/usr/lib/systemd/system/caddy.service","/usr/share/man/man1/caddy.1"})
        self.assertEqual(matches,{"/usr/lib/systemd":["systemd/noawait"],"/usr/share/man":["man-db/noawait"]})
        self.assertEqual(p.p3_trigger_matches(b"/lib/systemd systemd/noawait\n/usr/lib/systemd other\n",{"/usr/lib/systemd/a"}),{"/usr/lib/systemd":["other","systemd/noawait"]})
        with self.assertRaises(p.Blocked):p.p3_trigger_matches(b"/usr/share/man evil/unknown\n",{"/usr/share/man/a"})
    def test_full_manifest_pin_and_cross_package_collision(self):
        c=row("-","./usr/bin/caddy");n=row("-","./usr/bin/certutil")
        prior={"package":{"contents_sha256":p.sha(c.encode())}}
        with patch.object(p,"B2_DEP_CONTENTS",p.sha(n.encode())):
            rows,review=p.p3_payload_report(prior,{"caddy":c,"libnss3-tools":n},None)
            self.assertEqual(set(rows),{"/usr/bin/caddy","/usr/bin/certutil"})
            self.assertEqual(review["caddy"]["entries"],1)
            with self.assertRaisesRegex(p.Blocked,"P3_MANIFEST_PIN"):
                p.p3_payload_report(prior,{"caddy":c+" ","libnss3-tools":n},None)
        with patch.object(p,"B2_DEP_CONTENTS",p.sha(c.encode())),self.assertRaisesRegex(p.Blocked,"P3_CROSS_PACKAGE_COLLISION"):
            p.p3_payload_report(prior,{"caddy":c,"libnss3-tools":c},None)
    def test_real_dpkg_deb_payload_fixture_no_install(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);pkg=root/"pkg";(pkg/"DEBIAN").mkdir(parents=True)
            (pkg/"DEBIAN/control").write_text("Package: frfinance-p3-fixture\nVersion: 1\nArchitecture: all\nMaintainer: Fixture <fixture@example.invalid>\nDescription: disposable payload fixture\n")
            (pkg/"usr/bin").mkdir(parents=True);(pkg/"usr/bin/example").write_text("data")
            (pkg/"usr/bin/alias").symlink_to("example")
            deb=root/"fixture.deb"
            subprocess.run(["dpkg-deb","--root-owner-group","--build",str(pkg),str(deb)],check=True,capture_output=True,timeout=10)
            listing=subprocess.check_output(["dpkg-deb","--contents",str(deb)],text=True,timeout=10)
            rows=p.p3_manifest(listing)
            self.assertEqual(rows["/usr/bin/example"]["kind"],"REGULAR")
            self.assertEqual(rows["/usr/bin/alias"]["kind"],"SYMLINK")
            self.assertFalse((root/"usr/bin/example").exists())
    def test_report_is_blocked_exit_five(self):
        out=io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(p.emit_native_result(b'{}',{"result":p.P3_RESULT}),5)
        self.assertIn("R78B2P3_INSTALLATION=NOT_AUTHORIZED",out.getvalue())
        self.assertNotIn("PASS_NO_INSTALL",out.getvalue())
    def test_p1_observation_drift_rejected_before_report(self):
        with self.assertRaisesRegex(p.Diagnostic,"P3_REPORT"):
            p.p3_report(None,None,"a"*40,{},"b"*64,{"p3":{},"b2_preinstall":{},"host_witness_sha256":"c"*64})
    def test_transport_accepts_only_new_report(self):
        self.assertIn('req(verified["result"]==P3_RESULT,"P3_EXPECTED_REPORT")',Path(p.__file__).read_text())
        # Actual report verification rejects legacy report as P3 at both
        # relay call sites; historical P1 remains separately callable.
        self.assertEqual(Path(p.__file__).read_text().count('req(verified["result"]==P3_RESULT,"P3_EXPECTED_REPORT")'),2)

if __name__=="__main__":unittest.main()
