"""R78-B1 isolated review guards, no OCI, no package installation."""
import copy
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"backend/scripts"))
import frfinance_m18_15_f3b4_r78b_package_review as b
import frfinance_m18_15_f3b4_r78a_oci_review as a

class Package(unittest.TestCase):
    def setUp(self):
        self.version="2.6.2-6ubuntu0.24.04.1"
        self.sim="0 upgraded, 1 newly installed, 0 to remove and 10 not upgraded.\nInst caddy ("+self.version+" Ubuntu:24.04/noble [arm64])\nConf caddy ("+self.version+" Ubuntu:24.04/noble [arm64])\n"
        self.obs={"host_witness_sha256":"23e01830ca8f61d5db3ab0b132cce4cb64c599d7358d549dfae4b3f90621ff77",
            "dpkg_status_sha256":"1"*64,"simulation":["INSTALL_CADDY_ONLY","CONFIGURE_CADDY_ONLY"],
            "target_states":{k:"ABSENT" for k in b.TARGETS},
            "package":{"name":"caddy","architecture":"arm64","version":self.version,"sha256":"2"*64,
                "size":12345,"binary_sha256":"6da742da7bb1a73f89c01a1e098aaa5df3ba0f4dab4cbf229b614ea5d4030a3c",
                "contents_sha256":"3"*64,"control_sha256":{k:"4"*64 for k in ("control","postinst","prerm")},
                "depends":"libc6 (>= 2.34), libnss3","vendor_unit_path":"/lib/systemd/system/caddy.service",
                "vendor_unit_sha256":"5"*64,"vendor_config_sha256":"6"*64}}
        self.ev={"approved":"7"*64,"receipt":{"candidate_manifest":"8"*64}}

    def test_actual_receipt_and_assets(self):
        assets={n:(ROOT/rel).read_bytes() for n,(rel,_) in b.EXTRA.items()}
        b.checked_extra(assets)
        self.assertEqual(b.sha(b.R78A_RECEIPT),b.R78A_RECEIPT_SHA)
        r=b.parse(b.R78A_RECEIPT)
        ev={"approved":r["restore_plan_sha256"],"receipt":{"candidate_entries":r["candidate_entries"],
            "candidate_manifest":r["candidate_manifest"]}}
        self.assertEqual(b.checked_r78a(assets,ev),r)

    def test_exact_simulation(self):
        self.assertEqual(b.simulation(self.sim,self.version),self.obs["simulation"])

    def test_simulation_extra_or_upgrade_or_remove_rejected(self):
        for raw in (self.sim+"Inst libnew (1.0 Ubuntu [arm64])\n",
                    self.sim+"Remv libc6 [1]\n",self.sim.replace("0 upgraded","1 upgraded"),
                    self.sim.replace("Inst caddy (","Inst caddy [1] ("),
                    self.sim.replace("[arm64]","[amd64]"),self.sim.replace(self.version,"1.0")):
            with self.subTest(raw=raw),self.assertRaises(b.Blocked):
                b.simulation(raw,self.version)

    def test_simulation_precise_fail_closed_diagnostics(self):
        cases=[
            (self.sim+"Remv libc6 [1]\n","SIM_REMOVAL"),
            (self.sim+"Inst libnew (1.0 Ubuntu [arm64])\n","SIM_EXTRA_ACTIONS"),
            (self.sim.split("Conf ")[0],"SIM_ACTION_COUNT"),
            (self.sim.replace("Inst caddy (","Inst caddy [1] ("),"SIM_ACTION"),
            (self.sim.replace("[arm64]","[amd64]"),"SIM_ARCH"),
            (self.sim.replace("0 upgraded","1 upgraded"),"SIM_SUMMARY"),
            ("x"*131073,"SIM_OUTPUT"),
        ]
        for raw,reason in cases:
            with self.subTest(reason=reason),self.assertRaisesRegex(b.Diagnostic,"^R78B1_DIAG_"+reason+"$"):
                b.simulation(raw,self.version)

    def test_isolated_simulation_uses_real_status_and_only_simulate(self):
        with tempfile.TemporaryDirectory() as d:
            work=Path(d);apt=work/"apt";apt.mkdir();snapshot=apt/"status";snapshot.touch()
            status=b"Package: libc6\nStatus: install ok installed\n\n"
            def command(args,**kw):
                self.assertEqual(snapshot.read_bytes(),status)
                self.assertEqual(args,["apt-get","-s","--no-install-recommends","--no-remove",
                    "-o","Debug::NoLocking=true","install","caddy="+self.version])
                self.assertEqual(kw,{"env":{"LC_ALL":"C","APT_CONFIG":str(apt/"apt.conf"),
                    "HOME":str(work)},"limit":60})
                return self.sim
            f1=SimpleNamespace(BASE_ENV={"LC_ALL":"C"},command=Mock(side_effect=command))
            r8=SimpleNamespace(regular=lambda p,limit:p.read_bytes())
            self.assertEqual(b.simulate_dependencies(f1,r8,work,status,b.sha(status),self.version),
                self.obs["simulation"])
            f1.command.assert_called_once()

    def test_simulation_command_and_status_errors_are_distinct_and_redacted(self):
        with tempfile.TemporaryDirectory() as d:
            work=Path(d);apt=work/"apt";apt.mkdir();snapshot=apt/"status";snapshot.touch()
            status=b"Package: libc6\nStatus: install ok installed\n\n"
            r8=SimpleNamespace(regular=lambda p,limit:p.read_bytes())
            f1=SimpleNamespace(BASE_ENV={},command=Mock(side_effect=RuntimeError("private-data")))
            with self.assertRaisesRegex(b.Diagnostic,"^R78B1_DIAG_SIM_APT_COMMAND$"):
                b.simulate_dependencies(f1,r8,work,status,b.sha(status),self.version)
            with self.assertRaisesRegex(b.Diagnostic,"^R78B1_DIAG_SIM_STATUS_SNAPSHOT$"):
                b.simulate_dependencies(f1,r8,work,status,b.sha(status),self.version)
            self.assertEqual(f1.command.call_count,1)
            snapshot.write_bytes(b"")
            def mutate(*args,**kwargs):
                snapshot.write_bytes(b"unexpected");return self.sim
            f1.command=Mock(side_effect=mutate)
            with self.assertRaisesRegex(b.Diagnostic,"^R78B1_DIAG_SIM_STATUS_DRIFT$"):
                b.simulate_dependencies(f1,r8,work,status,b.sha(status),self.version)

    def test_failed_review_cleans_and_reattests_before_propagating(self):
        for fail in (False,True):
            with self.subTest(fail=fail):
                work=Path(tempfile.mkdtemp(prefix="frfinance-r78b1-package-",dir="/tmp"))
                (work/"temporary").write_bytes(b"data")
                def attest():
                    self.assertFalse(work.exists())
                    if fail:raise RuntimeError("drift")
                post=Mock(side_effect=attest)
                reason="HOST_AFTER" if fail else "SIM_EXTRA_ACTIONS"
                with self.assertRaisesRegex(b.Diagnostic,"^R78B1_DIAG_"+reason+"$"):
                    with b.temporary_package_review(work,lambda _:[("/",None,None)],post):
                        raise b.Diagnostic("R78B1_DIAG_SIM_EXTRA_ACTIONS")
                post.assert_called_once()
                self.assertFalse(work.exists())

    def test_new_diagnostics_cross_both_relays_but_raw_data_does_not(self):
        for hop in ("SSH","RELAY"):
            reason="R78B1_DIAG_SIM_APT_COMMAND"
            with self.assertRaisesRegex(b.Diagnostic,"^"+reason+"$"):
                b.classify_reply(hop,1,b.canonical({"reason":reason}),b"private-data")
            with self.assertRaisesRegex(b.Diagnostic,"^R78B1_DIAG_"+hop+"_EXIT$"):
                b.classify_reply(hop,1,b.canonical({"reason":"private-data"}),b"")

    def test_dpkg_no_caddy_or_pending(self):
        raw=b"Package: libc6\nStatus: install ok installed\n\n"
        self.assertEqual(b.status_absent(raw),b.sha(raw))
        for other in (b"Package: caddy\nStatus: deinstall ok config-files\n",
                      b"Package: libfoo\nStatus: install ok unpacked\n"):
            with self.assertRaises(b.Blocked):b.status_absent(raw+other)

    def test_receipt_no_apply(self):
        r=b.receipt_result(None,None,"9"*40,self.ev,"a"*64,self.obs)
        self.assertEqual(b.verify_result(None,None,b.canonical(r),"9"*40,self.ev,"a"*64),r)
        self.assertEqual(r["package_installations"],"NONE")
        self.assertEqual(r["deployment"],"NOT_AUTHORIZED")
        self.assertEqual(r["package_scripts_review"],"HASHES_ONLY_MANUAL_REVIEW_REQUIRED")
        for key,value in (("authority","OCI"),("service_starts","YES"),("production","READY"),
                          ("package_installations","YES"),("deployment","AUTHORIZED")):
            with self.assertRaises(b.Blocked):
                b.verify_result(None,None,b.canonical(dict(r,**{key:value})),"9"*40,self.ev,"a"*64)

    def test_wrong_binary_or_host_or_version_rejected(self):
        for key,value in (("binary_sha256","9"*64),("architecture","amd64"),("version","1;install"),
                          ("size",True),("control_sha256",{"control":"9"*64})):
            obs=copy.deepcopy(self.obs);obs["package"][key]=value
            with self.assertRaises(b.Blocked):b.validate_observed(obs)
        with self.assertRaises(b.Blocked):b.validate_observed(dict(self.obs,host_witness_sha256="9"*64))

    def test_target_states_and_marker(self):
        obs=copy.deepcopy(self.obs);obs["target_states"][b.TARGETS[1]]="MASK_DEV_NULL"
        obs["target_states"][b.TARGETS[0]]="REGULAR_SHA256:"+"2"*64
        b.validate_observed(obs)
        obs["target_states"][b.TARGETS[-1]]="REGULAR_SHA256:"+"2"*64
        with self.assertRaises(b.Blocked):b.validate_observed(obs)

    def test_transport_propagation(self):
        child="import sys;sys.stdin.buffer.read();sys.stderr.write('private-data');sys.stdout.write('{\\\"reason\\\":\\\"R78B1_DIAG_PACKAGE\\\"}');sys.exit(1)"
        with self.assertRaisesRegex(b.Diagnostic,"^R78B1_DIAG_PACKAGE$"):
            b.exchange(None,[sys.executable,"-I","-B","-c",child],b"test",5,hop="SSH")

    def test_approval_bound_to_r78a(self):
        self.assertEqual(b.approval_token("9"*40,"a"*64),
            b.APPROVAL+":"+"9"*40+":"+b.R78A_RECEIPT_SHA+":"+"a"*64)
        self.assertNotEqual(a.approval_token("9"*40,"a"*64),b.approval_token("9"*40,"a"*64))

if __name__=="__main__":unittest.main()
