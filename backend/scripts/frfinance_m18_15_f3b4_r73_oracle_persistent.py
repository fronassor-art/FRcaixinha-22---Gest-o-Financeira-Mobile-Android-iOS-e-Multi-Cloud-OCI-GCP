#!/usr/bin/env python3
"""R73 real private persistent candidate adapter for R72.

No native SSH dispatcher or public apply command. A future authenticated
transport must stage pinned bytes under the existing lock, authenticate
the retained local physical cipher, and supply live Termux observations
and the separately approved digest. The worker is internal, not a new
service or a second authoritative cluster.
"""
import contextlib
import json
import os
from pathlib import Path
import platform
import pwd
import resource
import shutil
import signal
import stat
import struct
import subprocess
import sys
import tempfile
import time

sys.path.insert(0,str(Path(__file__).resolve().parent))
import frfinance_m18_15_f3b4_r72_persistent_executor as core
import frfinance_m18_15_f3b4_r69_persistent_review as review
import frfinance_m18_15_f3d_r59_source_executor as r59

import frfinance_m18_15_f3b4_r70_physical_backup as physical
import frfinance_m18_15_f3b4_r67_supervisor as packet
import frfinance_m18_15_f3b4_r68_delivery as transport
import frfinance_m18_15_f3b4_r65_transport_contract as contract
import frfinance_m18_15_f3b4_backup as b
import frfinance_m18_15_f3b4_r2 as r2
import frfinance_m18_15_f3b4_r15 as data
import frfinance_m18_15_f3b4_r19 as typed
import frfinance_m18_15_f3b4_r63_fresh_compose as compose
import frfinance_m18_15_f3b3b_catalog_compare as overlay
import frfinance_m18_15_f3d_r27_supervisor as r27
import frfinance_m18_15_f3d_source_install as source
import frfinance_m18_15_f3_review as inventory
import frfinance_m18_15_f3b3c_delivery as delivery
from frfinance_m18_15_f2b_readonly_supervisor import ORIGINAL,CANDIDATE,directory_identity,manifest
from frfinance_m18_15_f2b_mount_rollback import private_mounts,protected_mount,run_cmd,fixture_pair,fixture_scope
from frfinance_m18_15_f3b4_r6 import write_all
from frfinance_m18_15_f3b4_r5 import read_exact

SELF="frfinance_m18_15_f3b4_r73_oracle_persistent.py"
LOCK=review.LOCK
JOURNAL=Path("/root/FR_FINANCE_M18_15_F3B4_R73_PERSISTENT_INTENT.jsonl")
WINDOW="AUTORIZO_JANELA_COOPERATIVA_E6_SEM_STARTS_EXTERNOS"
MAX_HEADER=16384
EXTRA_PINS={
    "frfinance_m18_15_f3b4_r69_persistent_review.py":"cc35142f0336a7cf243c1bb503b25eec10e37602",
    "frfinance_m18_15_f3b4_r70_physical_backup.py":"0161ce90060eb20b5c5b4b1e7d0c65a84c0eb211",
    "frfinance_m18_15_f3b4_r71_restore_plan.py":"1281f927235c374fade1611f99ec17a08b705458",
    "frfinance_m18_15_f3b4_r72_persistent_executor.py":"4afd28feaab790e05f2b0efca0ab822d6f53fbaf",
    r59.SELF:review.R59_PIN,
}
class Blocked(RuntimeError):pass
def req(ok,reason):
    if not ok:raise Blocked(reason)
def canonical(v):return core.canonical(v)
def sha(v):return core.sha(v)
def mounts():return Path("/proc/self/mountinfo").read_text()

def stage_pins(code_pin):
    req(core.pin(code_pin),"R73_STAGE_PIN")
    pins={}
    for scope in (transport.PINS,r59.PINS,EXTRA_PINS):
        for name,value in scope.items():
            req(name not in pins or pins[name]==value,"R73_STAGE_PIN_CONFLICT")
            pins[name]=value
    stage=LOCK/"code"
    req(Path(__file__).resolve()==stage/SELF,"R73_STAGE_SCOPE")
    for p in (LOCK,stage):
        st=p.lstat()
        req(p.resolve(strict=True)==p and stat.S_ISDIR(st.st_mode)
            and st.st_uid==0 and stat.S_IMODE(st.st_mode)==0o700,"R73_STAGE_CUSTODY")
    req({p.name for p in stage.iterdir()}==set(pins)|{SELF},"R73_STAGE_FILES")
    result={}
    for name in sorted(set(pins)|{SELF}):
        path=stage/name
        delivery.custody(path,{0o400})
        raw=path.read_bytes()
        req(0<len(raw)<=256*1024 and (sha(raw)==code_pin if name==SELF else
            review.blob(raw)==pins[name]),"R73_STAGE_PIN")
        result[name]=raw
    return result

