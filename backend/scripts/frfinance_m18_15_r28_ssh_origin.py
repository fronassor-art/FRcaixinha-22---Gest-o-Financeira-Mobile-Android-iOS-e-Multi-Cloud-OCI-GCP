#!/usr/bin/env python3
"""R28: operator-authorized replacement of one existing OCI SSH /32.
Native HTTPS consensus is not evidence of Debian/SSH egress. No fallback,
no broad rule, no key movement, no retry of mutation, no DB/service actions.
"""
import copy
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import resource
import secrets
import socket
import stat
import subprocess
import sys
import time
import urllib.request

ROOT=Path("/data/data/com.termux/files/home/fr-finance")
DEBIAN="/root/.venvs/oci-cli/bin/python"
REL="backend/scripts/frfinance_m18_15_r28_ssh_origin.py"
VM="f5e2939b6af5"
TOKEN="AUTORIZO_R28_SUBSTITUIR_ORIGEM_SSH_32_SEM_BANCO"
SOURCES=("https://api.ipify.org","https://checkip.amazonaws.com","https://ipv4.icanhazip.com")
class Blocked(RuntimeError):pass
def req(ok,reason):
    if not ok:raise Blocked(reason)
def canonical(x):
    return json.dumps(x,sort_keys=True,separators=(",",":"),ensure_ascii=True).encode("ascii")
def digest(x):return hashlib.sha256(canonical(x)).hexdigest()
def public(value):
    ip=ipaddress.IPv4Address(value)
    req(ip.is_global and not ip.is_multicast and not ip.is_reserved,"R28_PUBLIC_IPV4")
    return str(ip)
def consensus(sample):
    req(len(sample)==3,"R28_IPV4_INCOMPLETE")
    values=[public(v) for v in sample]
    req(len(set(values))==1,"R28_IPV4_NO_CONSENSUS")
    return values[0]
def sample():
    op=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    values=[]
    for url in SOURCES:
        with op.open(url,timeout=8) as response:
            req(response.url==url,"R28_IP_REDIRECT")
            values.append(response.read(128).decode("ascii").strip())
    return consensus(values)
def ssh_index(rules):
    indices=[]
    for i,rule in enumerate(rules):
        protocol=rule["protocol"]
        if protocol not in ("6","all"):continue
        tcp=rule.get("tcp_options") or {}
        ports=tcp.get("destination_port_range")
        if protocol=="6" and ports and not ports["min"]<=22<=ports["max"]:continue
        req(protocol=="6" and ports=={"min":22,"max":22}
            and rule.get("source_type")=="CIDR_BLOCK"
            and rule.get("is_stateless") is False
            and not tcp.get("source_port_range"),"R28_SSH_SCOPE")
        origin=ipaddress.IPv4Network(rule["source"],strict=True)
        req(origin.prefixlen==32,"R28_SSH_SCOPE")
        public(str(origin.network_address));indices.append(i)
    req(len(indices)==1,"R28_SSH_COUNT")
    return indices[0]
def normalize(s):
    out=copy.deepcopy(s)
    for name in ("ingress","egress"):
        out[name]=sorted(out[name],key=canonical)
    return out
def plan(s,ip):
    req(isinstance(s["etag"],str) and bool(s["etag"]),"R28_ETAG")
    ip=public(ip);i=ssh_index(s["ingress"])
    after=copy.deepcopy(s)
    after["ingress"][i]["source"]=ip+"/32"
    return after
def apply_change(read,write,persist,ip,expected,approval):
    req(approval==TOKEN,"R28_AUTHORIZATION")
    before=read()
    req(digest(normalize(before))==expected,"R28_STALE_PLAN")
    after=plan(before,ip)
    if before==after:return "ALREADY_AUTHORIZED"
    record={"before":before,"expected_after":after,"plan_sha256":expected}
    persist(record)
    # Re-read after durable journal. No write on drift; ETag protects the race.
    req(digest(normalize(read()))==expected,"R28_PRE_WRITE_DRIFT")
    write(before,ip)
    actual=normalize(read());wanted=normalize(after)
    req(actual.pop("etag",None) and wanted.pop("etag",None)
        and actual==wanted,"R28_POST_STATE_UNCONFIRMED")
    return "UPDATED_VERIFIED"
