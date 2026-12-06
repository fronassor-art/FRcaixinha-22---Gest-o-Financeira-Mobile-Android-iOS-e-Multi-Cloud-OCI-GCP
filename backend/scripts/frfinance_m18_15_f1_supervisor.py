#!/usr/bin/env python3
"""M18-15-F1: signed Ubuntu package, disposable synthetic HTTPS rehearsal.
No installation, host networking changes, real backend, DB or secret access.
"""
import hashlib
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import http.client
import importlib.util
import json
import os
from pathlib import Path
import platform
import pwd
import re
import shutil
import signal
import socket
import stat
import struct
import subprocess
import sys
import tempfile

BASE_ENV = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C"}
HOST_ID = "f5e2939b6af5"
PORTS = {80, 443, 5433, 8000, 8443, 2019}
KEYRING = Path("/usr/share/keyrings/ubuntu-archive-keyring.gpg")
ARCHIVE_FINGERPRINT = "F6ECB3762474EDA9D21B7022871920D1991BC93C"
ROOT = Path(__file__).resolve().parents[2]
MARKERS = ("PRIVATE_HTTPS_SYNTHETIC_ROUTE_MATRIX=PASS",
           "PRIVATE_HTTPS_NEGATIVE_ROUTES=12_OF_12_PASS",
           "PRIVATE_TLS_NEGATIVES=2_OF_2_PASS")


