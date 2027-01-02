#!/usr/bin/env python3
"""Disposable, networkless PG18 CI only: no service starts."""
import io
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import frfinance_m18_15_f3b4_r70_physical_backup as r
import frfinance_m18_15_f2b_readonly_supervisor as old
import frfinance_m18_15_f3b4_backup as backup

def main():
    assert os.environ.get("GITHUB_ACTIONS")=="true" and os.geteuid()!=0
    assert not Path("/var/lib/postgresql/18/frfinance").exists()
    with tempfile.TemporaryDirectory(prefix="frfinance-r70-ci-",dir="/tmp") as tmp:
        work=Path(tmp);source=work/"source";dest=work/"reconstruction"
        subprocess.run(["initdb","-D",str(source),"--data-checksums","--no-locale"],check=True,stdout=subprocess.DEVNULL)
        m=old.manifest(source);size=sum(p.stat().st_size for p in source.rglob("*") if p.is_file())
        plan="a"*64;raw=r.capture(source);frame=r.pack(raw,plan,(*m,size))
        key=work/"ci-key";subprocess.run(["age-keygen","-o",str(key)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        recipient=subprocess.check_output(["age-keygen","-y",str(key)],text=True).strip()
        cipher=backup.encrypt(shutil.which("age"),frame,["-r",recipient],os.environ.copy())
        _,archive=r.unpack(backup.decrypt(shutil.which("age"),cipher,["-i",str(key)],os.environ.copy()),plan)
        dest.mkdir(mode=0o700)
        with tarfile.open(fileobj=io.BytesIO(archive),mode="r:gz") as t:
            t.extractall(dest,filter="fully_trusted")
        assert old.manifest(dest)==m and old.manifest(source)==m
        subprocess.run(["pg_checksums","--check","-D",str(dest)],check=True,stdout=subprocess.DEVNULL)
        assert not (dest/"postmaster.pid").exists() and not (source/"postmaster.pid").exists()
        print("R70_CI_PG18_ENCRYPTED_PHYSICAL_RECONSTRUCTION=PASS",flush=True)
        print("R70_CI_SOURCE_MANIFEST_UNCHANGED=PASS",flush=True)
        print("R70_CI_PG18_OFFLINE_CHECKSUMS=PASS",flush=True)
if __name__=="__main__":main()
