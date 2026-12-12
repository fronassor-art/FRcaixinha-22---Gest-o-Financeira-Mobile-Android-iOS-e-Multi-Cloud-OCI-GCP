"""R78-B1 isolated review guards, no OCI, no package installation."""
import copy
import contextlib
import io
import subprocess
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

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
            def solver(env,where,version):
                self.assertEqual(snapshot.read_bytes(),status)
                self.assertEqual(where,work)
                self.assertEqual(version,self.version)
                self.assertEqual(env,{"LC_ALL":"C","APT_CONFIG":str(apt/"apt.conf"),"HOME":str(work)})
                return self.sim
            f1=SimpleNamespace(BASE_ENV={"LC_ALL":"C"})
            r8=SimpleNamespace(regular=lambda p,limit:p.read_bytes())
            with patch.object(b,"run_solver",side_effect=solver) as cmd:
                self.assertEqual(b.simulate_dependencies(f1,r8,work,status,b.sha(status),self.version),
                    self.obs["simulation"])
                cmd.assert_called_once()

    def test_simulation_command_and_status_errors_are_distinct_and_redacted(self):
        with tempfile.TemporaryDirectory() as d:
            work=Path(d);apt=work/"apt";apt.mkdir();snapshot=apt/"status";snapshot.touch()
            status=b"Package: libc6\nStatus: install ok installed\n\n"
            r8=SimpleNamespace(regular=lambda p,limit:p.read_bytes())
            f1=SimpleNamespace(BASE_ENV={})
            with patch.object(b,"run_solver",side_effect=RuntimeError("private-data")) as cmd:
                with self.assertRaisesRegex(b.Diagnostic,"^R78B1_DIAG_SIM_APT_COMMAND$"):
                    b.simulate_dependencies(f1,r8,work,status,b.sha(status),self.version)
                with self.assertRaisesRegex(b.Diagnostic,"^R78B1_DIAG_SIM_STATUS_SNAPSHOT$"):
                    b.simulate_dependencies(f1,r8,work,status,b.sha(status),self.version)
                self.assertEqual(cmd.call_count,1)
            snapshot.write_bytes(b"")
            def mutate(*args,**kwargs):
                snapshot.write_bytes(b"unexpected");return self.sim
            with patch.object(b,"run_solver",side_effect=mutate):
                with self.assertRaisesRegex(b.Diagnostic,"^R78B1_DIAG_SIM_STATUS_DRIFT$"):
                    b.simulate_dependencies(f1,r8,work,status,b.sha(status),self.version)

    def test_signed_main_universe_indexes_and_same_package(self):
        with tempfile.TemporaryDirectory() as d:
            work=Path(d);apt=work/"apt";apt.mkdir();lists=apt/"lists";lists.mkdir()
            key=work/"ubuntu-archive-snapshot.gpg";key.write_bytes(b"key")
            conf=apt/"apt.conf";conf.write_bytes(b"isolated")
            (apt/"status").touch()
            deb=work/"package.deb";deb.write_bytes(b"package")
            package={"version":self.version,"sha256":b.sha(deb.read_bytes()),"size":deb.stat().st_size}
            mirror="https://ports.ubuntu.com/ubuntu-ports";fingerprint="A"*40
            def lines(component):
                return "".join(f"deb [arch=arm64 signed-by={key},{fingerprint}] {mirror} {suite} {component}\n"
                    for suite in ("noble","noble-updates","noble-security"))
            sources=apt/"sources.list";sources.write_text(lines("universe"))
            for suite in ("noble","noble-updates","noble-security"):
                (lists/("ports.ubuntu.com_ubuntu-ports_dists_"+suite+"_InRelease")).touch()
            def cmd(args,**kwargs):
                if args[0]=="apt-get":
                    self.assertEqual(args,["apt-get","update"])
                    self.assertEqual(sources.read_text(),lines("main universe"))
                elif args[0]=="apt-cache":
                    self.assertEqual(args,["apt-cache","show","caddy="+self.version])
                else:
                    self.assertEqual(args[0],"gpgv")
                return "signed"
            f1=SimpleNamespace(BASE_ENV={},ARCHIVE_FINGERPRINT=fingerprint,
                archive_mirrors=lambda *a:(mirror,),command=Mock(side_effect=cmd),
                verify_signature_status=Mock(),package_record=Mock(return_value=(package["sha256"],package["size"])),
                digest=lambda p:b.sha(p.read_bytes()))
            r8=SimpleNamespace(regular=lambda p,limit:p.read_bytes())
            b.prepare_solver_indexes(f1,r8,work,package)
            self.assertEqual(f1.verify_signature_status.call_count,3)
            self.assertEqual(f1.command.call_count,5)
            self.assertEqual((apt/"status").read_bytes(),b"")
            for expected,change in (("SIM_INDEX_SCOPE",lambda:sources.write_text("foreign")),
                    ("SIM_INDEX_SIGNATURE",lambda:(lists/"ports.ubuntu.com_ubuntu-ports_dists_noble_InRelease").unlink()),
                    ("SIM_PACKAGE_DRIFT",lambda:setattr(f1.package_record,"return_value",("0"*64,1)))):
                sources.write_text(lines("universe"))
                (lists/"ports.ubuntu.com_ubuntu-ports_dists_noble_InRelease").touch()
                change()
                with self.assertRaisesRegex(b.Diagnostic,"^R78B1_DIAG_"+expected+"$"):
                    b.prepare_solver_indexes(f1,r8,work,package)

    def test_real_offline_apt_solver_fixture(self):
        # Actual APT process with a synthetic local index and status,
        # never apt update, never network, never an installation.
        if not Path("/usr/bin/apt-get").is_file():
            self.fail("real APT simulation fixture requires apt-get")
        with tempfile.TemporaryDirectory() as d:
            work=Path(d);apt=work/"apt";apt.mkdir()
            for n in ("lists","cache","archives","repo","trusted-empty"):
                (apt/n).mkdir()
            status=b"Package: libc6\nStatus: install ok installed\nArchitecture: arm64\nVersion: 2.39\nDescription: fixture\n\n"
            snapshot=apt/"status"
            sources=apt/"sources.list"
            sources.write_text(f"deb [arch=arm64] file:{apt/'repo'} ./\n")
            conf=apt/"apt.conf"
            conf.write_text("\n".join(f'{k} "{v}";' for k,v in {
                "Dir::Etc::main":"/dev/null","Dir::Etc::parts":"/dev/null",
                "Dir::Etc::sourcelist":sources,"Dir::Etc::sourceparts":"/dev/null",
                "Dir::Etc::preferences":"/dev/null","Dir::Etc::preferencesparts":"/dev/null",
                "Dir::Etc::trusted":"/dev/null","Dir::Etc::trustedparts":apt/"trusted-empty",
                "Dir::State":apt,"Dir::State::status":snapshot,"Dir::State::lists":apt/"lists",
                "Dir::Cache":apt/"cache","Dir::Cache::archives":apt/"archives",
                "Dir::Cache::pkgcache":"","Dir::Cache::srcpkgcache":"",
                "APT::Architecture":"arm64","Acquire::Languages":"none"}.items())+'\nAPT::Architectures { "arm64"; };\n')
            env={"PATH":"/usr/sbin:/usr/bin:/sbin:/bin","LC_ALL":"C",
                "APT_CONFIG":str(conf),"HOME":str(work)}
            target=subprocess.run(["/usr/bin/apt-get","indextargets","--no-release-info",
                "--format","$(FILENAME)"],env=env,stdin=subprocess.DEVNULL,
                capture_output=True,text=True,check=True,timeout=10).stdout.splitlines()
            target=[name for name in target if name.endswith("_Packages")]
            self.assertEqual(len(target),1)
            index=Path(target[0])
            self.assertEqual(index.parent,apt/"lists")
            def stanza(name,version,depends="",arch="arm64"):
                return f"Package: {name}\nVersion: {version}\nArchitecture: {arch}\n"+(
                    f"Depends: {depends}\n" if depends else "")+f"Filename: pool/main/{name}.deb\nSHA256: "+("2"*64 if name=="caddy" else "9"*64)+"\nSize: 100\nDescription: fixture\n\n"
            def command(args,**kw):
                self.assertEqual(args[0],"apt-cache")
                return subprocess.check_output(args,env=kw["env"],text=True,timeout=kw["limit"])
            f1=SimpleNamespace(BASE_ENV={"PATH":"/usr/sbin:/usr/bin:/sbin:/bin","LC_ALL":"C"},command=command)
            r8=SimpleNamespace(regular=lambda p,limit:p.read_bytes())
            cases=[
                (stanza("caddy",self.version,"libc6 (>= 2.34)"),None),
                (stanza("caddy",self.version,"libmissing"),"SIM_APT_UNMET"),
                (stanza("caddy",self.version,"libextra")+stanza("libextra","1"),"SIM_EXTRA_ACTIONS"),
                (stanza("unrelated","1"),"SIM_APT_NO_CANDIDATE"),
            ]
            for raw,reason in cases:
                with self.subTest(reason=reason):
                    snapshot.write_bytes(b"");index.write_text(raw)
                    if reason is None:
                        self.assertEqual(b.simulate_dependencies(f1,r8,work,status,b.sha(status),self.version),self.obs["simulation"])
                    else:
                        with self.assertRaisesRegex(b.Diagnostic,"^R78B1_DIAG_"+reason+"$"):
                            b.simulate_dependencies(f1,r8,work,status,b.sha(status),self.version)
                    self.assertEqual(snapshot.read_bytes(),status)
                    self.assertEqual(list((apt/"archives").iterdir()),[])
            snapshot.write_bytes(b"")
            index.write_text(stanza("caddy",self.version,"libextra, helper-data")+
                stanza("libextra","1")+stanza("helper-data","1.2",arch="all"))
            plan=b.simulate_dependencies(f1,r8,work,status,b.sha(status),self.version,report_extra=True)
            self.assertEqual({p["name"] for p in plan["packages"]},{"caddy","libextra","helper-data"})
            self.assertEqual(next(p["architecture"] for p in plan["packages"] if p["name"]=="helper-data"),"all")
            self.assertEqual(b.validate_extra_plan(plan,dict(self.obs["package"],size=100)),plan)
            self.assertEqual(snapshot.read_bytes(),status)
            self.assertEqual(list((apt/"archives").iterdir()),[])
    def test_solver_timeout_and_raw_failure_redaction(self):
        with tempfile.TemporaryDirectory() as d:
            work=Path(d)
            for error,code in ((b"E: private path data","SIM_APT_COMMAND"),
                    (b"E: Unable to correct problems, you have held broken packages.","SIM_APT_UNMET"),
                    (b"E: Unable to locate package private","SIM_APT_NO_CANDIDATE")):
                def runner(args,env):
                    self.assertEqual(args,["/usr/bin/apt-get","-s","--no-install-recommends",
                        "--no-remove","-o","Debug::NoLocking=true","install","caddy="+self.version])
                    return 100,b"",error
                with patch.object(b,"bounded_solver",side_effect=runner):
                    with self.assertRaisesRegex(b.Diagnostic,"^R78B1_DIAG_"+code+"$"):
                        b.run_solver({},work,self.version)
            with patch.object(b,"bounded_solver",side_effect=b.Diagnostic("R78B1_DIAG_SIM_APT_TIMEOUT")):
                with self.assertRaisesRegex(b.Diagnostic,"^R78B1_DIAG_SIM_APT_TIMEOUT$"):
                    b.run_solver({},work,self.version)

    def test_bounded_real_subprocess_streams(self):
        rc,out,err=b.bounded_solver([sys.executable,"-I","-B","-c",
            "import sys;print('ok');sys.stderr.write('private')"],{})
        self.assertEqual((rc,out,err),(0,b"ok\n",b"private"))
        for stream in ("stdout","stderr"):
            with self.assertRaisesRegex(b.Diagnostic,"^R78B1_DIAG_SIM_APT_OUTPUT$"):
                b.bounded_solver([sys.executable,"-I","-B","-c",
                    "import sys;sys."+stream+".write('x'*140000)"],{})

    def extra_fixture(self):
        v=self.version
        return ("0 upgraded, 2 newly installed, 0 to remove and 10 not upgraded.\n"
            "Inst helper-data (1.2 Ubuntu [all])\n"
            f"Inst caddy ({v} Ubuntu [arm64])\n"
            "Conf helper-data (1.2 Ubuntu [all])\n"
            f"Conf caddy ({v} Ubuntu [arm64])\n")

    def plan_fixture(self):
        plan=b.parse_extra_actions(self.extra_fixture(),self.version)
        for p in plan["packages"]:
            p.update(sha256="2"*64 if p["name"]=="caddy" else "9"*64,
                size=12345 if p["name"]=="caddy" else 100,component="universe" if p["name"]=="caddy" else "main")
        return plan

    def test_extra_plan_typed_actions_and_fail_closed(self):
        raw=self.extra_fixture()
        plan=self.plan_fixture()
        self.assertEqual(b.validate_extra_plan(plan,self.obs["package"]),plan)
        self.assertEqual([p["architecture"] for p in plan["packages"]],["all","arm64"])
        with self.assertRaisesRegex(b.Diagnostic,"SIM_EXTRA_ACTIONS"):
            b.simulation(raw,self.version)
        for broken in (raw+"Remv other [1]\n",raw.replace("Conf helper-data","Conf private/path"),
                       raw.replace("[all]","[amd64]"),raw.replace("2 newly","3 newly"),
                       raw.replace("Conf helper-data","Conf caddy"),raw.replace("Inst helper-data","Inst caddy"),
                       raw.replace(self.version,"9.9")):
            with self.subTest(broken=broken),self.assertRaisesRegex(b.Diagnostic,"SIM_PLAN_FORMAT"):
                b.parse_extra_actions(broken,self.version)
        upgraded=raw.replace("0 upgraded, 2 newly","1 upgraded, 1 newly").replace(
            "Inst helper-data (","Inst helper-data [1.0] (")
        self.assertEqual(b.parse_extra_actions(upgraded,self.version)["packages"][0]["old_version"],"1.0")

    def test_signed_extra_record_rejects_drift_and_ambiguous_metadata(self):
        p=self.plan_fixture()["packages"][0]
        record="Package: helper-data\nVersion: 1.2\nArchitecture: all\nFilename: pool/main/h/helper-data.deb\nSHA256: "+"9"*64+"\nSize: 100\n"
        self.assertEqual(b.signed_plan_record(record,p),{"sha256":"9"*64,"size":100,"component":"main"})
        self.assertEqual(b.signed_plan_record(record+"\n"+record,p)["size"],100)
        for bad in (record.replace("pool/main","pool/multiverse"),
                    record.replace("pool/main/h/","pool/main/../"),record.replace("Architecture: all","Architecture: amd64"),
                    record+"\n"+record.replace("9"*64,"8"*64),record.replace("Size: 100","Size: 0")):
            with self.subTest(bad=bad),self.assertRaisesRegex(b.Diagnostic,"SIM_PLAN_METADATA"):
                b.signed_plan_record(bad,p)

    def test_extra_report_distinct_from_receipt_and_exit_nonzero(self):
        observed=dict(self.obs,simulation=self.plan_fixture())
        report=b.exchange_result(None,None,"9"*40,self.ev,"a"*64,observed)
        raw=b.canonical(report)
        self.assertEqual(b.verify_exchange_result(None,None,raw,"9"*40,self.ev,"a"*64),report)
        self.assertEqual(report["result"],b.PLAN_RESULT)
        self.assertEqual(report["host_preservation"],"REOBSERVED_AFTER_TEMP_CLEANUP")
        self.assertEqual(report["package_installations"],"NONE")
        self.assertEqual(report["deployment"],"NOT_AUTHORIZED")
        self.assertEqual(report["production"],"BLOCKED")
        with self.assertRaises(b.Blocked):
            b.verify_result(None,None,raw,"9"*40,self.ev,"a"*64)
        for field,val in (("production","READY"),("host_preservation","NONE"),("package_installations","YES"),
                          ("source_head","8"*40),("result","SIGNED_PACKAGE_SIMULATED_NO_INSTALL")):
            with self.subTest(field=field),self.assertRaises(b.Blocked):
                b.verify_exchange_result(None,None,b.canonical(dict(report,**{field:val})),"9"*40,self.ev,"a"*64)
        for field,val in (("sha256","8"*64),("size",1),("version","9"),("architecture","all")):
            plan=copy.deepcopy(observed["simulation"])
            plan["packages"][1][field]=val
            with self.assertRaises(b.Blocked):
                b.exchange_result(None,None,"9"*40,self.ev,"a"*64,dict(observed,simulation=plan))
        plan=copy.deepcopy(observed["simulation"]);plan["order"].reverse()
        with self.assertRaises(b.Blocked):b.validate_extra_plan(plan,self.obs["package"])
        out=io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(b.emit_native_result(raw,report),2)
        self.assertIn("R78B1_DEPENDENCY_REPORT=",out.getvalue())
        self.assertIn("R78B1_PACKAGE_REVIEW=BLOCKED_EXTRA_ACTIONS",out.getvalue())
        self.assertNotIn("R78B1_RECEIPT=",out.getvalue())
        self.assertNotIn("PASS_NO_INSTALL",out.getvalue())
        for hop in ("SSH","RELAY"):
            self.assertEqual(b.classify_reply(hop,0,raw,b"private-data"),raw)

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

    def test_actual_r3_report_and_exact_plan(self):
        prior=b.parse(b.R3_REPORT)
        ev={"approved":prior["restore_plan_sha256"],"receipt":{"candidate_manifest":prior["candidate_manifest"]}}
        self.assertEqual(b.verified_r3(None,None,ev),prior)
        self.assertEqual(prior["simulation"]["new"],2)
        self.assertEqual(prior["simulation"]["upgraded"],0)
        self.assertEqual(prior["simulation"]["removed"],0)
        with self.assertRaises(b.Blocked):
            b.verified_r3(None,None,self.ev)
        with patch.object(b,"R3_REPORT",b.canonical(dict(prior,production="READY"))):
            with self.assertRaises(b.Blocked):b.verified_r3(None,None,ev)

    def test_control_review_public_text_hash_and_scope(self):
        raw="#!/bin/sh\nexit 0\n"
        obj={"sha256":{"control":b.sha(b"Package: fixture\n"),"postinst":b.sha(raw.encode())},
            "public_text":{"control":"Package: fixture\n","postinst":raw}}
        self.assertEqual(b.validate_control_review(obj),obj)
        for bad in (dict(obj,public_text={"control":"Package: fixture\n","postinst":"changed"}),
                    dict(obj,public_text={"control":"Package: fixture\n","postinst":raw+"\x00"}),
                    dict(obj,sha256=dict(obj["sha256"],templates="1"*64)),
                    dict(obj,public_text={"control":"Package: fixture\n"})):
            with self.assertRaises(b.Blocked):b.validate_control_review(bad)

    def test_r4_download_exact_signed_dependency_and_no_script_execution(self):
        prior=b.parse(b.R3_REPORT);dep=prior["simulation"]["packages"][0]
        with tempfile.TemporaryDirectory() as d:
            work=Path(d);(work/"apt").mkdir()
            calls=[]
            def command(args,**kw):
                args=list(map(str,args));calls.append(args)
                if args[:2]==["apt-get","download"]:
                    self.assertEqual(args,["apt-get","download","libnss3-tools="+dep["version"]])
                    self.assertEqual(kw["cwd"],work/"apt/dependency-download")
                    (kw["cwd"]/"fixture.deb").write_bytes(b"untrusted-fixture")
                    return ""
                if args[:2]==["dpkg-deb","--field"]:
                    return {"Package":dep["name"],"Version":dep["version"],"Architecture":dep["architecture"]}[args[-1]]
                if args[:2]==["dpkg-deb","--contents"]:
                    return "-rw-r--r-- root/root 10 2026-01-01 00:00 ./usr/bin/certutil\n"
                if args[:2]==["dpkg-deb","--control"]:
                    Path(args[-1]).mkdir()
                    return ""
                self.fail("Unexpected command "+str(args))
            f1=SimpleNamespace(BASE_ENV={},command=Mock(side_effect=command),copy_download=Mock(),
                verify_package=Mock())
            caddy={"sha256":{},"public_text":{}}
            dep_control={"sha256":{"control":"7"*64},"public_text":{"control":"fixture"}}
            with patch.object(b.os,"chown"),patch.object(b.pwd,"getpwnam",return_value=SimpleNamespace(pw_uid=1,pw_gid=1)),patch.object(b,"review_control",return_value=dep_control):
                result=b.package_review_metadata(f1,None,work,prior,caddy)
            self.assertEqual(result["libnss3-tools"]["artifact"],dep)
            self.assertEqual(result["libnss3-tools"]["activation_paths"],[])
            f1.verify_package.assert_called_once_with(work/"dependency.deb",dep["sha256"],dep["size"])
            self.assertEqual(len(calls),6)
        with tempfile.TemporaryDirectory() as d:
            work=Path(d);(work/"apt").mkdir()
            def command(args,**kw):
                (kw["cwd"]/"fixture.deb").write_bytes(b"untrusted-fixture")
                return ""
            f1=SimpleNamespace(BASE_ENV={},command=Mock(side_effect=command),copy_download=Mock(),
                verify_package=Mock(side_effect=RuntimeError("hash mismatch")))
            with patch.object(b.os,"chown"),patch.object(b.pwd,"getpwnam",return_value=SimpleNamespace(pw_uid=1,pw_gid=1)),patch.object(b,"review_control") as inspect:
                with self.assertRaisesRegex(b.Diagnostic,"R4_DOWNLOAD"):
                    b.package_review_metadata(f1,None,work,prior,caddy)
                inspect.assert_not_called()
            self.assertEqual(f1.command.call_count,1)

    def test_r4_public_control_utf8_and_bounds(self):
        self.assertEqual(b.public_control_text("Descrição\n".encode()),"Descrição\n")
        for raw in (b"x"*8193,b"\x1b[31m",b"\xff",b""):
            with self.assertRaises((b.Blocked,UnicodeError)):b.public_control_text(raw)

    def test_r4_report_binds_exact_plan_and_cannot_authorize_install(self):
        prior=b.parse(b.R3_REPORT)
        ev={"approved":prior["restore_plan_sha256"],"receipt":{"candidate_manifest":prior["candidate_manifest"]}}
        # Synthetic control texts with matching hashes. Substitute the
        # historical receipt only within this fixture, never runtime.
        controls={"control":"Package: caddy\n","postinst":"#!/bin/sh\nexit 0\n","prerm":"#!/bin/sh\nexit 0\n"}
        control={"sha256":{k:b.sha(v.encode()) for k,v in controls.items()},"public_text":controls}
        prior["package"]["control_sha256"]=control["sha256"]
        dep_text={"control":"Package: libnss3-tools\n"}
        dep_control={"sha256":{k:b.sha(v.encode()) for k,v in dep_text.items()},"public_text":dep_text}
        observed={k:prior[k] for k in ("host_witness_sha256","dpkg_status_sha256","package","simulation","target_states")}
        observed["artifact_reviews"]={"caddy":{"artifact":prior["simulation"]["packages"][1],"control":control},
            "libnss3-tools":{"artifact":prior["simulation"]["packages"][0],"contents_sha256":"7"*64,
                "activation_paths":[],"control":dep_control}}
        with patch.object(b,"R3_REPORT",b.canonical(prior)):
            report=b.exchange_result(None,None,"9"*40,ev,"a"*64,observed)
            raw=b.canonical(report)
            self.assertEqual(b.verify_exchange_result(None,None,raw,"9"*40,ev,"a"*64),report)
            self.assertEqual(report["result"],b.R4_RESULT)
            self.assertEqual(report["package_installations"],"NONE")
            self.assertEqual(report["preinstall_protection"]["caddy_mask"],"REQUIRED_NOT_APPLIED")
            for k,v in (("production","READY"),("deployment","AUTHORIZED"),
                        ("r3_report_sha256","0"*64),("package_installations","YES")):
                with self.assertRaises(b.Blocked):
                    b.verify_exchange_result(None,None,b.canonical(dict(report,**{k:v})),"9"*40,ev,"a"*64)
            altered=copy.deepcopy(observed)
            altered["simulation"]["packages"][0]["version"]="9"
            # deepcopy preserves shared references only in altered.
            with self.assertRaises(b.Blocked):
                b.exchange_result(None,None,"9"*40,ev,"a"*64,altered)
            # A changed dpkg digest with the exact original package set
            # produces only a separate, blocked report; the script bytes
            # can still be examined without accepting the new baseline.
            drift=copy.deepcopy(observed);drift["dpkg_status_sha256"]="8"*64
            dr=b.exchange_result(None,None,"9"*40,ev,"a"*64,drift)
            self.assertEqual(dr["result"],b.R5_RESULT)
            self.assertEqual(dr["artifact_review"],"EXACT_PUBLIC_SCRIPTS_ONLY_NOT_EXECUTED")
            self.assertEqual(dr["prior_dpkg_status_sha256"],prior["dpkg_status_sha256"])
            self.assertEqual(dr["drift"],{"dpkg_status":True,"target_fields":[],"package_fields":[],"simulation":False})
            self.assertEqual(b.verify_exchange_result(None,None,b.canonical(dr),"9"*40,ev,"a"*64),dr)
            with self.assertRaises(b.Blocked):b.verify_result(None,None,b.canonical(dr),"9"*40,ev,"a"*64)
            for k,v in (("historical_baseline","REBASED"),("package_installations","YES"),("drift",{}),
                        ("prior_dpkg_status_sha256","8"*64),("production","READY")):
                with self.assertRaises(b.Blocked):
                    b.verify_exchange_result(None,None,b.canonical(dict(dr,**{k:v})),"9"*40,ev,"a"*64)
            buf=io.StringIO()
            with contextlib.redirect_stdout(buf):self.assertEqual(b.emit_native_result(b.canonical(dr),dr),3)
            self.assertIn("R78B1R5_DRIFT_REPORT=",buf.getvalue())
            self.assertNotIn("PASS_NO_INSTALL",buf.getvalue())
            out=io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(b.emit_native_result(raw,report),2)
            self.assertIn("R78B1R4_ARTIFACT_REPORT=",out.getvalue())
            self.assertNotIn("PASS_NO_INSTALL",out.getvalue())

    def test_r5_target_drift_stops_before_package_acquisition(self):
        prior=b.parse(b.R3_REPORT)
        ev={"approved":prior["restore_plan_sha256"],"receipt":{"candidate_manifest":prior["candidate_manifest"]}}
        obs={k:prior[k] for k in ("host_witness_sha256","dpkg_status_sha256","target_states")}
        obs["target_states"]=dict(obs["target_states"],**{b.TARGETS[1]:"MASK_DEV_NULL"})
        obs.update(package=None,simulation=None,artifact_reviews=None)
        dr=b.exchange_result(None,None,"9"*40,ev,"a"*64,obs)
        self.assertEqual(dr["drift"]["target_fields"],[b.TARGETS[1]])
        self.assertIsNone(dr["drift"]["simulation"])
        self.assertEqual(dr["artifact_review"],"NOT_PERFORMED")
        self.assertEqual(b.verify_exchange_result(None,None,b.canonical(dr),"9"*40,ev,"a"*64),dr)
        for key,val in (("package",prior["package"]),("simulation",prior["simulation"]),("artifact_reviews",{})):
            with self.assertRaises(b.Blocked):
                b.exchange_result(None,None,"9"*40,ev,"a"*64,dict(obs,**{key:val}))

    def test_r5_package_and_simulation_drift_no_extra_artifact_download(self):
        prior=b.parse(b.R3_REPORT)
        ev={"approved":prior["restore_plan_sha256"],"receipt":{"candidate_manifest":prior["candidate_manifest"]}}
        obs={k:copy.deepcopy(prior[k]) for k in b.R5_KEYS if k!="artifact_reviews"}
        obs["artifact_reviews"]=None
        obs["package"]["contents_sha256"]="8"*64
        dr=b.exchange_result(None,None,"9"*40,ev,"a"*64,obs)
        self.assertEqual(dr["drift"]["package_fields"],["contents_sha256"])
        self.assertEqual(dr["drift"]["simulation"],False)
        self.assertEqual(dr["artifact_review"],"NOT_PERFORMED")
        obs["simulation"]=["INSTALL_CADDY_ONLY","CONFIGURE_CADDY_ONLY"]
        dr=b.exchange_result(None,None,"9"*40,ev,"a"*64,obs)
        self.assertTrue(dr["drift"]["simulation"])
        self.assertEqual(b.verify_exchange_result(None,None,b.canonical(dr),"9"*40,ev,"a"*64),dr)
        for bad in (dict(obs,artifact_reviews={}),dict(obs,dpkg_status_sha256="invalid"),
                    dict(obs,host_witness_sha256="8"*64),dict(obs,simulation=["unknown"])):
            with self.assertRaises(b.Blocked):
                b.exchange_result(None,None,"9"*40,ev,"a"*64,bad)

    def test_r5_no_drift_cannot_be_reported_as_drift(self):
        prior=b.parse(b.R3_REPORT)
        ev={"approved":prior["restore_plan_sha256"],"receipt":{"candidate_manifest":prior["candidate_manifest"]}}
        obs={k:prior[k] for k in b.R5_KEYS if k!="artifact_reviews"}
        obs["artifact_reviews"]=None
        with self.assertRaises(b.Blocked):
            b.drift_report_result(None,None,"9"*40,ev,"a"*64,obs)

    def test_r6_single_digit_transcription_correction_exact_and_auditable(self):
        prior=b.parse(b.R3_RECORDED_REPORT)
        corrected=b.verify_r3_transcription()
        self.assertEqual(b.sha(b.R3_RECORDED_REPORT),"23fd83a839841c9b6d44b72ae0ec79b5a8bdb2ec94d26b1df26f9a07e3eb78d9")
        self.assertEqual(b.sha(b.R3_REPORT),"8e2922f09844ce5d65dd83493ce360d5f2812b888d1d944a168757de6a74f7ef")
        self.assertEqual(prior["package"]["control_sha256"]["postrm"],"168ed13b8ad21e72780561f14d15a7632680269948b4f61598a28f46acbabd62")
        self.assertEqual(corrected["package"]["control_sha256"]["postrm"],"168ed13b8ad21e72780561f14d15a7633680269948b4f61598a28f46acbabd62")
        prior["package"]["control_sha256"]["postrm"]="168ed13b8ad21e72780561f14d15a7633680269948b4f61598a28f46acbabd62"
        self.assertEqual(prior,corrected)
        self.assertEqual(sum(x!=y for x,y in zip(b.R3_RECORDED_REPORT,b.R3_REPORT)),1)
        self.assertEqual(b.R3_REPORT,b.canonical(corrected))
        self.assertEqual(corrected["simulation"]["new"],2)
        self.assertEqual(corrected["simulation"]["upgraded"],0)
        self.assertEqual(corrected["simulation"]["removed"],0)

    def test_r6_reject_wrong_record_or_other_field_change(self):
        corrected=b.parse(b.R3_REPORT)
        for raw in (b.R3_RECORDED_REPORT,b.canonical(dict(corrected,production="READY")),
                    b.canonical(dict(corrected,dpkg_status_sha256="7"*64))):
            with patch.object(b,"R3_REPORT",raw),self.assertRaisesRegex(b.Diagnostic,"R6_TRANSCRIPTION"):
                b.verify_r3_transcription()
        with patch.object(b,"R3_RECORDED_REPORT",b.R3_REPORT),self.assertRaisesRegex(b.Diagnostic,"R6_TRANSCRIPTION"):
            b.verify_r3_transcription()

    def b2_fixture(self):
        prior=b.parse(b.R3_REPORT)
        ev={"approved":prior["restore_plan_sha256"],"receipt":{"candidate_manifest":prior["candidate_manifest"]}}
        obs={"dpkg_status_sha256":prior["dpkg_status_sha256"],
             "paths":{p:{"kind":"ABSENT"} for p in b.B2_PATHS},
             "helpers":{p:"7"*64 for p in b.B2_HELPERS},
             "account_state":{"caddy_user_exists":False,"caddy_group_exists":False,
                 "www_data_exists":True,"caddy_in_www_data":False},
             "units":{n:{"LoadState":"not-found","ActiveState":"inactive","UnitFileState":""}
                 for n in b.B2_UNITS+b.B2_TIMERS},"os_state_binding_sha256":"8"*64}
        return ev,{"b2_preinstall":obs,"host_witness_sha256":prior["host_witness_sha256"]}

    def test_b2_manual_review_includes_both_units_account_purge_reload(self):
        review=b.b2_review_record()
        self.assertEqual(review["r6_head"],"e5585f54c62a056892304586697b4ded8b047fb9")
        self.assertEqual(review["r6_executor_sha256"],"205f7dcd8c7e3aec5ff8abbbb9cac35d17c666debfe48d2959ac449035af7712")
        self.assertEqual(set(review["libnss3_tools_controls"]),{"control","md5sums"})
        self.assertIn("caddy-api.service",b.B2_UNITS)
        self.assertIn("SYSTEMCTL_DAEMON_RELOAD",review["effects"])
        self.assertIn("POSTRM_MASK_UNMASK_PURGE_AND_RECURSIVE_DELETE",review["effects"])
        self.assertEqual(review["scope"],"MANUAL_REVIEW_SUMMARY_NOT_FULL_RECEIPT")

    def test_b2_report_never_authorizes_apply_and_binds_scope(self):
        ev,obs=self.b2_fixture()
        report=b.exchange_result(None,None,"9"*40,ev,"a"*64,obs)
        self.assertEqual(report["result"],b.B2_RESULT)
        self.assertEqual(report["rollback_proof"],"PENDING_NOT_CREATED_OR_RESTORED")
        self.assertEqual(report["package_downloads"],"NONE")
        self.assertEqual(b.verify_exchange_result(None,None,b.canonical(report),"9"*40,ev,"a"*64),report)
        for k,v in (("production","READY"),("deployment","AUTHORIZED"),("package_installations","YES"),
                    ("rollback_proof","PASS"),("required_gates",[]),("service_reloads","YES"),
                    ("r6_manual_review_sha256","9"*64)):
            with self.assertRaises(b.Blocked):
                b.verify_exchange_result(None,None,b.canonical(dict(report,**{k:v})),"9"*40,ev,"a"*64)
        buf=io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(b.emit_native_result(b.canonical(report),report),4)
        self.assertIn("R78B2_PRECHECK_REPORT=",buf.getvalue())
        self.assertNotIn("PASS_NO_INSTALL",buf.getvalue())

    def test_b2_preexisting_account_paths_and_active_timer_are_reported(self):
        ev,obs=self.b2_fixture();pre=obs["b2_preinstall"]
        pre["account_state"]["caddy_user_exists"]=True
        pre["paths"]["/var/lib/caddy"]={"kind":"DIRECTORY","uid":100,"gid":100,"mode":0o700,
            "device":1,"inode":2,"mtime_ns":3,"size":4}
        pre["units"]["apt-daily.timer"]["ActiveState"]="active"
        result=b.b2_report_result(None,None,"9"*40,ev,"a"*64,obs)
        self.assertTrue(result["conflicts"]["existing_caddy_account"])
        self.assertEqual(result["conflicts"]["preexisting_paths"],["/var/lib/caddy"])
        self.assertEqual(result["conflicts"]["package_maintenance_observed_active"],["apt-daily.timer"])
        self.assertEqual(result["deployment"],"NOT_AUTHORIZED")

    def test_b2_drift_or_unknown_scope_rejected(self):
        ev,obs=self.b2_fixture()
        for change in ({"dpkg_status_sha256":"9"*64},{"helpers":{}},{"units":{}},{"paths":{}},
                       {"os_state_binding_sha256":"bad"}):
            altered=copy.deepcopy(obs);altered["b2_preinstall"].update(change)
            with self.assertRaises(b.Blocked):b.b2_report_result(None,None,"9"*40,ev,"a"*64,altered)
        altered=copy.deepcopy(obs)
        altered["b2_preinstall"]["paths"]["/usr/sbin/policy-rc.d"]={"kind":"MASK_DEV_NULL","uid":0,"gid":0,
            "mode":0o777,"device":1,"inode":2,"mtime_ns":3,"size":9}
        with self.assertRaises(b.Blocked):b.b2_report_result(None,None,"9"*40,ev,"a"*64,altered)

    def test_b2_path_state_does_not_follow_or_export_symlink(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"missing"
            self.assertEqual(b.b2_path_state(p),{"kind":"ABSENT"})
            p.symlink_to("/dev/null")
            self.assertEqual(b.b2_path_state(p)["kind"],"MASK_DEV_NULL")
            p.unlink();p.symlink_to("/secret/private")
            state=b.b2_path_state(p)
            self.assertEqual(state["kind"],"SYMLINK")
            self.assertNotIn("/secret/private",str(state))

    def test_approval_bound_to_r78a(self):
        self.assertEqual(b.approval_token("9"*40,"a"*64),
            b.APPROVAL+":"+"9"*40+":"+b.R78A_RECEIPT_SHA+":"+b.R3_RECORDED_SHA+":"+b.sha(b.R3_REPORT)+":"+b.sha(b.canonical(b.b2_review_record()))+":"+"a"*64)
        self.assertNotEqual(a.approval_token("9"*40,"a"*64),b.approval_token("9"*40,"a"*64))

if __name__=="__main__":unittest.main()
