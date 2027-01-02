#!/usr/bin/env python3
"""R25: conservative capacity scenario, retention coverage and read-only probe.

No deletion, config mutation, scheduling, WAL switch, credentials export or
runtime authorization. Supplied manifests and bounds are not attested here.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import getpass
import json
import os
from pathlib import Path
import resource
import subprocess
import sys
import warnings

import frfinance_m18_15_f3b4_r23_wal as r

b=r.b
req=b.req
DAY=86400
RETENTION=35
APPROVAL="AUTORIZO_R25_LEITURA_CAPACIDADE_WAL_TERMUX"
MAX_BYTES=2**63-1

def integer(n,lo=0,hi=MAX_BYTES):
    req(type(n) is int and lo<=n<=hi,"R25_INTEGER")
    return n

def ceil(n,d):
    return (n+d-1)//d

def capacity(*,full_cipher_bound,wal_bytes_daily_bound,segment_bytes,free_bytes,
             allocated_reusable_bytes,reserve_bytes):
    """Scenario: one full backup/day, at most one forced switch/15 min,
    no timeline change. Upper inputs must be independently justified.
    36 daily copies cover the window + preceding anchor, plus one in-flight.
    WAL budget covers 36 days + one day reserve for in-flight work.
    Reusable allocation must be verified exclusive to this custody policy.
    """
    for x in (full_cipher_bound,wal_bytes_daily_bound,segment_bytes,free_bytes,
              allocated_reusable_bytes,reserve_bytes):integer(x)
    req(full_cipher_bound>0 and reserve_bytes>0 and segment_bytes in r.SIZES,
        "R25_CAPACITY_SCOPE")
    # Byte volume alone undercounts segments closed before full. Include
    # 96 timeout-driven switches/day and one boundary segment per day.
    segments=ceil(wal_bytes_daily_bound,segment_bytes)+96+1
    envelope=segment_bytes+1024*1024+2048
    base=37*full_cipher_bound
    wal=37*segments*envelope
    need=base+wal+reserve_bytes
    req(need<=MAX_BYTES and free_bytes+allocated_reusable_bytes<=MAX_BYTES,"R25_CAPACITY_OVERFLOW")
    available=free_bytes+allocated_reusable_bytes
    return {"full_copies_budgeted":37,"wal_days_budgeted":37,
        "segments_daily_scenario":segments,"base_bytes":base,"wal_bytes":wal,
        "reserve_bytes":reserve_bytes,"required_bytes":need,
        "shortfall_bytes":max(0,need-available),
        "scenario_fits":available>=need,"operational_capacity":"NOT_ATTESTED",
        "production":"BLOCKED"}

@dataclass(frozen=True)
class Base:
    completed_at:datetime
    system_id:int
    timeline:int
    segment_bytes:int
    first_wal_index:int
    last_wal_index:int
    manifest_sha256:str

@dataclass(frozen=True)
class Span:
    system_id:int
    timeline:int
    segment_bytes:int
    first:int
    last:int
    manifest_sha256:str

def stamp(x):
    req(type(x) is datetime and x.tzinfo is not None and x.utcoffset() is not None,"R25_TIMESTAMP")
    return x.astimezone(timezone.utc)

def scope(x):
    integer(x.system_id,1,2**64-1);integer(x.timeline,1,2**32-1)
    req(type(x.segment_bytes) is int and x.segment_bytes in r.SIZES
        and type(x.manifest_sha256) is str and r.HASH.fullmatch(x.manifest_sha256),"R25_MANIFEST")
    return (x.system_id,x.timeline,x.segment_bytes)

def bounds(first,last,size):
    maximum=(2**32)*(2**32//size)-1
    integer(first,0,maximum);integer(last,first,maximum)

def coverage(bases,spans,*,now,target):
    """Coverage of DECLARED ranges, not cryptographic verification of manifests.
    No prune candidates and no restore/production permission. A trusted base
    catalog and replay target must be established independently.
    """
    now=stamp(now)
    req(type(bases) in (tuple,list) and 0<len(bases)<=4096
        and type(spans) in (tuple,list) and 0<len(spans)<=100000,"R25_COVERAGE_INPUT")
    req(all(type(x) is Base for x in bases) and all(type(x) is Span for x in spans),"R25_COVERAGE_TYPE")
    reference=scope(bases[0]);size=reference[2]
    bounds(target,target,size)
    dates=[]
    for x in bases:
        req(scope(x)==reference,"R25_BASE_SCOPE")
        bounds(x.first_wal_index,x.last_wal_index,size)
        date=stamp(x.completed_at)
        req(date<=now and x.last_wal_index<=target,"R25_BASE_FUTURE")
        if dates:
            req(date>dates[-1],"R25_BASE_ORDER")
        dates.append(date)
    for i in range(1,len(bases)):
        req(bases[i].first_wal_index>=bases[i-1].first_wal_index
            and bases[i].last_wal_index>=bases[i-1].last_wal_index,"R25_BASE_WAL_ORDER")
    cutoff=now-timedelta(days=RETENTION)
    anchor=max((i for i,date in enumerate(dates) if date<=cutoff),default=-1)
    failures=[]
    if anchor<0:failures.append("ANCHOR_MISSING")
    else:
        if cutoff-dates[anchor]>timedelta(days=1):failures.append("ANCHOR_TOO_OLD")
        if any(z-a>timedelta(days=1) for a,z in zip(dates[anchor:],dates[anchor+1:])):
            failures.append("DAILY_BASE_GAP")
    if now-dates[-1]>timedelta(days=1):failures.append("LATEST_BASE_STALE")
    previous=None
    for x in spans:
        req(scope(x)==reference,"R25_WAL_SCOPE")
        bounds(x.first,x.last,size)
        if previous is not None:
            req(x.first>previous,"R25_WAL_OVERLAP_OR_ORDER")
        previous=x.last
    start=bases[max(anchor,0)].first_wal_index
    cursor=start
    for x in spans:
        if x.last<cursor:continue
        if x.first>cursor:break
        cursor=x.last+1
        if cursor>target:break
    if cursor<=target:failures.append("WAL_RANGE_GAP")
    return {"declared_ranges_cover_window":not failures,"failures":tuple(failures),
        "required_start":start,"required_end":target,
        "retention_attested":False,"deletion_authorized":False,"production":"BLOCKED"}

# Only aggregate, non-secret observations. Database size is NOT cluster size.
# WAL counters since reset are NOT a conservative future daily bound.
SQL=b"""BEGIN READ ONLY;
SELECT json_build_object(
 'scope', current_database()='frcaixinha_aistudio_dev'
    AND current_user='frc_ai_owner' AND inet_server_addr()='127.0.0.1'::inet
    AND inet_server_port()=5433 AND current_setting('server_version_num')::int BETWEEN 180000 AND 189999
    AND NOT pg_is_in_recovery(),
 'database_bytes',pg_database_size(current_database()),
 'segment_bytes',pg_size_bytes(current_setting('wal_segment_size')),
 'wal_bytes',wal_bytes::text,
 'stats_seconds',floor(extract(epoch FROM clock_timestamp()-stats_reset))::bigint,
 'archive_mode',current_setting('archive_mode'))