def req(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def digest(path):
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def command(args, env=None, cwd=None, limit=30):
    # A private process group; never signal existing host processes.
    p = subprocess.Popen([str(a) for a in args], env=env or BASE_ENV,
                         cwd=cwd, stdin=subprocess.DEVNULL,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         start_new_session=True)
    try:
        out, err = p.communicate(timeout=limit)
    except BaseException:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        p.communicate(timeout=10)
        raise
    if p.returncode != 0:
        # No arbitrary subprocess output: report only a fixed label and
        # allowlisted worker reasons (no paths, credentials or raw logs).
        label=Path(str(args[0])).name.upper().replace("-", "_")
        print("F1_SUBPROCESS="+label+" EXIT="+str(p.returncode),flush=True)
        if label=="UNSHARE":
            for line in out.decode("utf-8",errors="replace").splitlines():
                if re.fullmatch(r"F1_(?:BLOCKED|REASON)=[A-Za-z0-9_]+",line):
                    print(line,flush=True)
        raise RuntimeError("COMMAND_FAILED_"+label)
    req(len(out) <= 8 * 1024 * 1024, "COMMAND_OUTPUT_LIMIT")
    return out.decode("utf-8", errors="strict")


def package_record(raw, version, arch):
    matches = set()
    for para in raw.strip().split("\n\n"):
        fields = {}
        for line in para.splitlines():
            if line and not line[0].isspace() and ": " in line:
                k, v = line.split(": ", 1)
                req(k not in fields, "PACKAGE_DUPLICATE_FIELD")
                fields[k] = v
        if (fields.get("Package"), fields.get("Version"), fields.get("Architecture")) != ("caddy", version, arch):
            continue
        sha, size = fields.get("SHA256", ""), fields.get("Size", "")
        req(re.fullmatch("[0-9a-f]{64}", sha) and size.isdecimal()
            and 0 < int(size) <= 100_000_000, "PACKAGE_METADATA")
        matches.add((sha, int(size)))
    req(len(matches) == 1, "PACKAGE_HASH_AMBIGUOUS_OR_MISSING")
    return next(iter(matches))


def verify_package(path, sha, size):
    st = path.lstat()
    req(stat.S_ISREG(st.st_mode) and st.st_size == size and digest(path) == sha,
        "PACKAGE_INTEGRITY")


def copy_download(source, dest, size):
    # The download directory belongs to _apt. Never follow a swapped symlink
    # or special file, never copy more than the signed package length.
    fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as src:
        st = os.fstat(src.fileno())
        req(stat.S_ISREG(st.st_mode) and st.st_size == size, "DOWNLOAD_SOURCE")
        out = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(out, "wb") as dst:
            remaining = size
            while remaining:
                data = src.read(min(remaining, 1024*1024))
                req(bool(data), "DOWNLOAD_TRUNCATED")
                dst.write(data)
                remaining -= len(data)
            req(not src.read(1), "DOWNLOAD_GREW")


def verify_elf(path, arch):
    st = path.lstat()
    req(stat.S_ISREG(st.st_mode) and not st.st_mode & 0o6022
        and st.st_mode & 0o111, "BINARY_MODE")
    with path.open("rb") as f:
        h = f.read(64)
    req(len(h) == 64 and h[:6] == b"\x7fELF\x02\x01"
        and struct.unpack_from("<H", h, 18)[0] == {"arm64": 183, "amd64": 62}[arch],
        "BINARY_ELF_ARCH")


def parent_custody_ok(m):
    return stat.S_ISDIR(m.st_mode) and m.st_uid==0 and not m.st_mode&0o022


def enforce_parent_custody(path, metadata, ci):
    if parent_custody_ok(metadata):
        return
    print("ARCHIVE_KEYRING_PARENT_REVIEW="+str(path),flush=True)
    print("ARCHIVE_KEYRING_PARENT_MODE="+format(stat.S_IMODE(metadata.st_mode),"04o"),flush=True)
    # Hosted CI has an ephemeral, sudo-capable runner. Its directory custody
    # is not an Oracle attestation. In CI only, use a protected snapshot
    # and require the independently pinned signature for every InRelease.
    req(ci and stat.S_ISDIR(metadata.st_mode), "ARCHIVE_KEYRING_PARENT_CUSTODY")


def enforce_keyring_source(metadata, ci, reason):
    # Only the ephemeral CI may consume a writable public-key source as
    # untrusted bytes. Oracle must reject it before any package acquisition.
    req(stat.S_ISREG(metadata.st_mode) and metadata.st_uid==0, reason)
    if metadata.st_mode & 0o022:
        print("ARCHIVE_KEYRING_SOURCE_MODE="+format(stat.S_IMODE(metadata.st_mode),"04o"),flush=True)
        req(ci, reason)
        print("ARCHIVE_KEYRING_SOURCE_TRUST=UNTRUSTED_CI_INPUT",flush=True)


def verify_public_key_identity(raw):
    primary=set()
    pending=False
    for line in raw.splitlines():
        fields=line.split(":")
        kind=fields[0]
        req(kind not in ("sec","ssb"),"ARCHIVE_KEYRING_SECRET_RECORD")
        if kind=="pub":
            req(not pending,"ARCHIVE_KEYRING_MISSING_FINGERPRINT")
            pending=True
        elif kind=="sub":
            req(not pending,"ARCHIVE_KEYRING_MISSING_FINGERPRINT")
        elif kind=="fpr" and pending:
            req(len(fields)>9 and re.fullmatch("[0-9A-F]{40,64}",fields[9]),
                "ARCHIVE_KEYRING_FINGERPRINT_FORMAT")
            primary.add(fields[9])
            pending=False
    req(not pending and ARCHIVE_FINGERPRINT in primary,"ARCHIVE_KEYRING_PIN_MISSING")


def trusted_keyring(work, ci):
    st=KEYRING.lstat()
    print("ARCHIVE_KEYRING_TYPE="+("SYMLINK" if stat.S_ISLNK(st.st_mode) else
          "REGULAR" if stat.S_ISREG(st.st_mode) else "OTHER"),flush=True)
    print("ARCHIVE_KEYRING_ROOT_OWNER="+("YES" if st.st_uid==0 else "NO"),flush=True)
    req(st.st_uid==0 and (stat.S_ISLNK(st.st_mode) or stat.S_ISREG(st.st_mode)),
        "ARCHIVE_KEYRING_ORIGINAL_METADATA")
    target=KEYRING.resolve(strict=True)
    req(target.parent in (Path("/usr/share/keyrings"),Path("/etc/apt/trusted.gpg.d")),
        "ARCHIVE_KEYRING_TARGET_SCOPE")
    for p in sorted(set(KEYRING.parents)|set(target.parents)):
        enforce_parent_custody(p,p.lstat(),ci)
    m=target.lstat()
    enforce_keyring_source(m,ci,"ARCHIVE_KEYRING_TARGET_CUSTODY")
    for p in set((KEYRING,target)):
        req(command(["dpkg-query","-S",p]).strip()=="ubuntu-keyring: "+str(p),
            "ARCHIVE_KEYRING_PACKAGE_OWNERSHIP")
    # The CI source may be replaced by another process with access to
    # ancestor directories; validate the opened descriptor and snapshot it.
    # Do not trust snapshot contents by pathname alone: APT and gpgv must
    # both verify the pinned Canonical fingerprint.
    fd=os.open(target,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as src:
        m=os.fstat(src.fileno())
        enforce_keyring_source(m,ci,"ARCHIVE_KEYRING_OPEN_CUSTODY")
        req(0<m.st_size<=1024*1024,"ARCHIVE_KEYRING_SOURCE_SIZE")
        data=src.read(1024*1024+1)
        req(len(data)==m.st_size,"ARCHIVE_KEYRING_SNAPSHOT_SIZE")
    dest=work/"ubuntu-archive-snapshot.gpg"
    fd=os.open(dest,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o644)
    with os.fdopen(fd,"wb") as out:
        out.write(data)
        os.fchmod(out.fileno(),0o444)
    m=dest.lstat()
    req(stat.S_ISREG(m.st_mode) and m.st_uid==0 and stat.S_IMODE(m.st_mode)==0o444
        and parent_custody_ok(work.lstat()),"ARCHIVE_KEYRING_SNAPSHOT_CUSTODY")
    gpg_home=work/"gpg-home"
    gpg_home.mkdir(mode=0o700)
    listing=command(["gpg","--no-options","--batch","--homedir",gpg_home,
                     "--with-colons","--fingerprint","--show-keys",dest],limit=30)
    verify_public_key_identity(listing)
    print("ARCHIVE_KEYRING_PIN_PRESENT=PASS",flush=True)
    print("ARCHIVE_KEYRING_SNAPSHOT_SHA256="+digest(dest),flush=True)
    print("ARCHIVE_KEYRING_CUSTODY="+("CI_SNAPSHOT_ONLY" if ci else "HOST_STRICT_PASS"),flush=True)
    return dest


def verify_signature_status(raw):
    signatures=[line.split() for line in raw.splitlines()
                if line.startswith("[GNUPG:] VALIDSIG ")]
    req(bool(signatures) and all(len(a)>=12 and a[-1]==ARCHIVE_FINGERPRINT
                                 for a in signatures), "ARCHIVE_SIGNER_FINGERPRINT")


def archive_mirrors(arch, ci):
    req((arch,ci) in (("amd64",True),("arm64",False)), "PACKAGE_ARCH_MODE")
    if ci:
        return ("https://security.ubuntu.com/ubuntu",
                "https://archive.ubuntu.com/ubuntu")
    return ("https://ports.ubuntu.com/ubuntu-ports",)


def signed_index_update(apt, conf, sources, keyring, arch, ci, env):
    # Retry only a timed-out transport, never a rejected APT/signature
    # check. Each attempt uses fresh index state, still verified by APT
    # and independently by the caller's pinned gpgv checks.
    mirrors=archive_mirrors(arch,ci)
    original_conf=conf.read_text()
    lists=apt/"lists"
    anchor=f'Dir::State::lists "{lists}";'
    req(original_conf.count(anchor)==1,"APT_LISTS_ANCHOR")
    for index,mirror in enumerate(mirrors):
        if index:
            lists=apt/"lists-ci-retry"
            lists.mkdir(mode=0o755)
        sources.write_text("".join(
            f"deb [arch={arch} signed-by={keyring},{ARCHIVE_FINGERPRINT}] {mirror} {suite} universe\n"
            for suite in ("noble","noble-updates","noble-security")))
        contents=original_conf.replace(anchor,f'Dir::State::lists "{lists}";')
        if ci:
            # Hosted CI only: avoid IPv6 routing stalls and unused metadata.
            contents+='\nAcquire::ForceIPv4 "true";\nAcquire::IndexTargets::deb::DEP-11::DefaultEnabled "false";\n'
            conf.write_text(contents)
        try:
            print("F1_INDEX_ATTEMPT="+str(index+1),flush=True)
            command(["apt-get","update"],env=env,limit=120 if ci else 240)
        except subprocess.TimeoutExpired:
            if index+1==len(mirrors):
                raise
            print("F1_INDEX_RETRY=TIMEOUT_FRESH_LISTS",flush=True)
            continue
        return lists
    raise RuntimeError("APT_INDEX_UNREACHABLE")


CI_LISTS=Path("/var/lib/apt/lists")
CI_SUITES=("noble","noble-updates","noble-security")
CI_INDEX_MAX=160*1024*1024

def release_index(raw,suite,now):
    fields={}
    name=None
    for line in raw.splitlines():
        if line.startswith((" ","\t")):
            req(name is not None,"CI_RELEASE_CONTINUATION")
            fields[name]+="\n"+line.strip()
        elif line:
            req(": " in line or line.endswith(":"),"CI_RELEASE_FIELD")
            name,value=line.split(":",1)
            req(name not in fields,"CI_RELEASE_DUPLICATE")
            fields[name]=value.strip()
    req(suite in CI_SUITES and fields.get("Origin")=="Ubuntu"
        and fields.get("Suite")==suite and fields.get("Codename")=="noble"
        and "amd64" in fields.get("Architectures","").split()
        and "universe" in fields.get("Components","").split(),"CI_RELEASE_SCOPE")
    def date(name):
        value=parsedate_to_datetime(fields[name])
        req(value.tzinfo is not None,"CI_RELEASE_DATE")
        return value
    req(date("Date")<=now+timedelta(seconds=10),"CI_RELEASE_FUTURE")
    if "Valid-Until" in fields:
        req(now<=date("Valid-Until"),"CI_RELEASE_EXPIRED")
    matches=[]
    for line in fields.get("SHA256","").splitlines():
        parts=line.split()
        if len(parts)==3 and parts[2]=="universe/binary-amd64/Packages":
            sha,size,_=parts
            req(re.fullmatch("[0-9a-f]{64}",sha) and size.isdecimal()
                and 0<int(size)<=CI_INDEX_MAX,"CI_INDEX_RECORD")
            matches.append((sha,int(size)))
    req(len(matches)==1,"CI_INDEX_RECORD_COUNT")
    return matches[0]

def ci_index_pair(directory,suite):
    req(suite in CI_SUITES,"CI_SUITE")
    suffix="_dists_"+suite+"_InRelease"
    pairs=[]
    for release in sorted(directory.glob("*"+suffix)):
        prefix=release.name[:-len("InRelease")]
        for ext in ("",".lz4",".xz",".gz",".zst"):
            index=directory/(prefix+"universe_binary-amd64_Packages"+ext)
            if index.exists() or index.is_symlink():
                pairs.append((release,index))
    req(len(pairs)==1,"CI_INDEX_PAIR_COUNT")
    return pairs[0]

def copy_ci_input(src,dst,maximum):
    st=src.lstat()
    req(stat.S_ISREG(st.st_mode) and 0<st.st_size<=maximum,"CI_INPUT_SCOPE")
    copy_download(src,dst,st.st_size)

def index_packages(path):
    # Consume only the already independently authenticated Packages file.
    # Retain all Caddy versions, reject ambiguous metadata.
    found={}
    with path.open("r",encoding="utf-8",errors="strict") as f:
        fields=[]
        for line in f:
            if line.strip():
                fields.append(line)
                continue
            if fields:
                parse_caddy_stanza("".join(fields),found)
                fields=[]
        if fields:
            parse_caddy_stanza("".join(fields),found)
    return found

def parse_caddy_stanza(raw,found):
    if "Package: caddy" not in raw.splitlines() or "Architecture: amd64" not in raw.splitlines():
        return
    versions=[l[9:] for l in raw.splitlines() if l.startswith("Version: ")]
    req(len(versions)==1 and re.fullmatch(r"[0-9][A-Za-z0-9.+:~\-]*",versions[0]),"CI_PACKAGE_VERSION")
    version=versions[0]
    record=package_record(raw,version,"amd64")
    req(version not in found or found[version]==record,"CI_PACKAGE_CONFLICT")
    found[version]=record

def select_ci_package(records):
    req(bool(records),"CI_PACKAGE_MISSING")
    merged={}
    for record in records:
        for version,meta in record.items():
            req(version not in merged or merged[version]==meta,"CI_PACKAGE_CONFLICT")
            merged[version]=meta
    req(bool(merged),"CI_PACKAGE_MISSING")
    best=None
    for version in sorted(merged):
        if best is None:
            best=version
            continue
        p=subprocess.run(["/usr/bin/dpkg","--compare-versions",version,"gt",best],
            env=BASE_ENV,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,timeout=10)
        req(p.returncode in (0,1),"CI_VERSION_COMPARISON")
        if p.returncode==0:
            best=version
    return best,*merged[best]

def verified_ci_package(work,keyring):
    req(os.environ.get("GITHUB_ACTIONS")=="true" and platform.machine()=="x86_64"
        and os.geteuid()==0,"CI_PACKAGE_MODE")
    # Public, untrusted inputs from the existing successful APT step of
    # THIS runner. No shared cache and no new network acquisition. APT
    # already checked the releases; independently reproduce their
    # signatures, freshness, package-index and .deb hash chain here.
    source=Path(os.environ.get("FR_FINANCE_F1_CI_PACKAGE",""))
    req(source.is_absolute() and source.name=="caddy.deb"
        and source.parent.name=="frfinance-f1-input","CI_PACKAGE_INPUT")
    area=work/"signed-ci"
    area.mkdir(mode=0o700)
    records=[]
    for suite in CI_SUITES:
        release,index=ci_index_pair(CI_LISTS,suite)
        slot=area/suite
        slot.mkdir(mode=0o700)
        sealed=slot/"InRelease"
        plain=slot/"Release"
        copy_ci_input(release,sealed,2*1024*1024)
        verify_signature_status(command(["gpgv","--homedir",work/"gpg-home",
            "--status-fd","1","--keyring",keyring,"--output",plain,sealed],limit=30))
        req(plain.is_file() and 0<plain.stat().st_size<=2*1024*1024,"CI_RELEASE_SIZE")
        sha,size=release_index(plain.read_text(encoding="utf-8"),suite,datetime.now(timezone.utc))
        packed=slot/("Packages"+index.suffix if index.suffix in (".lz4",".xz",".gz",".zst") else "Packages.input")
        copy_ci_input(index,packed,CI_INDEX_MAX)
        decoded=slot/"Packages.verified"
        with decoded.open("xb") as output:
            subprocess.run(["/usr/bin/prlimit","--fsize="+str(size)+":"+str(size),"--",
                "/usr/lib/apt/apt-helper","cat-file",str(packed)],
                env=BASE_ENV,stdin=subprocess.DEVNULL,stdout=output,
                stderr=subprocess.DEVNULL,timeout=90,check=True)
        verify_package(decoded,sha,size)
        records.append(index_packages(decoded))
        print("F1_CI_SIGNED_INDEX="+suite.upper()+"_PASS",flush=True)
    print("UBUNTU_ARCHIVE_SIGNER_FINGERPRINT=PASS",flush=True)
    version,sha,size=select_ci_package(records)
    dest=work/"package.deb"
    copy_download(source,dest,size)
    verify_package(dest,sha,size)
    print("F1_CI_PACKAGE_SOURCE=SAME_RUNNER_SIGNED_INDEX_CHAIN",flush=True)
    return version,sha,size,dest


def acquire_oracle_package(work,keyring,arch,ci):
    req((arch,ci)==("arm64",False),"ORACLE_PACKAGE_SCOPE")
    # No host APT config, hooks, cached lists, dpkg status, or third-party sources.
    apt = work / "apt"
    apt.mkdir(mode=0o755)
    for name in ("lists", "cache", "archives", "download", "trusted-empty"):
        (apt / name).mkdir(mode=0o755)
    account = pwd.getpwnam("_apt")
    os.chown(apt / "download", account.pw_uid, account.pw_gid)
    (apt / "status").touch()
    sources = apt / "sources.list"
    conf = apt / "apt.conf"
    conf.write_text(f'''
Dir::Etc::main "/dev/null";
Dir::Etc::parts "/dev/null";
Dir::Etc::sourcelist "{sources}";
Dir::Etc::sourceparts "/dev/null";
Dir::Etc::preferences "/dev/null";
Dir::Etc::preferencesparts "/dev/null";
Dir::Etc::trusted "/dev/null";
Dir::Etc::trustedparts "{apt}/trusted-empty";
APT::Sandbox::User "_apt";
Dir::State "{apt}";
Dir::Log "{apt}";
Dir::State::status "{apt}/status";
Dir::State::lists "{apt}/lists";
Dir::State::extended_states "{apt}/extended_states";
Dir::Cache "{apt}/cache";
Dir::Cache::archives "{apt}/archives";
Dir::Cache::pkgcache "";
Dir::Cache::srcpkgcache "";
APT::Architecture "{arch}";
APT::Architectures {{ "{arch}"; }};
APT::Update::Error-Mode "any";
APT::Get::AllowUnauthenticated "false";
Acquire::AllowInsecureRepositories "false";
Acquire::AllowDowngradeToInsecureRepositories "false";
Acquire::Check-Date "true";
Acquire::Check-Valid-Until "true";
Acquire::Languages "none";
Acquire::Retries "1";
Acquire::https::Timeout "20";
Acquire::https::Verify-Peer "true";
Acquire::https::Verify-Host "true";
''')
    env = dict(BASE_ENV, APT_CONFIG=str(conf), HOME=str(work))
    lists=signed_index_update(apt,conf,sources,keyring,arch,ci,env)
    releases = sorted(lists.glob("*_InRelease"))
    req(len(releases) == 3, "SIGNED_RELEASE_COUNT")
    for p in releases:
        # Independent verification against the preinstalled Ubuntu archive keyring.
        verify_signature_status(command(["gpgv","--homedir",work/"gpg-home",
                                        "--status-fd","1","--keyring",keyring,p],limit=30))
    print("UBUNTU_ARCHIVE_SIGNER_FINGERPRINT=PASS",flush=True)
    out = command(["apt-cache", "policy", "caddy"], env=env)
    candidates = re.findall(r"^\s*Candidate: ([^\s]+)$", out, re.M)
    req(len(candidates) == 1 and re.fullmatch(r"[0-9][A-Za-z0-9.+:~\-]*", candidates[0]),
        "PACKAGE_CANDIDATE")
    version = candidates[0]
    sha, size = package_record(command(["apt-cache", "show", "caddy="+version], env=env), version, arch)
    command(["apt-get", "download", "caddy="+version], env=env, cwd=apt/"download", limit=180)
    files = list((apt/"download").glob("*.deb"))
    req(len(files) == 1 and stat.S_ISREG(files[0].lstat().st_mode), "PACKAGE_DOWNLOAD_COUNT")
    # Copy into a root-owned non-writable directory before verification/extraction.
    dest = work / "package.deb"
    copy_download(files[0], dest, size)
    verify_package(dest, sha, size)
    return version,sha,size,dest


def acquire(work, arch, ci):
    req((arch,ci) in (("amd64",True),("arm64",False)), "PACKAGE_ARCH_MODE")
    keyring=trusted_keyring(work,ci)
    if ci:
        version,sha,size,dest=verified_ci_package(work,keyring)
    else:
        version,sha,size,dest=acquire_oracle_package(work,keyring,arch,ci)
    for field, expected in (("Package","caddy"),("Version",version),("Architecture",arch)):
        req(command(["dpkg-deb","--field",dest,field]).strip() == expected, "DEB_CONTROL_MISMATCH")
    extract = work / "extracted"
    extract.mkdir(mode=0o755)
    command(["dpkg-deb","--extract",dest,extract], limit=60)
    binary = extract / "usr/bin/caddy"
    req(binary.resolve(strict=True) == binary, "BINARY_SYMLINK")
    verify_elf(binary, arch)
    print("UBUNTU_SIGNED_INDEXES=3_OF_3_PASS", flush=True)
    print("CADDY_PACKAGE_VERSION="+version, flush=True)
    print("CADDY_PACKAGE_ARCH="+arch, flush=True)
    print("CADDY_PACKAGE_SHA256="+sha, flush=True)
    print("CADDY_BINARY_SHA256="+digest(binary), flush=True)
    return binary


def vm_identity():
    conn = http.client.HTTPConnection("169.254.169.254", 80, timeout=5)
    try:
        conn.request("GET", "/opc/v2/instance/id", headers={"Authorization":"Bearer Oracle"})
        r = conn.getresponse()
        req(r.status == 200 and hashlib.sha256(r.read(4096).strip()).hexdigest()[:12] == HOST_ID, "VM_IDENTITY")
    finally:
        conn.close()


def offline():
    rows = [l.split() for l in command(["pg_lsclusters","--no-header"]).splitlines()]
    req(len([r for r in rows if r[:4] == ["18","frfinance","5433","down"]]) == 1
        and all(len(r) > 3 and r[3] == "down" for r in rows), "PG_NOT_OFFLINE")
    req(not os.path.lexists("/var/lib/postgresql/18/frfinance/postmaster.pid"), "PG_PID_PRESENT")
    for flag in ("-ltnH","-lunH"):
        for l in command(["ss",flag]).splitlines():
            a=l.split()
            req(len(a)>3 and a[3].rsplit(":",1)[-1] not in {str(p) for p in PORTS}, "HOST_LISTENER")


def host_snapshot():
    offline()
    rules = json.loads(command(["nft","-j","list","ruleset"]))
    for item in rules["nftables"]:
        for expr in item.get("rule",{}).get("expr",[]):
            if "counter" in expr:
                expr["counter"] = None
    paths = ["/var/lib/dpkg/status","/etc/ssl/certs/ca-certificates.crt",
             "/etc/iptables/rules.v4","/etc/iptables/rules.v6",
             "/etc/postgresql/18/frfinance/postgresql.conf",
             "/etc/postgresql/18/frfinance/pg_hba.conf",
             "/etc/postgresql/18/frfinance/pg_ident.conf",
             "/etc/postgresql/18/frfinance/start.conf",
             "/etc/postgresql/18/frfinance/frfinance-e4-tls/private.conf",
             "/var/lib/postgresql/18/frfinance/postgresql.auto.conf",
             "/var/lib/postgresql/18/frfinance/global/pg_control"]
    return (hashlib.sha256(json.dumps(rules,sort_keys=True,separators=(",",":")).encode()).hexdigest(),
            tuple(digest(p) for p in paths),
            Path("/proc/sys/kernel/random/boot_id").read_text(),
            os.readlink("/proc/self/ns/net"))


def links_only_loopback(raw):
    links = json.loads(raw)
    req(isinstance(links,list) and len(links)==1 and links[0].get("ifname")=="lo",
        "NAMESPACE_NONLOOPBACK")
    req("UP" in links[0].get("flags",[]), "NAMESPACE_LOOPBACK_DOWN")


def private_namespace(parent_net):
    req(os.getpid()==1 and os.readlink("/proc/self/ns/net") != parent_net,
        "NAMESPACE_IDENTITY")
    links_only_loopback(command(["ip","-j","link","show"]))
    for family in ("-4","-6"):
        routes=json.loads(command(["ip","-j",family,"route","show","table","main"]))
        req(not routes, "NAMESPACE_EXTERNAL_ROUTE")


def worker(binary, template, trial, parent_net):
    account=pwd.getpwnam("nobody")
    req(os.geteuid()==account.pw_uid and os.getegid()==account.pw_gid
        and not os.getgroups(), "WORKER_IDENTITY")
    private_namespace(parent_net)
    # The preceding guards prove only lo and no main-table routes. No packet
    # should leave this disposable namespace; an unexpected connect is fatal.
    with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as probe:
        probe.settimeout(1)
        req(probe.connect_ex(("192.0.2.1",443)) != 0,"NAMESPACE_EGRESS")
    print("F1_NETWORK_NAMESPACE_EGRESS_DENIED=PASS",flush=True)
    status=Path("/proc/self/status").read_text()
    for key in ("CapEff","CapPrm","CapBnd"):
        req(re.search(r"^"+key+r":\s+0+$",status,re.M), "WORKER_CAPABILITIES")
    req(re.search(r"^NoNewPrivs:\s+1$",status,re.M), "WORKER_NO_NEW_PRIVS")
    spec=importlib.util.spec_from_file_location("private_trial",trial)
    mod=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.run_trial(binary,Path(template))
    for flag in ("-ltnH","-lunH"):
        req(not command(["ss",flag]).strip(),"WORKER_LISTENER_REMAINED")
    print("F1_NAMESPACE_WORKER=PASS",flush=True)


def namespace(binary, template, trial, parent_net, state):
    req(os.geteuid()==0 and os.getpid()==1 and os.readlink("/proc/self/ns/net") != parent_net,
        "NAMESPACE_INIT_IDENTITY")
    command(["ip","link","set","lo","up"])
    private_namespace(parent_net)
    nobody=pwd.getpwnam("nobody")
    env=dict(BASE_ENV,HOME=state,TMPDIR=state,PYTHONDONTWRITEBYTECODE="1")
    os.execve("/usr/bin/setpriv",["setpriv","--reuid="+str(nobody.pw_uid),
        "--regid="+str(nobody.pw_gid),"--clear-groups","--bounding-set=-all",
        "--inh-caps=-all","--ambient-caps=-all","--no-new-privs",
        "/usr/bin/python3","-I","-B",str(Path(__file__).resolve()),"--worker",
        binary,template,trial,parent_net],env)


def run(mode):
    req(os.geteuid()==0,"SUPERVISOR_ROOT")
    ci=mode=="--ci"
    if ci:
        req(os.environ.get("GITHUB_ACTIONS")=="true","CI_MODE_ONLY")
        arch="amd64"
        req(platform.machine()=="x86_64","CI_ARCH")
    else:
        req(mode=="--oracle" and platform.machine()=="aarch64","ORACLE_ARM64_ONLY")
        arch="arm64"
        req('VERSION_CODENAME=noble' in Path("/etc/os-release").read_text().splitlines(),
            "UBUNTU_NOBLE_REQUIRED")
        vm_identity()
    req(shutil.rmtree.avoids_symlink_attacks,"SAFE_CLEANUP_REQUIRED")
    baseline=host_snapshot() if not ci else None
    if not ci:
        req(baseline[0]=="04aae6c0dbf2a8c8260ea2477562b86a0248da7129bf975fff3100c0f47ac621",
            "C2_FIREWALL_BASELINE_DRIFT")
        req(baseline[1][-1]=="a121fb7752e2078fbd9b073b94dbcf1186111ae81c7fcf0cde0a803d07dd13cc",
            "E6_PG_CONTROL_BASELINE_DRIFT")
        print("VM_IDENTITY_AND_INITIAL_OFFLINE=PASS",flush=True)
        print("C2_FIREWALL_AND_E6_CONTROL_BASELINE=PASS",flush=True)
    # Temporary files only; root controls source and package; existing nobody
    # gets only the state directory. No new user or named network namespace.
    try:
        with tempfile.TemporaryDirectory(prefix="frfinance-f1-",dir="/tmp") as tmp:
            work=Path(tmp)
            work.chmod(0o711)
            code=work/"code"
            code.mkdir(mode=0o755)
            for src,name in ((Path(__file__),"supervisor.py"),
                (ROOT/"backend/scripts/frfinance_m18_15_private_https_ci.py","trial.py"),
                (ROOT/"infra/oci/staging-reuse/Caddyfile.template","Caddyfile")):
                shutil.copyfile(src,code/name)
                (code/name).chmod(0o444)
            state=work/"state"
            state.mkdir(mode=0o700)
            nobody=pwd.getpwnam("nobody")
            os.chown(state,nobody.pw_uid,nobody.pw_gid)
            parent_net=os.readlink("/proc/self/ns/net")
            binary=acquire(work,arch,ci)
            output=command(["unshare","--net","--pid","--fork","--kill-child=SIGKILL",
                "--mount-proc","--propagation","private","/usr/bin/python3","-I","-B",
                code/"supervisor.py","--namespace",binary,code/"Caddyfile",code/"trial.py",
                parent_net,state],limit=150)
            for marker in (*MARKERS,"F1_NAMESPACE_WORKER=PASS","F1_NETWORK_NAMESPACE_EGRESS_DENIED=PASS"):
                req(marker in output.splitlines(),"TRIAL_MARKER_MISSING")
            print(output,end="",flush=True)
        print("F1_TEMPORARY_AREA_REMOVED=PASS",flush=True)
    finally:
        if not ci:
            req(host_snapshot()==baseline,"HOST_BASELINE_CHANGED_REVIEW")
            print("F1_HOST_BASELINE_AND_FINAL_OFFLINE=PASS",flush=True)
    print("F1_SYNTHETIC_ONLY=PASS",flush=True)


def interrupted(signum, frame):
    raise KeyboardInterrupt


if __name__=="__main__":
    try:
        if sys.argv[1:2]==["--worker"] and len(sys.argv)==6:
            worker(*sys.argv[2:])
        elif sys.argv[1:2]==["--namespace"] and len(sys.argv)==7:
            namespace(*sys.argv[2:])
        elif len(sys.argv)==2 and sys.argv[1] in ("--ci","--oracle"):
            for sig in (signal.SIGTERM,signal.SIGHUP,signal.SIGINT):
                signal.signal(sig,interrupted)
            run(sys.argv[1])
        else:
            raise RuntimeError("INVALID_MODE")
    except BaseException as exc:
        print("F1_BLOCKED="+type(exc).__name__,flush=True)
        if isinstance(exc,RuntimeError) and re.fullmatch("[A-Z0-9_]+",str(exc)):
            print("F1_REASON="+str(exc),flush=True)
        sys.exit(1)
