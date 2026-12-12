#!/usr/bin/env python3
"""F2-B-R8: disposable write layer over the existing recovery candidate.
The host original AND candidate are never started directly. No new cluster,
host mount, data exchange, service installation, or migration.
"""
import errno
import os
from pathlib import Path
import pwd
import select
import signal
import stat
import subprocess
import sys
import tempfile
import time

from frfinance_m18_15_f2b_mount_rollback import (
    fixture_pair, fixture_scope, private_mounts, protected_mount, run_cmd,
)
from frfinance_m18_15_f2b_readonly_supervisor import (
    ORIGINAL, CANDIDATE, directory_identity, manifest, require,
)


def mount_scope(original, candidate, work, parent_ns, *, ci):
    require(os.geteuid()==0 and os.getpid()==1
            and os.readlink("/proc/self/ns/mnt")!=parent_ns,
            "R8_PRIVATE_MOUNT_NAMESPACE")
    if ci:
        fixture_scope(original,candidate)
        require(work.parent==Path("/tmp") and work.name.startswith("frfinance-f2b-r8-ci-"),
                "R8_CI_WORK_SCOPE")
    else:
        require((original,candidate)==(ORIGINAL,CANDIDATE)
                and work.parent==Path("/tmp")
                and work.name.startswith("frfinance-f2b-r8-"),
                "R8_ORACLE_MOUNT_SCOPE")
    require(work.resolve(strict=True)==work and work.is_dir(), "R8_WORK_PATH")
    directory_identity(original,candidate)
    rows=private_mounts(Path("/proc/self/mountinfo").read_text())
    require(not any(p==str(x) or p.startswith(str(x)+"/")
                    for p,_,_ in rows for x in (original,candidate)),
            "R8_PREEXISTING_MOUNT")
    def bind_ro(source,target):
        run_cmd(["mount","--bind",source,target])
        run_cmd(["mount","-o","remount,bind,ro,nosuid,nodev,noexec",target])
        protected_mount(Path("/proc/self/mountinfo").read_text(),target)
    # Parent is also read-only inside this namespace. The overlay is a
    # nested mount, so PostgreSQL cannot create siblings beside PGDATA.
    bind_ro(original.parent,original.parent)
    bind_ro(original,original)
    lower=work/"lower"; upper=work/"upper"; scratch=work/"overlay-work"
    for p in (lower,upper,scratch):
        require(not p.exists() and not p.is_symlink(),"R8_LAYER_EXISTS")
        p.mkdir(mode=0o700)
    st=candidate.lstat()
    os.chown(upper,st.st_uid,st.st_gid)
    upper.chmod(stat.S_IMODE(st.st_mode))
    bind_ro(candidate,lower)
    opts="lowerdir="+str(lower)+",upperdir="+str(upper)+",workdir="+str(scratch)+",index=off,metacopy=off,redirect_dir=off,nosuid,nodev,noexec"
    require(all("," not in str(p) and ":" not in str(p) for p in (lower,upper,scratch)), "R8_LAYER_PATH")
    run_cmd(["mount","-t","overlay","overlay","-o",opts,candidate])
    rows=private_mounts(Path("/proc/self/mountinfo").read_text())
    found=[o for p,o,_ in rows if p==str(candidate)]
    require(len(found)==1 and {"rw","nosuid","nodev","noexec"}<=found[0]
            and "ro" not in found[0],"R8_OVERLAY_OPTIONS")
    require(any(line.split(" - ")[-1].startswith("overlay ")
                and line.split()[4]==str(candidate)
                for line in Path("/proc/self/mountinfo").read_text().splitlines()),
            "R8_OVERLAY_TYPE")
    protected_mount(Path("/proc/self/mountinfo").read_text(),original)
    protected_mount(Path("/proc/self/mountinfo").read_text(),lower)
    require(manifest(lower)==manifest(candidate),"R8_LAYER_INITIAL_CONTENT")
    print("R8_ORIGINAL_AND_CANDIDATE_LOWER_READONLY=PASS",flush=True)
    return lower