FROM pg_stat_wal;
ROLLBACK;
"""
FIELDS={"scope","database_bytes","segment_bytes","wal_bytes","stats_seconds","archive_mode"}

def assess(raw,free,total):
    req(type(raw) is bytes and 0<len(raw)<=2048,"R25_METADATA_SIZE")
    x=json.loads(raw,object_pairs_hook=b.cap.unique)
    req(type(x) is dict and set(x)==FIELDS and x["scope"] is True
        and type(x["segment_bytes"]) is int and x["segment_bytes"] in r.SIZES
        and x["archive_mode"] in ("off","on","always"),"R25_METADATA_SCOPE")
    size=integer(x["database_bytes"],1)
    integer(total,1);integer(free,0,total)
    count=x["wal_bytes"];secs=x["stats_seconds"]
    # A NULL reset time or counter is insufficient, not a zero workload.
    if count is None or secs is None:
        observed="UNAVAILABLE"
    else:
        req(type(count) is str and len(count)<=19 and count.isascii()
            and count.isdecimal(),"R25_WAL_COUNTER")
        n=integer(int(count));integer(secs)
        observed=str(ceil(n*DAY,secs)) if secs>=DAY else "INSUFFICIENT_WINDOW"
    return {"R25_DATABASE_BYTES_NOT_CLUSTER":size,"R25_WAL_SEGMENT_BYTES":x["segment_bytes"],
        "R25_ARCHIVE_MODE":x["archive_mode"],"R25_WAL_DAILY_AVERAGE_NOT_BOUND":observed,
        "R25_BACKUP_FS_FREE_BYTES":free,"R25_BACKUP_FS_TOTAL_BYTES":total,
        "R25_BACKUP_FS_EXTERNAL_TO_PRIMARY":"NOT_ATTESTED",
        "R25_FULL_CIPHER_BOUND":"NOT_ATTESTED","R25_WAL_DAILY_BOUND":"NOT_ATTESTED",
        "R25_RETENTION_35_DAYS":"NOT_ATTESTED","R25_OPERATIONAL_RPO_RTO":"NOT_ATTESTED",
        "R25_PRODUCTION":"BLOCKED"}

def inspect(head):
    cap=b.cap
    env_git={"HOME":str(cap.HOME),"PATH":str(cap.PREFIX/"bin"),"LC_ALL":"C"}
    def pin():
        cap.preflight(head)
        for name in ("frfinance_m18_15_f3b4_r25.py","frfinance_m18_15_f3b4_r23_wal.py",
                     "frfinance_m18_15_f3b4_backup.py"):
            rel="backend/scripts/"+name;path=cap.ROOT/rel
            raw=subprocess.check_output([str(cap.PREFIX/"bin/git"),"-C",str(cap.ROOT),"show",head+":"+rel],
                 env=env_git,stderr=subprocess.DEVNULL,timeout=15)
            req(path.resolve(strict=True)==path and path.read_bytes()==raw,"R25_SOURCE_PIN")
    pin()
    directory=cap.HOME/".local/share/fr-finance/dev-backups"
    fd=r.directory_fd(directory)
    try:
        req(input("Confirme a autorizacao: "+APPROVAL+"\n").strip()==APPROVAL,"R25_CONFIRMATION")
        with warnings.catch_warnings():
            warnings.simplefilter("error",getpass.GetPassWarning)
            pw=getpass.getpass("Senha PostgreSQL local (oculta): ")
        req(bool(pw),"R25_PASSWORD")
        env={**env_git,"PGPASSFILE":"/dev/null","PGCONNECT_TIMEOUT":"5","PGPASSWORD":pw,
            "PGOPTIONS":"-c default_transaction_read_only=on -c statement_timeout=10000 -c lock_timeout=2000"}
        del pw
        try:
            raw=b.checked([str(cap.PREFIX/"bin/psql"),"-X","-w","-qAt","-v","ON_ERROR_STOP=1",
                "-h","127.0.0.1","-p","5433","-U","frc_ai_owner","-d",b.SOURCE],
                payload=SQL,env=env,limit=2048,timeout=20,reason="R25_METADATA_READ")
        finally:env.pop("PGPASSWORD",None)
        fs=os.fstatvfs(fd)
        result=assess(raw,fs.f_bavail*fs.f_frsize,fs.f_blocks*fs.f_frsize)
        r.preserved(directory,fd);pin()
        for k,v in result.items():print(k+"="+str(v))
        print("R25_METADATA=READONLY_OBSERVED_NOT_CAPACITY_APPROVAL")
        print("R25_DB_WRITES=NONE")
        print("R25_SERVICE_RESTARTS=NONE")
    finally:os.close(fd)

if __name__=="__main__":
    try:
        resource.setrlimit(resource.RLIMIT_CORE,(0,0));os.umask(0o077)
        req(len(sys.argv)==3 and sys.argv[1]=="--inspect-termux","R25_MODE")
        inspect(sys.argv[2])
    except Exception:
        print("R25_STATUS=BLOCKED_METADATA_REVIEW",file=sys.stderr);sys.exit(1)
