import os
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3b4_r75_private_integration as r

def fixture():
    h={k:"1"*64 for k in ("original_manifest","candidate_manifest","source_manifest","journal_sha256","host_sha256","rollback_cipher_sha256")}
    h.update(candidate_manifest="2"*64,target_start_exclusion="COOPERATIVE_WINDOW_ATTESTED",
        capacity="REMEASURED_PASS",source_freshness="RECHECKED_NOT_FREEZE",physical_backup_verified="EXACT_CANDIDATE_MATCH")
    p={"version":1,"review_sha256":"3"*64,"source_head":r.RESTORE_HEAD,"executor_sha256":"4"*64,"host":h,
        "operation":"RESTORE_EXISTING_E6_ONLY","authority":"TERMUX_UNCHANGED","cutover":"NOT_AUTHORIZED","production":"BLOCKED"}
    d=r.sha(r.canonical(p))
    q={"authority":"TERMUX_UNCHANGED","candidate_entries":1,"candidate_manifest":"5"*64,"nonce":"6"*64,
        "original":"UNCHANGED","plan_sha256":d,"production":"BLOCKED","result":"PERSISTENT_CANDIDATE_VERIFIED_NOT_PROMOTED",
        "source":"TERMUX_RECHECKED_NOT_FREEZE"}
    return p,q,d
