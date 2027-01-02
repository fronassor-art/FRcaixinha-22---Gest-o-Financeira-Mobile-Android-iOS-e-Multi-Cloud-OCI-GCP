"""Pinned Caddy preparation only. Never installs or starts a service."""
import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import stat

BASE_CONFIG="497b005bbbb4a9b86e1780d4c854e19b135dd7823720005c20b1a9bba0c39c51"
BASE_GATE="441ebe8bfb102a881ad130d6a903ad2e089d3f225b0f4360d08152cd918ff9f9"
SERVER="frfinance_r105c386_identity_only"
LISTEN="unix//run/frfinance-mp-identity/caddy.sock|0660"
HOST="frfinance-mp-identity.internal"
PROVIDER="api.mercadolibre.com"

def digest(data):
    return hashlib.sha256(data).hexdigest()

def unique(items):
    d={}
    for k,v in items:
        if k in d: raise ValueError("duplicate JSON key")
        d[k]=v
    return d

def compose(base):
    if type(base) is not dict or base.get("admin",{}).get("disabled") is not True:
        raise ValueError("CADDY_ADMIN_NOT_DISABLED")
    candidate=copy.deepcopy(base)
    servers=candidate["apps"]["http"]["servers"]
    if set(servers)!={"srv0"} or servers["srv0"].get("listen")!=["10.0.1.46:443"]:
        raise ValueError("CADDY_LISTENER_SCOPE")
    servers[SERVER]={
        "listen":[LISTEN],"automatic_https":{"disable":True},
        "read_timeout":"6s","read_header_timeout":"3s","write_timeout":"10s",
        "routes":[
            {"match":[{"host":[HOST],"method":["GET"],"path":["/users/me"],
                       "expression":"{http.request.uri} == '/users/me'"}],
             "handle":[{"handler":"reverse_proxy",
                        "rewrite":{"method":"GET","uri":"/users/me?"},
                        "upstreams":[{"dial":PROVIDER+":443"}],
                        "transport":{"protocol":"http","dial_timeout":"4s",
                                     "response_header_timeout":"5s",
                                     "tls":{"server_name":PROVIDER}},
                        "headers":{"request":{"set":{"Host":[PROVIDER],"Accept-Encoding":["identity"]},
                                              "delete":["Cookie","Proxy-Authorization","X-Fr-Identity-Probe"]}}}],
             "terminal":True},
            {"handle":[{"handler":"static_response","status_code":404}],"terminal":True}
        ]}
    check=copy.deepcopy(candidate)
    del check["apps"]["http"]["servers"][SERVER]
    if check!=base: raise ValueError("UNEXPECTED_DELTA")
    return candidate

def prepare(config,gate):
    if digest(config)!=BASE_CONFIG or digest(gate)!=BASE_GATE:
        raise ValueError("PREDECESSOR_HASH_MISMATCH")
    out=(json.dumps(compose(json.loads(config,object_pairs_hook=unique)),
                    sort_keys=True,separators=(",",":"))+"\n").encode()
    old=BASE_CONFIG.encode()
    if gate.count(old)!=1:
        raise ValueError("GATE_HASH_SCOPE")
    new_gate=gate.replace(old,digest(out).encode(),1)
    if new_gate.replace(digest(out).encode(),old,1)!=gate:
        raise ValueError("GATE_SCOPE")
    compile(new_gate,"candidate-gate","exec")
    return out,new_gate

def read_root_file(path):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC|os.O_NONBLOCK)
    try:
        before=os.fstat(fd)
        if (not stat.S_ISREG(before.st_mode) or before.st_uid!=0 or before.st_gid!=0
                or before.st_nlink!=1 or before.st_mode&0o022 or before.st_size>1048576):
            raise ValueError("UNSAFE_INPUT")
        with os.fdopen(fd,"rb",closefd=False) as stream:
            data=stream.read(1048577)
        after=os.fstat(fd)
        if len(data)!=before.st_size or before.st_ctime_ns!=after.st_ctime_ns:
            raise ValueError("INPUT_CHANGED")
        return data
    finally:
        os.close(fd)

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--output",type=Path,required=True)
    out=p.parse_args().output
    if os.geteuid()!=0 or out!=Path("/var/backups/frfinance-r105c386-prepared"):
        raise ValueError("OUTPUT_SCOPE")
    parent=out.parent.lstat()
    if not stat.S_ISDIR(parent.st_mode) or parent.st_uid!=0 or parent.st_mode&0o022:
        raise ValueError("UNSAFE_BACKUP_PARENT")
    config=read_root_file("/etc/frfinance-r105c53-caddy.json")
    gate=read_root_file("/etc/frfinance-r105c53-caddy-gate.py")
    candidate,candidate_gate=prepare(config,gate)
    os.umask(0o077)
    out.mkdir(mode=0o700)
    files={"original.json":config,"original-gate.py":gate,"candidate.json":candidate,
           "candidate-gate.py":candidate_gate}
    files["manifest.json"]=(json.dumps({k:digest(v) for k,v in files.items()},
                                        sort_keys=True)+"\n").encode()
    for name,data in files.items():
        fd=os.open(out/name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
        with os.fdopen(fd,"wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
    print("R105C386_CADDY=CANDIDATE_ONLY")
    print("BINARY_VALIDATION=NOT_ATTESTED")
    print("DEPLOYMENT=NONE")

if __name__=="__main__":
    try:
        main()
    except Exception as error:
        print("CANDIDATE_ERROR_CLASS="+type(error).__name__)
        raise SystemExit(1)
