#!/usr/bin/env python3
"""R30: exact-source Run Command capability probe, never an installer.
No arbitrary script input, sudo, database, service, firewall or IAM writes.
Cloud mutation is one explicitly authorized, nonprivileged diagnostic command.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import resource
import stat
import subprocess
import sys
import zlib
import base64

REL="backend/scripts/frfinance_m18_15_r30_agent_probe.py"
ROOT=Path("/data/data/com.termux/files/home/fr-finance")
GIT=ROOT.parent.parent/"usr/bin/git"
DEBIAN="/root/.venvs/oci-cli/bin/python"
VM_PIN="f5e2939b6af5"
GROUP_PIN="ab4669e17c16"
POLICY_PIN="4af4a319ef86"
PRIOR_PIN="a456ab2eac2e"
PRIOR_NAME="FR-FINANCE-R29-1-PROBE"
NAME="FR-FINANCE-R30-CAPABILITY"
TOKEN="AUTORIZO_R30_SONDAGEM_ORACLE_SEM_SUDO_SEM_BANCO"
INTENT=Path("/root/FR_FINANCE_R30_PROBE_INTENT.json")
MAX_SCRIPT=4096
MAX_OUTPUT=1024
FIELDS=("R30_UID","R30_ARCH","R30_OS","R30_PYTHON","R30_SUDO_BINARY","R30_SOURCE_ACCESS","R30_VENV_ACCESS","R30_END")
VALUES=({"ROOT","NONROOT"},{"ARM64","OTHER"},{"NOBLE","OTHER"},{"YES","NO"},{"YES","NO"},{"READABLE","NOT_ATTESTED"},{"EXECUTABLE","NOT_ATTESTED"},{"YES"})
class Blocked(RuntimeError):pass
def req(ok,reason):
    if not ok:raise Blocked(reason)
def sha(x):return hashlib.sha256(x).hexdigest()
def fp(x):return sha(x.encode())[:12]
def canonical(x):return json.dumps(x,sort_keys=True,separators=(",",":"),ensure_ascii=True).encode("ascii")
def head_ok(h):req(type(h) is str and re.fullmatch("[0-9a-f]{40}",h),"R30_HEAD")
def probe(head):
    head_ok(head)
    text=(
        "#!/bin/sh\nset -eu\n"
        "PATH=/usr/bin:/bin; export PATH; LC_ALL=C; export LC_ALL\n"
        "printf '%s\\n' 'R30_HEAD="+head+"'\n"
        "if [ \"$(id -u)\" = 0 ]; then echo R30_UID=ROOT; else echo R30_UID=NONROOT; fi\n"
        "if [ \"$(uname -m)\" = aarch64 ]; then echo R30_ARCH=ARM64; else echo R30_ARCH=OTHER; fi\n"
        "if grep -qx 'VERSION_CODENAME=noble' /etc/os-release; then echo R30_OS=NOBLE; else echo R30_OS=OTHER; fi\n"
        "if [ -x /usr/bin/python3 ]; then echo R30_PYTHON=YES; else echo R30_PYTHON=NO; fi\n"
        "if [ -x /usr/bin/sudo ]; then echo R30_SUDO_BINARY=YES; else echo R30_SUDO_BINARY=NO; fi\n"
        "if [ -r /opt/fr-finance/current/backend/app/database.py ]; then echo R30_SOURCE_ACCESS=READABLE; else echo R30_SOURCE_ACCESS=NOT_ATTESTED; fi\n"
        "if [ -x /opt/fr-finance/venv/bin/python ]; then echo R30_VENV_ACCESS=EXECUTABLE; else echo R30_VENV_ACCESS=NOT_ATTESTED; fi\n"
        "echo R30_END=YES\n")
    req(len(text.encode("ascii"))<=MAX_SCRIPT,"R30_SCRIPT_SIZE")
    return text
def execution_text(e,vm,command):
    req(e.instance_id==vm and e.instance_agent_command_id==command,"R30_EXECUTION_SCOPE")
    if e.delivery_state=="EXPIRED" or e.lifecycle_state in ("FAILED","TIMED_OUT","CANCELED"):
        raise Blocked("R30_TERMINAL_REVIEW")
    if e.lifecycle_state in ("ACCEPTED","IN_PROGRESS") and e.delivery_state in ("VISIBLE","PENDING","ACKED"):
        return None
    req(e.lifecycle_state=="SUCCEEDED" and e.delivery_state=="ACKED","R30_DELIVERY")
    c=e.content
    req(c is not None and type(c.exit_code) is int and c.exit_code==0
        and c.output_type=="TEXT" and type(c.text) is str,"R30_OUTPUT_TYPE")
    req(0<len(c.text.encode("ascii"))<=MAX_OUTPUT,"R30_OUTPUT_SIZE")
    return c.text
def prior_receipt(cmd,e,vm,cid):
    req(fp(cmd.id)==PRIOR_PIN and cmd.display_name==PRIOR_NAME
        and cmd.compartment_id==cid and cmd.target.instance_id==vm,"R30_PRIOR_SCOPE")
    m=re.fullmatch(r"#!/bin/bash\nset -eu\nprintf '%s\\n' '(FR_FINANCE_R29_1_[0-9a-f]{32})'\n",cmd.content.source.text)
    req(m is not None,"R30_PRIOR_SOURCE")
    output=execution_text(e,vm,cmd.id)
    if output is None:return False
    req(output in (m[1],m[1]+"\n"),"R30_PRIOR_RECEIPT")
    return True
def parse_probe(output,head):
    head_ok(head)
    req(type(output) is str and 0<len(output.encode("ascii"))<=MAX_OUTPUT,"R30_OUTPUT_SIZE")
    lines=output.splitlines()
    req(len(lines)==1+len(FIELDS) and lines[0]=="R30_HEAD="+head,"R30_OUTPUT_HEAD")
    values={}
    for line,key,allowed in zip(lines[1:],FIELDS,VALUES):
        req(line.startswith(key+"=") and line[len(key)+1:] in allowed,"R30_OUTPUT_SCHEMA")
        values[key]=line[len(key)+1:]
    # A nonroot account or sudo binary never establishes privilege.
    values["R30_R27_ROOT_REVIEW"]="CANDIDATE" if values["R30_UID"]=="ROOT" and values["R30_ARCH"]=="ARM64" and values["R30_OS"]=="NOBLE" and values["R30_PYTHON"]=="YES" and values["R30_SOURCE_ACCESS"]=="READABLE" and values["R30_VENV_ACCESS"]=="EXECUTABLE" else "NOT_ATTESTED"
    return values
def transport_budget(raw):
    req(type(raw) is bytes and 0<len(raw)<=1024*1024,"R30_BUNDLE_SIZE")
    size=len(base64.b64encode(zlib.compress(raw,9)))
    return {"raw_bytes":len(raw),"compressed_base64_bytes":size,"inline_review":"NOT_SUPPORTED" if size>=MAX_SCRIPT else "NOT_IMPLEMENTED"}
def intent_record(head,vm,cid):
    return {"head":head,"vm":vm,"compartment":cid,"script_sha256":sha(probe(head).encode()),"name":NAME}
def persist_intent(record,path=INTENT):
    directory=path.parent
    st=directory.lstat()
    req(directory.resolve(strict=True)==directory and stat.S_ISDIR(st.st_mode)
        and st.st_uid==os.geteuid() and not st.st_mode&0o077,"R30_INTENT_DIRECTORY")
    fd=os.open(directory,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    raw=canonical(record)+b"\n"
    try:
        now=os.fstat(fd)
        req((now.st_dev,now.st_ino)==(st.st_dev,st.st_ino),"R30_INTENT_DIRECTORY_DRIFT")
        f=os.open(path.name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=fd)
        with os.fdopen(f,"wb") as stream:
            stream.write(raw);stream.flush();os.fsync(stream.fileno())
        os.fsync(fd)
        req(read_intent(path)==record,"R30_INTENT_READBACK")
    finally:os.close(fd)
def read_intent(path=INTENT):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as stream:
        st=os.fstat(stream.fileno())
        req(stat.S_ISREG(st.st_mode) and st.st_uid==os.geteuid()
            and stat.S_IMODE(st.st_mode)==0o600 and st.st_nlink==1 and st.st_size<=4096,"R30_INTENT_CUSTODY")
        raw=stream.read(4097)
    value=json.loads(raw)
    req(raw==canonical(value)+b"\n","R30_INTENT_FORMAT")
    return value
def one(items,reason):
    req(len(items)==1,reason);return items[0]
def check_iam(group,policy,root,cid,vm):
    req(fp(group.id)==GROUP_PIN and group.name=="fr-finance-run-command-dg"
        and group.lifecycle_state=="ACTIVE" and group.compartment_id==root
        and group.matching_rule=="instance.id = '"+vm+"'","R30_GROUP_SCOPE")
    statement="Allow dynamic-group id "+group.id+" to use instance-agent-command-execution-family in compartment id "+cid+" where request.instance.id=target.instance.id"
    req(fp(policy.id)==POLICY_PIN and policy.name=="fr-finance-run-command-policy"
        and policy.lifecycle_state=="ACTIVE" and policy.compartment_id==cid and policy.statements==[statement],"R30_POLICY_SCOPE")
def dispatch_once(read_commands,create,persist,record,approval):
    req(approval==TOKEN,"R30_AUTHORIZATION")
    req(not read_commands(),"R30_EXISTING_COMMAND")
    persist(record)
    req(not read_commands(),"R30_COMMAND_DRIFT")
    # Deterministic idempotency key, no automatic retry, intent remains on any error.
    return create(sha(canonical(record)))
def debian(head,mode,approval):
    import oci
    head_ok(head)
    req(os.geteuid()==0 and Path(sys.executable).resolve()==Path(DEBIAN).resolve()
        and not sys.stdin.isatty(),"R30_DEBIAN_SCOPE")
    cfg=oci.config.from_file();root=cfg["tenancy"]
    req(cfg["region"]=="sa-saopaulo-1","R30_REGION")
    identity=oci.identity.IdentityClient(cfg);compute=oci.core.ComputeClient(cfg)
    agent=oci.compute_instance_agent.ComputeInstanceAgentClient(cfg,timeout=(10,20))
    plugin=oci.compute_instance_agent.PluginClient(cfg)
    def pages(fn,*a,**kw):return oci.pagination.list_call_get_all_results(fn,*a,**kw).data
    cid=one([c for c in pages(identity.list_compartments,root,compartment_id_in_subtree=True,
        access_level="ACCESSIBLE",name="fr-finance-staging") if c.name=="fr-finance-staging" and c.lifecycle_state=="ACTIVE"],"R30_COMPARTMENT").id
    vm=one([v for v in pages(compute.list_instances,cid,display_name="fr-finance-a1-always-free")
        if fp(v.id)==VM_PIN],"R30_VM").id
    req(compute.get_instance(vm).data.lifecycle_state=="RUNNING","R30_VM_STATE")
    groups=pages(identity.list_dynamic_groups,root)
    group=identity.get_dynamic_group(one([g for g in groups if fp(g.id)==GROUP_PIN],"R30_GROUP").id).data
    policy=identity.get_policy(one([p for p in pages(identity.list_policies,cid) if fp(p.id)==POLICY_PIN],"R30_POLICY").id).data
    check_iam(group,policy,root,cid,vm)
    req(one([p for p in pages(plugin.list_instance_agent_plugins,compartment_id=cid,instanceagent_id=vm)
        if p.name=="Compute Instance Run Command"],"R30_PLUGIN").status=="RUNNING","R30_PLUGIN_STATE")
    def inventory():return pages(agent.list_instance_agent_commands,cid)
    def load(summary):return agent.get_instance_agent_command(summary.instance_agent_command_id).data
    def execution(cmd):return agent.get_instance_agent_command_execution(instance_agent_command_id=cmd.id,instance_id=vm).data
    prior=load(one([c for c in inventory() if fp(c.instance_agent_command_id)==PRIOR_PIN and c.display_name==PRIOR_NAME],"R30_PRIOR"))
    if not prior_receipt(prior,execution(prior),vm,cid):
        print("R30_R29_RECEIPT=PENDING");return 2
    print("R30_R29_RECEIPT=PASS")
    record=intent_record(head,vm,cid)
    def current():
        rows=inventory()
        req(all(c.display_name in (PRIOR_NAME,NAME) for c in rows)
            and len([c for c in rows if c.display_name==PRIOR_NAME])==1,"R30_COMMAND_INVENTORY")
        return [c for c in rows if c.display_name==NAME]
    if mode=="--debian-submit":
        req(not os.path.lexists(INTENT),"R30_EXISTING_INTENT")
        def create(token):
            m=oci.compute_instance_agent.models
            details=m.CreateInstanceAgentCommandDetails(compartment_id=cid,display_name=NAME,
                execution_time_out_in_seconds=60,target=m.InstanceAgentCommandTarget(instance_id=vm),
                content=m.InstanceAgentCommandContent(source=m.InstanceAgentCommandSourceViaTextDetails(text=probe(head)),
                    output=m.InstanceAgentCommandOutputViaTextDetails()))
            print("R30_DISPATCH=START_NO_RETRY",flush=True)
            return agent.create_instance_agent_command(details,opc_retry_token=token,
                retry_strategy=oci.retry.NoneRetryStrategy()).data
        cmd=dispatch_once(current,create,persist_intent,record,approval)
        print("R30_COMMAND_ID_HASH="+fp(cmd.id))
    else:
        req(mode=="--debian-status" and approval=="","R30_MODE")
        req(read_intent()==record,"R30_INTENT_MISMATCH")
        cmd=load(one(current(),"R30_EXISTING_PROBE"))
    req(cmd.display_name==NAME and cmd.compartment_id==cid and cmd.target.instance_id==vm
        and cmd.content.source.text==probe(head) and cmd.execution_time_out_in_seconds==60,
        "R30_PROBE_SCOPE")
    output=execution_text(execution(cmd),vm,cmd.id)
    if output is None:
        print("R30_PROBE=PENDING");return 2
    for key,value in parse_probe(output,head).items():print(key+"="+value)
    print("R30_PROBE=VERIFIED")
    return 0
def native(head,mode):
    import frfinance_m18_15_f3b3a_catalog_capture as cap
    import frfinance_m18_15_f3d_r27_supervisor as r27
    import frfinance_m18_15_f3d_source_install as f
    import frfinance_m18_15_f3b3c_delivery as delivery
    def verify():
        cap.preflight(head)
        raw=subprocess.check_output([str(GIT),"-C",str(ROOT),"show",head+":"+REL],
            stderr=subprocess.DEVNULL,timeout=15)
        req((ROOT/REL).resolve(strict=True)==ROOT/REL and (ROOT/REL).read_bytes()==raw,"R30_SOURCE")
        f.trial.verify_checkout(ROOT,head,GIT,f.pins()[1])
        files=r27.source(ROOT,head,GIT)
        return raw,r27.pack(head,files)
    raw,bundle=verify()
    for k,v in transport_budget(bundle).items():print("R30_"+k.upper()+"="+str(v))
    print("R30_PROBE_SCRIPT_BYTES="+str(len(probe(head).encode("ascii"))))
    if mode=="--native-plan":return 0
    approval=""
    if mode=="--native-submit":
        req(input("Confirme a autorizacao: "+TOKEN+"\n").strip()==TOKEN,"R30_AUTHORIZATION");approval=TOKEN
    req(verify()==(raw,bundle),"R30_SOURCE_DRIFT")
    target="--debian-submit" if mode=="--native-submit" else "--debian-status"
    rc,out=delivery.bounded(["proot-distro","login","debian","--",DEBIAN,"-I","-B","-u","-c",
        raw.decode(),target,head,approval],limit=4096,timeout=240)
    # No raw OCI error, OCID, command content, or unknown output forwarded.
    for line in out.decode("ascii").splitlines():
        req(re.fullmatch(r"R30_[A-Z0-9_]+=[A-Z0-9_]+|R30_COMMAND_ID_HASH=[0-9a-f]{12}",line),"R30_RECEIPT_FORMAT")
    print(out.decode("ascii"),end="")
    return rc
def main(args):
    resource.setrlimit(resource.RLIMIT_CORE,(0,0));os.umask(0o077)
    if len(args)==2 and args[0] in ("--native-plan","--native-submit","--native-status"):
        return native(args[1],args[0])
    if len(args)==3 and args[0] in ("--debian-submit","--debian-status"):
        return debian(args[1],args[0],args[2])
    raise Blocked("R30_MODE")
if __name__=="__main__":
    try:sys.exit(main(sys.argv[1:]))
    except Exception as exc:
        reason=str(exc) if isinstance(exc,Blocked) and re.fullmatch("R30_[A-Z0-9_]+",str(exc)) else "R30_REVIEW_REQUIRED_NO_RETRY"
        print("R30_REASON="+reason,flush=True);sys.exit(1)
    finally:
        print("R30_DB_CONNECTIONS=NONE\nR30_DB_WRITES=NONE\nR30_MIGRATIONS=NONE\nR30_SERVICE_RESTARTS=NONE\nR30_IAM_CHANGES=NONE\nR30_PRODUCTION=BLOCKED",flush=True)
