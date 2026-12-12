#!/usr/bin/env python3
"""R26: authenticated physical backup inventory; disposable CI adapter only.

A pinned Ed25519 public key and exact expected cluster/target bind a canonical
inventory of encrypted base and WAL envelopes. This is not external attestation
or proof of key separation, retention, or recovery performance in production.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile

import frfinance_m18_15_f3b4_r24 as prior
r=prior.r
b=r.b
req=b.req
BASE="base.tar.age"
MANIFEST="backup_manifest"
INDEX="inventory.json"
SIG="inventory.sig"
PUB="inventory.pub"
MAX_INDEX=1024*1024
MAX_BASE=512*1024*1024

def canonical(x):
    return json.dumps(x,sort_keys=True,separators=(",",":"),ensure_ascii=True).encode("ascii")

def digest_file(path,limit):
    """Read bounded regular private files, refusing links and mutation."""
    req(isinstance(path,Path) and path.is_absolute() and path.parent.resolve(strict=True)==path.parent,"R26_PATH")
    with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),"rb") as f:
        st=os.fstat(f.fileno())
        req(stat.S_ISREG(st.st_mode) and st.st_uid==os.geteuid() and not st.st_mode&0o077
            and st.st_nlink==1 and 0<st.st_size<=limit,"R26_FILE")
        h=hashlib.sha256();total=0
        while True:
            part=f.read(1024*1024)
            if not part:break
            total+=len(part);req(total<=limit,"R26_LIMIT");h.update(part)
        req(total==st.st_size and r.ident(st)==r.ident(os.fstat(f.fileno()))==
            r.ident(path.lstat()),"R26_DRIFT")
        return {"bytes":total,"sha256":h.hexdigest()}

def entry(x,limit):
    req(type(x) is dict and set(x)=={"bytes","sha256"}
        and type(x["bytes"]) is int and 0<x["bytes"]<=limit
        and type(x["sha256"]) is str and r.HASH.fullmatch(x["sha256"]),"R26_ENTRY")

def parse(raw,system,target,size,recipient):
    req(type(raw) is bytes and 0<len(raw)<=MAX_INDEX,"R26_INDEX_SIZE")
    x=json.loads(raw,object_pairs_hook=b.cap.unique)
    req(type(x) is dict and set(x)=={"schema","system","target","segment_bytes","recipient","base","pg_manifest","wal"}
        and canonical(x)==raw and x["schema"]=="FRFINANCE_R26_V1","R26_INDEX")
    req(type(system) is int and type(size) is int and type(x["system"]) is int
        and type(x["segment_bytes"]) is int and (x["system"],x["target"],x["segment_bytes"],x["recipient"])==
        (system,target,size,recipient) and type(recipient) is str and r.RECIPIENT.fullmatch(recipient),"R26_SCOPE")
    entry(x["base"],MAX_BASE);entry(x["pg_manifest"],MAX_INDEX)
    req(type(x["wal"]) is list and 0<len(x["wal"])<=4096,"R26_WAL_COUNT")
    segments=[]
    for z in x["wal"]:
        req(type(z) is dict and set(z)=={"name","file"},"R26_WAL_ENTRY")
        entry(z["file"],prior.LIMIT)
        segments.append(r.Segment(system,z["name"],size,"0"*64))
    r.chain(segments)
    req(target in {z.name for z in segments},"R26_TARGET_MISSING")
    return x

def verify_files(root,x):
    """Exact ciphertext inventory; no extra or missing WAL files accepted."""
    req(digest_file(root/BASE,MAX_BASE)==x["base"],"R26_BASE_DIGEST")
    vault=root/"vault"
    b.cap.private_dir(vault,os.geteuid())
    expected={prior.name(r.Segment(x["system"],z["name"],x["segment_bytes"],"0"*64)):z["file"] for z in x["wal"]}
    req(set(expected)=={p.name for p in vault.iterdir()},"R26_INVENTORY_SET")
    for name,meta in expected.items():
        req(digest_file(vault/name,prior.LIMIT)==meta,"R26_WAL_DIGEST")

def openssl_context(prefix,home):
    """Only the known native Termux toolchain or the Linux system binary.

    Do not trust caller PATH or OpenSSL/loader environment overrides.
    A partial native identity is a configuration error, never a fallback.
    """
    native=b.cap.PREFIX
    native_home=b.cap.HOME
    if prefix==str(native) or home==native_home:
        req(prefix==str(native) and home==native_home,"R26_NATIVE_SCOPE")
        return native/"bin/openssl",{"PATH":str(native/"bin"),"HOME":str(native_home),"LC_ALL":"C"}
    return Path("/usr/bin/openssl"),{"PATH":"/usr/bin:/bin","LC_ALL":"C"}

def checked(cmd):
    req(type(cmd) is list and bool(cmd) and cmd[0]=="openssl","R26_OPENSSL_SCOPE")
    exe,env=openssl_context(os.environ.get("PREFIX"),Path.home())
    req(exe.is_file() and os.access(exe,os.X_OK),"R26_OPENSSL_REQUIRED")
    subprocess.run([str(exe),*cmd[1:]],check=True,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL,timeout=30,env=env)

def verify_signature(raw,sig,pub,pin):
    req(type(raw) is bytes and 0<len(raw)<=MAX_INDEX and type(sig) is bytes and len(sig)==64
        and type(pub) is bytes and 0<len(pub)<=1024 and type(pin) is str
        and r.HASH.fullmatch(pin) and b.sha(pub)==pin,"R26_SIGNATURE_SCOPE")
    # These files hold only public metadata, never a private key or plaintext DB.
    with tempfile.TemporaryDirectory(prefix="r26-verify-") as tmp:
        path=Path(tmp)
        for name,value in ((INDEX,raw),(SIG,sig),(PUB,pub)):
            (path/name).write_bytes(value)
        try:
            checked(["openssl","pkeyutl","-verify","-pubin","-inkey",str(path/PUB),
                     "-rawin","-in",str(path/INDEX),"-sigfile",str(path/SIG)])
        except subprocess.CalledProcessError:
            raise b.Blocked("R26_SIGNATURE") from None

def ci_create(root,system,target):
    vault=root/"vault";recipient=b.checked(["/usr/bin/age-keygen","-y",str(root/"recovery.key")],
        env=prior.ENV,limit=256,reason="R26_RECIPIENT").decode().strip()
    x={"schema":"FRFINANCE_R26_V1","system":system,"target":target,"segment_bytes":prior.SIZE,
       "recipient":recipient,"base":digest_file(root/BASE,MAX_BASE),
       "pg_manifest":digest_file(root/"recovery"/MANIFEST,MAX_INDEX),"wal":[]}
    # pg_basebackup creates its manifest with owner-only permissions; no chmod
    # on any real database. CI fixture only.
    for path in sorted(vault.iterdir()):
        m=re.fullmatch(r"R23_WAL_([0-9a-f]{16})_([0-9A-F]{24})\.age\.r24",path.name)
        req(m and int(m[1],16)==system,"R26_CI_WAL_NAME")
        x["wal"].append({"name":m[2],"file":digest_file(path,prior.LIMIT)})
    raw=canonical(x);parse(raw,system,target,prior.SIZE,recipient);verify_files(root,x)
    with (root/INDEX).open("xb") as f:f.write(raw)
    key=root/"ci-signer.key"
    checked(["openssl","genpkey","-algorithm","ED25519","-out",str(key)])
    checked(["openssl","pkey","-in",str(key),"-pubout","-out",str(root/PUB)])
    checked(["openssl","pkeyutl","-sign","-inkey",str(key),"-rawin","-in",str(root/INDEX),"-out",str(root/SIG)])
    # Delete only the ephemeral CI signing key; restore has public key only.
    key.unlink()

def ci_review(root,system,target,pin,*,restored=False):
    raw=(root/INDEX).read_bytes();sig=(root/SIG).read_bytes();pub=(root/PUB).read_bytes()
    verify_signature(raw,sig,pub,pin)
    recipient=b.checked(["/usr/bin/age-keygen","-y",str(root/"recovery.key")],
        env=prior.ENV,limit=256,reason="R26_RECIPIENT").decode().strip()
    x=parse(raw,system,target,prior.SIZE,recipient);verify_files(root,x)
    if restored:
        req(digest_file(root/"recovery"/MANIFEST,MAX_INDEX)==x["pg_manifest"],"R26_PG_MANIFEST")
        print("R26_CI_RESTORED_MANIFEST_BINDING=PASS")
    else:print("R26_CI_SIGNED_CIPHERTEXT_INVENTORY=PASS")

if __name__=="__main__":
    try:
        os.umask(0o077)
        req(len(sys.argv) in (5,6),"R26_CI_MODE")
        root=prior.ci_root(sys.argv[2]);system=int(sys.argv[3]);target=sys.argv[4]
        if sys.argv[1]=="--ci-create" and len(sys.argv)==5:ci_create(root,system,target)
        elif sys.argv[1] in ("--ci-review","--ci-restored") and len(sys.argv)==6:
            ci_review(root,system,target,sys.argv[5],restored=sys.argv[1]=="--ci-restored")
        else:raise b.Blocked("R26_CI_MODE")
    except Exception:
        print("R26_CI_OPERATION=BLOCKED",file=sys.stderr);sys.exit(1)
