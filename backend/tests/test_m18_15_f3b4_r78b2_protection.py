import copy
import fcntl
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3b4_r78b2_protection as p

HELPERS=dict(x.split("=") for x in """\
/usr/bin/apt-get=72b29af53586c32a444186ee5768975b33bf3d551f41b4e9d75f958f1c84527e
/usr/bin/deb-systemd-helper=a895d5f077651960b6ca4ed9c53f8b36eae422ae170f61c972d0c6579e9f8732
/usr/bin/deb-systemd-invoke=92eadae89f4df4cd6088f6316f5390b685faf8d0e312a4e5af3a507caaf81bdb
/usr/bin/dpkg=32cf5b3ab2fd7166eb9bbb9aea29efbe552c520907641207020fc5f031e24888
/usr/bin/getent=a3f9dd2699fefd2604e5bb2c395adda7f6a26e733cc71cebe7dc61f884ff2ac3
/usr/bin/systemctl=911551e684e499c3a85b11a3289eb00d943e9c29077803fe282f77dfc4960ec7
/usr/sbin/groupadd=379538392b98cbb3cb13727f1393120316c4384b119cc7b54a9199e7a2a88010
/usr/sbin/invoke-rc.d=1d389fa6f6297e77b2ba1d2df4a6ec60f4d4d37815b727889f38ba602e713f77
/usr/sbin/useradd=b23ce975fd7ba8040e1782763f0475bd4bb3d5937461dbdeb816ceba10f9f8aa
/usr/sbin/usermod=ae0fc5ec9ddc70751b25e262e4986f9147acb5d5fa5dfdf0093cc7752037410b""".splitlines())

def observed_report():
    b=p.historical()
    prior=b.verify_r3_transcription()
    ev={"approved":prior["restore_plan_sha256"],"receipt":{"candidate_manifest":prior["candidate_manifest"]}}
    units={n:dict(ActiveState="inactive",LoadState="not-found",UnitFileState="") for n in p.UNITS}
    units.update({n:dict(ActiveState="active",LoadState="loaded",UnitFileState="enabled") for n in p.MAINTENANCE})
    units.update({n:dict(ActiveState="inactive",LoadState="loaded",UnitFileState="static")
        for n in ("apt-daily.service","apt-daily-upgrade.service")})
    obs={"account_state":{"caddy_group_exists":False,"caddy_in_www_data":False,
            "caddy_user_exists":False,"www_data_exists":True},
        "dpkg_status_sha256":prior["dpkg_status_sha256"],"helpers":HELPERS.copy(),
        "os_state_binding_sha256":"8f5e3fe3dd7a05b828444e6a4e63fc942b9d289fc6947b98708b4219902806d5",
        "paths":{k:{"kind":"ABSENT"} for k in b.B2_PATHS},"units":units}
    # Test reconstruction of the typed observation, not a new operational receipt.
    return b.b2_report_result(None,None,p.BASE,ev,p.EXECUTOR,
        {"b2_preinstall":obs,"host_witness_sha256":prior["host_witness_sha256"]})