def check_mounts(raw,original,candidate,extras=()):
    rows=private_mounts(raw)
    def exact(path,mode,noexec=True):
        matches=[o for p,o,_ in rows if p==str(path)]
        needed={mode,"nosuid","nodev"}|({"noexec"} if noexec else set())
        req(len(matches)==1 and needed<=matches[0] and
            ("rw" if mode=="ro" else "ro") not in matches[0],"R73_MOUNT_OPTIONS")
    exact(original.parent,"ro")
    protected_mount(raw,original)
    exact(candidate,"rw")
    req(not any(p.startswith(str(candidate)+"/") for p,_,_ in rows),"R73_CANDIDATE_SUBMOUNT")
    req({p for p,_,_ in rows if p.startswith(str(original.parent)+"/")}==
        {str(original),str(candidate)},"R73_SIBLING_MOUNT")
    # Require a bind of the existing filesystem, never the R67 overlay.
    lines=[x.split(" - ",1)[1].split()[0] for x in raw.splitlines()
        if x.split()[4]==str(candidate)]
    req(len(lines)==1 and lines[0] not in ("overlay","tmpfs","ramfs"),"R73_PERSISTENT_MOUNT")
    for p in extras:
        exact(p,"ro",noexec=False)
        req(not any(q.startswith(str(p)+"/") for q,_,_ in rows),"R73_PROTECTED_SUBMOUNT")

def bind(path,mode,noexec=True):
    run_cmd(["mount","--bind",path,path])
    options="remount,bind,"+mode+",nosuid,nodev"+(",noexec" if noexec else "")
    run_cmd(["mount","-o",options,path])

def mount_scope(original,candidate,parent_mount,*,ci=False,extras=()):
    req(os.geteuid()==0 and os.getpid()==1
        and os.readlink("/proc/self/ns/mnt")!=parent_mount,"R73_NAMESPACE")
    if ci:fixture_scope(original,candidate)
    else:req((original,candidate)==(ORIGINAL,CANDIDATE),"R73_TARGET")
    identity=directory_identity(original,candidate)
    baseline=manifest(original),manifest(candidate)
    rows=private_mounts(mounts())
    req(not any(p==str(original.parent) or p.startswith(str(original.parent)+"/")
        for p,_,_ in rows),"R73_PREEXISTING_MOUNT")
    # Make the parent read-only, then establish exactly one writable bind
    # of the same existing candidate inode. Nothing is exchanged or copied.
    bind(original.parent,"ro")
    bind(original,"ro")
    bind(candidate,"rw")
    for p in extras:
        req(p.resolve(strict=True)==p and p.is_dir()
            and not any(q==str(p) or q.startswith(str(p)+"/") for q,_,_ in rows),"R73_PROTECTED_PATH")
        bind(p,"ro",False)
    check_mounts(mounts(),original,candidate,extras)
    req(directory_identity(original,candidate)==identity
        and (manifest(original),manifest(candidate))==baseline,"R73_MOUNT_DRIFT")
    return identity,baseline

def exact_journal(digest):
    st=JOURNAL.lstat()
    req(JOURNAL.resolve(strict=True)==JOURNAL and stat.S_ISREG(st.st_mode)
        and st.st_uid==0 and stat.S_IMODE(st.st_mode)==0o600 and st.st_nlink==1
        and st.st_size<=4096,"R73_JOURNAL_CUSTODY")
    wanted=b"".join(canonical({"plan":digest,"phase":p})+b"\n" for p in ("INTENT","STARTING"))
    req(JOURNAL.read_bytes()==wanted,"R73_JOURNAL_INTENT")