def journal(record,directory=Path("/root")):
    req(directory.resolve(strict=True)==directory,"R28_JOURNAL_DIRECTORY")
    st=directory.lstat()
    req(stat.S_ISDIR(st.st_mode) and st.st_uid==os.geteuid()
        and not st.st_mode&0o077,"R28_JOURNAL_CUSTODY")
    fd=os.open(directory,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    name="FR_FINANCE_R28_SSH_"+secrets.token_hex(16)+".json"
    raw=canonical(record)+b"\n"
    try:
        now=os.fstat(fd)
        req((now.st_dev,now.st_ino)==(st.st_dev,st.st_ino),"R28_JOURNAL_DRIFT")
        f=os.open(name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=fd)
        with os.fdopen(f,"wb") as stream:
            stream.write(raw);stream.flush();os.fsync(stream.fileno())
            meta=os.fstat(stream.fileno())
            req(meta.st_nlink==1 and meta.st_uid==os.geteuid()
                and stat.S_IMODE(meta.st_mode)==0o600,"R28_JOURNAL_CUSTODY")
        with os.fdopen(os.open(name,os.O_RDONLY|os.O_NOFOLLOW,dir_fd=fd),"rb") as stream:
            req(stream.read(len(raw)+1)==raw,"R28_JOURNAL_READBACK")
        os.fsync(fd)
    finally:os.close(fd)
    return hashlib.sha256(raw).hexdigest()
def clients():
    import oci
    cfg=oci.config.from_file()
    req(cfg["region"]=="sa-saopaulo-1","R28_REGION")
    return oci,cfg,oci.identity.IdentityClient(cfg),oci.core.ComputeClient(cfg),oci.core.VirtualNetworkClient(cfg)
def adapter():
    oci,cfg,identity,compute,network=clients()
    pages=lambda fn,*a,**kw:oci.pagination.list_call_get_all_results(fn,*a,**kw).data
    cache={}
    def read():
        comps=[c for c in pages(identity.list_compartments,cfg["tenancy"],
            compartment_id_in_subtree=True,access_level="ACCESSIBLE",name="fr-finance-staging")
            if c.name=="fr-finance-staging" and c.lifecycle_state=="ACTIVE"]
        req(len(comps)==1,"R28_COMPARTMENT");cid=comps[0].id
        vms=[i for i in pages(compute.list_instances,cid,display_name="fr-finance-a1-always-free")
            if hashlib.sha256(i.id.encode()).hexdigest()[:12]==VM]
        req(len(vms)==1 and vms[0].lifecycle_state=="RUNNING","R28_VM")
        vm=vms[0]
        links=[a for a in pages(compute.list_vnic_attachments,cid,instance_id=vm.id)
            if a.lifecycle_state=="ATTACHED"]
        req(len(links)==1,"R28_VNIC")
        vnic=network.get_vnic(links[0].vnic_id).data
        req(not vnic.nsg_ids,"R28_NSG")
        subnet=network.get_subnet(vnic.subnet_id).data
        vcn=network.get_vcn(subnet.vcn_id).data
        req(subnet.display_name=="FR Finance" and vcn.display_name=="FR Finance"
            and subnet.compartment_id==cid and vcn.compartment_id==cid
            and subnet.lifecycle_state=="AVAILABLE" and vcn.lifecycle_state=="AVAILABLE"
            and len(subnet.security_list_ids)==1,"R28_NETWORK_SCOPE")
        subs=[x for x in pages(network.list_subnets,cid,vcn_id=vcn.id)
            if x.lifecycle_state!="TERMINATED"]
        req(len(subs)==1 and subs[0].id==subnet.id,"R28_SUBNET_SCOPE")
        response=network.get_security_list(subnet.security_list_ids[0])
        sl=response.data
        req(sl.compartment_id==cid and sl.vcn_id==vcn.id
            and sl.lifecycle_state=="AVAILABLE","R28_LIST_SCOPE")
        metadata=oci.util.to_dict(sl)
        ingress=metadata.pop("ingress_security_rules");egress=metadata.pop("egress_security_rules")
        state={"vm":vm.id,"vnic":vnic.id,"subnet":subnet.id,"vcn":vcn.id,
            "dest":public(vnic.public_ip),"etag":response.headers.get("etag"),
            "metadata":metadata,"ingress":ingress,"egress":egress}
        plan(state,str(ipaddress.IPv4Network(ingress[ssh_index(ingress)]["source"]).network_address))
        cache["sl"]=sl;cache["state"]=state
        return state
    def write(before,ip):
        req(digest(normalize(cache["state"]))==digest(normalize(before)),"R28_CACHE_DRIFT")
        sl=cache["sl"]
        ingress=copy.deepcopy(sl.ingress_security_rules)
        index=ssh_index(oci.util.to_dict(ingress))
        ingress[index].source=public(ip)+"/32"
        network.update_security_list(sl.id,
            oci.core.models.UpdateSecurityListDetails(ingress_security_rules=ingress,
                egress_security_rules=copy.deepcopy(sl.egress_security_rules)),
            if_match=before["etag"],retry_strategy=oci.retry.NoneRetryStrategy())
    return read,write
def tcp(dest):
    try:
        with socket.create_connection((public(dest),22),timeout=12):pass
        return "REACHABLE"
    except TimeoutError:return "TIMEOUT"
    except ConnectionRefusedError:return "REFUSED"
    except OSError:return "NETWORK_ERROR"
def debian(mode):
    req(os.geteuid()==0 and Path(sys.executable).resolve()==Path(DEBIAN).resolve()
        and not sys.stdin.isatty(),"R28_DEBIAN_SCOPE")
    raw=sys.stdin.buffer.read(4097)
    req(0<len(raw)<=4096,"R28_REQUEST_SIZE")
    obj=json.loads(raw)
    req(type(obj) is dict,"R28_REQUEST")
    ip=public(obj["ip"]);read,write=adapter()
    if mode=="--debian-plan":
        req(set(obj)=={"ip"},"R28_REQUEST")
        state=read();after=plan(state,ip)
        print(canonical({"plan":digest(normalize(state)),"change":state!=after,
            "dest":state["dest"]}).decode())
    else:
        req(set(obj)=={"ip","plan","approval"}
            and re.fullmatch("[0-9a-f]{64}",obj["plan"]) is not None,"R28_REQUEST")
        receipts=[];records=[]
        def persist(record):
            receipts.append(journal(record));records.append(record)
        try:
            status=apply_change(read,write,persist,ip,obj["plan"],obj["approval"])
            state=read()
            if status=="UPDATED_VERIFIED":
                actual=normalize(state);wanted=normalize(records[0]["expected_after"])
                req(actual.pop("etag",None) and wanted.pop("etag",None)
                    and actual==wanted,"R28_POST_STATE_UNCONFIRMED")
            else:
                req(digest(normalize(state))==obj["plan"],"R28_POST_STATE_UNCONFIRMED")
            print(canonical({"status":status,"journal":receipts[0] if receipts else None,
                "debian_tcp":tcp(state["dest"]),"dest":state["dest"]}).decode())
        except BaseException:
            print(canonical({"status":"UNCONFIRMED_NO_RETRY",
                "journal":receipts[0] if receipts else None}).decode())
            raise Blocked("R28_APPLY_REVIEW_REQUIRED") from None
def native(head):
    import frfinance_m18_15_f3b3a_catalog_capture as cap
    import frfinance_m18_15_f3b3c_delivery as d
    cap.preflight(head)
    def source():
        cap.preflight(head)
        git=ROOT.parent.parent/"usr/bin/git"
        raw=subprocess.check_output([str(git),"-C",str(ROOT),"show",head+":"+REL],
            stderr=subprocess.DEVNULL,timeout=15)
        req((ROOT/REL).resolve(strict=True)==ROOT/REL and (ROOT/REL).read_bytes()==raw,
            "R28_SOURCE")
        return raw
    raw=source()
    def invoke(mode,obj):
        req(source()==raw,"R28_SOURCE_DRIFT")
        rc,out=d.bounded(["proot-distro","login","debian","--",DEBIAN,
            "-I","-B","-u","-c",raw.decode(),mode],payload=canonical(obj),limit=4096,timeout=240)
        value=json.loads(out)
        if rc!=0:
            receipt=value.get("journal")
            if isinstance(receipt,str) and re.fullmatch("[0-9a-f]{64}",receipt):
                print("R28_JOURNAL_SHA256="+receipt)
            raise Blocked("R28_DEBIAN_REVIEW_REQUIRED")
        return value
    first=sample();time.sleep(2);req(sample()==first,"R28_IPV4_CHANGED")
    preview=invoke("--debian-plan",{"ip":first})
    req(set(preview)=={"plan","change","dest"} and type(preview["change"]) is bool
        and re.fullmatch("[0-9a-f]{64}",preview["plan"]) is not None,"R28_PLAN_RECEIPT")
    public(preview["dest"])
    print("R28_IP_CONSENSUS=PASS\nR28_SSH_RULE_SCOPE=ONE_TCP22_IPV4_32")
    print("R28_SOURCE_CHANGE_REQUIRED="+("YES" if preview["change"] else "NO"))
    req(input("Confirme a autorizacao: "+TOKEN+"\n").strip()==TOKEN,"R28_AUTHORIZATION")
    req(sample()==first,"R28_IPV4_CHANGED")
    print("R28_DISPATCH=START_NO_RETRY",flush=True)
    try:
        result=invoke("--debian-apply",{"ip":first,"plan":preview["plan"],"approval":TOKEN})
        req(set(result)=={"status","journal","debian_tcp","dest"}
            and result["status"] in ("ALREADY_AUTHORIZED","UPDATED_VERIFIED")
            and result["dest"]==preview["dest"]
            and result["debian_tcp"] in ("REACHABLE","TIMEOUT","REFUSED","NETWORK_ERROR"),
            "R28_RESULT")
        if result["status"]=="UPDATED_VERIFIED":
            req(isinstance(result["journal"],str) and re.fullmatch("[0-9a-f]{64}",result["journal"]),
                "R28_JOURNAL_RECEIPT")
            print("R28_JOURNAL_SHA256="+result["journal"])
        print("R28_RULE="+result["status"])
        print("R28_DEBIAN_TCP_22="+result["debian_tcp"])
        native_tcp=tcp(result["dest"])
        print("R28_NATIVE_TCP_22="+native_tcp)
        print("R28_SSH_AUTHENTICATION=NOT_TESTED")
        print("R28_DEBIAN_REACHABILITY="+("TCP_ONLY" if result["debian_tcp"]=="REACHABLE" else "NOT_CONFIRMED"))
    except BaseException:
        print("R28_STATE=UNCONFIRMED_NO_RETRY",flush=True)
        raise
def main(args):
    resource.setrlimit(resource.RLIMIT_CORE,(0,0));os.umask(0o077)
    if len(args)==2 and args[0]=="--native":native(args[1])
    elif len(args)==1 and args[0] in ("--debian-plan","--debian-apply"):debian(args[0])
    else:raise Blocked("R28_MODE")
if __name__=="__main__":
    try:main(sys.argv[1:])
    except BaseException as e:
        code=str(e) if isinstance(e,Blocked) and re.fullmatch("R28_[A-Z0-9_]+",str(e)) else "R28_REVIEW_REQUIRED"
        print("R28_REASON="+code,file=sys.stderr)
        sys.exit(1)