def ci_worker(original,candidate,work,parent,mode):
    lower=mount_scope(original,candidate,work,parent,ci=True)
    baseline=manifest(lower)
    nobody=pwd.getpwnam("nobody")
    code="""import errno,os,sys
from pathlib import Path
o,c=map(Path,sys.argv[1:])
for p in (o/'probe',o/'forbidden'):
    try: fd=os.open(p,os.O_WRONLY|os.O_CREAT|os.O_NOFOLLOW,0o600)
    except OSError as e:
        if e.errno!=errno.EROFS:raise
    else:os.close(fd);raise RuntimeError('original write')
(c/'probe').write_text('overlay only')
(c/'new').write_text('ephemeral')
assert (c/'probe').read_text()=='overlay only'
"""
    run_cmd(["/usr/bin/setpriv","--reuid="+str(nobody.pw_uid),
             "--regid="+str(nobody.pw_gid),"--clear-groups","--bounding-set=-all",
             "--inh-caps=-all","--ambient-caps=-all","--no-new-privs",
             "/usr/bin/python3","-I","-B","-c",code,original,candidate])
    require(manifest(lower)==baseline and manifest(candidate)!=baseline,
            "R8_CI_LAYER_ISOLATION")
    print("R8_CI_LAYER_WRITE_ISOLATED=PASS",flush=True)
    if mode=="signal":
        # PID1 is killed from the ancestor namespace after the write proof.
        while True:time.sleep(1)
    return 23 if mode=="failure" else 0


def ci_launch(cmd,mode):
    p=subprocess.Popen(cmd,env={"PATH":"/usr/sbin:/usr/bin:/sbin:/bin","LC_ALL":"C",
                                "GITHUB_ACTIONS":"true"},stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE,start_new_session=True)
    prefix=b""
    try:
        if mode=="signal":
            deadline=time.monotonic()+40
            while b"R8_CI_LAYER_WRITE_ISOLATED=PASS" not in prefix:
                require(time.monotonic()<deadline,"R8_CI_SIGNAL_MARKER_TIMEOUT")
                ready,_,_=select.select([p.stdout],[],[],1)
                if ready:
                    chunk=os.read(p.stdout.fileno(),4096)
                    require(bool(chunk),"R8_CI_SIGNAL_EOF")
                    prefix+=chunk
                    require(len(prefix)<=65536,"R8_CI_SIGNAL_OUTPUT")
            os.killpg(p.pid,signal.SIGKILL)
        raw,_=p.communicate(timeout=40)
        return p.returncode,prefix+raw
    except BaseException:
        try:os.killpg(p.pid,signal.SIGKILL)
        except ProcessLookupError:pass
        p.communicate(timeout=15)
        raise


def ci():
    require(os.environ.get("GITHUB_ACTIONS")=="true" and os.geteuid()==0,
            "R8_CI_ONLY")
    for mode,expected in (("success",0),("failure",23),("signal",137)):
        with tempfile.TemporaryDirectory(prefix="frfinance-f2b-mount-ci-",dir="/tmp") as d:
            root=Path(d);root.chmod(0o711)
            original,candidate=fixture_pair(root)
            # Work is outside the read-only parent mount.
            with tempfile.TemporaryDirectory(prefix="frfinance-f2b-r8-ci-",dir="/tmp") as w:
                work=Path(w);work.chmod(0o711)
                before=(manifest(original),manifest(candidate))
                rc,raw=ci_launch(["unshare","--mount","--pid","--fork",
                    "--kill-child=SIGKILL","--mount-proc","--propagation","private",
                    sys.executable,"-B",str(Path(__file__).resolve()),"--ci-worker",
                    str(original),str(candidate),str(work),
                    os.readlink("/proc/self/ns/mnt"),mode],mode)
                require(rc in ({expected,-9} if mode=="signal" else {expected})
                        and b"R8_CI_LAYER_WRITE_ISOLATED=PASS" in raw,
                        "R8_CI_WORKER_EXIT_"+mode.upper())
                require((manifest(original),manifest(candidate))==before,
                        "R8_CI_HOST_CONTENT_DRIFT")
                require(not original.is_mount() and not candidate.is_mount()
                        and not (work/"lower").is_mount(),"R8_CI_HOST_MOUNT_LEAK")
                print("R8_CI_ROLLBACK_"+mode.upper()+"=PASS",flush=True)
    print("R8_COW_ROLLBACK_CI=3_OF_3_PASS",flush=True)


if __name__=="__main__":
    if sys.argv[1:]==["--ci"]:
        ci()
    elif len(sys.argv)==7 and sys.argv[1]=="--ci-worker":
        sys.exit(ci_worker(*(Path(p) for p in sys.argv[2:5]),*sys.argv[5:]))
    else:
        raise SystemExit("R8_INVALID_MODE")
