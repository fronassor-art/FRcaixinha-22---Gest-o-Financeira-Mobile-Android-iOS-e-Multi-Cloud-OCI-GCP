import contextlib
import copy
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
from test_m18_15_f3b4_r78b2_protection import observed_report

def row(kind,path):
    return kind+"rwxr-xr-x root/root 0 2026-01-01 00:00 "+path+"\n"

class TestP3(unittest.TestCase):
    def test_historical_p1_immutable(self):
        self.assertEqual(p.sha(Path(old.__file__).read_bytes()),"6eb8ed336d8e563eb0787d3798343a900a661f279b75df18c23afa0c94025aaa")
        self.assertEqual(p.P3_OBSERVATION,"1dd33793611c484f5ed58483ec1c28f021f1194eb9bd5074e9fd0b3ca7119170")
        self.assertNotEqual(p.approval_token("a"*40,"b"*64),old.approval_token("a"*40,"b"*64))
        self.assertIn(p.P3_OBSERVATION,p.approval_token("a"*40,"b"*64))

    def test_archive_manifest_normalizes_usrmerge_and_links(self):
        rows=p.p3_manifest(row("d","./")+row("d","./lib/")+row("-","./lib/a")+row("l","./usr/bin/link -> ../lib/a"))
        self.assertEqual(rows["/usr/lib/a"]["archive_path"],"/lib/a")
        self.assertEqual(rows["/usr/bin/link"]["kind"],"SYMLINK")
        self.assertEqual(rows["/usr/bin/link"]["target"],"/usr/lib/a")

    def test_path_traversal_duplicate_ambiguous_and_special(self):
        for bad in (row("-","./../etc/a"),row("-","./x//y"),row("-","./lib/a")+row("-","./usr/lib/a"),
                    row("h","./x link to ./y"),row("l","./x -> y -> z"),row("l","./x -> ../../outside"),row("l","./x -> //etc/x"),row("-","./x")+row("-","./x/y"),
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
    def test_report_roundtrip_and_tampered_fields_fail_closed(self):
        fixture=observed_report()
        obs=copy.deepcopy(fixture["b2_preinstall"])
        helper_text={k:"#!/bin/sh\nexit 0\n" for k in p.P3_HELPERS}
        for k,v in helper_text.items():obs["helpers"][k]=p.sha(v.encode())
        c=row("-","./usr/bin/caddy")
        n=row("-","./usr/bin/certutil")
        prior=p.verify_r3_transcription()
        ev={"approved":prior["restore_plan_sha256"],"receipt":{"candidate_manifest":prior["candidate_manifest"]}}
        # Replace only the synthetic payload-manifest input while leaving
        # the historical B2 report validator and receipt rules active.
        payload_prior=copy.deepcopy(prior)
        payload_prior["package"]["contents_sha256"]=p.sha(c.encode())
        actual_payload=p.p3_payload_report
        with patch.object(p,"B2_DEP_CONTENTS",p.sha(n.encode())),patch.object(p,"P3_OBSERVATION",p.sha(p.canonical(obs))):
            rows,payload=actual_payload(payload_prior,{"caddy":c,"libnss3-tools":n},None)
            metadata={"metadata_hashes":{k:"1"*64 for k in p.P3_METADATA},
                "ownership_lists_sha256":"2"*64,"ownership_lists_count":2,
                "owned_payload_paths":[],"diversion_hits":[],"statoverride_hits":[],
                "file_trigger_matches":{"/usr/bin":["fixture/noawait"]},
                "named_trigger_registry_sha256":"3"*64,"named_trigger_count":1,
                "matched_handler_hashes":{"fixture":"4"*64},"unincorporated_triggers":False}
            observed={"b2_preinstall":obs,"host_witness_sha256":fixture["host_witness_sha256"],
                "p3":{"payload":payload,"collisions":{},"metadata":metadata,"helper_text":helper_text}}
            def fixture_payload(_prior,manifests,root):
                return actual_payload(payload_prior,manifests,root)
            with patch.object(p,"p3_payload_report",side_effect=fixture_payload):
                head="a"*40;executor="b"*64
                result=p.p3_report(None,None,head,ev,executor,observed)
                self.assertEqual(p.verify_exchange_result(None,None,p.canonical(result),head,ev,executor),result)
                self.assertEqual(result["deployment"],"NOT_AUTHORIZED")
                self.assertEqual(result["production"],"BLOCKED")
                for key,value in (("production","READY"),("deployment","AUTHORIZED"),
                                  ("package_installations","YES"),("rollback_proof","PASS")):
                    with self.subTest(key=key),self.assertRaises(Exception):
                        p.verify_exchange_result(None,None,p.canonical(dict(result,**{key:value})),head,ev,executor)
                for field,value in (("owned_payload_paths",["/etc/shadow"]),
                                    ("file_trigger_matches",{"/etc/shadow":["fixture"]}),
                                    ("matched_handler_hashes",{})):
                    altered=copy.deepcopy(result)
                    altered["p3"]["metadata"][field]=value
                    with self.subTest(field=field),self.assertRaises(Exception):
                        p.verify_exchange_result(None,None,p.canonical(altered),head,ev,executor)
                altered=copy.deepcopy(result);altered["p3"]["helper_text"][p.P3_HELPERS[0]]="different"
                with self.assertRaises(Exception):
                    p.verify_exchange_result(None,None,p.canonical(altered),head,ev,executor)

    def test_transport_accepts_only_new_report(self):
        self.assertIn('req(verified["result"]==P3_RESULT,"P3_EXPECTED_REPORT")',Path(p.__file__).read_text())
        # Actual report verification rejects legacy report as P3 at both
        # relay call sites; historical P1 remains separately callable.
        self.assertEqual(Path(p.__file__).read_text().count('req(verified["result"]==P3_RESULT,"P3_EXPECTED_REPORT")'),2)

if __name__=="__main__":unittest.main()
