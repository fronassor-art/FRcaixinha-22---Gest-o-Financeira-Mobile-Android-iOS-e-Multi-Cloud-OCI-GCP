import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3d_r59_source_executor as r
import frfinance_m18_15_f3d_r41_review_binding as binding
import frfinance_m18_15_f3d_r27_supervisor as supervisor
import frfinance_m18_15_f3d_source_install as f
from test_m18_15_f3d_source_install import native_fixture_attributes

class Executor(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        if not callable(getattr(os,"listxattr",None)):
            adapter=patch.object(f,"extended_attributes",
                side_effect=lambda p:native_fixture_attributes(self.root,p))
            adapter.start();self.addCleanup(adapter.stop)
        self.base=self.root/"current";(self.base/"backend/app/routers").mkdir(parents=True)
        self.old={n:f.r8.blob(("old:"+n).encode()) for n in f.SCOPE-{f.NEW}}
        self.payload={n:("new:"+n).encode() for n in f.SCOPE}
        self.new={**self.old,**{n:f.r8.blob(v) for n,v in self.payload.items()}}
        for n in self.old:
            p=self.base/n;p.write_bytes(("old:"+n).encode());p.chmod(0o440)
        self.tx=f.SourceTransaction(self.base,self.root/"journal",self.old,self.new,
                                    self.payload,os.getuid(),os.getgid(),os.getgid())
        self.head="a"*40;self.bundle="b"*64
        self.obs={"host_sha256":"c"*64,"recovery_sha256":"d"*64,
                  "services_offline":True,"database_authority":"TERMUX"}
    def snapshot(self):return dict(self.obs)
    def review(self,guard,op):
        out=r.execute(self.tx,guard,self.snapshot,self.head,self.bundle,op,"-",r.REVIEW_APPROVAL)
        r.parse_receipt(0,out,op,"-")
        return next(l.split("=",1)[1] for l in out.decode().splitlines()
                    if l.startswith("R59_PLAN_SHA256="))
    def apply(self,guard,op,plan,token=None):
        return r.execute(self.tx,guard,self.snapshot,self.head,self.bundle,op,plan,
                         r.authorization(op,plan) if token is None else token)
    def test_real_install_and_separate_rollback(self):
        with supervisor.Exclusive(self.root/"lock") as guard:
            plan=self.review(guard,"install")
            self.assertFalse(self.tx.journal.exists())
            out=self.apply(guard,"install",plan);r.parse_receipt(0,out,"install",plan)
            f.trial.verify_files(self.base,self.new)
            rollback=self.review(guard,"rollback")
            self.assertNotEqual(plan,rollback)
            out=self.apply(guard,"rollback",rollback);r.parse_receipt(0,out,"rollback",rollback)
            f.trial.verify_files(self.base,self.old)
            self.assertTrue(self.tx.journal.is_file())
    def test_wrong_token_no_writes(self):
        with supervisor.Exclusive(self.root/"lock") as guard:
            plan=self.review(guard,"install")
            with self.assertRaises(r.Blocked):self.apply(guard,"install",plan,"wrong")
            self.assertFalse(self.tx.journal.exists())
            f.trial.verify_files(self.base,self.old)
    def test_recovery_drift_no_writes(self):
        with supervisor.Exclusive(self.root/"lock") as guard:
            plan=self.review(guard,"install")
            self.obs["recovery_sha256"]="e"*64
            with self.assertRaisesRegex(binding.Blocked,"R41_STALE_REVIEW"):
                self.apply(guard,"install",plan)
            self.assertFalse(self.tx.journal.exists())

class Transport(unittest.TestCase):
    def test_unit_exclusion(self):
        def raw(load,active,unit):
            return ("LoadState="+load+"\nActiveState="+active+"\nUnitFileState="+unit+"\n").encode()
        for values in (("masked","inactive","masked"),("not-found","inactive",""),
                       ("masked","failed","masked-runtime")):
            r.unit_state(raw(*values),0)
        for values in (("loaded","inactive","disabled"),("masked","active","masked"),
                       ("loaded","inactive","enabled"),("not-found","failed","")):
            with self.assertRaises(r.Blocked):r.unit_state(raw(*values),0)
    def test_exact_receipt(self):
        digest="a"*64;out=r.receipt("install",digest,digest)
        self.assertEqual(r.parse_receipt(0,out,"install",digest),out)
        for rc,bad,op,pin in ((1,out,"install",digest),(0,out+b"x","install",digest),
                (0,out,"rollback",digest),(0,out,"install","-"),(0,out,"install","b"*64)):
            with self.assertRaises(r.Blocked):r.parse_receipt(rc,bad,op,pin)
    def test_bundle_and_recovery_hash(self):
        root=Path(__file__).resolve().parents[2]
        head=subprocess.check_output(["git","-C",str(root),"rev-parse","HEAD"],text=True).strip()
        files=r.source(root,head,"git");record={"version":1,"source_head":head,"restore_head":"e9b3c599729bc463b11ce246f722e269ad2842c1",
                "cipher_sha256":"a"*64,"frame_sha256":"b"*64,"reference_sha256":"c"*64,
                "bundle_sha256":"d"*64,"verified_utc":"2026-12-07T18:00:00+00:00",
                "result":"E6_EXTERNAL_ARCHIVE_RESTORE_VERIFIED_NOT_PROMOTED"}
        e={"record":record,"receipt_sha256":r.sha(r.canonical(record))}
        raw=r.pack(head,files,e);self.assertEqual(r.unpack(raw,head,r.sha(raw)),(files,e))
        with self.assertRaises(r.Blocked):r.pack(head,files,{**e,"receipt_sha256":"f"*64})
    def test_backup_inspection_keeps_frame_separate_from_receipt(self):
        import frfinance_m18_15_f3b4_backup as backup
        import frfinance_m18_15_f3b4_r1 as transfer
        import frfinance_m18_15_f3b4_r21 as retained
        cipher=b"cipher";plain=b"plain";capture="a"*40
        with patch.object(transfer,"private_cipher",return_value=cipher), \
             patch.object(backup,"decrypt",return_value=plain), \
             patch.object(backup,"unframe",return_value=(b"archive",b"report")), \
             patch.object(retained,"content"):
            evidence,read=r.inspect_backup(capture,"backup",r.sha(cipher))
            self.assertEqual(evidence["frame_sha256"],r.sha(plain))
            self.assertEqual(read(),cipher)
    def test_apply_requires_digest(self):
        with self.assertRaises(r.Blocked):
            r.main(["--native-apply","a"*40,"install","backup","b"*64,"receipt","c"*64,"-"])
    def r68_fixture(self):
        import frfinance_m18_15_f3b4_r68_delivery as delivery
        p=delivery.spec("a"*40,dict(zip(delivery.ROLES,(delivery.REF,delivery.PROTECTED,"b"*40))),
            dict(zip(delivery.ROLES,("c"*64,"d"*64,"e"*64))))
        return delivery.local_record(delivery.receipt(p,"f"*64,"1"*64),
            dict(zip(delivery.ROLES,("2"*64,"3"*64,"4"*64))))

    def test_r68_receipt_bundle_and_no_legacy_relabel(self):
        root=Path(__file__).resolve().parents[2]
        head=subprocess.check_output(["git","-C",str(root),"rev-parse","HEAD"],text=True).strip()
        files=r.source(root,head,"git")
        record=self.r68_fixture()
        e={"record":record,"receipt_sha256":r.sha(r.canonical(record))}
        raw=r.pack(head,files,e)
        self.assertEqual(r.unpack(raw,head,r.sha(raw)),(files,e))
        for bad in ({**record,"version":1},{**record,"freshness":"WRITE_FREEZE"},
                    {**record,"production":"ACTIVE"},{**record,"verified_utc":"2026-12-07"},
                    {**record,"remote":{**record["remote"],"result":"E6_EXTERNAL_ARCHIVE_RESTORE_VERIFIED_NOT_PROMOTED"}}):
            with self.assertRaises(r.Blocked):
                r.recovery({"record":bad,"receipt_sha256":r.sha(r.canonical(bad))})
        with self.assertRaises(r.Blocked):r.recovery({**e,"receipt_sha256":"a"*64})

    def test_r68_receipt_custody_and_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory=Path(tmp).resolve()
            record=self.r68_fixture();raw=r.canonical(record)
            name="F3B4_r68_recovery_"+"a"*32+".json"
            path=directory/name;path.write_bytes(raw);path.chmod(0o600)
            self.assertEqual(r.read_r68(directory,name,r.sha(raw)),record)
            with self.assertRaises(r.Blocked):r.read_r68(directory,name,"a"*64)
            path.chmod(0o644)
            with self.assertRaises(r.Blocked):r.read_r68(directory,name,r.sha(raw))
            path.chmod(0o600);other=directory/("F3B4_r68_recovery_"+"b"*32+".json")
            other.symlink_to(path)
            with self.assertRaises((r.Blocked,OSError)):r.read_r68(directory,other.name,r.sha(raw))

    def test_r68_apply_requires_separate_digest(self):
        with self.assertRaises(r.Blocked):
            r.main(["--native-apply-r68","a"*40,"install","ref","protected","fresh","receipt","c"*64,"-"])

if __name__=="__main__":unittest.main()
