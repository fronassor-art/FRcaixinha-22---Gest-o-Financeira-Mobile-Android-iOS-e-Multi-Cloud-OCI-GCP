import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3b4_r68_delivery as r

class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.files={n:(Path(__file__).resolve().parents[1]/"scripts"/n).read_bytes() for n in r.PINS}
        self.head="d"*40
        self.captures=dict(zip(r.ROLES,(r.REF,r.PROTECTED,"c"*40)))
        self.hashes=dict(zip(r.ROLES,("a"*64,"b"*64,"c"*64)))
        self.raw=r.bundle(self.head,self.files,self.captures,self.hashes)
        self.p=r.spec(self.head,self.captures,self.hashes)
        self.w,self.old=r.wire(self.files)

    def test_real_pinned_bundle(self):
        self.assertEqual(len(self.files),36)
        self.assertEqual(r.decode(self.raw,self.head,r.sha(self.raw)),(self.files,self.p))

    def test_pin_and_capture_drift(self):
        files=dict(self.files);files[r.WIRE]+=b"\n"
        with self.assertRaises(r.Blocked):r.bundle(self.head,files,self.captures,self.hashes)
        with self.assertRaises(r.Blocked):r.bundle(self.head,self.files,{**self.captures,"reference":"d"*40},self.hashes)
        with self.assertRaises(r.Blocked):r.decode(self.raw,"a"*40,r.sha(self.raw))
        with self.assertRaises(r.Blocked):r.decode(self.raw,self.head,"a"*64)
        with self.assertRaises(r.Blocked):r.decode(self.raw+b" ",self.head,r.sha(self.raw+b" "))

    def test_receipt_is_new_schema_and_bound(self):
        raw=r.receipt(self.p,r.sha(self.raw),"e"*64)
        self.assertEqual(r.parse(raw[:-1])["version"],2)
        self.assertNotEqual(raw,r.receipt(self.p,r.sha(self.raw),"f"*64))
        self.assertIn(b"TERMUX_UNCHANGED",raw)
        self.assertNotIn(b"E6_EXTERNAL_ARCHIVE_RESTORE_VERIFIED_NOT_PROMOTED",raw)

    def packets(self,raw):
        with tempfile.TemporaryFile() as source, tempfile.TemporaryFile() as target:
            source.write(raw);source.seek(0)
            r.relay_packets(self.w,source.fileno(),target.fileno())
            target.seek(0);return target.read()

    def test_ciphertext_relay_exact_three(self):
        import hashlib,struct
        def packet(v):
            cipher=b"age-encryption.org/v1\n"+v
            return self.w["REQUEST"]+struct.pack(">I",len(cipher))+hashlib.sha256(cipher).digest()+cipher
        frames=[packet(k.encode()) for k in r.ROLES]
        raw=b"".join(frames)
        self.assertEqual(self.packets(raw),raw)
        for bad in (raw[:-1],raw+b"x",b"".join(frames[:2]),raw[:-1]+b"x"):
            with self.assertRaises((r.Blocked,self.w["Blocked"])):self.packets(bad)

    def test_stage_success_cleanup_and_failure(self):
        for fail in (False,True):
            with tempfile.TemporaryDirectory() as tmp:
                lock=Path(tmp)/"lock"
                fake={"vm_identity":lambda:None,"prior_absent":lambda **kw:None,
                      "custody":lambda *a:None}
                def run(code):
                    self.assertEqual({p.name for p in code.iterdir()},set(self.files))
                    if fail:raise r.Blocked("FAIL")
                    return r.RESULT
                with patch.object(r,"LOCK",lock):
                    if fail:
                        with self.assertRaises(r.Blocked):r.stage(self.files,fake,run)
                    else:self.assertEqual(r.stage(self.files,fake,run),r.RESULT)
                    self.assertFalse(lock.exists())

    def test_existing_lock_is_never_deleted(self):
        with tempfile.TemporaryDirectory() as tmp:
            lock=Path(tmp)/"lock";lock.mkdir()
            with patch.object(r,"LOCK",lock):
                with self.assertRaises(FileExistsError):
                    r.stage(self.files,{"vm_identity":lambda:None,"prior_absent":lambda:None},lambda _:None)
                self.assertTrue(lock.exists())

    def test_ssh_policy_reused(self):
        old=dict(self.old)
        old["custody"]=lambda *a:None
        old["bounded"]=lambda *a,**kw:(0,b"")
        argv=r.ssh_argv(self.w,old,"192.0.2.1",self.files,b"print('fixture')",self.head,r.sha(self.raw))
        for flag in ("StrictHostKeyChecking=yes","IdentitiesOnly=yes","ClearAllForwardings=yes","PasswordAuthentication=no"):
            self.assertIn(flag,argv)
        self.assertIn("ubuntu@192.0.2.1",argv)
        self.assertIn("--remote "+self.head,argv[-1])

    def test_local_record_not_historical_receipt(self):
        raw=r.receipt(self.p,r.sha(self.raw),"e"*64)
        value=r.local_record(raw,self.hashes)
        self.assertEqual(value["remote"]["spec"],self.p)
        self.assertEqual(value["freshness"],"PRE_POST_MATCH_NOT_WRITE_FREEZE")
        self.assertEqual(value["production"],"BLOCKED")
        with self.assertRaises(r.Blocked):r.local_record(raw,{"fresh":"a"*64})
        with self.assertRaises(r.Blocked):r.local_record(raw.replace(b"BLOCKED",b"ACTIVE"),self.hashes)

    def test_fresh_drift_prevents_receipt(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        backup=SimpleNamespace(report=Mock(return_value=b"report"),compare=Mock(side_effect=[{},{"data":["sessions"]}]))
        with self.assertRaisesRegex(r.Blocked,"R68_FRESH_DRIFT"):
            r.check_fresh(backup,["psql"],{},b"expected")
        self.assertEqual(backup.report.call_count,2)

    def test_record_publication_readback(self):
        from types import SimpleNamespace
        def publish(fd,src,dst):
            os.link(src,dst,src_dir_fd=fd,dst_dir_fd=fd);os.unlink(src,dir_fd=fd)
        backup=SimpleNamespace(cap=SimpleNamespace(private_dir=lambda p,u:p.lstat()),publish_noreplace=publish)
        with tempfile.TemporaryDirectory() as root:
            directory=Path(root)
            record=r.local_record(r.receipt(self.p,r.sha(self.raw),"e"*64),self.hashes)
            name,pin=r.persist_record(directory,record,backup)
            raw=(directory/name).read_bytes()
            self.assertEqual(r.sha(raw),pin)
            self.assertEqual(r.parse(raw),record)
            self.assertEqual((directory/name).stat().st_mode & 0o777,0o600)
            self.assertEqual(len(list(directory.iterdir())),1)

    def test_failure_frame_strict_and_no_secret(self):
        for reason in ("R67_WORKER_EXIT","R68_SSH_OFFER_EOF","R5_WIRE_EOF"):
            raw=r.failure_frame(r.Blocked(reason))
            with self.assertRaisesRegex(r.Blocked,reason):r.check_failure(raw)
        self.assertEqual(r.failure_frame(ValueError("SECRET")),r.FAILURE+b"R68_INTERNAL_ERROR\n")
        self.assertEqual(r.failure_frame(r.Blocked("SECRET=do-not-log")),r.FAILURE+b"R68_INTERNAL_ERROR\n")
        with self.assertRaisesRegex(r.Blocked,"R68_FAILURE_FRAME"):r.check_failure(r.FAILURE+b"bad secret\n")

    def test_offer_eof_and_remote_failure_distinguished(self):
        for raw,reason in ((b"","R68_SSH_OFFER_EOF"),
            (r.failure_frame(r.Blocked("R67_STAGE_CUSTODY")),"R67_STAGE_CUSTODY")):
            with tempfile.TemporaryFile() as f:
                f.write(raw);f.seek(0)
                with self.assertRaisesRegex(r.Blocked,reason):
                    r.read_offer(self.w,f.fileno(),r.REF,self.head,"SSH")

    def test_bidirectional_subprocess_offer_packets_receipt_and_failure(self):
        # Actual pipe lifecycle and exact framing, no database or SSH credentials.
        import hashlib,struct,time
        scripts=str(Path(__file__).resolve().parents[1]/"scripts")
        recipient="age1"+"q"*58
        # The pinned R6 recipient regex is the authority for this synthetic fixture.
        self.assertTrue(self.w["RECIPIENT"].fullmatch(recipient))
        nonce="e"*64
        packets=b""
        for role in r.ROLES:
            cipher=b"age-encryption.org/v1\n"+role.encode()
            packets+=self.w["REQUEST"]+struct.pack(">I",len(cipher))+hashlib.sha256(cipher).digest()+cipher
        offer=self.w["OFFER"]+(r.REF+" "+self.head+" "+nonce+" "+recipient+"\n").encode()
        digest=r.sha(self.raw)
        fixture="""import os,sys
sys.path.insert(0,sys.argv[1])
import frfinance_m18_15_f3b4_r68_delivery as r
raw=r.read_initial(0)
assert r.sha(raw)==sys.argv[2]
os.write(1,bytes.fromhex(sys.argv[3]))
got=sys.stdin.buffer.read()
assert got==bytes.fromhex(sys.argv[4])
os.write(1,bytes.fromhex(sys.argv[5]))
sys.exit(int(sys.argv[6]))
"""
        for fail in (False,True):
            response=r.failure_frame(r.Blocked("R67_WORKER_EXIT")) if fail else r.receipt(self.p,digest,nonce)
            argv=[sys.executable,"-B","-c",fixture,scripts,digest,offer.hex(),packets.hex(),response.hex(),"1" if fail else "0"]
            with tempfile.TemporaryFile() as source,tempfile.TemporaryFile() as target:
                source.write(packets);source.seek(0)
                if fail:
                    with self.assertRaisesRegex(r.Blocked,"R67_WORKER_EXIT"):
                        r.relay(self.w,argv,self.raw,self.p,digest,source.fileno(),target.fileno())
                else:
                    self.assertEqual(r.relay(self.w,argv,self.raw,self.p,digest,source.fileno(),target.fileno()),response)
                target.seek(0);self.assertEqual(target.read(),offer)

    def test_real_closed_upload_retains_peer_failure(self):
        import time
        # Child closes its input before returning a bounded failure. Read an
        # independent ready byte first, eliminating scheduling races.
        fixture="""import os,sys
os.close(0)
os.write(1,b'R')
os.write(1,bytes.fromhex(sys.argv[1]))
sys.exit(int(sys.argv[2]))
"""
        good_reason="R67_WORKER_COMPOSE_R66_RESTORE"
        cases=(
            (r.failure_frame(r.Blocked(good_reason)),1,good_reason),
            (b"",1,"R68_SSH_UPLOAD_PIPE_NO_FRAME"),
            (r.receipt(self.p,r.sha(self.raw),"e"*64),0,"R68_SSH_UPLOAD_PIPE_INVALID_RESULT"),
            (r.failure_frame(r.Blocked(good_reason)),0,"R68_FAILURE_EXIT_STATUS"),
        )
        for output,rc,reason in cases:
            with self.w["process"]([sys.executable,"-B","-c",fixture,output.hex(),str(rc)]) as child:
                self.assertEqual(self.w["exact"](child.stdout.fileno(),1,time.monotonic()+10),b"R")
                with self.assertRaisesRegex(r.Blocked,"^"+reason+"$"):
                    r.upload(self.w,child,lambda:self.w["write_all"](
                        child.stdin.fileno(),b"synthetic",time.monotonic()+10),"SSH")

    def test_actual_nested_relay_retains_worker_failure(self):
        import hashlib,struct
        scripts=str(Path(__file__).resolve().parents[1]/"scripts")
        recipient="age1"+"q"*58
        nonce="e"*64
        offer=self.w["OFFER"]+(r.REF+" "+self.head+" "+nonce+" "+recipient+"\n").encode()
        cipher=b"age-encryption.org/v1\n"+b"x"*262144
        packet=self.w["REQUEST"]+struct.pack(">I",len(cipher))+hashlib.sha256(cipher).digest()+cipher
        reason="R67_WORKER_COMPOSE_R66_RESTORE"
        failure=r.failure_frame(r.Blocked(reason))
        fixture="""import os,sys
sys.path.insert(0,sys.argv[1])
import frfinance_m18_15_f3b4_r68_delivery as r
r.read_initial(0)
os.close(0)
os.write(1,bytes.fromhex(sys.argv[2]))
os.write(1,bytes.fromhex(sys.argv[3]))
sys.exit(1)
"""
        argv=[sys.executable,"-B","-c",fixture,scripts,offer.hex(),failure.hex()]
        with tempfile.TemporaryFile() as source,tempfile.TemporaryFile() as target:
            source.write(packet*3);source.seek(0)
            with self.assertRaisesRegex(r.Blocked,"^"+reason+"$"):
                r.relay(self.w,argv,self.raw,self.p,r.sha(self.raw),source.fileno(),target.fileno())
            target.seek(0);self.assertEqual(target.read(),offer)



    def test_real_result_eof_retains_exit_and_remote_phase(self):
        cases=(
            (b"FRFINANCE_R68_PHASE=OFFER_SENT\nFRFINANCE_R68_PHASE=RECEIVED\n"
             b"FRFINANCE_R68_PHASE=WORKER_START\nclient_loop: send disconnect: Broken pipe\n",
             255,"R68_SSH_EOF_RC255_WORKER_START_PIPE"),
            (b"FRFINANCE_R68_PHASE=WORKER_RETURNED\nFRFINANCE_R68_FAILURE=R67_WORKER_COMPOSE_R66_RESTORE\n",
             1,"R67_WORKER_COMPOSE_R66_RESTORE"),
            (b"FRFINANCE_R68_PHASE=STAGE_CLEANED\n",0,"R68_SSH_EOF_RC0_STAGE_CLEANED_UNKNOWN"),
            (b"x"*100000+b"FRFINANCE_R68_PHASE=RECEIPT_SENT\n"
             b"private SQL SECRET\nFRFINANCE_R68_PHASE=RECEIVED\n",1,"R68_SSH_EOF_RC1_RECEIVED_UNKNOWN"),
        )
        fixture="import os,sys;os.write(2,bytes.fromhex(sys.argv[1]));sys.exit(int(sys.argv[2]))"
        for logs,rc,reason in cases:
            # Avoid platform argv limits while still flooding stderr beyond pipe capacity.
            if len(logs)>65536:
                argv=[sys.executable,"-B","-c","import os,sys;os.write(2,b'x'*100000);os.write(2,bytes.fromhex(sys.argv[1]));sys.exit(1)",logs[100000:].hex()]
            else:argv=[sys.executable,"-B","-c",fixture,logs.hex(),str(rc)]
            with r.observed_process(argv) as child:
                with self.assertRaisesRegex(r.Blocked,"^"+reason+"$"):
                    r.terminal(self.w,child,"SSH",timeout=10)

    def test_observed_process_nonzero_never_accepts_receipt(self):
        raw=r.receipt(self.p,r.sha(self.raw),"e"*64)
        fixture="import os,sys;os.write(1,bytes.fromhex(sys.argv[1]));sys.exit(1)"
        with r.observed_process([sys.executable,"-B","-c",fixture,raw.hex()]) as child:
            with self.assertRaisesRegex(r.Blocked,"R68_REMOTE_RESULT"):
                r.result(self.w,child,self.p,r.sha(self.raw),"e"*64,"SSH")

if __name__=="__main__":unittest.main()