class Guards(unittest.TestCase):
    def test_receipt(self):
        p,q,d=fixture()
        self.assertEqual(r.evidence(p,q,d)["approved"],d)
        for k,v in (("production","READY"),("original","CHANGED"),("candidate_manifest",p["host"]["candidate_manifest"]),
            ("plan_sha256","a"*64),("candidate_entries",True),("result","REVIEW_ONLY_NO_WRITE")):
            with self.assertRaises(r.Blocked):r.evidence(p,{**q,k:v},d)
    def test_plan_drift_and_scope(self):
        p,q,d=fixture()
        with self.assertRaises(r.Blocked):r.evidence({**p,"cutover":"AUTHORIZED"},q,d)
        bad={**p,"cutover":"AUTHORIZED"};digest=r.sha(r.canonical(bad))
        with self.assertRaises(r.Blocked):r.evidence(bad,{**q,"plan_sha256":digest},digest)
    def test_completed_intent_only(self):
        _,_,d=fixture()
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"intent";raw=r.journal_bytes(d)
            p.write_bytes(raw);p.chmod(0o600)
            self.assertEqual(r.completed_journal(p,d,uid=os.geteuid()),r.sha(raw))
            for v in (raw.splitlines(keepends=True)[0],raw+b"\n",raw.replace(b"COMPLETE",b"FAILED")):
                p.write_bytes(v)
                with self.assertRaises(r.Blocked):r.completed_journal(p,d,uid=os.geteuid())
            p.write_bytes(raw);p.chmod(0o644)
            with self.assertRaises(r.Blocked):r.completed_journal(p,d,uid=os.geteuid())
            p.chmod(0o600);link=Path(tmp)/"link";link.symlink_to(p)
            with self.assertRaises(r.Blocked):r.completed_journal(link,d,uid=os.geteuid())
    def test_receipt_exact_journal_binding(self):
        p,q,d=fixture();ev=r.evidence(p,q,d)
        result=r.receipt_result("7"*40,ev,"8"*64,r.sha(r.journal_bytes(d)))
        self.assertEqual(r.verify_result(r.canonical(result),"7"*40,ev,"8"*64),result)
        for k,v in (("completed_intent_sha256","9"*64),("persistent_db_writes","UNKNOWN"),("candidate_manifest","9"*64)):
            with self.assertRaises(r.Blocked):r.verify_result(r.canonical({**result,k:v}),"7"*40,ev,"8"*64)
    def test_pool_real_metadata(self):
        row={"role":"frc_ai_app","login":"frc_ai_app","db":"frcaixinha_aistudio_dev","ro":"on","default_ro":"on",
            "rls":"on","ssl":True,"tls":"TLSv1.3","pid":11,"version":180006}
        self.assertEqual(r.app_row(row),11)
        for k,v in (("role","frc_ai_owner"),("db","postgres"),("ro","off"),("default_ro","off"),("rls","off"),
            ("ssl",False),("tls","TLSv1.1"),("version",170000)):
            with self.assertRaises(r.Blocked):r.app_row({**row,k:v})
    def test_exact_r74_bundle_pin_and_roundtrip(self):
        root=Path(__file__).resolve().parents[2]
        raw74=(root/"backend/scripts"/r.R74).read_bytes();old=r.load_r74(raw74)
        files={n:(root/old.PAYLOAD.get(n,"backend/scripts/"+n)).read_bytes() for n in old.PINS}
        p,q,d=fixture();ev=r.evidence(p,q,d);head="7"*40;code="8"*64
        raw=r.pack(old,head,files,raw74,ev,code,r.APPROVAL+":"+d,r.WINDOW)
        self.assertEqual(r.unpack(raw,head,r.sha(raw))[1],files)
        for token,window in ((r.APPROVAL,r.WINDOW),(r.APPROVAL+":"+d,"")):
            with self.assertRaises(r.Blocked):r.pack(old,head,files,raw74,ev,code,token,window)
        with self.assertRaises(r.Blocked):r.load_r74(raw74+b"x")
    def test_restore_baseline_reports_each_divergence_without_weakening_guard(self):
        p,q,_=fixture()
        stable={"source":p["host"]["source_manifest"],"journal":p["host"]["journal_sha256"],
            "original":(3,p["host"]["original_manifest"]),"identity":[[1,2],[1,3]],"system":"test","host":"a"*64}
        h={**p["host"],"host_sha256":r.sha(r.canonical(stable))}
        candidate=(q["candidate_entries"],q["candidate_manifest"])
        r.require_restore_baseline(stable,candidate,h,q)
        for key,name in (("host_sha256","HOST"),("source_manifest","SOURCE"),
            ("journal_sha256","JOURNAL"),("original_manifest","ORIGINAL")):
            with self.assertRaisesRegex(r.Blocked,"^R75_BASELINE_"+name+"$"):
                r.require_restore_baseline(stable,candidate,{**h,key:"9"*64},q)
        for changed in ((candidate[0]+1,candidate[1]),(candidate[0],"9"*64)):
            with self.assertRaisesRegex(r.Blocked,"^R75_BASELINE_CANDIDATE$"):
                r.require_restore_baseline(stable,changed,h,q)
        with self.assertRaisesRegex(r.Blocked,"^R75_BASELINE_HOST_SOURCE_JOURNAL_ORIGINAL_CANDIDATE$"):
            r.require_restore_baseline(stable,(2,"9"*64),
                {**h,**dict.fromkeys(("host_sha256","source_manifest","journal_sha256","original_manifest"),"9"*64)},q)
    def test_package_history_proves_only_exact_single_component(self):
        host=("a"*64,tuple(["b"*64]+["c"*64]*10),"boot","net")
        runtime="d"*64;units={"pg":"masked"}
        stable={"identity":[1,2],"original":[3,"e"*64],
            "source":"f"*64,"journal":"1"*64,"system":"synthetic",
            "host":r.sha(r.canonical([*host,runtime,units]))}
        old_host=(host[0],("2"*64,*host[1][1:]),host[2],host[3])
        expected=r.sha(r.canonical({**stable,"host":r.sha(r.canonical([*old_host,runtime,units]))}))
        self.assertEqual(r.historical_package_match(stable,host,runtime,units,expected,["3"*64,"2"*64]),r.sha(r.canonical(stable)))
        self.assertIsNone(r.historical_package_match(stable,host,runtime,units,expected,["3"*64]))
        self.assertIsNone(r.historical_package_match({**stable,"identity":[1,3]},host,runtime,units,expected,["2"*64]))
        self.assertIsNone(r.historical_package_match(stable,host,runtime,units,r.sha(r.canonical(stable)),["2"*64]))
        with self.assertRaises(r.Blocked):r.historical_package_match(stable,host,runtime,{"pg":"active"},expected,["2"*64])
    def test_package_proof_does_not_accept_changed_host(self):
        p,q,_=fixture()
        stable={"source":p["host"]["source_manifest"],"journal":p["host"]["journal_sha256"],"original":(3,p["host"]["original_manifest"]),"host":"a"*64}
        with self.assertRaisesRegex(r.Blocked,"^R75_BASELINE_HOST$"):
            r.require_restore_baseline(stable,(q["candidate_entries"],q["candidate_manifest"]),p["host"],q)
    def test_review_exact_binding_and_new_consent(self):
        p,q,d=fixture()
        review={**r.REVIEW,"restore_plan_sha256":d,
            "restore_receipt_sha256":r.sha(r.canonical(q)),
            "historical_host_sha256":p["host"]["host_sha256"]}
        with patch.object(r,"REVIEW",review):
            ev=r.evidence(p,q,d,review)
            self.assertEqual(ev["plan"],p)
            self.assertEqual(r.approval_token(ev),r.REVIEW_APPROVAL+":"+d+":"+r.sha(r.canonical(review)))
            self.assertNotEqual(r.approval_token(ev),r.APPROVAL+":"+d)
            with self.assertRaises(r.Blocked):r.evidence(p,q,d,{**review,"production":"READY"})
            with self.assertRaises(r.Blocked):r.evidence(p,{**q,"nonce":"9"*64},d,review)
            root=Path(__file__).resolve().parents[2]
            raw74=(root/"backend/scripts"/r.R74).read_bytes();old=r.load_r74(raw74)
            files={n:(root/old.PAYLOAD.get(n,"backend/scripts/"+n)).read_bytes() for n in old.PINS}
            with self.assertRaisesRegex(r.Blocked,"^R75_APPROVAL$"):
                r.pack(old,"7"*40,files,raw74,ev,"8"*64,r.APPROVAL+":"+d,r.WINDOW)
            raw=r.pack(old,"7"*40,files,raw74,ev,"8"*64,r.approval_token(ev),r.WINDOW)
            self.assertEqual(r.unpack(raw,"7"*40,r.sha(raw))[2]["evidence"],ev)
            result=r.receipt_result("7"*40,ev,"8"*64,r.sha(r.journal_bytes(d)))
            self.assertEqual(result["host_review_sha256"],r.sha(r.canonical(review)))
            self.assertEqual(r.verify_result(r.canonical(result),"7"*40,ev,"8"*64),result)
            with self.assertRaises(r.Blocked):r.verify_result(r.canonical(result),"7"*40,r.evidence(p,q,d),"8"*64)
    def test_review_only_exact_observed_host_and_package(self):
        review=r.REVIEW
        r.require_reviewed_host(review,review["observed_host_sha256"],review["dpkg_status_sha256"])
        for observed,package in ((None,review["dpkg_status_sha256"]),
            (review["historical_host_sha256"],review["dpkg_status_sha256"]),
            (review["observed_host_sha256"],"9"*64)):
            with self.assertRaisesRegex(r.Blocked,"^R75_REVIEW_OBSERVATION$"):
                r.require_reviewed_host(review,observed,package)
        with self.assertRaises(r.Blocked):
            r.require_reviewed_host({**review,"operation":"CUTOVER"},review["observed_host_sha256"],review["dpkg_status_sha256"])
    def test_no_duplicate_or_trailing_metadata(self):
        for raw in (b'{"a":1,"a":1}',b'{"a": 1}',b'{"a":1}\n'):
            with self.assertRaises(r.Blocked):r.parse(raw)

    def test_diagnostic_stage_never_serializes_exception_payload(self):
        secret="postgresql://user:private-password@host/db"
        with self.assertRaisesRegex(r.Diagnostic,"^R75_DIAG_WORKER_APP_IMPORT$"):
            with r.diagnose("WORKER_APP_IMPORT"):
                raise RuntimeError(secret)
        with self.assertRaisesRegex(r.Diagnostic,"^R75_DIAG_WORKER_POOL_CLOSE$"):
            with r.diagnose("WORKER_LIFESPAN"):
                with r.diagnose("WORKER_POOL_CLOSE"):
                    raise ValueError(secret)
        with self.assertRaisesRegex(r.Blocked,"^R75_DIAGNOSTIC_SCOPE$"):
            with r.diagnose(secret):
                self.fail("unexpected stage allowed")

    def test_diagnostic_worker_namespace_relay_is_failure_only(self):
        import io
        import contextlib
        code="R75_DIAG_WORKER_TLS_BEFORE"
        output=io.StringIO()
        with self.assertRaisesRegex(r.Diagnostic,"^"+code+"$") as failure:
            r.check_child(1,(code+"\n").encode(),r.MARKERS,r.WORKER_DIAGNOSTICS,"R75_WORKER_RESULT")
        with contextlib.redirect_stdout(output):
            r.emit_child_diagnostic(failure.exception,"--namespace")
        self.assertEqual(output.getvalue(),code+"\n")
        with self.assertRaisesRegex(r.Diagnostic,"^"+code+"$"):
            r.check_child(1,output.getvalue().encode(),(*r.MARKERS,r.NAMESPACE_MARKER),
                r.DIAGNOSTICS,"R75_PRIVATE_TRIAL")
        with self.assertRaisesRegex(r.Blocked,"^R75_PRIVATE_TRIAL$"):
            r.check_child(0,output.getvalue().encode(),(*r.MARKERS,r.NAMESPACE_MARKER),
                r.DIAGNOSTICS,"R75_PRIVATE_TRIAL")

    def test_diagnostic_rejects_raw_duplicate_and_cross_scope(self):
        for raw in (b"R75_DIAG_WORKER_TLS_BEFORE_private_password\n",
                    b"R75_DIAG_WORKER_TLS_BEFORE\nR75_DIAG_WORKER_TLS_BEFORE\n",
                    b"R75_DIAG_WORKER_TLS_BEFORE\nR75_DIAG_FAKE\n",
                    b"R75_DIAG_NS_PG_START\n",b"password=private\n"):
            with self.assertRaisesRegex(r.Blocked,"^R75_WORKER_RESULT$"):
                r.check_child(1,raw,r.MARKERS,r.WORKER_DIAGNOSTICS,"R75_WORKER_RESULT")
        import io
        import contextlib
        output=io.StringIO()
        with contextlib.redirect_stdout(output):
            r.emit_child_diagnostic(RuntimeError("R75_DIAG_WORKER_TLS_BEFORE"),"--worker")
            r.emit_child_diagnostic(r.Diagnostic("R75_DIAG_NS_PG_START"),"--worker")
        self.assertEqual(output.getvalue(),"")

    def test_diagnostic_success_still_requires_every_unique_marker(self):
        markers=(*r.MARKERS,r.NAMESPACE_MARKER)
        raw=("\n".join(markers)+"\n").encode()
        r.check_child(0,raw,markers,r.DIAGNOSTICS,"R75_PRIVATE_TRIAL")
        for rc,data in ((1,raw),(0,raw+raw),(0,raw+b"R75_DIAG_NS_PG_START\n"),
                        (0,raw.replace(r.NAMESPACE_MARKER.encode(),b""))):
            with self.assertRaisesRegex(r.Blocked,"^R75_PRIVATE_TRIAL$"):
                r.check_child(rc,data,markers,r.DIAGNOSTICS,"R75_PRIVATE_TRIAL")
        with self.assertRaisesRegex(r.Blocked,"^R75_CHILD_OUTPUT_LIMIT$"):
            r.check_child(1,b"x"*(256*1024+1),markers,r.DIAGNOSTICS,"R75_PRIVATE_TRIAL")

    def test_diagnostic_fixed_pg_setting_and_cleanup_precedence(self):
        with self.assertRaisesRegex(r.Diagnostic,"^R75_DIAG_NS_PG_SETTING_SSL$"):
            with r.diagnose("NS_PG_SETTING_SSL"):
                raise OSError("sensitive")
        with self.assertRaisesRegex(r.Diagnostic,"^R75_DIAG_NS_PG_STOP_AFTER_FAILURE$"):
            try:
                with r.diagnose("NS_WORKER_EXEC"):
                    raise ValueError("sensitive")
            finally:
                with r.diagnose("NS_PG_STOP_AFTER_FAILURE"):
                    raise RuntimeError("sensitive")


    def test_r756_exact_mount_topology_and_strict_leaf_guard(self):
        from frfinance_m18_15_f2b_mount_rollback import protected_mount
        parent=Path("/var/lib/postgresql/18")
        original=parent/"frfinance";candidate=parent/".e6"
        lower=Path("/tmp/frfinance-f2b-r8-test/lower")
        ro="ro,nosuid,nodev,noexec"
        rw="rw,nosuid,nodev,noexec"
        def line(mid,pid,dev,root,path,flags,fs,source,superopts):
            return f"{mid} {pid} {dev} {root} {path} {flags} - {fs} {source} {superopts}"
        records=[
            line(10,1,"8:1","/var/lib/postgresql/18",parent,ro,"ext4","/dev/sda1","rw"),
            line(11,10,"8:1","/var/lib/postgresql/18/frfinance",original,ro,"ext4","/dev/sda1","rw"),
            line(12,10,"0:44","/",candidate,rw,"overlay","overlay",
                f"rw,lowerdir={lower},upperdir={lower.parent/'upper'},workdir={lower.parent/'overlay-work'}"),
            line(13,1,"8:1","/var/lib/postgresql/18/.e6",lower,ro,"ext4","/dev/sda1","rw"),
        ]
        raw="\n".join(records)
        # The former R75 check necessarily failed on the valid parent.
        with self.assertRaisesRegex(RuntimeError,"F2B_ORIGINAL_SUBMOUNT"):
            protected_mount(raw,parent)
        baseline=r.protected_topology(raw,original,candidate,lower)
        self.assertEqual(len(baseline),4)
        self.assertEqual(r.protected_topology("\n".join(reversed(records)),original,candidate,lower),baseline)
        # Changed mount identity remains structurally valid but cannot match baseline.
        drift=raw.replace("12 10 0:44","42 10 0:44")
        self.assertNotEqual(r.protected_topology(drift,original,candidate,lower),baseline)
        bad=[
            raw.replace(f"{parent} {ro}",f"{parent} {rw}"),
            raw.replace(f"{original} {ro}",f"{original} {rw}"),
            raw.replace(f"{lower} {ro}",f"{lower} {rw}"),
            raw.replace(f"{candidate} {rw}",f"{candidate} {ro}"),
            raw.replace(" - overlay overlay "," - tmpfs tmpfs "),
            raw.replace(f"lowerdir={lower}", "lowerdir=/unapproved"),
            raw.replace(f"upperdir={lower.parent/'upper'}","upperdir=/unapproved"),
            raw.replace(f"workdir={lower.parent/'overlay-work'}","workdir=/unapproved"),
            raw.replace(" - ext4"," shared:42 - ext4",1),
            "\n".join(records[:2]+records[3:]),
            raw+"\n"+records[2],
        ]
        for p in (parent/"extra",original/"extra",candidate/"extra",lower/"extra"):
            bad.append(raw+"\n"+line(14,10,"0:45","/",p,rw,"tmpfs","tmpfs","rw"))
        for invalid in bad:
            with self.subTest(case=bad.index(invalid)):
                with self.assertRaises(RuntimeError):
                    r.protected_topology(invalid,original,candidate,lower)

    def test_r756_path_scope_and_distinct_manifest_diagnostics(self):
        parent=Path("/var/lib/postgresql/18")
        original=parent/"frfinance";candidate=parent/".e6"
        for other,lower in ((original,Path("/tmp/lower")),(Path("/tmp/e6"),Path("/tmp/lower")),
                            (candidate,parent/"lower")):
            with self.assertRaisesRegex(r.Blocked,"R75_MOUNT_PATH_SCOPE"):
                r.protected_topology("",original,other,lower)
        for stage in ("NS_LOWER_MANIFEST","NS_ORIGINAL_MANIFEST","NS_MOUNT_BEFORE","NS_MOUNT_AFTER"):
            with self.assertRaisesRegex(r.Diagnostic,"^R75_DIAG_"+stage+"$"):
                with r.diagnose(stage):
                    raise RuntimeError("private details")

if __name__=="__main__":unittest.main()