class OracleState:
    """Concrete host observer; never substitute synthetic pass strings."""
    def __init__(self,guard,files,evidence,reviewed,window,fresh,code_pin,stage):
        req(os.geteuid()==0 and platform.machine()=="aarch64"
            and "VERSION_CODENAME=noble" in Path("/etc/os-release").read_text().splitlines(),
            "R73_ORACLE_ENV")
        req(window==WINDOW,"R73_MAINTENANCE_WINDOW")
        self.lock=guard;self.files=files;self.evidence=evidence;self.reviewed=reviewed
        self.fresh=fresh;self.r8=source.r8;self.code_pin=code_pin;self.stage=stage
        self.tx=source.SourceTransaction(self.r8.BASE,r59.JOURNAL,*source.pins(),
            {rel:files[n] for n,(rel,_) in r59.PAYLOAD.items()},0,987,0)
        self.before=None
        req(not os.path.lexists(JOURNAL),"R73_PRIOR_INTENT")
    def source_state(self):
        actual=r59.full_source(self.tx)
        req(actual==r27.new_delta(self.tx),"R73_SOURCE_NOT_INSTALLED")
        self.tx.read_journal()
        return sha(canonical([self.tx.binding,actual])),sha(self.r8.regular(self.tx.journal))
    def offline_state(self,*,initial):
        self.lock.check()
        req(stage_pins(self.code_pin)==self.stage,"R73_STAGE_DRIFT")
        delivery.prior_absent(owned=LOCK)
        units=r59.maintenance(self.r8,inventory)
        self.r8.f1.vm_identity()
        host=self.r8.f1.host_snapshot()
        req(host[0]==self.r8.r3.FIREWALL_PIN and host[1][-1]==self.r8.r3.CONTROL_PIN,"R73_HOST_BASELINE")
        ids=directory_identity(ORIGINAL,CANDIDATE)
        self.r8.history_check(ids);self.r8.venv_check()
        runtime,_=self.r8.runtime_values();self.r8.tls_ca();overlay.safe_ident(self.r8)
        src,journal=self.source_state()
        req(review.ROLLBACK_PARENT.resolve(strict=True)==review.ROLLBACK_PARENT
            and review.ROLLBACK_PARENT.is_dir() and review.ROLLBACK_PARENT.stat().st_uid==0
            and not review.ROLLBACK_PARENT.stat().st_mode&0o077,"R73_ROLLBACK_PARENT")
        req(not any(p==str(x) or p.startswith(str(x)+"/") for p,_,_ in
            review_mounts() for x in (ORIGINAL,CANDIDATE)),"R73_HOST_MOUNT")
        for p in (ORIGINAL,CANDIDATE):
            req(not any(os.path.lexists(p/n) for n in ("postmaster.pid","standby.signal","recovery.signal")),
                "R73_ONLINE_OR_RECOVERY")
        control=[self.r8.r3.control_fields(self.r8.r3.pg_command("pg_controldata",p)) for p in (ORIGINAL,CANDIDATE)]
        req(control[0]==control[1],"R73_CLUSTER_ID")
        if initial:req(self.r8.r4.verify_r3_manifests()==ids,"R73_HISTORICAL_BASELINE")
        stable={"identity":ids,"original":manifest(ORIGINAL),"source":src,"journal":journal,
            "system":control[0],"host":sha(canonical([host[0],host[1],host[2],host[3],
                sha(runtime),units]))}
        req(r59.maintenance(self.r8,inventory)==units,"R73_UNITS_DRIFT")
        self.lock.check()
        return stable
    def observe(self):
        state=self.offline_state(initial=True)
        if self.before is None:self.before=state
        req(state==self.before,"R73_BASELINE_DRIFT")
        measured=review.footprint(CANDIDATE)
        pg=os.statvfs(CANDIDATE);back=os.statvfs(review.ROLLBACK_PARENT)
        cap=review.capacity(measured,pg.f_bavail*pg.f_frsize,back.f_bavail*back.f_frsize,
            CANDIDATE.stat().st_dev==review.ROLLBACK_PARENT.stat().st_dev)
        count,pin=manifest(CANDIDATE)
        req(cap["capacity_scenario_fits"] and count==measured[0]
            and count==self.reviewed["r70_entries"] and pin==self.reviewed["r70_manifest_sha256"],
            "R73_ROLLBACK_OR_CAPACITY")
        self.fresh() # authenticated native reader; mismatch raises
        req(self.offline_state(initial=True)==state,"R73_PRESTART_DRIFT")
        return {"original_manifest":state["original"][1],"candidate_manifest":pin,
            "source_manifest":state["source"],"journal_sha256":state["journal"],
            "host_sha256":sha(canonical(state)),"rollback_cipher_sha256":self.reviewed["r70_cipher_sha256"],
            "target_start_exclusion":"COOPERATIVE_WINDOW_ATTESTED","capacity":"REMEASURED_PASS",
            "source_freshness":"RECHECKED_NOT_FREEZE","physical_backup_verified":"EXACT_CANDIDATE_MATCH"}
    def post(self):
        req(self.before is not None and self.offline_state(initial=False)==self.before,"R73_HOST_DRIFT")
        self.r8.r3.pg_command("pg_checksums","--check","-D",CANDIDATE,limit=180)
        self.fresh()
        req(self.offline_state(initial=False)==self.before,"R73_HOST_DRIFT")
        return manifest(CANDIDATE)