class TestP2(unittest.TestCase):
    def test_exact_observed_scope_and_plan(self):
        report=observed_report()
        self.assertEqual(p.sha(p.canonical(report["b2_preinstall"])),p.OBSERVATION)
        plan=p.build_plan(p.canonical(report))
        self.assertEqual(plan["guards"]["policy_exit"],101)
        self.assertEqual(len(plan["guards"]["persistent_masks"]),3)
        self.assertEqual(set(plan["guards"]["maintenance_original"]),set(p.MAINTENANCE))
        self.assertEqual(plan["package_plan"]["new"],2)
        self.assertEqual(plan["prior_report_sha256"],p.sha(p.canonical(report)))
        self.assertFalse(any(plan[k] for k in ("install_authorized","start_authorized","production_authorized")))
        self.assertEqual(plan["rollback"],"NOT_PROVEN_ON_OCI")

    def test_report_tampering_and_noncanonical_rejected(self):
        report=observed_report()
        for k,v in (("source_head","a"*40),("executor_sha256","b"*64),
                    ("production","READY"),("rollback_proof","PASS"),("required_gates",[]),
                    ("package_installations","YES"),("conflicts",{})):
            with self.subTest(k=k),self.assertRaises(Exception):
                p.build_plan(p.canonical(dict(report,**{k:v})))
        for raw in (b"{}",p.canonical(report)+b" ",b'{"a":1,"a":2}'):
            with self.assertRaises(Exception): p.build_plan(raw)

    def test_observation_cannot_be_rebased(self):
        report=observed_report()
        for key,value in (("dpkg_status_sha256","a"*64),("helpers",{}),("paths",{}),
                          ("units",{}),("os_state_binding_sha256","c"*64)):
            altered=copy.deepcopy(report)
            altered["b2_preinstall"][key]=value
            with self.subTest(key=key),self.assertRaisesRegex(p.Blocked,"P2_OBSERVATION_DRIFT"):
                p.build_plan(p.canonical(altered))

    def test_historical_executor_pin(self):
        with patch.object(p,"EXECUTOR","a"*64),self.assertRaisesRegex(p.Blocked,"P2_HISTORICAL_EXECUTOR"):
            p.historical()

    def test_create_verify_rollback_and_policy_exit(self):
        with p.GuardFixture() as f:
            f.apply()
            f.verify()
            self.assertEqual(subprocess.run([str(f.root/p.POLICY)],timeout=5).returncode,101)
            with self.assertRaisesRegex(p.Blocked,"P2_ALREADY_CREATED"): f.apply()
            f.rollback()
            self.assertTrue(all(not os.path.lexists(f.root/k) for k in (*p.MASKS,p.POLICY)))

    def test_existing_policy_and_dangling_mask_collision(self):
        for rel in (p.POLICY,p.MASKS[0]):
            with self.subTest(rel=rel),p.GuardFixture() as f:
                (f.root/rel).symlink_to("/missing-fixture")
                with self.assertRaisesRegex(p.Blocked,"P2_COLLISION"): f.apply()
                self.assertEqual(os.readlink(f.root/rel),"/missing-fixture")
                self.assertEqual(f.created,{})

    def test_policy_drift_refuses_rollback_before_any_unlink(self):
        with p.GuardFixture() as f:
            f.apply()
            (f.root/p.POLICY).write_bytes(b"#!/bin/sh\nexit 0\n")
            with self.assertRaises(p.Blocked): f.rollback()
            self.assertTrue(all((f.root/k).is_symlink() for k in p.MASKS))

    def test_replaced_mask_and_missing_mask_refuse_rollback(self):
        for replace in (True,False):
            with p.GuardFixture() as f:
                f.apply()
                (f.root/p.MASKS[0]).unlink()
                if replace: (f.root/p.MASKS[0]).symlink_to("/dev/null")
                with self.assertRaises(p.Blocked): f.rollback()
                self.assertTrue((f.root/p.POLICY).exists())
                self.assertTrue((f.root/p.MASKS[1]).is_symlink())

    def test_parent_symlink_refuses_creation(self):
        with p.GuardFixture() as f:
            parent=(f.root/p.MASKS[0]).parent
            parent.rmdir()
            target=f.root/"other"
            target.mkdir()
            parent.symlink_to(target)
            with self.assertRaisesRegex(p.Blocked,"P2_FIXTURE_PARENT_DRIFT"): f.apply()
            self.assertEqual(list(target.iterdir()),[])

    def test_posix_record_lock_contention_and_release(self):
        child="import fcntl,sys; f=open(sys.argv[1],'r+b'); fcntl.lockf(f,fcntl.LOCK_EX|fcntl.LOCK_NB)"
        with p.GuardFixture() as f:
            held=f.acquire_fixture_locks()
            try:
                for rel in p.LOCKS:
                    result=subprocess.run([sys.executable,"-c",child,str(f.root/rel)],capture_output=True,timeout=5)
                    self.assertNotEqual(result.returncode,0)
                    self.assertIn(b"BlockingIOError",result.stderr)
            finally:
                for handle in held: handle.close()
            for rel in p.LOCKS:
                self.assertEqual(subprocess.run([sys.executable,"-c",child,str(f.root/rel)],timeout=5).returncode,0)

    def test_second_lock_contention_releases_first(self):
        code=("import fcntl,sys; f=open(sys.argv[1],'w+b'); "
              "fcntl.lockf(f,fcntl.LOCK_EX); print('READY',flush=True); sys.stdin.read(1)")
        with p.GuardFixture() as f:
            child=subprocess.Popen([sys.executable,"-c",code,str(f.root/p.LOCKS[1])],
                stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
            try:
                import select
                self.assertTrue(select.select([child.stdout],[],[],5)[0])
                self.assertEqual(child.stdout.readline().strip(),"READY")
                with self.assertRaises(BlockingIOError): f.acquire_fixture_locks()
                check="import fcntl,sys; f=open(sys.argv[1],'r+b'); fcntl.lockf(f,fcntl.LOCK_EX|fcntl.LOCK_NB)"
                self.assertEqual(subprocess.run([sys.executable,"-c",check,str(f.root/p.LOCKS[0])],timeout=5).returncode,0)
            finally:
                child.communicate("x",timeout=5)

    def helper_fixture(self,f):
        # Runner helpers only, DPKG_ROOT disposable; no actual host systemctl invocation.
        vendor=f.root/"lib/systemd/system"
        vendor.mkdir(parents=True)
        for n in p.UNITS:
            (vendor/n).write_text("[Unit]\nDescription=fixture\n[Service]\nExecStart=/bin/false\n[Install]\nWantedBy=multi-user.target\n")
        bindir=f.root/"spy"
        bindir.mkdir()
        spy=bindir/"systemctl"
        marker=f.root/"SYSTEMCTL_CALLED"
        spy.write_text("#!/bin/sh\nprintf called > '"+str(marker)+"'\nexit 99\n")
        spy.chmod(0o755)
        env={"PATH":str(bindir)+":/usr/bin:/bin","DPKG_ROOT":str(f.root),
             "DPKG_MAINTSCRIPT_PACKAGE":"caddy","LC_ALL":"C","HOME":str(f.root)}
        return env,marker

    def test_runner_helper_unmask_preserves_admin_masks(self):
        with p.GuardFixture() as f:
            f.apply()
            env,marker=self.helper_fixture(f)
            for unit in p.UNITS[:2]:
                result=subprocess.run(["/usr/bin/deb-systemd-helper","unmask",unit],env=env,
                    capture_output=True,timeout=10)
                self.assertEqual(result.returncode,0,result.stderr)
            f.verify()
            self.assertFalse(marker.exists())

    def test_runner_helper_owned_marker_can_remove_mask(self):
        with p.GuardFixture() as f:
            f.apply()
            env,marker=self.helper_fixture(f)
            own=f.root/"var/lib/systemd/deb-systemd-helper-masked/caddy.service"
            own.parent.mkdir(parents=True)
            own.touch()
            result=subprocess.run(["/usr/bin/deb-systemd-helper","unmask","caddy.service"],env=env,
                capture_output=True,timeout=10)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertFalse(os.path.lexists(f.root/p.MASKS[0]))
            with self.assertRaises(p.Blocked): f.rollback()
            self.assertTrue((f.root/p.POLICY).exists())
            self.assertFalse(marker.exists())

    def test_runner_invoke_policy_blocks_start_restart_and_try_restart(self):
        with p.GuardFixture() as f:
            f.apply()
            env,marker=self.helper_fixture(f)
            for verb in ("start","restart","try-restart"):
                result=subprocess.run(["/usr/bin/deb-systemd-invoke",verb,*p.UNITS[:2]],
                    env=env,capture_output=True,timeout=10)
                self.assertEqual(result.returncode,0,result.stderr)
                self.assertIn(b"returned 101",result.stderr)
                self.assertFalse(marker.exists())
            f.verify()

if __name__=="__main__": unittest.main()