def review_mounts():
    from frfinance_m18_15_f2b_mount_rollback import mount_rows
    return mount_rows(mounts())

class Target:
    """Actual namespace PG process, no systemd, no TCP and no overlay."""
    def __init__(self,work,net,mount,plan,frames,expected):
        req(os.geteuid()==0 and os.getpid()==1 and not sys.stdin.isatty()
            and not sys.stdout.isatty() and os.readlink("/proc/self/ns/net")!=net
            and os.readlink("/proc/self/ns/mnt")!=mount,"R73_WORKER_NAMESPACE")
        st=work.lstat()
        req(work.parent==Path("/tmp") and work.name.startswith("frfinance-f2b-r8-r73-")
            and work.resolve(strict=True)==work and stat.S_ISDIR(st.st_mode)
            and st.st_uid==0 and stat.S_IMODE(st.st_mode)==0o711,"R73_WORK_SCOPE")
        self.r8=overlay.helpers();self.net=net;self.plan=plan;self.p=None
        self.account=pwd.getpwnam("postgres");self.sock=work/"sock"
        self.extra=(self.r8.BASE,self.r8.VENV,self.r8.r3.CONFIG.parent)
        self.r8.f1.command(["ip","link","set","lo","up"])
        self.r8.f1.private_namespace(net)
        self.identity,baselines=mount_scope(ORIGINAL,CANDIDATE,mount,extras=self.extra)
        req(baselines[0][1]==plan["host"]["original_manifest"]
            and baselines[1][1]==plan["host"]["candidate_manifest"],"R73_WORKER_BASELINE")
        self.r8.f1.command(["ip","link","show","lo"])
        overlay.safe_ident(self.r8)
        self.sock.mkdir(mode=0o700);os.chown(self.sock,self.account.pw_uid,self.account.pw_gid)
        self.config=overlay.settings(self.r8,self.sock)
        # Disable asynchronous workers/autovacuum during the maintenance
        # transaction; no extension preload, archive or host config changes.
        self.config.update({"autovacuum":"off","max_worker_processes":"0","max_parallel_workers":"0",
            "shared_preload_libraries":"","session_preload_libraries":"","local_preload_libraries":""})
        self.args=overlay.command_args(self.r8,self.config)
        for key,value in self.config.items():
            got=self.r8.f1.command(self.r8.unprivileged("postgres",*self.args,"-C",key),limit=15).strip()
            req(overlay.config_matches(key,value,got),"R73_PG_CONFIG")
        self.psql=self.r8.unprivileged("postgres",self.r8.r3.PG_BIN/"psql",
            "-X","-w","-qAt","-v","ON_ERROR_STOP=1","-h",self.sock,"-p","5433",
            "-U","frc_ai_owner","-d",b.SOURCE,"-f","-")
        self.restore_tool=self.r8.unprivileged("postgres",self.r8.r3.PG_BIN/"pg_restore")
        self.reference=contract.verify_frame("reference",frames["reference"],expected)[1]
        self.protected_archive,self.protected=contract.verify_frame("protected",frames["protected"],expected)
        self.fresh_archive,self.fresh=contract.verify_frame("fresh",frames["fresh"],expected)
        compose.plan(self.reference,self.protected,self.fresh)
    def static_guard(self):
        self.r8.f1.private_namespace(self.net)
        check_mounts(mounts(),ORIGINAL,CANDIDATE,self.extra)
        for p,ident in zip((ORIGINAL,CANDIDATE),self.identity):
            st=p.lstat();req((st.st_dev,st.st_ino)==ident,"R73_TARGET_ID")
        req(not self.r8.f1.command(["ss","-ltnH"]).strip()
            and not self.r8.f1.command(["ss","-lunH"]).strip(),"R73_LISTENER")
    def guard(self):
        self.static_guard()
        req(self.p is not None and self.p.poll() is None,"R73_PG_NOT_RUNNING")
        overlay.socket_custody(self.sock,self.account.pw_uid,self.account.pw_gid)
    def start(self):
        self.static_guard()
        self.p=subprocess.Popen(self.r8.unprivileged("postgres",*self.args),env=overlay.ENV,
            stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        deadline=time.monotonic()+35
        while True:
            req(self.p.poll() is None and time.monotonic()<deadline,"R73_PG_STARTUP")
            check=subprocess.run(self.r8.unprivileged("postgres",self.r8.r3.PG_BIN/"pg_isready",
                "-h",self.sock,"-p","5433","-U","frc_ai_owner","-d",b.SOURCE),env=overlay.ENV,
                stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=5)
            if check.returncode==0:break
            time.sleep(.25)
        self.guard()
    def report(self):
        self.guard()
        raw=b.checked(self.psql,payload=r2.oracle_capture_sql().encode(),
            env=overlay.ENV,limit=b.MAX_REPORT,timeout=180,reason="R73_REPORT")
        b.parse(raw);return raw
    def transaction(self):
        def extract(archive):
            self.guard();return data.extract(self.restore_tool,archive,overlay.ENV)
        def render(archive):
            self.guard();req(archive==self.protected_archive,"R73_TEMPLATE_SCOPE")
            return b.checked([*self.restore_tool,"--clean","--if-exists","--file=-"],
                payload=archive,env=overlay.ENV,limit=b.MAX_DUMP,timeout=300,reason="R73_RENDER")
        def metadata():
            self.guard()
            return typed.meta.parse(b.checked(self.psql,payload=typed.meta.sql("oracle").encode(),
                env=overlay.ENV,limit=typed.meta.LIMIT,timeout=120,reason="R73_METADATA"))
        def typed_query(sql):
            self.guard()
            return b.checked(self.psql,payload=sql,env=overlay.ENV,limit=b.MAX_REPORT,timeout=180,reason="R73_TYPED")
        def restore(sql):
            self.guard()
            env={**overlay.ENV,"PGOPTIONS":"-c default_transaction_read_only=off -c statement_timeout=120000 -c lock_timeout=2000"}
            b.checked([*self.psql,"--single-transaction"],payload=sql,env=env,
                limit=b.MAX_REPORT,timeout=300,reason="R73_TRANSACTION")
            self.guard()
        result=core.restore_transaction(self.reference,self.protected,self.fresh,
            self.protected_archive,self.fresh_archive,extract,render,self.report,restore,self.guard,
            read_metadata=metadata,typed_query=typed_query)
        req(result["protected_catalog"]=="EXACT" and result["current_content"]=="EXACT","R73_POSTCONDITION")
    def verify(self):
        compose.verify_result(self.protected,self.fresh,self.report())
        self.guard()
    def stop(self):
        if self.p is None:return
        if self.p.poll() is None:
            self.p.send_signal(signal.SIGINT)
            try:self.p.wait(timeout=30)
            except subprocess.TimeoutExpired:
                self.p.kill();self.p.wait(timeout=5);raise Blocked("R73_STOP_TIMEOUT")
        req(self.p.returncode==0,"R73_STOP_FAILED")
        self.static_guard()
        req(not os.path.lexists(self.sock/".s.PGSQL.5433")
            and not os.path.lexists(CANDIDATE/"postmaster.pid"),"R73_STOP_REMAINS")
        req(manifest(ORIGINAL)[1]==self.plan["host"]["original_manifest"],"R73_ORIGINAL_DRIFT")

def send(fd,raw,timeout=60):
    write_all(fd,raw,time.monotonic()+timeout)
def read(fd,n,timeout=60):
    return read_exact(fd,n,time.monotonic()+timeout)
def message(fd,value):
    send(fd,value+b"\n")
def expect(fd,value,timeout):
    req(read(fd,len(value)+1,timeout)==value+b"\n","R73_WORKER_RESPONSE")

def worker(args):
    req(len(args)==4 and Path(__file__).resolve().parent==LOCK/"code","R73_WORKER_SCOPE")
    digest,path,net,mount=args
    req(core.pin(digest),"R73_WORKER_PIN")
    for p in (LOCK,LOCK/"code"):
        st=p.lstat()
        req(p.resolve(strict=True)==p and stat.S_ISDIR(st.st_mode)
            and st.st_uid==0 and stat.S_IMODE(st.st_mode)==0o700,"R73_LOCK")
    exact_journal(digest)
    fd=sys.stdin.fileno();out=sys.stdout.fileno()
    size=struct.unpack(">I",read(fd,4))[0]
    req(0<size<=MAX_HEADER,"R73_HEADER")
    raw=read(fd,size)
    obj=review.parse(raw,MAX_HEADER)
    req(type(obj) is dict and set(obj)=={"plan","reviewed","token","packet_sha256","packet_length"},"R73_HEADER")
    plan=obj["plan"];req(sha(canonical(plan))==digest and obj["token"]==core.TOKEN+":"+digest
        and plan==core.apply_plan(obj["reviewed"],plan["review_sha256"],plan["source_head"],
            plan["executor_sha256"],plan["host"]),"R73_WORKER_APPROVAL")
    req(type(obj["packet_length"]) is int and 0<obj["packet_length"]<=b.MAX_CIPHER,"R73_PACKET")
    stage_pins(plan["executor_sha256"])
    frames,expected=packet.unpack(read(fd,obj["packet_length"],120),obj["packet_sha256"])
    req(expected["frame_sha256"]==obj["reviewed"]["r68_frames"]
        and expected["source_head"]==plan["source_head"],"R73_FRAME_BINDING")
    target=None
    def interrupted(*_):raise Blocked("R73_INTERRUPTED")
    for sig in (signal.SIGTERM,signal.SIGINT,signal.SIGHUP):signal.signal(sig,interrupted)
    try:
        target=Target(Path(path),net,mount,plan,frames,expected);target.start()
        message(out,b"READY")
        state=0
        while True:
            # Fixed six-byte commands; guards may repeat, transaction cannot.
            cmd=read(fd,6,900)
            if cmd==b"GUARD\n":target.guard();message(out,b"GUARD_OK")
            elif cmd==b"APPLY\n" and state==0:
                target.transaction();state=1;message(out,b"APPLY_OK")
            elif cmd==b"CHECK\n" and state==1:
                target.verify();state=2;message(out,b"CHECK_OK")
            elif cmd==b"STOP!\n":break
            else:raise Blocked("R73_WORKER_SEQUENCE")
    finally:
        if target is not None:target.stop()
    message(out,b"STOPPED")

class PrivateProcess:
    def __init__(self,work,plan,reviewed,digest,token,frames,expected):
        self.work=work;self.digest=digest;self.p=None;self.ready=False;self.inflight=False
        raw=packet.pack(frames,expected)
        header=canonical({"plan":plan,"reviewed":reviewed,"token":token,
            "packet_sha256":sha(raw),"packet_length":len(raw)})
        req(len(header)<=MAX_HEADER,"R73_HEADER")
        self.header=struct.pack(">I",len(header))+header;self.raw=raw
    def start(self):
        req(self.work is None,"R73_WORK_EXISTS")
        self.work=Path(tempfile.mkdtemp(prefix="frfinance-f2b-r8-r73-",dir="/tmp"));self.work.chmod(0o711)
        self.p=subprocess.Popen(["unshare","--net","--mount","--pid","--fork",
            "--kill-child=SIGKILL","--mount-proc","--propagation","private",
            "/usr/bin/python3","-I","-B","-S",str(Path(__file__).resolve()),"--namespace-worker",
            self.digest,str(self.work),os.readlink("/proc/self/ns/net"),os.readlink("/proc/self/ns/mnt")],
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,bufsize=0,env=overlay.ENV)
        send(self.p.stdin.fileno(),self.header);send(self.p.stdin.fileno(),self.raw,120)
        expect(self.p.stdout.fileno(),b"READY",120);self.ready=True
    def command(self,cmd,answer,timeout=60):
        req(self.ready and self.p.poll() is None,"R73_WORKER_NOT_READY")
        self.inflight=True
        send(self.p.stdin.fileno(),cmd);expect(self.p.stdout.fileno(),answer,timeout)
        self.inflight=False
    def guard(self):self.command(b"GUARD\n",b"GUARD_OK")
    def transaction(self):self.command(b"APPLY\n",b"APPLY_OK",900)
    def verify(self):self.command(b"CHECK\n",b"CHECK_OK",300)
    def stop(self):
        if self.p is None:return
        try:
            if self.p.poll() is None and self.ready and not self.inflight:
                self.command(b"STOP!\n",b"STOPPED",60)
                self.p.stdin.close()
                req(self.p.wait(timeout=20)==0 and self.p.stdout.read(1)==b"","R73_WORKER_EXIT")
            else:
                # EOF lets worker finally stop after incomplete startup.
                if not self.p.stdin.closed:self.p.stdin.close()
                self.p.wait(timeout=90)
                raise Blocked("R73_WORKER_UNCONFIRMED")
        finally:
            if not self.p.stdin.closed:self.p.stdin.close()
            if self.p.poll() is None:
                try:self.p.wait(timeout=45)
                except subprocess.TimeoutExpired:
                    self.p.kill();self.p.wait(timeout=15)
            self.p.stdout.close()

def prepare(guard,files,evidence,reviewed,review_digest,source_head,code_pin,
            record,receipt_pin,physical_frame,physical_pin,frames,review_head,review_code_pin,
            window,read_fresh):
    """Called by a pinned, authenticated transport holding the shared lock.

    read_fresh must return an actual native read-only report, never a status
    supplied by OCI. The source and physical ciphertext must be authenticated
    locally and rechecked by that transport before and after dispatch.
    """
    guard.check()
    stage=stage_pins(code_pin)
    req(type(files) is dict and set(files)==r59.FILES and all(stage[n]==v for n,v in files.items()),"R73_SOURCE_BUNDLE")
    req(sha(stage[core.review.SELF])==review_code_pin,"R73_REVIEW_CODE")
    req(evidence==r59.recovery({"record":record,"receipt_sha256":receipt_pin}),"R73_RECOVERY_EVIDENCE")
    r59.pack(source_head,files,evidence)
    reports,changed=core.validate_review(reviewed,review_digest,record=record,
        receipt_pin=receipt_pin,physical_frame=physical_frame,physical_pin=physical_pin,
        frames=frames,head=review_head,code_pin=review_code_pin,r70=physical)
    def fresh():
        core.review.verify_observations(b,reports["fresh"],read_fresh)
    state=OracleState(guard,files,evidence,reviewed,window,fresh,code_pin,stage)
    state.captures=record["remote"]["spec"]["captures"]
    host=state.observe()
    plan=core.apply_plan(reviewed,review_digest,source_head,code_pin,host)
    return plan,state

def execute_locked(plan,digest,token,reviewed,state,frames,expected):
    """No public caller; lock and operator-specific token are mandatory."""
    state.lock.check()
    # Validate approval before allocating any private work or starting PG.
    req(sha(canonical(plan))==digest and token==core.TOKEN+":"+digest,"R73_APPROVAL")
    expected=contract.checked_manifest(expected)
    req(expected["frame_sha256"]==reviewed["r68_frames"] and expected["captures"]==state.captures
        and expected["source_head"]==plan["source_head"] and state.reviewed==reviewed,"R73_FRAME_BINDING")
    delivery.prior_absent(owned=LOCK)
    child=PrivateProcess(None,plan,reviewed,digest,token,frames,expected)
    result=None;post=None
    def offline():
        nonlocal post
        # Child has exited. Only owned scratch may be cleaned.
        work=child.work;req(work is not None,"R73_WORK_MISSING")
        packet.no_mounts(work,state.r8)
        req(not any(p.name!="sock" or not p.is_dir() or p.is_symlink() for p in work.iterdir()),"R73_WORK_DRIFT")
        if (work/"sock").exists():req(not any((work/"sock").iterdir()),"R73_SOCKET_REMAINS")
        shutil.rmtree(work)
        delivery.prior_absent(owned=LOCK)
        post=state.post()
    try:
        result=core.execute(plan,digest,token,JOURNAL,reviewed=reviewed,observe=state.observe,
            guard=child.guard,start=child.start,transaction=child.transaction,verify=child.verify,
            stop=child.stop,offline=offline)
    finally:
        # Do not delete the intent or ambiguous scratch. No blind rollback.
        state.lock.check()
    req(result is not None and post is not None and child.work is not None and not child.work.exists(),"R73_RESULT")
    return {**result,"candidate_entries":post[0],"candidate_manifest":post[1],
        "original":"UNCHANGED","source":"TERMUX_RECHECKED_NOT_FREEZE"}

def ci_mount_worker(args):
    req(os.environ.get("GITHUB_ACTIONS")=="true" and len(args)==3,"R73_CI_ONLY")
    original,candidate=map(Path,args[:2]);parent=args[2]
    _,baseline=mount_scope(original,candidate,parent,ci=True)
    nobody=pwd.getpwnam("nobody")
    code="""import os,errno,sys
from pathlib import Path
o,c=map(Path,sys.argv[1:])
for p in (o/'probe',o/'forbidden',o.parent/'forbidden'):
    try:fd=os.open(p,os.O_WRONLY|os.O_CREAT|os.O_NOFOLLOW,0o600)
    except OSError as e:
        if e.errno!=errno.EROFS:raise
    else:os.close(fd);raise RuntimeError('unexpected write')
(c/'probe').write_text('persistent candidate only')
"""
    run_cmd(["/usr/bin/setpriv","--reuid="+str(nobody.pw_uid),"--regid="+str(nobody.pw_gid),
        "--clear-groups","--bounding-set=-all","--inh-caps=-all","--ambient-caps=-all","--no-new-privs",
        "/usr/bin/python3","-I","-B","-c",code,original,candidate])
    req(manifest(original)==baseline[0] and manifest(candidate)!=baseline[1],"R73_CI_MOUNT_RESULT")
    print("R73_CI_KERNEL_ORIGINAL_EROFS=PASS",flush=True)

def ci():
    req(os.environ.get("GITHUB_ACTIONS")=="true" and os.geteuid()==0,"R73_CI_ONLY")
    req(not ORIGINAL.exists() and not CANDIDATE.exists(),"R73_CI_HOST_SCOPE")
    with tempfile.TemporaryDirectory(prefix="frfinance-f2b-mount-ci-",dir="/tmp") as tmp:
        work=Path(tmp);work.chmod(0o777)
        original,candidate=fixture_pair(work)
        before=manifest(original),manifest(candidate)
        subprocess.run(["unshare","--mount","--pid","--fork","--kill-child=SIGKILL",
            "--mount-proc","--propagation","private","/usr/bin/python3","-B",__file__,
            "--ci-mount-worker",str(original),str(candidate),os.readlink("/proc/self/ns/mnt")],
            check=True,timeout=60)
        req(manifest(original)==before[0] and manifest(candidate)!=before[1]
            and not original.is_mount() and not candidate.is_mount() and not work.is_mount()
            and (candidate/"probe").read_text()=="persistent candidate only"
            and not (work/"forbidden").exists(),"R73_CI_PERSISTENCE")
    print("R73_CI_CANDIDATE_PERSISTED_WITHOUT_HOST_MOUNT=PASS",flush=True)

if __name__=="__main__":
    resource.setrlimit(resource.RLIMIT_CORE,(0,0));os.umask(0o077)
    try:
        args=sys.argv[1:]
        if args==["--ci"]:ci()
        elif args[:1]==["--ci-mount-worker"]:ci_mount_worker(args[1:])
        elif args[:1]==["--namespace-worker"]:
            worker(args[1:])
        else:raise Blocked("R73_NO_PUBLIC_APPLY")
    except BaseException as exc:
        reason=str(exc)
        import re
        if not re.fullmatch(r"(?:R73|R72|R63|R69|F2B)_[A-Z0-9_]{1,80}",reason):reason="R73_FAILED"
        print(reason,file=sys.stderr,flush=True);sys.exit(1)
