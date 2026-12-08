#!/usr/bin/env python3
"""R78-B2-P4: observed P3 trigger, diversion and hook inventory ONLY.
Derived from successful R78-A-R1 transport; historical executor remains pinned.
Temporary signed package acquisition and dependency simulation are not install.
No start, host APT writes, config mutation, DB connection, or promotion.
"""
import base64
import contextlib
import hashlib
import grp
import ipaddress
import json
import os
from pathlib import Path
import platform
import pwd
import re
import resource
import select
import selectors
import shutil
import stat
import tempfile
import shlex
import signal
import subprocess
import sys
import time
import types

SELF="frfinance_m18_15_f3b4_r78b4_trigger_review.py"
R75="frfinance_m18_15_f3b4_r75_private_integration.py"
R76="frfinance_m18_15_f3b4_r76_https_ci.py"
R74="frfinance_m18_15_f3b4_r74_persistent_delivery.py"
R77="frfinance_m18_15_f3b4_r77_private_https.py"
R75_HEAD="fb88fa7281bdcbfba6402c8db8dcfeab5d3dc881"
R77_HEAD="d61678749103840e9c166ac75073f1b2c8e6e665"
R78_HEAD="ab2085ab13a3ceabb871f849620c167ce362753d"
PLAN_SHA="c5e834ebb19ce540fee4cd0734c1f2a8fe46bfd7ea53db0fc4c2691d1fab15f9"
HTTPS_SHA="228f50154a03c16547ed2a521aa65d86fb4bd7ca70fe9b87e557f4eeeccc0bfc"
HTTPS_CODE="dcb419959504c160e4188fcbbe77fe62a5943a9c526059aee5017cfa75f84fa0"
PRIOR_RECEIPT_SHA="f6edd9700816e6b2dd3e23731fee1c748141b737cbcad6284d402d8c2f743944"
R78A="frfinance_m18_15_f3b4_r78a_oci_review.py"
R78A_HEAD="1424f857359adc56b0f3c4c6cc20322a9274ca1c"
R78A_CODE="d5918ffe947d61701e76c2dcf2e49c23e71b0616bc00296bb61ca6e1c2b015b1"
R78A_RECEIPT_SHA="995c7b9ec63570582699467a2cf6bc7f9f3a233a127a34dcb2b0fdad133d3c33"
R78A_RECEIPT=bytes('{"authority":"TERMUX_UNCHANGED","candidate_entries":1671,"candidate_manifest":"a2aa67ea0287cc2942bb2a693a30d72b915ce4118c55134e79cbe7698a97eb5d","capacity":{"archive_budget_bytes":1156902912,"backup_free_bytes":97886326784,"candidate_allocated_bytes":76316672,"candidate_bytes":76127836,"candidate_entries":1671,"capacity_scenario_fits":true,"pg_free_bytes":97886326784,"same_device":true,"work_budget_bytes":1240064000},"database_connections":"NONE","deployment":"NOT_AUTHORIZED","executor_sha256":"d5918ffe947d61701e76c2dcf2e49c23e71b0616bc00296bb61ca6e1c2b015b1","host_witness_sha256":"23e01830ca8f61d5db3ab0b132cce4cb64c599d7358d549dfae4b3f90621ff77","oci_cloud_rules":"NOT_REATTESTED_BY_HOST_REVIEW","package_installations":"NONE","persistent_db_writes":"NONE","production":"BLOCKED","public_listener":"NONE","r77_receipt_sha256":"228f50154a03c16547ed2a521aa65d86fb4bd7ca70fe9b87e557f4eeeccc0bfc","r78_plan_sha256":"c5e834ebb19ce540fee4cd0734c1f2a8fe46bfd7ea53db0fc4c2691d1fab15f9","restore_plan_sha256":"90ca823d395928b9cf4f9359698cb8e949207d1f5654f2048e192d862b583339","result":"OFFLINE_HOST_REVIEW_VERIFIED_NO_APPLY","service_starts":"NONE","source_head":"1424f857359adc56b0f3c4c6cc20322a9274ca1c"}',"ascii")
EXTRA={
    R78A:("backend/scripts/"+R78A,"ab147a72cfe0b3de957c25d4d790142c11593a60"),
    "api.service.template":("infra/oci/staging-reuse/fr-finance-staging-api.service.template","7d4f201bc1c77e6a071cac2b52ee00ade2008569"),
    "runtime.env.example":("infra/oci/staging-reuse/staging-runtime.env.example","ba9dc3ff71ec21c389d207a405d24449381ea51d"),
    "iam.review.template":("infra/oci/staging-reuse/iam-instance-principal.review.template","cfb243b1cbaeca229c9fad1afe8dd27543cffd78"),
    R75:("backend/scripts/"+R75,"b3784d0715cc5bd9039e3b87678286acc204ba8b"),
    R76:("backend/scripts/"+R76,"962dfd4c0d29cbb397f85a3733be1bb1f29bc030"),
    "Caddyfile":("infra/oci/staging-reuse/Caddyfile.template","0314a859a397a6110d7827748e20b937595a06de"),
}
ROOT=Path("/data/data/com.termux/files/home/fr-finance")
PREFIX=ROOT.parent.parent/"usr"
LOCK=Path("/run/frfinance-f3b3b-f3b4-lock")
DEBIAN="/root/.venvs/oci-cli/bin/python"
WINDOW="AUTORIZO_JANELA_COOPERATIVA_E6_SEM_STARTS_EXTERNOS"
APPROVAL="AUTORIZO_R78B2P4_GATILHOS_DIVERSIONS_SEM_INSTALAR"
R3_RECORDED_REPORT=bytes("{\"authority\":\"TERMUX_UNCHANGED\",\"candidate_manifest\":\"a2aa67ea0287cc2942bb2a693a30d72b915ce4118c55134e79cbe7698a97eb5d\",\"database_connections\":\"NONE\",\"deployment\":\"NOT_AUTHORIZED\",\"dpkg_status_sha256\":\"1a3e8c586206f494bdeaf5e241fea3592212c586bf60f3fcde0a9bcc262ef71a\",\"executor_sha256\":\"f79d6e3b25b8fba9f76ab9416d848118e4244d6a57a552d84c52ee0403be8030\",\"host_preservation\":\"REOBSERVED_AFTER_TEMP_CLEANUP\",\"host_witness_sha256\":\"23e01830ca8f61d5db3ab0b132cce4cb64c599d7358d549dfae4b3f90621ff77\",\"install_plan\":\"BLOCKED_REQUIRES_EXACT_DEPENDENCY_AND_ROLLBACK_REVIEW\",\"oci_cloud_rules\":\"NOT_REATTESTED_BY_HOST_REVIEW\",\"package\":{\"architecture\":\"arm64\",\"binary_sha256\":\"6da742da7bb1a73f89c01a1e098aaa5df3ba0f4dab4cbf229b614ea5d4030a3c\",\"contents_sha256\":\"00a437cefcf4d2aed6b6f292385132940dd4982c06971e0214f074e22b2e8e66\",\"control_sha256\":{\"conffiles\":\"42103f9025c41e84fc67aa5dda744dc75fa243bdd3edc5ac3440aec89a7a0f11\",\"control\":\"8bee127038b6dff012829d53bdb0d7a028350c8770298d7e815c4786b88f318f\",\"md5sums\":\"e7a3497bd4f50bb52cef850d6ecfc8d6a0fa8187874e909a51e69fec323bb0f7\",\"postinst\":\"61e41b0b9aa3409abada3ec3f589592bebb83eb631d2168feca45e8c3614c926\",\"postrm\":\"168ed13b8ad21e72780561f14d15a7632680269948b4f61598a28f46acbabd62\",\"prerm\":\"7bc9264d9c99efd82ed9527b7a827f407abf970744a7f7925ed57081d79e8401\"},\"depends\":\"libc6 (>= 2.34), libzstd1 (>= 1.5.5), libnss3-tools, media-types\",\"name\":\"caddy\",\"sha256\":\"83c00e66c175a8f86c5085a0a67c802cc72f7b43bb4f55eae024041a3e6ac686\",\"size\":9457164,\"vendor_config_sha256\":\"66177d46fa761acb07208065db9b0274cb1b12c02ac43b9bfc9857b698b1ccfe\",\"vendor_unit_path\":\"/lib/systemd/system/caddy.service\",\"vendor_unit_sha256\":\"df2189b76e606ba16f620a348a4ecab446c6760234363566d473a2a51636ebe7\",\"version\":\"2.6.2-6ubuntu0.24.04.3\"},\"package_installations\":\"NONE\",\"package_scripts_review\":\"CADDY_HASHES_ONLY_DEPENDENCIES_NOT_DOWNLOADED\",\"persistent_db_writes\":\"NONE\",\"production\":\"BLOCKED\",\"public_listener\":\"NONE\",\"r78_plan_sha256\":\"c5e834ebb19ce540fee4cd0734c1f2a8fe46bfd7ea53db0fc4c2691d1fab15f9\",\"r78a_receipt_sha256\":\"995c7b9ec63570582699467a2cf6bc7f9f3a233a127a34dcb2b0fdad133d3c33\",\"restore_plan_sha256\":\"90ca823d395928b9cf4f9359698cb8e949207d1f5654f2048e192d862b583339\",\"result\":\"DEPENDENCY_ACTIONS_REVIEW_REQUIRED_NO_INSTALL\",\"service_starts\":\"NONE\",\"simulation\":{\"new\":2,\"order\":[{\"name\":\"libnss3-tools\",\"verb\":\"Inst\"},{\"name\":\"caddy\",\"verb\":\"Inst\"},{\"name\":\"libnss3-tools\",\"verb\":\"Conf\"},{\"name\":\"caddy\",\"verb\":\"Conf\"}],\"packages\":[{\"architecture\":\"arm64\",\"component\":\"main\",\"name\":\"libnss3-tools\",\"old_version\":null,\"sha256\":\"f6f1f244dcf90322f2c8733589c35ee0c66f647ea065b1ac9f5452afe110c4dd\",\"size\":597572,\"version\":\"2:3.98-1ubuntu0.3\"},{\"architecture\":\"arm64\",\"component\":\"universe\",\"name\":\"caddy\",\"old_version\":null,\"sha256\":\"83c00e66c175a8f86c5085a0a67c802cc72f7b43bb4f55eae024041a3e6ac686\",\"size\":9457164,\"version\":\"2.6.2-6ubuntu0.24.04.3\"}],\"removed\":0,\"upgraded\":0},\"source_head\":\"e9f41171ce854338eabfe0e93859710d9e8708a2\",\"target_states\":{\"/etc/caddy/Caddyfile\":\"ABSENT\",\"/etc/fr-finance/explicitly-reviewed-staging-deploy\":\"ABSENT\",\"/etc/systemd/system/caddy.service\":\"ABSENT\",\"/etc/systemd/system/fr-finance-staging-api.service\":\"ABSENT\",\"/usr/sbin/policy-rc.d\":\"ABSENT\"}}","ascii")
# R3 and R5 operator returns agree on the same postrm digest; R4
# transcribed one digit incorrectly. Preserve the erroneous record verbatim.
R3_RECORDED_SHA="23fd83a839841c9b6d44b72ae0ec79b5a8bdb2ec94d26b1df26f9a07e3eb78d9"
R3_REPORT_SHA="8e2922f09844ce5d65dd83493ce360d5f2812b888d1d944a168757de6a74f7ef"
R3_POSTRM_TRANSCRIBED=b"168ed13b8ad21e72780561f14d15a7632680269948b4f61598a28f46acbabd62"
R3_POSTRM_OBSERVED=b"168ed13b8ad21e72780561f14d15a7633680269948b4f61598a28f46acbabd62"
R3_REPORT=R3_RECORDED_REPORT.replace(R3_POSTRM_TRANSCRIBED,R3_POSTRM_OBSERVED)
R3_CORRECTION="POSTRM_SINGLE_HEX_DIGIT_TRANSCRIPTION_R3_R5_MATCH"
R4_RESULT="EXACT_TWO_PACKAGE_ARTIFACT_REVIEW_NO_INSTALL"
R5_RESULT="R3_BASELINE_DRIFT_REVIEW_REQUIRED_NO_INSTALL"
R5_KEYS=("host_witness_sha256","dpkg_status_sha256","package","simulation","target_states","artifact_reviews")
# Typed manual review of the R6 operator report. This is a summary,
# not a fabricated full R6 receipt or a new host baseline.
B2_R6_HEAD="e5585f54c62a056892304586697b4ded8b047fb9"
B2_R6_EXECUTOR="205f7dcd8c7e3aec5ff8abbbb9cac35d17c666debfe48d2959ac449035af7712"
B2_DEP_CONTROL={"control":"9a68e0fb92e1b5fb5b350ac764b58122a180683dbbd1138f6c56da81d8321a6e",
    "md5sums":"6041caa479ad04eca61c50ad197844f95d57b78dfe36eec6afc11822f91f87ad"}
B2_DEP_CONTENTS="35196c2dbc67e915738391cffd1a2edfb4a6af7178c6dd0dc2511e8a9b8d46a1"
B2_RESULT="PREINSTALL_ROLLBACK_SCOPE_REVIEW_NO_APPLY"
B2_UNITS=("caddy.service","caddy-api.service","fr-finance-staging-api.service")
B2_TIMERS=("apt-daily.timer","apt-daily-upgrade.timer","apt-daily.service","apt-daily-upgrade.service","unattended-upgrades.service")
B2_PATHS=("/etc/caddy","/var/lib/caddy","/var/log/caddy",
    "/etc/systemd/system/caddy.service","/etc/systemd/system/caddy-api.service",
    "/etc/systemd/system/fr-finance-staging-api.service",
    "/run/systemd/system/caddy.service","/run/systemd/system/caddy-api.service",
    "/run/systemd/system/fr-finance-staging-api.service",
    "/etc/systemd/system/multi-user.target.wants/caddy.service",
    "/etc/systemd/system/multi-user.target.wants/caddy-api.service",
    "/usr/lib/systemd/system/caddy.service","/usr/lib/systemd/system/caddy-api.service",
    "/var/lib/systemd/deb-systemd-helper-enabled/caddy.service.dsh-also",
    "/var/lib/systemd/deb-systemd-helper-enabled/caddy-api.service.dsh-also",
    "/var/lib/systemd/deb-systemd-helper-masked/caddy.service",
    "/var/lib/systemd/deb-systemd-helper-masked/caddy-api.service",
    "/usr/sbin/policy-rc.d","/etc/fr-finance/explicitly-reviewed-staging-deploy")
B2_HELPERS=("/usr/bin/systemctl","/usr/bin/deb-systemd-helper","/usr/bin/deb-systemd-invoke",
    "/usr/sbin/invoke-rc.d","/usr/bin/dpkg","/usr/bin/apt-get","/usr/sbin/groupadd",
    "/usr/sbin/useradd","/usr/sbin/usermod","/usr/bin/getent")
B2_DB_FILES=("/etc/passwd","/etc/group","/etc/shadow","/etc/gshadow",
    "/var/lib/dpkg/status","/var/lib/apt/extended_states")
B2_EFFECTS=("CADDY_ACCOUNT_AND_GROUP_CREATION","CADDY_WWW_DATA_MEMBERSHIP",
    "CADDY_HOME_AND_LOG_DIR_CREATION","DEB_SYSTEMD_HELPER_ENABLE_AND_UNMASK_BOTH_UNITS",
    "DEB_SYSTEMD_INVOKE_START_OR_RESTART","SYSTEMCTL_DAEMON_RELOAD",
    "PRERM_STOP_BOTH_UNITS","POSTRM_MASK_UNMASK_PURGE_AND_RECURSIVE_DELETE",
    "LIBNSS3_TOOLS_NO_MAINTAINER_SCRIPTS_OR_REPORTED_ACTIVATION_PATHS")
B2_GATES=("EXACT_SIGNED_PACKAGE_PAYLOAD_COLLISION_REVIEW",
    "EXACT_HELPER_AND_TRIGGER_REVIEW","THREE_PERSISTENT_MASKS_AND_POLICY_RC_D_101",
    "EXCLUSIVE_DPKG_APT_TRANSACTION_AND_MAINTENANCE_WINDOW",
    "ENCRYPTED_RESTORABLE_BOOT_VOLUME_OR_EQUIVALENT_FULL_OS_RECOVERY",
    "EXPLICIT_ACCOUNT_CREATION_AND_DAEMON_RELOAD_AUTHORIZATION",
    "EXPLICIT_INSTALL_AUTHORIZATION_BOUND_TO_CURRENT_EVIDENCE")
R4_OUTPUT_LIMIT=131072
REVIEW_TEXT_NAMES=frozenset(("preinst","postinst","prerm","postrm","config","triggers","conffiles","control"))
LIMIT=4*1024*1024
STAGES=frozenset("R78B1_DIAG_"+x for x in (
    "HOST_BEFORE","PACKAGE","DEPENDENCY_SIMULATION","CONFIG_REVIEW","HOST_AFTER","REMOTE","DEBIAN","NATIVE",
    "SIM_STATUS_SNAPSHOT","SIM_APT_COMMAND","SIM_OUTPUT","SIM_REMOVAL","SIM_EXTRA_ACTIONS",
    "SIM_ACTION_COUNT","SIM_ACTION","SIM_ARCH","SIM_SUMMARY","SIM_STATUS_DRIFT",
    "SIM_INDEX_SCOPE","SIM_INDEX_UPDATE","SIM_INDEX_SIGNATURE","SIM_PACKAGE_DRIFT",
    "SIM_APT_UNMET","SIM_APT_NO_CANDIDATE","SIM_APT_TIMEOUT","SIM_APT_OUTPUT",
    "SIM_PLAN_FORMAT","SIM_PLAN_METADATA","SIM_PLAN_BINDING",
    "R4_PRIOR","R4_PLAN_DRIFT","R4_DOWNLOAD","R4_CONTROL","R4_REPORT",
    "R5_DRIFT_REPORT","R6_TRANSCRIPTION","B2_PRECHECK","B2_REPORT","P3_PAYLOAD","P3_HELPERS","P3_TRIGGERS","P3_REPORT","P4_METADATA","P4_REPORT",
    "REMOTE_BOOTSTRAP","REMOTE_IDENTITY","REMOTE_STAGE","REMOTE_CLEANUP","REMOTE_RECEIPT",
    "SSH_CUSTODY","SSH_LOCATOR","SSH_RECEIPT","RELAY_RECEIPT",
    *(hop+"_"+reason for hop in ("SSH","RELAY") for reason in (
        "SPAWN","WRITE","TIMEOUT","OUTPUT_LIMIT","EXIT","EMPTY","FORMAT","AUTH",
        "HOST_KEY","NETWORK","SUDO","PROTOCOL"))))
class Blocked(RuntimeError):pass
def req(ok,reason):
    if not ok:raise Blocked(reason)
def canonical(value):
    return json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=True,allow_nan=False).encode("ascii")
def sha(raw):return hashlib.sha256(raw).hexdigest()
def blob(raw):return hashlib.sha1(("blob %d\0"%len(raw)).encode()+raw).hexdigest()
def pin(value,n=64):return type(value) is str and re.fullmatch("[0-9a-f]{%d}"%n,value) is not None and value!="0"*n
def parse(raw,limit=16384):
    req(type(raw) is bytes and 0<len(raw)<=limit,"R78B1_JSON_LIMIT")
    def unique(pairs):
        value={}
        for k,v in pairs:
            req(k not in value,"R78B1_DUPLICATE");value[k]=v
        return value
    obj=json.loads(raw,object_pairs_hook=unique)
    req(canonical(obj)==raw,"R78B1_CANONICAL")
    return obj

class Diagnostic(Blocked):pass
@contextlib.contextmanager
def stage(name):
    code="R78B1_DIAG_"+name
    req(code in STAGES,"R78B1_STAGE_SCOPE")
    try:yield
    except Diagnostic:raise
    except Exception:raise Diagnostic(code) from None

def checked_extra(files):
    req(type(files) is dict and set(files)==set(EXTRA),"R78B1_EXTRA_SCOPE")
    req(all(type(raw) is bytes and 0<len(raw)<=256*1024 and blob(raw)==EXTRA[n][1]
        for n,raw in files.items()),"R78B1_EXTRA_PIN")
    return files

def load_r75(extra):
    checked_extra(extra)
    mod=types.ModuleType("verified_r75");mod.__file__=R75
    exec(compile(extra[R75],R75,"exec"),mod.__dict__)
    return mod

def checked_evidence(r75,plan,restore,prior,extra):
    ev=r75.evidence(plan,restore,r75.REVIEW["restore_plan_sha256"],r75.REVIEW)
    verify_prior(r75,ev,prior,extra)
    return ev

def verify_prior(r75,ev,prior,extra):
    raw=canonical(prior)
    req(sha(raw)==PRIOR_RECEIPT_SHA,"R78B1_PRIOR_RECEIPT_PIN")
    r75.verify_result(raw,R75_HEAD,ev,sha(extra[R75]))
    return PRIOR_RECEIPT_SHA

def checked_deploy(r75,ev,deploy,https):
    req(type(deploy) is dict and sha(canonical(deploy))==PLAN_SHA,"R78B1_PLAN_PIN")
    req(type(https) is dict and sha(canonical(https))==HTTPS_SHA,"R78B1_HTTPS_PIN")
    req(deploy.get("review_head")==R78_HEAD and deploy.get("r77_head")==R77_HEAD
        and deploy.get("r77_receipt_sha256")==HTTPS_SHA
        and deploy.get("decision")=="PLAN_ONLY_NO_APPLY"
        and deploy.get("authority")=="TERMUX_UNCHANGED"
        and deploy.get("production")=="BLOCKED"
        and deploy.get("bind")=="127.0.0.1"
        and all(deploy.get(k) is False for k in ("install_authorized","start_authorized",
            "rollback_authorized","cutover_authorized","production_authorized","public_https_authorized")),
        "R78B1_PLAN_SCOPE")
    expected={"source_head":R77_HEAD,"executor_sha256":HTTPS_CODE,
        "r75_receipt_sha256":PRIOR_RECEIPT_SHA,"restore_plan_sha256":ev["approved"],
        "candidate_manifest":ev["receipt"]["candidate_manifest"],
        "candidate_entries":ev["receipt"]["candidate_entries"],
        "completed_intent_sha256":sha(r75.journal_bytes(ev["approved"])),
        "host_review_sha256":sha(canonical(ev["review"])),
        "caddy_binary_sha256":https.get("caddy_binary_sha256"),
        "result":"PRIVATE_HTTPS_POOL_VERIFIED_OVERLAY_DISCARDED",
        "authority":"TERMUX_UNCHANGED","production":"BLOCKED",
        "persistent_db_writes":"NONE","public_listener":"NONE",
        "real_sessions":"NONE","service_installations":"NONE"}
    req(pin(expected["caddy_binary_sha256"]) and https==expected,"R78B1_HTTPS_BINDING")

def checked_r78a(extra,ev):
    checked_extra(extra)
    req(sha(R78A_RECEIPT)==R78A_RECEIPT_SHA and sha(extra[R78A])==R78A_CODE,"R78B1_R78A_PIN")
    ns={"__name__":"verified_r78a_history","__file__":R78A}
    exec(compile(extra[R78A],R78A,"exec"),ns)
    return ns["verify_result"](None,None,R78A_RECEIPT,R78A_HEAD,ev,R78A_CODE)

def verify_r3_transcription():
    with stage("R6_TRANSCRIPTION"):
        req(sha(R3_RECORDED_REPORT)==R3_RECORDED_SHA and sha(R3_REPORT)==R3_REPORT_SHA
            and R3_RECORDED_REPORT.count(R3_POSTRM_TRANSCRIBED)==1
            and len(R3_RECORDED_REPORT)==len(R3_REPORT)
            and sum(x!=y for x,y in zip(R3_RECORDED_REPORT,R3_REPORT))==1,
            "R6_TRANSCRIPTION_HASH")
        original=parse(R3_RECORDED_REPORT);corrected=parse(R3_REPORT)
        req(original["package"]["control_sha256"]["postrm"]==R3_POSTRM_TRANSCRIBED.decode("ascii"),
            "R6_TRANSCRIPTION_FIELD")
        original["package"]["control_sha256"]["postrm"]=R3_POSTRM_OBSERVED.decode("ascii")
        req(original==corrected,"R6_TRANSCRIPTION_ONLY_POSTRM")
        return corrected

def approval_token(head,code_pin):
    req(pin(head,40) and pin(code_pin),"R78B1_APPROVAL_PIN")
    return APPROVAL+":"+head+":"+R78A_RECEIPT_SHA+":"+R3_RECORDED_SHA+":"+sha(R3_REPORT)+":"+sha(canonical(b2_review_record()))+":"+P3_OBSERVATION+":"+sha(canonical(P4_METADATA))+":"+code_pin

def pack(r74,r75,head,files,raw74,extra,plan,restore,prior,deploy,https,code_pin,token,window):
    verify_r3_transcription()
    checked_extra(extra);r74.checked_files(files)
    req(blob(raw74)==r75.R74_PIN,"R78B1_R74_PIN")
    ev=checked_evidence(r75,plan,restore,prior,extra)
    checked_deploy(r75,ev,deploy,https);checked_r78a(extra,ev)
    req(token==approval_token(head,code_pin) and window==WINDOW,"R78B1_APPROVAL")
    raw=canonical({"head":head,"files":{n:r74.b64(v) for n,v in files.items()},
        "r74":r74.b64(raw74),"extra":{n:r74.b64(v) for n,v in extra.items()},
        "plan":plan,"restore":restore,"prior":prior,"deploy":deploy,"https":https,
        "code_sha256":code_pin,"token":token,"window":window})
    req(len(raw)<=LIMIT,"R78B1_BUNDLE_LIMIT")
    return raw

def unpack(raw,head,digest):
    req(pin(digest) and sha(raw)==digest,"R78B1_BUNDLE_PIN")
    obj=parse(raw,LIMIT)
    req(type(obj) is dict and set(obj)=={"head","files","r74","extra","plan","restore","prior",
        "deploy","https","code_sha256","token","window"} and obj["head"]==head
        and type(obj["extra"]) is dict and type(obj["files"]) is dict,"R78B1_BUNDLE_SCOPE")
    req(set(obj["extra"])==set(EXTRA),"R78B1_EXTRA_SCOPE")
    extra=checked_extra({n:base64.b64decode(v,validate=True) for n,v in obj["extra"].items()})
    r75=load_r75(extra)
    raw74=base64.b64decode(obj["r74"],validate=True);r74=r75.load_r74(raw74)
    req(set(obj["files"])==set(r74.PINS),"R78B1_FILE_SCOPE")
    files=r74.checked_files({n:r74.unb64(v,256*1024) for n,v in obj["files"].items()})
    req(pack(r74,r75,head,files,raw74,extra,obj["plan"],obj["restore"],obj["prior"],
        obj["deploy"],obj["https"],obj["code_sha256"],obj["token"],obj["window"])==raw,"R78B1_BUNDLE_CANONICAL")
    ev=checked_evidence(r75,obj["plan"],obj["restore"],obj["prior"],extra)
    return r74,r75,files,extra,obj,ev

VERSION_RE=r"[0-9][A-Za-z0-9.+:~\-]{0,100}"
TARGETS=("/etc/caddy/Caddyfile","/etc/systemd/system/caddy.service",
    "/etc/systemd/system/fr-finance-staging-api.service","/usr/sbin/policy-rc.d",
    "/etc/fr-finance/explicitly-reviewed-staging-deploy")
CONTROL_NAMES=frozenset(("control","md5sums","conffiles","preinst","postinst","prerm","postrm","triggers","config","templates"))

def simulation(raw,version):
    with stage("SIM_OUTPUT"):
        req(type(raw) is str and len(raw)<=128*1024 and re.fullmatch(VERSION_RE,version),"R78B1_SIM_SCOPE")
    # Keep the exact original acceptance rule; finite codes disclose no
    # package names, solver output, host paths or credentials.
    lines=[x for x in raw.splitlines() if x.startswith(("Inst ","Conf ","Remv ","Purg "))]
    with stage("SIM_REMOVAL"):
        req(not any(x.startswith(("Remv ","Purg ")) for x in lines),"R78B1_SIM_REMOVAL")
    with stage("SIM_EXTRA_ACTIONS"):
        req(len(lines)<=2,"R78B1_SIM_EXTRA")
    with stage("SIM_ACTION_COUNT"):
        req(len(lines)==2,"R78B1_SIM_ACTIONS")
    for verb,line in zip(("Inst","Conf"),lines):
        with stage("SIM_ACTION"):
            req(re.fullmatch(verb+r" caddy(?:\:arm64)? \("+re.escape(version)+r" [^\r\n]+\)",line),
                "R78B1_SIM_ACTION")
        with stage("SIM_ARCH"):
            req("[arm64]" in line,"R78B1_SIM_ARCH")
    with stage("SIM_SUMMARY"):
        summary=re.findall(r"(?m)^0 upgraded, 1 newly installed, 0 to remove and [0-9]+ not upgraded\.$",raw)
        req(len(summary)==1,"R78B1_SIM_SUMMARY")
    return ["INSTALL_CADDY_ONLY","CONFIGURE_CADDY_ONLY"]


def prepare_solver_indexes(f1,r8,work,package):
    # F1 is historically pinned: its universe-only indexes prove the
    # Caddy artifact, not the completeness of the dependency universe.
    # Expand only the disposable source list, on the same signed Ubuntu
    # archive, and verify the exact downloaded package again.
    apt=work/"apt";sources=apt/"sources.list";conf=apt/"apt.conf"
    keyring=work/"ubuntu-archive-snapshot.gpg"
    with stage("SIM_INDEX_SCOPE"):
        req(all(p.resolve(strict=True)==p for p in (sources,conf,keyring,apt/"lists")),
            "R78B1_INDEX_PATH")
        mirror,=f1.archive_mirrors("arm64",False)
        req(mirror=="https://ports.ubuntu.com/ubuntu-ports","R78B1_INDEX_MIRROR")
        def source_lines(components):
            return "".join(f"deb [arch=arm64 signed-by={keyring},{f1.ARCHIVE_FINGERPRINT}] {mirror} {suite} {components}\n"
                for suite in ("noble","noble-updates","noble-security"))
        req(sources.read_text()==source_lines("universe") and
            r8.regular(apt/"status",32*1024*1024)==b"","R78B1_INDEX_ORIGINAL")
        config=r8.regular(conf,128*1024)
        key_pin=sha(r8.regular(keyring,1024*1024))
        sources.write_text(source_lines("main universe"))
    env=dict(f1.BASE_ENV,APT_CONFIG=str(conf),HOME=str(work))
    with stage("SIM_INDEX_UPDATE"):
        f1.command(["apt-get","update"],env=env,limit=240)
    with stage("SIM_INDEX_SIGNATURE"):
        releases=sorted((apt/"lists").glob("*_InRelease"))
        req(len(releases)==3 and all(p.resolve(strict=True)==p for p in releases)
            and {p.name for p in releases}=={
                "ports.ubuntu.com_ubuntu-ports_dists_"+suite+"_InRelease"
                for suite in ("noble","noble-updates","noble-security")},"R78B1_RELEASE_SCOPE")
        for p in releases:
            f1.verify_signature_status(f1.command(["gpgv","--homedir",work/"gpg-home",
                "--status-fd","1","--keyring",keyring,p],limit=30))
        req(sources.read_text()==source_lines("main universe")
            and r8.regular(conf,128*1024)==config
            and sha(r8.regular(keyring,1024*1024))==key_pin
            and r8.regular(apt/"status",32*1024*1024)==b"","R78B1_INDEX_DRIFT")
    with stage("SIM_PACKAGE_DRIFT"):
        raw=f1.command(["apt-cache","show","caddy="+package["version"]],env=env)
        req(f1.package_record(raw,package["version"],"arm64")==
            (package["sha256"],package["size"])
            and f1.digest(work/"package.deb")==package["sha256"]
            and (work/"package.deb").stat().st_size==package["size"],
            "R78B1_SOLVER_PACKAGE_PIN")


def bounded_solver(argv,env):
    # Limit streams rather than RLIMIT_FSIZE: APT may need a larger
    # anonymous working cache. Never expose its output to the operator.
    p=subprocess.Popen(argv,env=env,stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,stderr=subprocess.PIPE,start_new_session=True)
    buffers={"stdout":bytearray(),"stderr":bytearray()}
    deadline=time.monotonic()+60
    try:
        with selectors.DefaultSelector() as sel:
            sel.register(p.stdout,selectors.EVENT_READ,"stdout")
            sel.register(p.stderr,selectors.EVENT_READ,"stderr")
            while sel.get_map():
                remaining=deadline-time.monotonic()
                if remaining<=0:raise Diagnostic("R78B1_DIAG_SIM_APT_TIMEOUT")
                for key,_ in sel.select(remaining):
                    data=os.read(key.fd,8192)
                    if not data:sel.unregister(key.fileobj);continue
                    buf=buffers[key.data];buf.extend(data)
                    with stage("SIM_APT_OUTPUT"):
                        req(len(buf)<131072,"R78B1_SOLVER_OUTPUT")
        try:rc=p.wait(timeout=max(0.01,deadline-time.monotonic()))
        except subprocess.TimeoutExpired:
            raise Diagnostic("R78B1_DIAG_SIM_APT_TIMEOUT") from None
        return rc,bytes(buffers["stdout"]),bytes(buffers["stderr"])
    finally:
        if p.poll() is None:
            try:os.killpg(p.pid,signal.SIGKILL)
            except ProcessLookupError:pass
            p.wait(timeout=10)
        p.stdout.close();p.stderr.close()


def run_solver(env,work,version):
    req(work.resolve(strict=True)==work and re.fullmatch(VERSION_RE,version),
        "R78B1_SOLVER_SCOPE")
    # APT -s cannot execute package scripts or perform an installation.
    argv=["/usr/bin/apt-get","-s","--no-install-recommends","--no-remove",
        "-o","Debug::NoLocking=true","install","caddy="+version]
    rc,stdout,stderr=bounded_solver(argv,env)
    with stage("SIM_APT_OUTPUT"):
        req(len(stdout)<131072 and len(stderr)<131072,"R78B1_SOLVER_OUTPUT")
        output=stdout.decode("utf-8",errors="strict")
        errors=stderr.decode("utf-8",errors="strict")
    if rc:
        # Never relay raw APT messages, package names or paths.
        message=(output+"\n"+errors).lower()
        if any(x in message for x in ("unmet dependencies","held broken packages",
                "unable to correct problems","dependency problems")):
            raise Diagnostic("R78B1_DIAG_SIM_APT_UNMET")
        if any(x in message for x in ("unable to locate package","has no installation candidate",
                "was not found","can't find a source to download version")):
            raise Diagnostic("R78B1_DIAG_SIM_APT_NO_CANDIDATE")
        raise Diagnostic("R78B1_DIAG_SIM_APT_COMMAND")
    return output


PLAN_NAME_RE=r"[a-z0-9][a-z0-9+.\-]{1,127}"
PLAN_MAX_PACKAGES=16
PLAN_RESULT="DEPENDENCY_ACTIONS_REVIEW_REQUIRED_NO_INSTALL"

def parse_extra_actions(raw,version):
    # Only public archive package names and versions leave the host.
    # Refuse unknown formats, removals and unpaired actions; no policy
    # change to the original Caddy-only success path.
    with stage("SIM_PLAN_FORMAT"):
        req(type(raw) is str and len(raw)<131072 and re.fullmatch(VERSION_RE,version),"R78B1_PLAN_INPUT")
        lines=[x for x in raw.splitlines() if x.startswith(("Inst ","Conf ","Remv ","Purg "))]
        req(2<len(lines)<=2*PLAN_MAX_PACKAGES,"R78B1_PLAN_COUNT")
        pattern=(r"(Inst|Conf) ("+PLAN_NAME_RE+r")(?::(arm64|all))?"
            r"(?: \[("+VERSION_RE+r")\])? \(("+VERSION_RE+r") [^\r\n\[\]]+ \[(arm64|all)\]\)")
        packages={};configured=set();order=[]
        for line in lines:
            m=re.fullmatch(pattern,line)
            req(m is not None,"R78B1_PLAN_ACTION_FORMAT")
            verb,name,suffix,old,ver,arch=m.groups()
            req(suffix in (None,arch) or (suffix=="arm64" and arch=="all"),"R78B1_PLAN_ARCH")
            if verb=="Inst":
                req(name not in packages and (old is None or old!=ver),"R78B1_PLAN_DUPLICATE")
                packages[name]={"name":name,"architecture":arch,"version":ver,"old_version":old}
            else:
                req(old is None and name in packages and name not in configured
                    and (ver,arch)==(packages[name]["version"],packages[name]["architecture"]),
                    "R78B1_PLAN_CONFIG_PAIR")
                configured.add(name)
            order.append({"verb":verb,"name":name})
        req(set(packages)==configured and "caddy" in packages and
            packages["caddy"]=={"name":"caddy","architecture":"arm64","version":version,"old_version":None},
            "R78B1_PLAN_CADDY")
        summaries=re.findall(r"(?m)^([0-9]+) upgraded, ([0-9]+) newly installed, 0 to remove and [0-9]+ not upgraded\.$",raw)
        req(len(summaries)==1,"R78B1_PLAN_SUMMARY")
        upgraded,new=map(int,summaries[0])
        req(upgraded==sum(p["old_version"] is not None for p in packages.values())
            and new==len(packages)-upgraded,"R78B1_PLAN_SUMMARY_COUNT")
        return {"packages":list(packages.values()),"order":order,"upgraded":upgraded,"new":new,"removed":0}

def signed_plan_record(raw,p):
    # apt-cache reads the already verified main/universe index. Never
    # include filenames, descriptions, dependencies or other raw output.
    with stage("SIM_PLAN_METADATA"):
        req(type(raw) is str and 0<len(raw)<=1024*1024,"R78B1_PLAN_RECORD_SIZE")
        records=set()
        for para in raw.strip().split("\n\n"):
            fields={}
            for line in para.splitlines():
                if line and not line[0].isspace() and ": " in line:
                    k,v=line.split(": ",1)
                    req(k not in fields,"R78B1_PLAN_DUPLICATE_FIELD");fields[k]=v
            if tuple(fields.get(k) for k in ("Package","Version","Architecture"))!=(
                p["name"],p["version"],p["architecture"]):continue
            filename=fields.get("Filename","")
            match=re.fullmatch(r"pool/(main|universe)/[A-Za-z0-9.+~_/-]+\.deb",filename)
            digest=fields.get("SHA256","");size=fields.get("Size","")
            # Installed status entries without a signed archive record
            # are not evidence. Reject malformed or conflicting records.
            if not filename and not digest and not size:continue
            req(match is not None and ".." not in filename.split("/")
                and pin(digest) and re.fullmatch(r"[1-9][0-9]{0,8}",size)
                and int(size)<=100000000,"R78B1_PLAN_RECORD")
            records.add((digest,int(size),match.group(1)))
        req(len(records)==1,"R78B1_PLAN_RECORD_AMBIGUOUS")
        digest,size,component=next(iter(records))
        return {"sha256":digest,"size":size,"component":component}

def collect_extra_actions(f1,env,raw,version):
    plan=parse_extra_actions(raw,version)
    with stage("SIM_PLAN_METADATA"):
        for p in plan["packages"]:
            record=f1.command(["apt-cache","show",p["name"]+"="+p["version"]],env=env,limit=15)
            p.update(signed_plan_record(record,p))
    return plan

def validate_extra_plan(plan,package):
    with stage("SIM_PLAN_BINDING"):
        req(type(plan) is dict and set(plan)=={"packages","order","upgraded","new","removed"},
            "R78B1_PLAN_SCOPE")
        packages=plan["packages"];order=plan["order"]
        req(type(packages) is list and 2<=len(packages)<=PLAN_MAX_PACKAGES
            and type(order) is list and len(order)==2*len(packages),"R78B1_PLAN_LENGTH")
        by_name={}
        for p in packages:
            req(type(p) is dict and set(p)=={"name","architecture","version","old_version","sha256","size","component"}
                and type(p["name"]) is str and re.fullmatch(PLAN_NAME_RE,p["name"])
                and p["name"] not in by_name and p["architecture"] in ("arm64","all")
                and type(p["version"]) is str and re.fullmatch(VERSION_RE,p["version"])
                and (p["old_version"] is None or (type(p["old_version"]) is str
                    and re.fullmatch(VERSION_RE,p["old_version"]) and p["old_version"]!=p["version"]))
                and pin(p["sha256"]) and type(p["size"]) is int and 0<p["size"]<=100000000
                and p["component"] in ("main","universe"),"R78B1_PLAN_PACKAGE")
            by_name[p["name"]]=p
        installed=[];configured=set()
        for a in order:
            req(type(a) is dict and set(a)=={"verb","name"} and type(a["name"]) is str
                and a["name"] in by_name,"R78B1_PLAN_ORDER")
            name=a["name"]
            if a["verb"]=="Inst":
                req(name not in installed,"R78B1_PLAN_ORDER_DUP");installed.append(name)
            else:
                req(a["verb"]=="Conf" and name in installed and name not in configured,"R78B1_PLAN_ORDER_PAIR")
                configured.add(name)
        req(installed==list(by_name) and set(installed)==configured,"R78B1_PLAN_ORDER_SCOPE")
        upgraded=sum(p["old_version"] is not None for p in packages)
        req(all(type(plan[k]) is int for k in ("upgraded","new","removed"))
            and (plan["upgraded"],plan["new"],plan["removed"])==(upgraded,len(packages)-upgraded,0),
            "R78B1_PLAN_COUNTS")
        c=by_name.get("caddy")
        req(c is not None and c["old_version"] is None and
            all(c[k]==package[k] for k in ("name","architecture","version","sha256","size")),
            "R78B1_PLAN_CADDY_PIN")
        return plan

def simulate_dependencies(f1,r8,work,status,status_pin,ver,*,report_extra=False):
    # No dependency downloads, host APT writes or transactions.
    apt=work/"apt";snapshot=apt/"status"
    with stage("SIM_STATUS_SNAPSHOT"):
        req(snapshot.resolve(strict=True)==snapshot and
            r8.regular(snapshot,32*1024*1024)==b"","R78B1_STATUS_SNAPSHOT")
        snapshot.write_bytes(status)
    env=dict(f1.BASE_ENV,APT_CONFIG=str(apt/"apt.conf"),HOME=str(work))
    try:
        with stage("SIM_APT_COMMAND"):
            req(re.fullmatch(VERSION_RE,ver),"R78B1_SOLVER_VERSION")
            out=run_solver(env,work,ver)
        try:return simulation(out,ver)
        except Diagnostic as exc:
            if not report_extra or str(exc)!="R78B1_DIAG_SIM_EXTRA_ACTIONS":raise
            return collect_extra_actions(f1,env,out,ver)
    finally:
        with stage("SIM_STATUS_DRIFT"):
            req(sha(r8.regular(snapshot,32*1024*1024))==status_pin,"R78B1_STATUS_DRIFT")


@contextlib.contextmanager
def temporary_package_review(work,mount_rows,postcheck):
    try:
        yield
    finally:
        with stage("REMOTE_CLEANUP"):
            req(work.resolve(strict=True)==work and work.parent==Path("/tmp")
                and work.name.startswith("frfinance-r78b1-package-"),"R78B1_TEMP_SCOPE")
            rows=mount_rows(Path("/proc/self/mountinfo").read_text())
            req(rows and not any(p==str(work) or p.startswith(str(work)+"/") for p,_,_ in rows),"R78B1_MOUNT")
            shutil.rmtree(work)
            req(not os.path.lexists(work),"R78B1_TEMP_REMAINS")
        # Even a failed resolver must reobserve preservation. Cleanup or
        # host drift overrides the original error; neither yields a receipt.
        with stage("HOST_AFTER"):
            postcheck()


def status_absent(raw):
    req(type(raw) is bytes and 0<len(raw)<=32*1024*1024,"R78B1_DPKG_STATUS")
    # Refuse residual caddy package records too; no upgrade or reinstallation.
    req(not re.search(rb"(?m)^Package: caddy$",raw),"R78B1_CADDY_EXISTING")
    for m in re.finditer(rb"(?m)^Status: (.+)$",raw):
        req(m.group(1) in (b"install ok installed",b"deinstall ok config-files",
             b"hold ok installed",b"purge ok not-installed"),"R78B1_DPKG_PENDING")
    return sha(raw)

def targets_snapshot(r8):
    result={}
    for name in TARGETS:
        p=Path(name)
        if not os.path.lexists(p):result[name]="ABSENT";continue
        st=p.lstat()
        req(st.st_uid==0,"R78B1_TARGET_OWNER")
        if stat.S_ISLNK(st.st_mode):
            req(name in TARGETS[1:3] and os.readlink(p)=="/dev/null","R78B1_TARGET_LINK")
            result[name]="MASK_DEV_NULL"
        else:
            req(stat.S_ISREG(st.st_mode) and not st.st_mode&0o022
                and p.resolve(strict=True)==p,"R78B1_TARGET_FILE")
            result[name]="REGULAR_SHA256:"+sha(r8.regular(p,1024*1024))
    # No approval marker may appear. Preserve both existing masks. R78-A
    # permits absent units, but package installation must have an explicit
    # protective mask plan if a mask is not already present.
    req(result[TARGETS[-1]]=="ABSENT","R78B1_START_MARKER")
    return result

def verified_r3(r74,files,ev):
    with stage("R4_PRIOR"):
        prior=parse(R3_REPORT)
        req(prior["source_head"]=="e9f41171ce854338eabfe0e93859710d9e8708a2"
            and prior["executor_sha256"]=="f79d6e3b25b8fba9f76ab9416d848118e4244d6a57a552d84c52ee0403be8030",
            "R4_PRIOR_PIN")
        keys=("host_witness_sha256","dpkg_status_sha256","package","simulation","target_states")
        req(prior==dependency_report_result(r74,files,prior["source_head"],ev,prior["executor_sha256"],
            {k:prior[k] for k in keys}),"R4_PRIOR_BINDING")
        req([p["name"] for p in prior["simulation"]["packages"]]==["libnss3-tools","caddy"]
            and prior["simulation"]["new"]==2 and prior["simulation"]["upgraded"]==0
            and prior["simulation"]["removed"]==0 and set(prior["target_states"].values())=={"ABSENT"},
            "R4_PRIOR_SCOPE")
        return prior

def public_control_text(raw):
    req(type(raw) is bytes and 0<len(raw)<=8192,"R4_PUBLIC_TEXT_SIZE")
    value=raw.decode("utf-8",errors="strict")
    req(all(c in "\t\n\r" or c.isprintable() for c in value),"R4_PUBLIC_TEXT_CHAR")
    return value


def review_control(r8,folder):
    with stage("R4_CONTROL"):
        req(folder.resolve(strict=True)==folder and folder.is_dir(),"R4_CONTROL_DIR")
        hashes={};texts={}
        for p in sorted(folder.iterdir()):
            req(p.name in CONTROL_NAMES and p.resolve(strict=True)==p and p.lstat().st_uid==0,"R4_CONTROL_FILE")
            raw=r8.regular(p,1024*1024);hashes[p.name]=sha(raw)
            if p.name in REVIEW_TEXT_NAMES:
                texts[p.name]=public_control_text(raw)
            elif p.name=="templates":
                raise Blocked("R4_TEMPLATE_MANUAL_SCOPE")
        req("control" in hashes and set(texts)==set(hashes)&REVIEW_TEXT_NAMES,
            "R4_CONTROL_MISSING")
        return {"sha256":hashes,"public_text":texts}

def package_review_metadata(f1,r8,work,prior,caddy_controls):
    # Reacquire only the exact signed libnss3-tools artifact. No install,
    # no package script execution, no persistent package cache.
    with stage("R4_DOWNLOAD"):
        dependency=prior["simulation"]["packages"][0]
        req(dependency["name"]=="libnss3-tools" and dependency["architecture"]=="arm64"
            and dependency["old_version"] is None,"R4_DEP_SCOPE")
        apt=work/"apt";download=apt/"dependency-download"
        download.mkdir(mode=0o755);download.chmod(0o755)
        account=pwd.getpwnam("_apt")
        os.chown(download,account.pw_uid,account.pw_gid)
        env=dict(f1.BASE_ENV,APT_CONFIG=str(apt/"apt.conf"),HOME=str(work))
        f1.command(["apt-get","download","libnss3-tools="+dependency["version"]],
            env=env,cwd=download,limit=180)
        files=list(download.iterdir())
        req(len(files)==1 and files[0].suffix==".deb" and stat.S_ISREG(files[0].lstat().st_mode),
            "R4_DOWNLOAD_COUNT")
        deb=work/"dependency.deb"
        f1.copy_download(files[0],deb,dependency["size"])
        f1.verify_package(deb,dependency["sha256"],dependency["size"])
        for field,key in (("Package","name"),("Architecture","architecture"),("Version","version")):
            req(f1.command(["dpkg-deb","--field",deb,field]).strip()==dependency[key],"R4_DEB_IDENTITY")
        manifest=f1.command(["dpkg-deb","--contents",deb],limit=60)
        req(0<len(manifest)<=1024*1024,"R4_PAYLOAD_MANIFEST")
        # Report only public archive metadata, never host file contents.
        # Include all paths bearing service/activation hooks, without
        # asserting absence of side effects elsewhere.
        activation=[]
        for line in manifest.splitlines():
            parts=line.split(maxsplit=5)
            req(len(parts)==6 and parts[5].startswith("./"),"R4_PAYLOAD_FORMAT")
            path=parts[5].split(" -> ",1)[0]
            if any(marker in path for marker in ("/systemd/","/init.d/","/cron.","/dbus-1/","/udev/","/tmpfiles.d/","/sysusers.d/")):
                if not path.endswith("/"):
                    req(re.fullmatch(r"\./[A-Za-z0-9_.+@/\-]{1,300}",path),"R4_ACTIVATION_PATH")
                    activation.append(path)
        req(len(activation)<=64 and len(set(activation))==len(activation),"R4_ACTIVATION_COUNT")
        control=work/"dependency-control"
        f1.command(["dpkg-deb","--control",deb,control],limit=30)
    controls=review_control(r8,control)
    return {"libnss3-tools":{"artifact":dependency,"contents_sha256":sha(manifest.encode()),
        "activation_paths":sorted(activation),"control":controls},
        "caddy":{"artifact":prior["simulation"]["packages"][1],"control":caddy_controls}}

def review_host(guard,files,ev,extra):
    import frfinance_m18_15_f2b_oracle_trial as r8
    import frfinance_m18_15_f3b4_r75_private_integration as r75
    from frfinance_m18_15_f2b_mount_rollback import mount_rows
    f1=r8.f1
    a=checked_r78a(extra,ev)
    prior=verified_r3(None,files,ev)
    with stage("HOST_BEFORE"):
        req(not any(p.name.startswith("frfinance-r78b1-package-") for p in Path("/tmp").iterdir()),"R78B1_PRIOR_WORKSPACE")
        before=r75.host_state(guard,files,ev)
        req(sha(canonical(before))==a["host_witness_sha256"],"R78B1_R78A_HOST_DRIFT")
        status=r8.regular(Path("/var/lib/dpkg/status"),32*1024*1024)
        status_pin=status_absent(status)
        targets=targets_snapshot(r8)
        tmp=os.statvfs("/tmp")
        req(tmp.f_bavail*tmp.f_frsize>=2*1024**3 and shutil.rmtree.avoids_symlink_attacks,"R78B1_TEMP_CAPACITY")
    def postcheck():
        after=r75.host_state(guard,files,ev);guard.check()
        req(after==before and targets_snapshot(r8)==targets
            and sha(r8.regular(Path("/var/lib/dpkg/status"),32*1024*1024))==status_pin
            and not any(p.name.startswith("frfinance-r78b1-package-") for p in Path("/tmp").iterdir()),
            "R78B1_HOST_DRIFT")
    # A changed target is never eligible for acquisition. A changed dpkg
    # digest alone permits only a fresh, read-only simulation, not a rebase.
    base={"host_witness_sha256":sha(canonical(before)),"dpkg_status_sha256":status_pin,
        "target_states":targets}
    if targets!=prior["target_states"]:
        with stage("HOST_AFTER"):postcheck()
        return dict(base,package=None,simulation=None,artifact_reviews=None)
    work=Path(tempfile.mkdtemp(prefix="frfinance-r78b1-package-",dir="/tmp"))
    with temporary_package_review(work,mount_rows,postcheck):
        with stage("PACKAGE"):
            work.chmod(0o711)
            old_mask=os.umask(0o022)
            try:binary=f1.acquire(work,"arm64",False)
            finally:os.umask(old_mask)
            binary_pin=sha(r8.regular(binary))
            req(binary_pin=="6da742da7bb1a73f89c01a1e098aaa5df3ba0f4dab4cbf229b614ea5d4030a3c",
                "R78B1_R77_BINARY_DRIFT")
            deb=work/"package.deb"
            ver=f1.command(["dpkg-deb","--field",deb,"Version"]).strip()
            req(re.fullmatch(VERSION_RE,ver),"R78B1_PACKAGE_VERSION")
            package={"name":"caddy","architecture":"arm64","version":ver,
                "sha256":f1.digest(deb),"size":deb.stat().st_size,"binary_sha256":binary_pin}
            manifest=f1.command(["dpkg-deb","--contents",deb],limit=60)
            req(0<len(manifest)<=1024*1024,"R78B1_PACKAGE_CONTENTS")
            package["contents_sha256"]=sha(manifest.encode())
            control=work/"control"
            f1.command(["dpkg-deb","--control",deb,control],limit=30)
            controls={}
            for p in sorted(control.iterdir()):
                req(p.name in CONTROL_NAMES and p.resolve(strict=True)==p and p.lstat().st_uid==0,
                    "R78B1_CONTROL_SCOPE")
                controls[p.name]=sha(r8.regular(p,1024*1024))
            req("control" in controls and "postinst" in controls and "prerm" in controls,
                "R78B1_CONTROL_INCOMPLETE")
            package["control_sha256"]=controls
            deps=f1.command(["dpkg-deb","--field",deb,"Depends"]).strip()
            req(0<len(deps)<=4096 and re.fullmatch(r"[A-Za-z0-9 .:+~<>=(),|\-]+",deps),"R78B1_DEPENDS")
            package["depends"]=deps
            units=[p for p in (work/"extracted/lib/systemd/system/caddy.service",
                work/"extracted/usr/lib/systemd/system/caddy.service") if p.is_file()]
            req(len(units)==1 and units[0].resolve(strict=True)==units[0],"R78B1_VENDOR_UNIT")
            package["vendor_unit_path"]="/"+str(units[0].relative_to(work/"extracted"))
            package["vendor_unit_sha256"]=sha(r8.regular(units[0],128*1024))
            default=work/"extracted/etc/caddy/Caddyfile"
            req(default.resolve(strict=True)==default,"R78B1_VENDOR_CONFIG")
            package["vendor_config_sha256"]=sha(r8.regular(default,128*1024))
        with stage("DEPENDENCY_SIMULATION"):
            prepare_solver_indexes(f1,r8,work,package)
            actions=simulate_dependencies(f1,r8,work,status,status_pin,ver,report_extra=True)
            if type(actions) is dict:validate_extra_plan(actions,package)
            # Exact artifact and action identities remain mandatory for
            # the dependency download. No changed package is accepted.
            reviews=None
            if package==prior["package"] and actions==prior["simulation"]:
                caddy_controls=review_control(r8,control)
                reviews=package_review_metadata(f1,r8,work,prior,caddy_controls)
        with stage("CONFIG_REVIEW"):
            req(blob(extra["Caddyfile"])==EXTRA["Caddyfile"][1]
                and blob(extra["api.service.template"])==EXTRA["api.service.template"][1],"R78B1_TEMPLATE")
            guard.check()
    return dict(base,package=package,simulation=actions,artifact_reviews=reviews)


def validate_observed(observed):
    req(type(observed) is dict and set(observed)=={"host_witness_sha256","dpkg_status_sha256",
        "package","simulation","target_states"},"R78B1_RESULT_SCOPE")
    req(observed["host_witness_sha256"]=="23e01830ca8f61d5db3ab0b132cce4cb64c599d7358d549dfae4b3f90621ff77"
        and pin(observed["dpkg_status_sha256"]),"R78B1_WITNESS")
    p=observed["package"]
    req(type(p) is dict and set(p)=={"name","architecture","version","sha256","size","binary_sha256",
        "contents_sha256","control_sha256","depends","vendor_unit_path","vendor_unit_sha256","vendor_config_sha256"}
        and p["name"]=="caddy" and p["architecture"]=="arm64" and type(p["version"]) is str
        and re.fullmatch(VERSION_RE,p["version"]) and type(p["size"]) is int and 0<p["size"]<=100000000
        and p["binary_sha256"]=="6da742da7bb1a73f89c01a1e098aaa5df3ba0f4dab4cbf229b614ea5d4030a3c"
        and all(pin(p[k]) for k in ("sha256","contents_sha256","vendor_unit_sha256","vendor_config_sha256"))
        and p["vendor_unit_path"] in ("/lib/systemd/system/caddy.service","/usr/lib/systemd/system/caddy.service"),
        "R78B1_PACKAGE")
    controls=p["control_sha256"]
    req(type(controls) is dict and {"control","postinst","prerm"}<=set(controls)<=CONTROL_NAMES
        and all(pin(x) for x in controls.values()),"R78B1_CONTROL")
    req(type(p["depends"]) is str and 0<len(p["depends"])<=4096
        and re.fullmatch(r"[A-Za-z0-9 .:+~<>=(),|\-]+",p["depends"]),"R78B1_DEPENDS")
    req(observed["simulation"]==["INSTALL_CADDY_ONLY","CONFIGURE_CADDY_ONLY"],"R78B1_SIMULATION")
    targets=observed["target_states"]
    req(type(targets) is dict and set(targets)==set(TARGETS) and targets[TARGETS[-1]]=="ABSENT","R78B1_TARGETS")
    for k,v in targets.items():
        req(type(v) is str and (v=="ABSENT" or (v=="MASK_DEV_NULL" and k in TARGETS[1:3])
            or (v.startswith("REGULAR_SHA256:") and pin(v[15:]))),"R78B1_TARGET_STATE")
    return observed

def receipt_result(r74,files,head,ev,code_pin,observed):
    req(pin(head,40) and pin(code_pin),"R78B1_RESULT_PIN")
    validate_observed(observed)
    return {"source_head":head,"executor_sha256":code_pin,"r78a_receipt_sha256":R78A_RECEIPT_SHA,
        "r78_plan_sha256":PLAN_SHA,"restore_plan_sha256":ev["approved"],
        "candidate_manifest":ev["receipt"]["candidate_manifest"],
        **observed,"result":"SIGNED_PACKAGE_SIMULATED_NO_INSTALL","authority":"TERMUX_UNCHANGED",
        "production":"BLOCKED","database_connections":"NONE","persistent_db_writes":"NONE",
        "package_installations":"NONE","service_starts":"NONE","public_listener":"NONE",
        "package_scripts_review":"HASHES_ONLY_MANUAL_REVIEW_REQUIRED",
        "install_plan":"NOT_AUTHORIZED_REQUIRES_AUTOSTART_AND_ROLLBACK_REVIEW",
        "oci_cloud_rules":"NOT_REATTESTED_BY_HOST_REVIEW","deployment":"NOT_AUTHORIZED"}

def verify_result(r74,files,raw,head,ev,code_pin):
    obj=parse(raw)
    keys=("host_witness_sha256","dpkg_status_sha256","package","simulation","target_states")
    req(type(obj) is dict and obj==receipt_result(r74,files,head,ev,code_pin,
        {k:obj.get(k) for k in keys}),"R78B1_RESULT_BINDING")
    return obj

def dependency_report_result(r74,files,head,ev,code_pin,observed):
    # Keep receipt_result/verify_result strictly Caddy-only. This is
    # evidence of a blocked simulation, never an installation receipt.
    plan=observed["simulation"]
    validate_extra_plan(plan,observed["package"])
    result=receipt_result(r74,files,head,ev,code_pin,
        dict(observed,simulation=["INSTALL_CADDY_ONLY","CONFIGURE_CADDY_ONLY"]))
    result.update(result=PLAN_RESULT,simulation=plan,
        package_scripts_review="CADDY_HASHES_ONLY_DEPENDENCIES_NOT_DOWNLOADED",
        install_plan="BLOCKED_REQUIRES_EXACT_DEPENDENCY_AND_ROLLBACK_REVIEW",
        host_preservation="REOBSERVED_AFTER_TEMP_CLEANUP")
    req(len(canonical(result))<=16384,"R78B1_PLAN_REPORT_LIMIT")
    return result

def validate_control_review(obj):
    with stage("R4_REPORT"):
        req(type(obj) is dict and set(obj)=={"sha256","public_text"},"R4_CONTROL_REVIEW")
        hashes=obj["sha256"];texts=obj["public_text"]
        req(type(hashes) is dict and "control" in hashes and set(hashes)<=CONTROL_NAMES
            and "templates" not in hashes and all(pin(v) for v in hashes.values())
            and type(texts) is dict and set(texts)==set(hashes)&REVIEW_TEXT_NAMES,"R4_CONTROL_KEYS")
        for name,value in texts.items():
            req(type(value) is str and public_control_text(value.encode("utf-8"))==value
                and sha(value.encode("utf-8"))==hashes[name],"R4_CONTROL_TEXT_PIN")
    return obj

def validate_artifact_reviews(prior,reviews):
    with stage("R4_REPORT"):
        req(type(reviews) is dict and set(reviews)=={"libnss3-tools","caddy"},"R4_REVIEW_SCOPE")
        caddy=reviews["caddy"];dep=reviews["libnss3-tools"]
        req(type(caddy) is dict and set(caddy)=={"artifact","control"}
            and caddy["artifact"]==prior["simulation"]["packages"][1]
            and validate_control_review(caddy["control"])["sha256"]==prior["package"]["control_sha256"],
            "R4_CADDY_REVIEW")
        req(type(dep) is dict and set(dep)=={"artifact","contents_sha256","activation_paths","control"}
            and dep["artifact"]==prior["simulation"]["packages"][0]
            and pin(dep["contents_sha256"]),"R4_DEP_REVIEW")
        validate_control_review(dep["control"])
        paths=dep["activation_paths"]
        req(type(paths) is list and len(paths)<=64 and all(type(p) is str and
            re.fullmatch(r"\./[A-Za-z0-9_.+@/\-]{1,300}",p) and ".." not in p.split("/") for p in paths)
            and paths==sorted(set(paths)),"R4_ACTIVATION_REVIEW")
    return reviews

def artifact_review_result(r74,files,head,ev,code_pin,observed):
    prior=verified_r3(r74,files,ev)
    keys=("host_witness_sha256","dpkg_status_sha256","package","simulation","target_states")
    with stage("R4_REPORT"):
        req(set(observed)==set(keys)|{"artifact_reviews"} and
            all(observed[k]==prior[k] for k in keys),"R4_OBSERVED_DRIFT")
        reviews=validate_artifact_reviews(prior,observed["artifact_reviews"])
        result=dependency_report_result(r74,files,head,ev,code_pin,{k:observed[k] for k in keys})
        result.update(result=R4_RESULT,r3_report_sha256=sha(R3_REPORT),artifact_reviews=reviews,
            r3_recorded_report_sha256=R3_RECORDED_SHA,r3_transcription_correction=R3_CORRECTION,
            package_scripts_review="PUBLIC_SIGNED_SCRIPTS_EXPOSED_NOT_EXECUTED_MANUAL_REVIEW_REQUIRED",
            install_plan="BLOCKED_REQUIRES_SCRIPT_REVIEW_NO_START_PROTECTION_AND_ROLLBACK",
            preinstall_protection={"caddy_mask":"REQUIRED_NOT_APPLIED","api_mask":"REQUIRED_NOT_APPLIED",
                "policy_rc_d":"REQUIRED_NOT_APPLIED","direct_start_review":"PENDING",
                "rollback":"PENDING_RESTORE_PROOF_NO_APPLY"})
        req(len(canonical(result))<=R4_OUTPUT_LIMIT,"R4_REPORT_LIMIT")
    return result

def drift_report_result(r74,files,head,ev,code_pin,observed):
    prior=verified_r3(r74,files,ev)
    with stage("R5_DRIFT_REPORT"):
        req(pin(head,40) and pin(code_pin) and type(observed) is dict
            and set(observed)==set(R5_KEYS),"R5_OBSERVED_SCOPE")
        req(observed["host_witness_sha256"]==prior["host_witness_sha256"]
            and pin(observed["dpkg_status_sha256"]),"R5_WITNESS")
        targets=observed["target_states"]
        # Reuse strict target shape, Caddy metadata and hash validation;
        # the comparison baseline is not rewritten.
        base={k:observed[k] for k in ("host_witness_sha256","dpkg_status_sha256","target_states")}
        target_changed=targets!=prior["target_states"]
        package=observed["package"];simulation=observed["simulation"]
        reviews=observed["artifact_reviews"]
        if target_changed:
            req(package is None and simulation is None and reviews is None,"R5_TARGET_STOP")
            validate_observed(dict(base,package=prior["package"],
                simulation=["INSTALL_CADDY_ONLY","CONFIGURE_CADDY_ONLY"]))
            package_fields=[];simulation_changed=None
        else:
            validate_observed(dict(base,package=package,
                simulation=["INSTALL_CADDY_ONLY","CONFIGURE_CADDY_ONLY"]))
            if type(simulation) is dict:validate_extra_plan(simulation,package)
            else:req(simulation==["INSTALL_CADDY_ONLY","CONFIGURE_CADDY_ONLY"],"R5_SIMULATION")
            package_fields=sorted(k for k in prior["package"] if package[k]!=prior["package"][k])
            simulation_changed=simulation!=prior["simulation"]
            if not package_fields and not simulation_changed:
                # Exact public package artifacts may be reviewed even
                # when host dpkg changed; this never accepts the new state.
                validate_artifact_reviews(prior,reviews)
            else:req(reviews is None,"R5_CHANGED_ARTIFACT_REVIEW")
        status_changed=observed["dpkg_status_sha256"]!=prior["dpkg_status_sha256"]
        req(status_changed or target_changed or package_fields or simulation_changed,"R5_NO_DRIFT")
        result={"result":R5_RESULT,"source_head":head,"executor_sha256":code_pin,
            "r3_report_sha256":sha(R3_REPORT),"r3_recorded_report_sha256":R3_RECORDED_SHA,
            "r3_transcription_correction":R3_CORRECTION,"r78a_receipt_sha256":R78A_RECEIPT_SHA,
            "r78_plan_sha256":PLAN_SHA,"restore_plan_sha256":ev["approved"],
            "candidate_manifest":ev["receipt"]["candidate_manifest"],
            "authority":"TERMUX_UNCHANGED","production":"BLOCKED","deployment":"NOT_AUTHORIZED",
            "database_connections":"NONE","persistent_db_writes":"NONE","package_installations":"NONE",
            "service_starts":"NONE","public_listener":"NONE","host_preservation":"REOBSERVED_AFTER_REVIEW",
            "historical_baseline":"RETAINED_NOT_REBASED","oci_cloud_rules":"NOT_REATTESTED_BY_HOST_REVIEW",
            "install_plan":"BLOCKED_REQUIRES_DRIFT_RESOLUTION_AND_SEPARATE_APPROVAL",
            "prior_dpkg_status_sha256":prior["dpkg_status_sha256"],
            "drift":{"dpkg_status":status_changed,
                "target_fields":sorted(k for k in prior["target_states"] if targets[k]!=prior["target_states"][k]),
                "package_fields":package_fields,"simulation":simulation_changed},
            "artifact_review":"EXACT_PUBLIC_SCRIPTS_ONLY_NOT_EXECUTED" if reviews is not None else "NOT_PERFORMED",
            **observed}
        req(len(canonical(result))<=R4_OUTPUT_LIMIT,"R5_REPORT_LIMIT")
        return result

def b2_review_record():
    prior=parse(R3_REPORT)
    return {"r6_head":B2_R6_HEAD,"r6_executor_sha256":B2_R6_EXECUTOR,
        "r6_result":R4_RESULT,"r3_corrected_sha256":sha(R3_REPORT),
        "caddy_controls":prior["package"]["control_sha256"],
        "libnss3_tools_controls":B2_DEP_CONTROL,"libnss3_tools_contents":B2_DEP_CONTENTS,
        "libnss3_tools_activation_paths":[],"effects":list(B2_EFFECTS),
        "scope":"MANUAL_REVIEW_SUMMARY_NOT_FULL_RECEIPT"}

def b2_path_state(path):
    try:st=path.lstat()
    except FileNotFoundError:return {"kind":"ABSENT"}
    # Do not dereference any symlink or expose link targets or file bytes.
    if stat.S_ISLNK(st.st_mode):
        kind="MASK_DEV_NULL" if os.readlink(path)=="/dev/null" else "SYMLINK"
    elif stat.S_ISREG(st.st_mode):kind="REGULAR"
    elif stat.S_ISDIR(st.st_mode):kind="DIRECTORY"
    else:kind="OTHER"
    return {"kind":kind,"uid":st.st_uid,"gid":st.st_gid,"mode":stat.S_IMODE(st.st_mode),
        "device":st.st_dev,"inode":st.st_ino,"mtime_ns":st.st_mtime_ns,"size":st.st_size}

def b2_unit_state(name):
    req(name in B2_UNITS+B2_TIMERS,"B2_UNIT_SCOPE")
    p=subprocess.run(["/usr/bin/systemctl","show","--no-pager","--property=LoadState",
        "--property=ActiveState","--property=UnitFileState","--",name],
        env={"PATH":"/usr/bin:/bin","LC_ALL":"C"},stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=15)
    req(p.returncode in (0,1) and len(p.stdout)<=4096,"B2_UNIT_QUERY")
    rows={}
    for line in p.stdout.decode("ascii").splitlines():
        k,sep,v=line.partition("=")
        req(sep and k in ("LoadState","ActiveState","UnitFileState") and k not in rows
            and re.fullmatch(r"[a-z0-9-]{0,40}",v),"B2_UNIT_FIELDS")
        rows[k]=v
    req(set(rows)=={"LoadState","ActiveState","UnitFileState"},"B2_UNIT_FIELDS")
    return rows

def b2_account_state():
    try:pwd.getpwnam("caddy");user=True
    except KeyError:user=False
    try:grp.getgrnam("caddy");group=True
    except KeyError:group=False
    try:members=grp.getgrnam("www-data").gr_mem;www=True;member="caddy" in members
    except KeyError:www=False;member=False
    return {"caddy_user_exists":user,"caddy_group_exists":group,
        "www_data_exists":www,"caddy_in_www_data":member}

def b2_snapshot(r8):
    # Read only. Hash public executable helpers; account database contents
    # stay on the host, even their hashes are never exported separately.
    status=r8.regular(Path("/var/lib/dpkg/status"),32*1024*1024)
    status_pin=status_absent(status)
    req(not re.search(rb"(?m)^Package: libnss3-tools$",status),"B2_DEP_ALREADY_PRESENT")
    paths={p:b2_path_state(Path(p)) for p in B2_PATHS}
    helpers={}
    for name in B2_HELPERS:
        p=Path(name).resolve(strict=True);st=p.lstat()
        req(st.st_uid==0 and stat.S_ISREG(st.st_mode) and not st.st_mode&0o022
            and st.st_mode&0o111,"B2_HELPER_CUSTODY")
        helpers[name]=sha(r8.regular(p,32*1024*1024))
    db={}
    for name in B2_DB_FILES:
        p=Path(name)
        if name==B2_DB_FILES[-1] and not os.path.lexists(p):db[name]="ABSENT";continue
        st=p.lstat()
        req(st.st_uid==0 and stat.S_ISREG(st.st_mode) and not st.st_mode&0o022
            and p.resolve(strict=True)==p,"B2_STATE_FILE_CUSTODY")
        db[name]=sha(r8.regular(p,32*1024*1024))
    return {"dpkg_status_sha256":status_pin,"paths":paths,"helpers":helpers,
        "account_state":b2_account_state(),"units":{n:b2_unit_state(n) for n in B2_UNITS+B2_TIMERS},
        "os_state_binding_sha256":sha(canonical(db))}

def b2_review_host(guard,files,ev,extra):
    import frfinance_m18_15_f2b_oracle_trial as r8
    import frfinance_m18_15_f3b4_r75_private_integration as r75
    a=checked_r78a(extra,ev);prior=verified_r3(None,files,ev)
    with stage("B2_PRECHECK"):
        before=r75.host_state(guard,files,ev)
        req(sha(canonical(before))==a["host_witness_sha256"],"B2_HOST_BASELINE")
        obs=b2_snapshot(r8)
        req(obs["dpkg_status_sha256"]==prior["dpkg_status_sha256"]
            and targets_snapshot(r8)==prior["target_states"],"B2_HISTORICAL_DRIFT")
        guard.check()
        after=r75.host_state(guard,files,ev)
        req(after==before and b2_snapshot(r8)==obs
            and targets_snapshot(r8)==prior["target_states"],"B2_OBSERVATION_DRIFT")
        guard.check()
    return {"b2_preinstall":obs,"host_witness_sha256":sha(canonical(before))}

def b2_report_result(r74,files,head,ev,code_pin,observed):
    prior=verified_r3(r74,files,ev)
    with stage("B2_REPORT"):
        req(pin(head,40) and pin(code_pin) and type(observed) is dict
            and set(observed)=={"b2_preinstall","host_witness_sha256"}
            and observed["host_witness_sha256"]==prior["host_witness_sha256"],"B2_WITNESS")
        obs=observed["b2_preinstall"]
        req(type(obs) is dict and set(obs)=={"dpkg_status_sha256","paths","helpers","account_state","units","os_state_binding_sha256"}
            and obs["dpkg_status_sha256"]==prior["dpkg_status_sha256"]
            and pin(obs["os_state_binding_sha256"]),"B2_SCOPE")
        paths=obs["paths"]
        req(type(paths) is dict and set(paths)==set(B2_PATHS),"B2_PATH_SCOPE")
        for v in paths.values():
            req(type(v) is dict and v.get("kind") in ("ABSENT","MASK_DEV_NULL","SYMLINK","REGULAR","DIRECTORY","OTHER"),"B2_PATH_STATE")
            if v["kind"]=="ABSENT":req(set(v)=={"kind"},"B2_ABSENT")
            else:req(set(v)=={"kind","uid","gid","mode","device","inode","mtime_ns","size"}
                and all(type(v[k]) is int and v[k]>=0 for k in v if k!="kind")
                and v["mode"]<=0o7777,"B2_PATH_METADATA")
        for p in prior["target_states"]:
            if p in paths:req(paths[p]=={"kind":"ABSENT"},"B2_TARGET_BINDING")
        helpers=obs["helpers"]
        req(type(helpers) is dict and set(helpers)==set(B2_HELPERS) and all(pin(v) for v in helpers.values()),"B2_HELPER_BINDING")
        accounts=obs["account_state"]
        req(type(accounts) is dict and set(accounts)=={"caddy_user_exists","caddy_group_exists","www_data_exists","caddy_in_www_data"}
            and all(type(v) is bool for v in accounts.values()),"B2_ACCOUNT_BINDING")
        units=obs["units"]
        req(type(units) is dict and set(units)==set(B2_UNITS+B2_TIMERS),"B2_UNIT_SCOPE")
        for row in units.values():
            req(type(row) is dict and set(row)=={"LoadState","ActiveState","UnitFileState"}
                and all(type(v) is str and re.fullmatch(r"[a-z0-9-]{0,40}",v) for v in row.values()),"B2_UNIT_BINDING")
        conflicts={"preexisting_paths":[p for p in B2_PATHS if paths[p]["kind"]!="ABSENT"],
            "existing_caddy_account":accounts["caddy_user_exists"] or accounts["caddy_group_exists"] or accounts["caddy_in_www_data"],
            "application_units_not_inactive":[n for n in B2_UNITS if units[n]["ActiveState"]!="inactive"
                or units[n]["LoadState"]!="not-found"],
            "package_maintenance_observed_active":[n for n in B2_TIMERS if units[n]["ActiveState"] in ("active","activating","reloading")]}
        result={"result":B2_RESULT,"source_head":head,"executor_sha256":code_pin,
            "r6_manual_review":b2_review_record(),"r6_manual_review_sha256":sha(canonical(b2_review_record())),
            "r78a_receipt_sha256":R78A_RECEIPT_SHA,"r78_plan_sha256":PLAN_SHA,
            "restore_plan_sha256":ev["approved"],"candidate_manifest":ev["receipt"]["candidate_manifest"],
            **observed,"conflicts":conflicts,"required_gates":list(B2_GATES),
            "package_plan":prior["simulation"],"authority":"TERMUX_UNCHANGED","production":"BLOCKED",
            "deployment":"NOT_AUTHORIZED","database_connections":"NONE","persistent_db_writes":"NONE",
            "package_installations":"NONE","service_starts":"NONE","service_reloads":"NONE","public_listener":"NONE",
            "host_preservation":"REOBSERVED_NO_APPLY","rollback_proof":"PENDING_NOT_CREATED_OR_RESTORED",
            "oci_cloud_rules":"NOT_REATTESTED_BY_HOST_REVIEW","package_downloads":"NONE",
            "install_plan":"BLOCKED_SEPARATE_INSTALL_AND_ROLLBACK_APPROVAL_REQUIRED"}
        req(len(canonical(result))<=R4_OUTPUT_LIMIT,"B2_REPORT_LIMIT")
        return result

def exchange_result(r74,files,head,ev,code_pin,observed):
    if "p4" in observed:return p4_report(r74,files,head,ev,code_pin,observed)
    if "p3" in observed:return p3_report(r74,files,head,ev,code_pin,observed)
    if "b2_preinstall" in observed:
        return b2_report_result(r74,files,head,ev,code_pin,observed)
    if "artifact_reviews" in observed:
        prior=verified_r3(r74,files,ev)
        if any(observed.get(k)!=prior[k] for k in R5_KEYS if k!="artifact_reviews"):
            return drift_report_result(r74,files,head,ev,code_pin,observed)
        return artifact_review_result(r74,files,head,ev,code_pin,observed)
    if type(observed.get("simulation")) is dict:
        return dependency_report_result(r74,files,head,ev,code_pin,observed)
    return receipt_result(r74,files,head,ev,code_pin,observed)

def verify_exchange_result(r74,files,raw,head,ev,code_pin):
    obj=parse(raw,R4_OUTPUT_LIMIT)
    if type(obj) is dict and obj.get("result")==P4_RESULT:
        req(obj==p4_report(r74,files,head,ev,code_pin,{k:obj.get(k) for k in ("p4","b2_preinstall","host_witness_sha256")}),"P4_REPORT_BINDING")
        return obj
    if type(obj) is dict and obj.get("result")==P3_RESULT:
        req(obj==p3_report(r74,files,head,ev,code_pin,{k:obj.get(k) for k in ("p3","b2_preinstall","host_witness_sha256")}),"P3_REPORT_BINDING")
        return obj
    if type(obj) is dict and obj.get("result")==B2_RESULT:
        req(obj==b2_report_result(r74,files,head,ev,code_pin,
            {k:obj.get(k) for k in ("b2_preinstall","host_witness_sha256")}),"B2_REPORT_BINDING")
        return obj
    if type(obj) is dict and obj.get("result")==R5_RESULT:
        req(obj==drift_report_result(r74,files,head,ev,code_pin,{k:obj.get(k) for k in R5_KEYS}),
            "R5_REPORT_BINDING")
        return obj
    if type(obj) is dict and obj.get("result")==R4_RESULT:
        keys=("host_witness_sha256","dpkg_status_sha256","package","simulation","target_states","artifact_reviews")
        req(obj==artifact_review_result(r74,files,head,ev,code_pin,{k:obj.get(k) for k in keys}),"R4_REPORT_BINDING")
        return obj
    if type(obj) is dict and obj.get("result")==PLAN_RESULT:
        keys=("host_witness_sha256","dpkg_status_sha256","package","simulation","target_states")
        req(obj==dependency_report_result(r74,files,head,ev,code_pin,
            {k:obj.get(k) for k in keys}),"R78B1_PLAN_REPORT_BINDING")
        return obj
    return verify_result(r74,files,raw,head,ev,code_pin)

def emit_native_result(result,verified):
    if verified["result"]==P4_RESULT:
        print("R78B2P4_REPORT="+result.decode("ascii"),flush=True)
        print("R78B2P4_REVIEW=TRIGGER_DIVERSION_AND_HOOK_MANUAL_REVIEW_PENDING\nR78B2P4_INSTALLATION=NOT_AUTHORIZED\nR78B2P4_PRODUCTION=BLOCKED",flush=True)
        return 6
    if verified["result"]==P3_RESULT:
        print("R78B2P3_REPORT="+result.decode("ascii"),flush=True)
        print("R78B2P3_REVIEW=MANUAL_HELPER_TRIGGER_AND_ROLLBACK_GATES_PENDING\nR78B2P3_INSTALLATION=NOT_AUTHORIZED\nR78B2P3_PRODUCTION=BLOCKED",flush=True)
        return 5
    # A verified blocked report travels with protocol success but exits
    # the operator command nonzero. It can never print a PASS receipt.
    if verified["result"]==B2_RESULT:
        print("R78B2_PRECHECK_REPORT="+result.decode("ascii"),flush=True)
        print("R78B2_REVIEW=ROLLBACK_AND_INSTALL_GATES_PENDING",flush=True)
        print("R78B2_INSTALLATION=NOT_AUTHORIZED\nR78B2_PACKAGE_INSTALLATIONS=NONE\nR78B2_SERVICE_STARTS=NONE\nR78B2_PRODUCTION=BLOCKED",flush=True)
        return 4
    if verified["result"]==R5_RESULT:
        print("R78B1R5_DRIFT_REPORT="+result.decode("ascii"),flush=True)
        print("R78B1R5_REVIEW=DRIFT_REVIEW_REQUIRED_NO_REBASE",flush=True)
        print("R78B1_REMOTE_STATE=PRESERVED_AFTER_REVIEW\nR78B1_PACKAGE_INSTALLATIONS=NONE\nR78B1_DATABASE_AUTHORITY=TERMUX_UNCHANGED\nR78B1_DEPLOYMENT=NOT_AUTHORIZED\nR78B1_PRODUCTION=BLOCKED",flush=True)
        return 3
    if verified["result"]==R4_RESULT:
        print("R78B1R4_ARTIFACT_REPORT="+result.decode("ascii"),flush=True)
        print("R78B1R4_REVIEW=ARTIFACTS_VERIFIED_MANUAL_REVIEW_REQUIRED",flush=True)
        print("R78B1_REMOTE_STATE=PRESERVED_AFTER_TEMP_CLEANUP\nR78B1_PACKAGE_INSTALLATIONS=NONE\nR78B1_DATABASE_AUTHORITY=TERMUX_UNCHANGED\nR78B1_DEPLOYMENT=NOT_AUTHORIZED\nR78B1_PRODUCTION=BLOCKED",flush=True)
        return 2
    if verified["result"]==PLAN_RESULT:
        print("R78B1_DEPENDENCY_REPORT="+result.decode("ascii"),flush=True)
        print("R78B1_PACKAGE_REVIEW=BLOCKED_EXTRA_ACTIONS",flush=True)
        print("R78B1_REMOTE_STATE=PRESERVED_AFTER_TEMP_CLEANUP",flush=True)
        print("R78B1_PACKAGE_INSTALLATIONS=NONE\nR78B1_DATABASE_AUTHORITY=TERMUX_UNCHANGED\nR78B1_DEPLOYMENT=NOT_AUTHORIZED\nR78B1_PRODUCTION=BLOCKED",flush=True)
        return 2
    print("R78B1_RECEIPT="+result.decode("ascii"))
    print("R78B1_PACKAGE_REVIEW=PASS_NO_INSTALL\nR78B1_PERSISTENT_DB_WRITES=NONE\nR78B1_DATABASE_AUTHORITY=TERMUX_UNCHANGED\nR78B1_DEPLOYMENT=NOT_AUTHORIZED\nR78B1_PRODUCTION=BLOCKED")
    return 0

def initial(raw):
    req(type(raw) is bytes and 0<len(raw)<=LIMIT,"R78B1_INPUT_LIMIT")
    return len(raw).to_bytes(4,"big")+raw
def read_initial():
    fd=sys.stdin.fileno();end=time.monotonic()+90
    def exact(n):
        data=bytearray()
        while len(data)<n:
            left=end-time.monotonic()
            req(left>0 and bool(select.select([fd],[],[],left)[0]),"R78B1_INPUT_TIMEOUT")
            part=os.read(fd,min(65536,n-len(data)));req(bool(part),"R78B1_INPUT_EOF");data.extend(part)
        return bytes(data)
    n=int.from_bytes(exact(4),"big");req(0<n<=LIMIT,"R78B1_INPUT_LIMIT")
    return exact(n)
def transport_error(hop,reason):
    code="R78B1_DIAG_"+hop+"_"+reason
    req(code in STAGES,"R78B1_STAGE_SCOPE")
    return Diagnostic(code)

def classify_reply(hop,rc,raw,stderr):
    """Only fixed, allowlisted diagnostics cross the relay; no raw stderr."""
    if rc:
        try:obj=parse(raw)
        except Exception:obj=None
        if type(obj) is dict and set(obj)=={"reason"} and type(obj["reason"]) is str and obj["reason"] in STAGES:
            raise Diagnostic(obj["reason"])
        err=stderr.lower()
        # Distinguish an SSH authentication/host/network failure from remote
        # Python or sudo exit. Never print stderr, addresses or command lines.
        if hop=="SSH":
            if b"host key verification failed" in err or b"remote host identification has changed" in err:
                raise transport_error(hop,"HOST_KEY")
            if b"sudo:" in err:raise transport_error(hop,"SUDO")
            if rc==255 and b"permission denied" in err:
                raise transport_error(hop,"AUTH")
            if rc==255 and any(x in err for x in (b"connection timed out",b"connection refused",
                b"connection reset",b"no route to host",b"connection closed",b"broken pipe")):
                raise transport_error(hop,"NETWORK")
        raise transport_error(hop,"EXIT")
    if not raw:raise transport_error(hop,"EMPTY")
    try:obj=parse(raw,R4_OUTPUT_LIMIT)
    except Exception:raise transport_error(hop,"FORMAT") from None
    if type(obj) is not dict or "reason" in obj:
        raise transport_error(hop,"PROTOCOL")
    return raw

def exchange(r74,argv,payload,timeout,*,hop):
    """Bound all three streams concurrently; stdin is protocol, not passphrase.
    Preserve controlling tty for OpenSSH; no new session, no raw log export,
    no retry. Close input at EOF and require successful exit plus exact receipt.
    """
    req(hop in ("SSH","RELAY") and type(payload) is bytes
        and 0<len(payload)<=2*LIMIT+8 and 0<timeout<=1260,"R78B1_EXCHANGE_SCOPE")
    try:
        p=subprocess.Popen(argv,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,bufsize=0)
    except OSError:raise transport_error(hop,"SPAWN") from None
    out=bytearray();err=bytearray();offset=0;write_failed=False
    deadline=time.monotonic()+timeout;write_deadline=min(deadline,time.monotonic()+180)
    try:
        with selectors.DefaultSelector() as sel:
            for stream,events,name in ((p.stdin,selectors.EVENT_WRITE,"in"),
                (p.stdout,selectors.EVENT_READ,"out"),(p.stderr,selectors.EVENT_READ,"err")):
                os.set_blocking(stream.fileno(),False);sel.register(stream,events,name)
            def close_stream(stream):
                sel.unregister(stream);stream.close()
            while sel.get_map():
                limit=deadline if p.stdin.closed else min(deadline,write_deadline)
                left=limit-time.monotonic()
                if left<=0:raise transport_error(hop,"TIMEOUT")
                events=sel.select(left)
                if not events:raise transport_error(hop,"TIMEOUT")
                for key,_ in events:
                    stream=key.fileobj;name=key.data
                    if name=="in":
                        try:n=os.write(stream.fileno(),payload[offset:offset+65536])
                        except BlockingIOError:continue
                        except BrokenPipeError:
                            write_failed=True;close_stream(stream);continue
                        if n<=0:raise transport_error(hop,"WRITE")
                        offset+=n
                        if offset==len(payload):close_stream(stream)
                    else:
                        try:part=os.read(stream.fileno(),65536)
                        except BlockingIOError:continue
                        if not part:close_stream(stream);continue
                        if name=="out":
                            out.extend(part)
                            if len(out)>R4_OUTPUT_LIMIT:raise transport_error(hop,"OUTPUT_LIMIT")
                        else:
                            # Bounded rolling diagnostic tail, even when the
                            # remote writes more than a pipe buffer to stderr.
                            err.extend(part)
                            if len(err)>32768:del err[:-32768]
        try:rc=p.wait(timeout=max(0.01,deadline-time.monotonic()))
        except subprocess.TimeoutExpired:raise transport_error(hop,"TIMEOUT") from None
        raw=classify_reply(hop,rc,bytes(out),bytes(err))
        if write_failed or offset!=len(payload):raise transport_error(hop,"WRITE")
        return raw
    finally:
        for stream in (p.stdin,p.stdout,p.stderr):
            if not stream.closed:stream.close()
        if p.poll() is None:
            try:p.wait(timeout=20)
            except subprocess.TimeoutExpired:
                p.terminate()
                try:p.wait(timeout=15)
                except subprocess.TimeoutExpired:p.kill();p.wait(timeout=15)

def remote(head,digest,bootstrap_pin):
    with stage("REMOTE"):
        req(os.geteuid()==0 and platform.machine()=="aarch64"
            and "VERSION_CODENAME=noble" in Path("/etc/os-release").read_text().splitlines()
            and not sys.stdin.isatty() and not sys.stdout.isatty(),"R78B1_REMOTE_ENV")
        with stage("REMOTE_BOOTSTRAP"):
            r74,r75,files,extra,obj,ev=unpack(read_initial(),head,digest)
            bootstrap=read_initial()
            req(obj["code_sha256"]==bootstrap_pin and sha(bootstrap)==bootstrap_pin
                and len(bootstrap)<=256*1024,"R78B1_BOOTSTRAP")
            req(sha(files["frfinance_m18_15_f3b4_r73_oracle_persistent.py"])==ev["plan"]["executor_sha256"],
                "R78B1_RESTORE_EXECUTOR")
        old=r74.load(files,"frfinance_m18_15_f3b3c_delivery.py")
        lock=r74.load(files,"frfinance_m18_15_f3d_r27_supervisor.py")
        with stage("REMOTE_IDENTITY"):
            old["vm_identity"]();old["prior_absent"]()
        req(not set(files)&set(extra),"R78B1_STAGE_COLLISION")
        payload={**files,**extra}
        with lock["Exclusive"](LOCK) as guard:
            folder=LOCK/"code";folder.mkdir(mode=0o700);created=set()
            try:
                with stage("REMOTE_STAGE"):
                    for n,v in payload.items():
                        p=folder/n
                        with p.open("xb") as f:created.add(n);f.write(v)
                        p.chmod(0o400);old["custody"](p,{0o400});req(p.read_bytes()==v,"R78B1_STAGE")
                    sys.path.insert(0,str(folder))
                with contextlib.redirect_stdout(sys.stderr):
                    observed=p4_review_host(guard,files,ev,extra)
            finally:
                with stage("REMOTE_CLEANUP"):
                    old["prior_absent"](owned=LOCK);guard.check()
                    req({p.name for p in folder.iterdir()}==created,"R78B1_STAGE_DRIFT")
                    for n in created:
                        p=folder/n;old["custody"](p,{0o400});req(p.read_bytes()==payload[n],"R78B1_STAGE_DRIFT");p.unlink()
                    folder.rmdir()
        with stage("REMOTE_CLEANUP"):old["prior_absent"]()
        with stage("REMOTE_RECEIPT"):
            sys.stdout.buffer.write(canonical(exchange_result(r74,files,head,ev,bootstrap_pin,observed)))
            sys.stdout.buffer.flush()

def debian(head,digest,bootstrap_pin):
    with stage("DEBIAN"):
        req(Path(sys.executable).resolve()==Path(DEBIAN).resolve()
            and not sys.stdin.isatty() and not sys.stdout.isatty(),"R78B1_DEBIAN_ENV")
        env=parse(read_initial(),LIMIT)
        req(type(env) is dict and set(env)=={"bundle","audit","bootstrap"},"R78B1_ENVELOPE")
        raw=base64.b64decode(env["bundle"],validate=True);bootstrap=base64.b64decode(env["bootstrap"],validate=True)
        req(sha(bootstrap)==bootstrap_pin and len(bootstrap)<=256*1024,"R78B1_BOOTSTRAP")
        r74,r75,files,extra,obj,ev=unpack(raw,head,digest)
        req(obj["code_sha256"]==bootstrap_pin,"R78B1_BOOTSTRAP_PIN")
        old=r74.load(files,"frfinance_m18_15_f3b3c_delivery.py")
        audit=old["load_verified"](r74.unb64(env["audit"],256*1024),old["AUDIT_SHA"],"r78a_locator","verified_audit.py")
        attempts=[];results=[];failures=[]
        def once(dest):
            try:
                req(not attempts,"R78B1_NO_RETRY");attempts.append(True)
                with stage("SSH_CUSTODY"):
                    dest=str(ipaddress.IPv4Address(dest))
                    old["custody"](old["KEY"],{0o400,0o600});old["custody"](old["KNOWN"],{0o400,0o600,0o644})
                    rc,_=old["bounded"](["/usr/bin/ssh-keygen","-F",dest,"-f",str(old["KNOWN"])],limit=16384,timeout=10)
                    req(rc==0,"R78B1_KNOWN_HOST")
                cmd="sudo -n /usr/bin/python3 -I -B -u -c "+shlex.quote(bootstrap.decode())+" --remote "+head+" "+digest+" "+bootstrap_pin
                argv=["/usr/bin/ssh","-F","/dev/null","-T","-o","StrictHostKeyChecking=yes","-o",
                    "UserKnownHostsFile="+str(old["KNOWN"]),"-o","GlobalKnownHostsFile=/dev/null","-o","IdentitiesOnly=yes",
                    "-o","PreferredAuthentications=publickey","-o","PasswordAuthentication=no","-o","KbdInteractiveAuthentication=no",
                    "-o","ClearAllForwardings=yes","-o","ForwardAgent=no","-o","ForwardX11=no","-o","ConnectTimeout=12",
                    "-o","ServerAliveInterval=10","-o","ServerAliveCountMax=3","-i",str(old["KEY"]),"ubuntu@"+dest,cmd]
                result=exchange(r74,argv,initial(raw)+initial(bootstrap),1200,hop="SSH")
                with stage("SSH_RECEIPT"):
                    verified=verify_exchange_result(r74,files,result,head,ev,bootstrap_pin)
                    req(verified["result"]==P4_RESULT,"P4_EXPECTED_REPORT")
                results.append(result);return 0
            except BaseException as exc:
                failures.append(exc if isinstance(exc,Diagnostic) else Diagnostic("R78B1_DIAG_DEBIAN"));raise
        audit["ssh_audit"]=once;audit["https_status"]=lambda *a,**kw:None
        with open(os.devnull,"w") as sink,contextlib.redirect_stdout(sink):
            try:rc=audit["debian"]()
            except SystemExit as exc:rc=exc.code
            except Exception:
                if failures:raise failures[0] from None
                raise
        if failures:raise failures[0]
        with stage("SSH_LOCATOR"):
            req(rc in (None,0) and attempts==[True] and len(results)==1,"R78B1_DEBIAN_RESULT")
        sys.stdout.buffer.write(results[0]);sys.stdout.buffer.flush()

def native(head,plan_json,restore_json,prior_json,deploy_json,https_json):
    req(pin(head,40) and Path.cwd()==ROOT and Path.home()==ROOT.parent
        and os.environ.get("PREFIX")==str(PREFIX) and os.geteuid()!=0 and sys.stdin.isatty(),"R78B1_NATIVE_ENV")
    git=str(PREFIX/"bin/git")
    def read(rel):
        p=ROOT/rel;raw=subprocess.check_output([git,"-C",str(ROOT),"show",head+":"+rel],timeout=30)
        req(p.resolve(strict=True)==p and p.is_file() and p.read_bytes()==raw
            and 0<len(raw)<=256*1024,"R78B1_NATIVE_FILE")
        return raw
    extra=checked_extra({n:read(rel) for n,(rel,_) in EXTRA.items()});r75=load_r75(extra)
    raw74=read("backend/scripts/"+R74);r74=r75.load_r74(raw74)
    files,observed74=r74.native_sources(head);req(observed74==raw74,"R78B1_R74_DRIFT")
    import frfinance_m18_15_f3b3a_catalog_capture as cap
    import frfinance_m18_15_f3b3c_delivery as delivery
    cap.preflight(head)
    subprocess.check_call([git,"-C",str(ROOT),"merge-base","--is-ancestor",R78A_HEAD,head],
        stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=30)
    plan,restore,prior=(parse(v.encode("ascii")) for v in (plan_json,restore_json,prior_json))
    ev=checked_evidence(r75,plan,restore,prior,extra)
    deploy,https=(parse(v.encode("ascii")) for v in (deploy_json,https_json))
    checked_deploy(r75,ev,deploy,https);checked_r78a(extra,ev)
    bootstrap=read("backend/scripts/"+SELF);code_pin=sha(bootstrap)
    _,audit=delivery.downloaded("FR_Finance_Auditoria_OCI_Readonly",delivery.AUDIT_SHA)
    print("R78B1_R78A_RECEIPT_SHA256=VERIFIED",flush=True)
    print("R78B2P4_SCOPE=EXACT_P3_METADATA_TRIGGER_DIVERSION_HOOK_REVIEW_NO_INSTALL",flush=True)
    verify_r3_transcription()
    verified_r3(r74,files,ev)
    print("R78B1R6_TRANSCRIPTION=VERIFIED_SINGLE_POSTRM_DIGIT",flush=True)
    print("R78B1R6_RECORDED_R3_SHA256="+R3_RECORDED_SHA,flush=True)
    print("R78B1R6_CORRECTED_R3_SHA256="+R3_REPORT_SHA,flush=True)
    print("R78B2P3_P1_OBSERVATION_SHA256="+P3_OBSERVATION,flush=True)
    print("R78B2_R6_MANUAL_REVIEW_SHA256="+sha(canonical(b2_review_record())),flush=True)
    print("R78B2P4_PACKAGE_DOWNLOADS=NONE",flush=True)
    token=input("Confirme a autorizacao: "+approval_token(head,code_pin)+"\n").strip()
    window=input("Confirme a janela de manutencao: "+WINDOW+"\n").strip()
    raw=pack(r74,r75,head,files,raw74,extra,plan,restore,prior,deploy,https,code_pin,token,window)
    envelope=canonical({"audit":r74.b64(audit),"bundle":r74.b64(raw),"bootstrap":r74.b64(bootstrap)})
    try:
        print("R78B1_DISPATCH=EXISTING_SSH_SINGLE_ATTEMPT",flush=True)
        result=exchange(r74,["proot-distro","login","debian","--",DEBIAN,"-I","-B","-u","-c",
            bootstrap.decode(),"--debian",head,sha(raw),code_pin],initial(envelope),1260,hop="RELAY")
        with stage("RELAY_RECEIPT"):
            verified=verify_exchange_result(r74,files,result,head,ev,code_pin)
            req(verified["result"]==P4_RESULT,"P4_EXPECTED_REPORT")
        cap.preflight(head)
        req(r74.native_sources(head)==(files,raw74) and read("backend/scripts/"+SELF)==bootstrap
            and checked_extra({n:read(rel) for n,(rel,_) in EXTRA.items()})==extra,"R78B1_LOCAL_DRIFT")
    except BaseException:
        print("R78B1_REMOTE_STATE=UNCONFIRMED_NO_RETRY",flush=True);raise
    return emit_native_result(result,verified)


# P3 derives the previously proven transport, but never edits the P1
# executor pinned by P2. The historical observed snapshot is immutable.
P3_OBSERVATION="1dd33793611c484f5ed58483ec1c28f021f1194eb9bd5074e9fd0b3ca7119170"
P3_RESULT="EXACT_PAYLOAD_HELPER_TRIGGER_REVIEW_NO_INSTALL"
P3_HELPERS=("/usr/bin/deb-systemd-helper","/usr/bin/deb-systemd-invoke","/usr/sbin/invoke-rc.d")
P3_METADATA=("/var/lib/dpkg/triggers/File","/var/lib/dpkg/triggers/Unincorp",
             "/var/lib/dpkg/diversions","/var/lib/dpkg/statoverride")
P3_ALIASES={"lib":"usr/lib","bin":"usr/bin","sbin":"usr/sbin"}
P3_PATH_RE=r"/[A-Za-z0-9_.+@:/%-]+"

def p3_path(path):
    req(type(path) is str and len(path)<=512 and re.fullmatch(P3_PATH_RE,path)
        and all(x not in ("",".","..") for x in path[1:].split("/")),"P3_PATH")
    parts=path[1:].split("/")
    if parts[0] in P3_ALIASES:parts[0]=P3_ALIASES[parts[0]]
    return "/"+"/".join(parts)

def p3_link_target(archive_path,target):
    req(type(target) is str and re.fullmatch(r"[A-Za-z0-9_.+@:/%-]{1,512}",target)
        and not target.startswith("//"),"P3_LINK_TARGET")
    parts=[] if target.startswith("/") else archive_path[1:].split("/")[:-1]
    for piece in target.split("/"):
        if piece in ("","."):continue
        if piece=="..":
            req(bool(parts),"P3_LINK_ESCAPE")
            parts.pop()
        else:parts.append(piece)
    req(bool(parts),"P3_LINK_ROOT")
    return p3_path("/"+"/".join(parts))

def p3_manifest(raw):
    req(type(raw) is str and 0<len(raw.encode())<=1024*1024,"P3_MANIFEST_SIZE")
    rows={}
    for line in raw.splitlines():
        parts=line.split(maxsplit=5)
        req(len(parts)==6 and parts[0][0] in "d-l" and parts[5].startswith("./"),"P3_MANIFEST_FORMAT")
        kind=parts[0][0]
        body=parts[5]
        if kind=="l":
            req(body.count(" -> ")==1,"P3_LINK")
            body,target=body.split(" -> ")
            req(re.fullmatch(r"[A-Za-z0-9_.+@:/%-]{1,512}",target) is not None,"P3_LINK_TARGET")
        else:req(" -> " not in body and " link to " not in body,"P3_LINK_FORMAT")
        if body=="./":
            req(kind=="d","P3_ROOT")
            continue
        rawpath="/"+body[2:].rstrip("/")
        path=p3_path(rawpath)
        req(path not in rows and len(rows)<2048,"P3_DUP_PATH")
        rows[path]={"kind":{"d":"DIRECTORY","-":"REGULAR","l":"SYMLINK"}[kind],
                    "archive_path":rawpath}
        if kind=="l":rows[path]["target"]=p3_link_target(rawpath,target)
    req(rows and any(x["kind"]!="DIRECTORY" for x in rows.values()),"P3_EMPTY_PAYLOAD")
    for path,row in rows.items():
        for parent in Path(path).parents:
            if str(parent) in rows:req(rows[str(parent)]["kind"]=="DIRECTORY","P3_ARCHIVE_PARENT")
    return rows

def p3_aliases(root):
    for alias,target in P3_ALIASES.items():
        p=root/alias
        st=p.lstat()
        req(stat.S_ISLNK(st.st_mode) and st.st_uid==0
            and os.readlink(p) in (target,"/"+target)
            and p.resolve(strict=True)==root/target,"P3_USRMERGE")

def p3_collision(root,rows,*,expected_uid=0):
    found={}
    for name,row in rows.items():
        p=root/name[1:]
        bad=False
        for parent in reversed(p.parents):
            if parent==root or root not in parent.parents:continue
            try:st=parent.lstat()
            except FileNotFoundError:break
            if not stat.S_ISDIR(st.st_mode) or st.st_uid!=expected_uid or st.st_mode&0o022:
                found[name]="UNTRUSTED_PARENT";bad=True;break
        if bad:continue
        try:st=p.lstat()
        except FileNotFoundError:continue
        if row["kind"]=="DIRECTORY" and stat.S_ISDIR(st.st_mode) and st.st_uid==expected_uid and not st.st_mode&0o022:
            continue
        found[name]="EXISTING_TARGET"
    return found

def p3_read(r8,p,limit):
    st=p.lstat()
    req(st.st_uid==0 and stat.S_ISREG(st.st_mode) and not st.st_mode&0o022
        and p.resolve(strict=True)==p,"P3_METADATA_CUSTODY")
    return r8.regular(p,limit)

def p3_trigger_matches(raw,paths):
    result={}
    for line in raw.decode("utf-8").splitlines():
        fields=line.split()
        req(len(fields)>=2,"P3_TRIGGER_FORMAT")
        trigger=p3_path(fields[0])
        if not any(x==trigger or x.startswith(trigger+"/") for x in paths):continue
        req(all(re.fullmatch(r"[a-z0-9][a-z0-9+.-]*(?::[a-z0-9-]+)?(?:/noawait)?",x) for x in fields[1:]),
            "P3_TRIGGER_OWNER")
        result[trigger]=sorted(set(result.get(trigger,[]))|set(fields[1:]))
    return result

def p3_metadata(r8,rows):
    paths=set(rows)
    file_paths={p for p,row in rows.items() if row["kind"]!="DIRECTORY"}
    raw={}
    for name in P3_METADATA:
        p=Path(name)
        if name.endswith(("diversions","statoverride")) and not os.path.lexists(p):
            raw[name]=None
        else:raw[name]=p3_read(r8,p,8*1024*1024)
    trigger_matches=p3_trigger_matches(raw[P3_METADATA[0]],paths)
    # Match diversions and overrides without returning unrelated host metadata.
    div=raw[P3_METADATA[2]]
    diversion_hits=set()
    if div is not None:
        lines=div.decode("utf-8").splitlines()
        req(len(lines)%3==0,"P3_DIVERSION_FORMAT")
        for i in range(0,len(lines),3):
            for value in lines[i:i+2]:
                if re.fullmatch(P3_PATH_RE,value):
                    path=p3_path(value)
                    if path in paths:diversion_hits.add(path)
                else:raise Blocked("P3_DIVERSION_PATH")
    overrides=set()
    if raw[P3_METADATA[3]] is not None:
        for line in raw[P3_METADATA[3]].decode("utf-8").splitlines():
            parts=line.split(maxsplit=3);req(len(parts)==4,"P3_OVERRIDE_FORMAT")
            if re.fullmatch(P3_PATH_RE,parts[3]):
                path=p3_path(parts[3])
                if path in paths:overrides.add(path)
            else:raise Blocked("P3_OVERRIDE_PATH")
    info=Path("/var/lib/dpkg/info")
    req(info.resolve(strict=True)==info and info.lstat().st_uid==0 and not info.lstat().st_mode&0o022,"P3_INFO_CUSTODY")
    lists=sorted(info.glob("*.list"))
    req(0<len(lists)<=10000,"P3_LIST_COUNT")
    aggregate={};owned=set();size=0
    for p in lists:
        value=p3_read(r8,p,8*1024*1024);size+=len(value)
        req(size<=256*1024*1024,"P3_LIST_LIMIT")
        aggregate[p.name]=sha(value)
        for line in value.decode("utf-8").splitlines():
            # Unrelated paths may use spaces. Match our exact public path
            # set and its usrmerge aliases, never return unrelated paths.
            if line in ("/.","/"):continue
            if re.fullmatch(P3_PATH_RE,line):
                normalized=p3_path(line)
                if normalized in file_paths:owned.add(normalized)
    # Named trigger registrations are not automatically executed here.
    # Their aggregate digest and matched handlers bind later manual review.
    trdir=Path("/var/lib/dpkg/triggers")
    entries={}
    for p in sorted(trdir.iterdir()):
        if p.name in ("Lock","File","Unincorp"):continue
        req(re.fullmatch(r"[A-Za-z0-9_.+:-]{1,200}",p.name) is not None and len(entries)<1024,"P3_TRIGGER_NAME")
        entries[p.name]=sha(p3_read(r8,p,1024*1024))
    handlers={}
    for owner in sorted({v.split("/")[0] for values in trigger_matches.values() for v in values}):
        candidates=[info/(owner+".postinst")]
        if ":" in owner:candidates.append(info/(owner.split(":")[0]+".postinst"))
        existing=[p for p in candidates if os.path.lexists(p)]
        req(len(existing)<=1,"P3_HANDLER_AMBIGUOUS")
        handlers[owner]=sha(p3_read(r8,existing[0],1024*1024)) if existing else "ABSENT"
    return {"metadata_hashes":{k:sha(v) if v is not None else "ABSENT" for k,v in raw.items()},
        "ownership_lists_sha256":sha(canonical(aggregate)),"ownership_lists_count":len(lists),
        "owned_payload_paths":sorted(owned),"diversion_hits":sorted(diversion_hits),
        "statoverride_hits":sorted(overrides),"file_trigger_matches":trigger_matches,
        "named_trigger_registry_sha256":sha(canonical(entries)),"named_trigger_count":len(entries),
        "matched_handler_hashes":handlers,"unincorporated_triggers":bool(raw[P3_METADATA[1]].strip())}

def p3_helpers(r8,obs):
    # Only these three exact previously hashed distribution scripts are
    # returned. Never export host config, account files or arbitrary logs.
    result={}
    for name in P3_HELPERS:
        path=Path(name).resolve(strict=True)
        raw=p3_read(r8,path,32768)
        req(sha(raw)==obs["helpers"][name],"P3_HELPER_DRIFT")
        txt=raw.decode("utf-8",errors="strict")
        req(all(c in "\t\n\r" or c.isprintable() for c in txt),"P3_HELPER_TEXT")
        result[name]=txt
    return result

def p3_payload_report(prior,manifests,root):
    expected={"caddy":prior["package"]["contents_sha256"],
        "libnss3-tools":B2_DEP_CONTENTS}
    req(type(manifests) is dict and set(manifests)==set(expected),"P3_PACKAGE_SCOPE")
    combined={};result={}
    for name,text in manifests.items():
        req(sha(text.encode())==expected[name],"P3_MANIFEST_PIN")
        rows=p3_manifest(text)
        for path,row in rows.items():
            if path in combined:
                req(combined[path]["kind"]==row["kind"]=="DIRECTORY","P3_CROSS_PACKAGE_COLLISION")
            combined[path]=row
        result[name]={"manifest":text,"entries":len(rows)}
    return combined,result

def p3_acquire(f1,r8,work,prior):
    # Acquire only the exact two artifacts. No dependency solver replay.
    work.chmod(0o711);old_mask=os.umask(0o022)
    try:binary=f1.acquire(work,"arm64",False)
    finally:os.umask(old_mask)
    c=prior["package"]
    req(sha(r8.regular(binary))==c["binary_sha256"],"P3_BINARY")
    f1.verify_package(work/"package.deb",c["sha256"],c["size"])
    prepare_solver_indexes(f1,r8,work,c)
    dep=prior["simulation"]["packages"][0]
    apt=work/"apt";download=apt/"dependency-download"
    download.mkdir(mode=0o755);download.chmod(0o755)
    account=pwd.getpwnam("_apt");os.chown(download,account.pw_uid,account.pw_gid)
    env=dict(f1.BASE_ENV,APT_CONFIG=str(apt/"apt.conf"),HOME=str(work))
    signed=signed_plan_record(f1.command(["apt-cache","show",dep["name"]+"="+dep["version"]],env=env),dep)
    req(all(signed[k]==dep[k] for k in signed),"P3_DEP_SIGNED_PIN")
    f1.command(["apt-get","download",dep["name"]+"="+dep["version"]],env=env,cwd=download,limit=180)
    items=list(download.iterdir())
    req(len(items)==1 and items[0].suffix==".deb","P3_DOWNLOAD_COUNT")
    dest=work/"dependency.deb";f1.copy_download(items[0],dest,dep["size"])
    f1.verify_package(dest,dep["sha256"],dep["size"])
    for field,key in (("Package","name"),("Architecture","architecture"),("Version","version")):
        req(f1.command(["dpkg-deb","--field",dest,field]).strip()==dep[key],"P3_DEP_IDENTITY")
    return {"caddy":f1.command(["dpkg-deb","--contents",work/"package.deb"],limit=60),
        "libnss3-tools":f1.command(["dpkg-deb","--contents",dest],limit=60)}

def p3_review_host(guard,files,ev,extra):
    import frfinance_m18_15_f2b_oracle_trial as r8
    import frfinance_m18_15_f3b4_r75_private_integration as r75
    from frfinance_m18_15_f2b_mount_rollback import mount_rows
    a=checked_r78a(extra,ev);prior=verified_r3(None,files,ev)
    with stage("B2_PRECHECK"):
        before=r75.host_state(guard,files,ev);obs=b2_snapshot(r8)
        req(sha(canonical(before))==a["host_witness_sha256"]
            and sha(canonical(obs))==P3_OBSERVATION,"P3_PRIOR_DRIFT")
        p3_aliases(Path("/"))
        req(not any(p.name.startswith("frfinance-r78b1-package-") for p in Path("/tmp").iterdir()),"P3_WORKSPACE")
        tmp=os.statvfs("/tmp")
        req(tmp.f_bavail*tmp.f_frsize>=2*1024**3 and shutil.rmtree.avoids_symlink_attacks,"P3_CAPACITY")
    recorded={}
    def postcheck():
        req(r75.host_state(guard,files,ev)==before and b2_snapshot(r8)==obs,"P3_HOST_DRIFT")
        p3_aliases(Path("/"));guard.check()
        if recorded:
            rows=recorded["rows"]
            req(p3_collision(Path("/"),rows)==recorded["collisions"]
                and p3_metadata(r8,rows)==recorded["metadata"]
                and p3_helpers(r8,obs)==recorded["helpers"],"P3_EVIDENCE_DRIFT")
    work=Path(tempfile.mkdtemp(prefix="frfinance-r78b1-package-",dir="/tmp"))
    with temporary_package_review(work,mount_rows,postcheck):
        with stage("P3_PAYLOAD"):
            manifests=p3_acquire(r8.f1,r8,work,prior)
            rows,payload=p3_payload_report(prior,manifests,Path("/"))
            collisions=p3_collision(Path("/"),rows)
        with stage("P3_HELPERS"):helpers=p3_helpers(r8,obs)
        with stage("P3_TRIGGERS"):metadata=p3_metadata(r8,rows)
        recorded.update(rows=rows,collisions=collisions,metadata=metadata,helpers=helpers)
        guard.check()
    return {"p3":{"payload":payload,"collisions":collisions,"metadata":metadata,"helper_text":helpers},
        "b2_preinstall":obs,"host_witness_sha256":sha(canonical(before))}

def p3_report(r74,files,head,ev,code_pin,observed):
    with stage("P3_REPORT"):
        req(set(observed)=={"p3","b2_preinstall","host_witness_sha256"},"P3_OBS_SCOPE")
        obs=observed["b2_preinstall"]
        req(sha(canonical(obs))==P3_OBSERVATION,"P3_OBSERVATION")
        base=b2_report_result(r74,files,head,ev,code_pin,{k:observed[k] for k in ("b2_preinstall","host_witness_sha256")})
        p=observed["p3"]
        req(type(p) is dict and set(p)=={"payload","collisions","metadata","helper_text"},"P3_SCOPE")
        prior=verified_r3(r74,files,ev)
        req(type(p["payload"]) is dict and all(type(x) is dict and set(x)=={"manifest","entries"} for x in p["payload"].values()),"P3_PAYLOAD_SCOPE")
        rows,payload=p3_payload_report(prior,{k:v["manifest"] for k,v in p["payload"].items()},None)
        req(payload==p["payload"],"P3_PAYLOAD_BINDING")
        collisions=p["collisions"]
        req(type(collisions) is dict and set(collisions)<=set(rows)
            and all(v in ("UNTRUSTED_PARENT","EXISTING_TARGET") for v in collisions.values()),"P3_COLLISION_SCOPE")
        helpers=p["helper_text"]
        req(type(helpers) is dict and set(helpers)==set(P3_HELPERS),"P3_HELPER_SCOPE")
        for k,v in helpers.items():
            req(type(v) is str and 0<len(v.encode())<=32768 and sha(v.encode())==obs["helpers"][k]
                and all(c in "\t\n\r" or c.isprintable() for c in v),"P3_HELPER_BINDING")
        m=p["metadata"]
        req(type(m) is dict and set(m)=={"metadata_hashes","ownership_lists_sha256","ownership_lists_count",
            "owned_payload_paths","diversion_hits","statoverride_hits","file_trigger_matches","named_trigger_registry_sha256",
            "named_trigger_count","matched_handler_hashes","unincorporated_triggers"},"P3_META_SCOPE")
        req(type(m["metadata_hashes"]) is dict and set(m["metadata_hashes"])==set(P3_METADATA)
            and all(pin(v) or (k in P3_METADATA[2:] and v=="ABSENT") for k,v in m["metadata_hashes"].items()),"P3_META_HASHES")
        req(pin(m["ownership_lists_sha256"]) and pin(m["named_trigger_registry_sha256"])
            and type(m["ownership_lists_count"]) is int and 0<m["ownership_lists_count"]<=10000
            and type(m["named_trigger_count"]) is int and 0<=m["named_trigger_count"]<=1024
            and type(m["unincorporated_triggers"]) is bool,"P3_META_FIELDS")
        for k in ("owned_payload_paths","diversion_hits","statoverride_hits"):
            v=m[k]
            req(type(v) is list and all(type(x) is str for x in v) and v==sorted(set(v)) and set(v)<=set(rows),"P3_META_PATHS")
        req(all(rows[x]["kind"]!="DIRECTORY" for x in m["owned_payload_paths"]),"P3_OWNED_FILE_SCOPE")
        matches=m["file_trigger_matches"];owners=set()
        req(type(matches) is dict,"P3_MATCH_SCOPE")
        for k,v in matches.items():
            req(p3_path(k)==k and any(x==k or x.startswith(k+"/") for x in rows)
                and type(v) is list and v and all(type(x) is str and re.fullmatch(r"[a-z0-9][a-z0-9+.-]*(?::[a-z0-9-]+)?(?:/noawait)?",x) for x in v)
                and v==sorted(set(v)),"P3_MATCH_BINDING")
            owners.update(x.split("/")[0] for x in v)
        req(type(m["matched_handler_hashes"]) is dict and set(m["matched_handler_hashes"])==owners
            and all(pin(x) or x=="ABSENT" for x in m["matched_handler_hashes"].values()),"P3_HANDLER_SCOPE")
        base.update(result=P3_RESULT,p3=p,package_downloads="EXACT_TWO_TEMPORARY_ARTIFACTS",
            host_preservation="REOBSERVED_AFTER_TEMP_CLEANUP",
            helper_review="EXACT_PUBLIC_SOURCE_CAPTURED_MANUAL_REVIEW_PENDING",
            trigger_review="REGISTRY_AND_MATCHED_HANDLER_HASHES_ONLY_MANUAL_REVIEW_PENDING",
            payload_review="FULL_ARCHIVE_MANIFESTS_AND_HOST_COLLISION_OBSERVATION_NO_INSTALL",
            rollback_proof="PENDING_NOT_CREATED_OR_RESTORED")
        req(len(canonical(base))<=R4_OUTPUT_LIMIT,"P3_REPORT_LIMIT")
        return base



# P4 uses the exact public P3 observation returned by the operator.
# The path list is a transcription of the already validated manifests,
# not new package acquisition or independently signed archive evidence.
P4_RESULT="EXACT_P3_TRIGGER_DIVERSION_HOOK_REVIEW_NO_INSTALL"
P4_PRIOR_HEAD="351312f0aff9cd632cd4c3090def24ef394cef7b"
P4_PRIOR_CODE="80263868021dd501eea1a6740e64ed13c8bb4c6096071f186bd2634eb772803f"
P4_FILES={"caddy":["/etc/caddy/Caddyfile","/usr/lib/systemd/system/caddy-api.service","/usr/lib/systemd/system/caddy.service","/usr/bin/caddy","/usr/share/bash-completion/completions/caddy","/usr/share/caddy/index.html","/usr/share/doc/caddy/README.Debian","/usr/share/doc/caddy/TODO.Debian","/usr/share/doc/caddy/changelog.Debian.gz","/usr/share/doc/caddy/copyright","/usr/share/fish/vendor_completions.d/caddy.fish","/usr/share/lintian/overrides/caddy","/usr/share/man/man8/caddy-adapt.8.gz","/usr/share/man/man8/caddy-build-info.8.gz","/usr/share/man/man8/caddy-completion.8.gz","/usr/share/man/man8/caddy-environ.8.gz","/usr/share/man/man8/caddy-file-server.8.gz","/usr/share/man/man8/caddy-fmt.8.gz","/usr/share/man/man8/caddy-hash-password.8.gz","/usr/share/man/man8/caddy-list-modules.8.gz","/usr/share/man/man8/caddy-manpage.8.gz","/usr/share/man/man8/caddy-reload.8.gz","/usr/share/man/man8/caddy-respond.8.gz","/usr/share/man/man8/caddy-reverse-proxy.8.gz","/usr/share/man/man8/caddy-run.8.gz","/usr/share/man/man8/caddy-start.8.gz","/usr/share/man/man8/caddy-stop.8.gz","/usr/share/man/man8/caddy-trust.8.gz","/usr/share/man/man8/caddy-untrust.8.gz","/usr/share/man/man8/caddy-validate.8.gz","/usr/share/man/man8/caddy-version.8.gz","/usr/share/man/man8/caddy.8.gz","/usr/share/zsh/vendor-completions/_caddy"],"libnss3-tools":["/usr/bin/certutil","/usr/bin/chktest","/usr/bin/cmsutil","/usr/bin/crlutil","/usr/bin/derdump","/usr/bin/httpserv","/usr/bin/modutil","/usr/bin/nss-addbuiltin","/usr/bin/nss-dbtest","/usr/bin/nss-pp","/usr/bin/ocspclnt","/usr/bin/p7content","/usr/bin/p7env","/usr/bin/p7sign","/usr/bin/p7verify","/usr/bin/pk12util","/usr/bin/pk1sign","/usr/bin/pwdecrypt","/usr/bin/rsaperf","/usr/bin/selfserv","/usr/bin/shlibsign","/usr/bin/signtool","/usr/bin/signver","/usr/bin/ssltap","/usr/bin/strsclnt","/usr/bin/symkeyutil","/usr/bin/tstclnt","/usr/bin/vfychain","/usr/bin/vfyserv","/usr/share/doc/libnss3-tools/copyright","/usr/share/doc/libnss3-tools/changelog.Debian.gz","/usr/share/man/man1/certutil.1.gz","/usr/share/man/man1/cmsutil.1.gz","/usr/share/man/man1/crlutil.1.gz","/usr/share/man/man1/derdump.1.gz","/usr/share/man/man1/modutil.1.gz","/usr/share/man/man1/nss-pp.1.gz","/usr/share/man/man1/pk12util.1.gz","/usr/share/man/man1/signtool.1.gz","/usr/share/man/man1/signver.1.gz","/usr/share/man/man1/ssltap.1.gz","/usr/share/man/man1/vfychain.1.gz","/usr/share/man/man1/vfyserv.1.gz"]}

P4_METADATA={
    "diversion_hits":["/usr/bin","/usr/lib"],
    "file_trigger_matches":{"/usr/share/man":["man-db/noawait"]},
    "matched_handler_hashes":{"man-db":"591a58ad4e6d2df6746382af57b4b14b96aa4b7558d679f4fef75ebdf18eed53"},
    "metadata_hashes":{
        "/var/lib/dpkg/diversions":"a1c154d35075390072184b07c829e0871c35a6154c2ab8ff4d0035db153267b5",
        "/var/lib/dpkg/statoverride":"7030d78dd44621719095b99f5d18e47b67fa00308cf4b4178215752c90f393d7",
        "/var/lib/dpkg/triggers/File":"fc775de8a7f7a14a5ba3b93211a79ec5003b4e660d4a51f1c39accd2dee7747a",
        "/var/lib/dpkg/triggers/Unincorp":"e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"},
    "named_trigger_count":15,
    "named_trigger_registry_sha256":"493d2233b4678ef7b10bd4aaeea06adc9ce179fbd5092300bda527019d1e964d",
    "owned_payload_paths":[],"ownership_lists_count":664,
    "ownership_lists_sha256":"d3ff8b69edd5e98c24d4f72559e13b0cd82e6fc91a38217c5b4d979ed7487376",
    "statoverride_hits":[],"unincorporated_triggers":False}
P4_OWNER=r"[a-z0-9][a-z0-9+.-]*(?::[a-z0-9-]+)?(?:/noawait)?"
P4_HOOK=r"[A-Za-z0-9_:+.-]{1,256}"
P4_HANDLER="/var/lib/dpkg/info/man-db.postinst"

def p4_rows():
    combined={}
    for name,entries in P4_FILES.items():
        rows={}
        for path in entries:
            req(p3_path(path)==path and path not in rows,"P4_PATH_TRANSCRIPTION")
            rows[path]={"kind":"SYMLINK" if path=="/usr/share/doc/libnss3-tools/changelog.Debian.gz" else "REGULAR"}
        for path in entries:
            for parent in Path(path).parents:
                if str(parent)!="/":
                    req(str(parent) not in rows or rows[str(parent)]["kind"]=="DIRECTORY","P4_PARENT")
                    rows[str(parent)]={"kind":"DIRECTORY"}
        req(len(rows)=={"caddy":54,"libnss3-tools":50}[name],"P4_ENTRY_COUNT")
        for path,row in rows.items():
            req(path not in combined or row==combined[path]=={"kind":"DIRECTORY"},"P4_CROSS_PACKAGE")
            combined[path]=row
    return combined

def p4_diversions(raw,rows):
    lines=raw.decode("utf-8").splitlines()
    req(len(lines)%3==0,"P4_DIVERSION_FORMAT")
    records=[]
    for i in range(0,len(lines),3):
        src,dst,owner=lines[i:i+3]
        normalized={p3_path(src),p3_path(dst)}
        hits=sorted(normalized&set(rows))
        if not hits:continue
        req(owner==":" or re.fullmatch(P4_OWNER,owner) is not None,"P4_DIVERSION_OWNER")
        records.append({"source":src,"destination":dst,"owner":owner,"normalized_hits":hits,
            "classification":"SHARED_DIRECTORY_REVIEW" if all(rows[x]["kind"]=="DIRECTORY" for x in hits)
                else "FILE_CONFLICT_REVIEW_REQUIRED"})
    return sorted(records,key=lambda x:(x["source"],x["destination"],x["owner"]))

def p4_named_registry(r8):
    out={}
    for path in sorted(Path("/var/lib/dpkg/triggers").iterdir()):
        if path.name in ("Lock","File","Unincorp"):continue
        req(re.fullmatch(r"[A-Za-z0-9_.+:-]{1,200}",path.name) and len(out)<1024,"P4_TRIGGER_NAME")
        raw=p3_read(r8,path,1024*1024)
        # These are package-owned trigger registration records, not
        # arbitrary host files. Unknown syntax blocks instead of guessing.
        owners=[]
        for line in raw.decode("utf-8").splitlines():
            fields=line.split()
            req(len(fields)==1 and re.fullmatch(P4_OWNER,fields[0]),"P4_TRIGGER_OWNER")
            owners.append(fields[0])
        out[path.name]={"sha256":sha(raw),"owners":sorted(set(owners)),"registry_text":raw.decode("utf-8")}
    return out

def p4_hook_inventory(text):
    # apt-config values can contain proxy credentials or private commands.
    # Return only names and hashes of relevant hook lines, not their text.
    req(type(text) is str and len(text.encode())<=1024*1024,"P4_APT_CONFIG_SIZE")
    result={}
    for line in text.splitlines():
        parts=line.strip().split(None,1)
        if not parts:continue
        key=parts[0]
        if not re.search(r"(?:^|::)(?:Pre-Invoke|Post-Invoke(?:-Success)?|Pre-Install-Pkgs|Pre-Install-Pkgs-Options)(?:::|$)",key,re.I):
            continue
        req(re.fullmatch(P4_HOOK,key) and len(parts)==2,"P4_HOOK_KEY")
        result.setdefault(key,[]).append(sha(line.encode()))
    return {k:sorted(v) for k,v in sorted(result.items())}

def p4_dpkg_config(r8):
    result={}
    paths=[Path("/etc/dpkg/dpkg.cfg")]
    folder=Path("/etc/dpkg/dpkg.cfg.d")
    req(folder.resolve(strict=True)==folder and folder.lstat().st_uid==0
        and not folder.lstat().st_mode&0o022,"P4_DPKG_CONFIG_DIR")
    paths.extend(sorted(folder.iterdir()))
    for path in paths:
        req(re.fullmatch(r"[A-Za-z0-9_.+-]{1,200}",path.name) and len(result)<256,"P4_DPKG_CONFIG_NAME")
        raw=p3_read(r8,path,1024*1024)
        result[str(path)]={"sha256":sha(raw),"hook_lines":sum(bool(re.match(
            rb"^\s*(?:--)?(?:pre-invoke|post-invoke)\b",line)) for line in raw.splitlines())}
    return result

def p4_status_pending(raw):
    # Status can contain pending/awaited triggers even if Unincorp is empty.
    return sum(bool(re.match(rb"^(?:Triggers-Pending|Triggers-Awaited):\s*\S",line))
        for line in raw.splitlines())

def p4_collect(r8,rows):
    meta=p3_metadata(r8,rows)
    req(meta==P4_METADATA,"P4_P3_METADATA_DRIFT")
    req(not p3_collision(Path("/"),rows),"P4_PAYLOAD_COLLISION")
    raw=p3_read(r8,Path("/var/lib/dpkg/diversions"),8*1024*1024)
    records=p4_diversions(raw,rows)
    named=p4_named_registry(r8)
    handler=p3_read(r8,Path(P4_HANDLER),32768)
    req(sha(handler)==P4_METADATA["matched_handler_hashes"]["man-db"],"P4_HANDLER_PIN")
    text=handler.decode("utf-8",errors="strict")
    req(all(c in "\t\r\n" or c.isprintable() for c in text),"P4_HANDLER_TEXT")
    hooks=p4_hook_inventory(r8.f1.command(["apt-config","dump"],limit=30))
    configs=p4_dpkg_config(r8)
    pending=p4_status_pending(p3_read(r8,Path("/var/lib/dpkg/status"),32*1024*1024))
    return {"p3_metadata_sha256":sha(canonical(meta)),"diversions":records,"named_triggers":named,
        "man_db_postinst":text,"apt_hook_hashes":hooks,"dpkg_config":configs,
        "pending_status_trigger_fields":pending}

def p4_review_host(guard,files,ev,extra):
    import frfinance_m18_15_f2b_oracle_trial as r8
    import frfinance_m18_15_f3b4_r75_private_integration as r75
    a=checked_r78a(extra,ev)
    with stage("B2_PRECHECK"):
        before=r75.host_state(guard,files,ev);obs=b2_snapshot(r8)
        req(sha(canonical(before))==a["host_witness_sha256"]
            and sha(canonical(obs))==P3_OBSERVATION,"P4_P3_HOST_DRIFT")
        p3_aliases(Path("/"))
        req(not any(p.name.startswith("frfinance-r78b1-package-") for p in Path("/tmp").iterdir()),"P4_WORKSPACE")
    rows=p4_rows()
    with stage("P4_METADATA"):
        first=p4_collect(r8,rows);guard.check()
        req(p4_collect(r8,rows)==first and b2_snapshot(r8)==obs
            and r75.host_state(guard,files,ev)==before,"P4_OBSERVATION_DRIFT")
        guard.check()
    return {"p4":first,"b2_preinstall":obs,"host_witness_sha256":sha(canonical(before))}

def p4_report(r74,files,head,ev,code_pin,observed):
    with stage("P4_REPORT"):
        req(type(observed) is dict and set(observed)=={"p4","b2_preinstall","host_witness_sha256"}
            and sha(canonical(observed["b2_preinstall"]))==P3_OBSERVATION,"P4_SCOPE")
        base=b2_report_result(r74,files,head,ev,code_pin,{k:observed[k] for k in ("b2_preinstall","host_witness_sha256")})
        v=observed["p4"]
        req(type(v) is dict and set(v)=={"p3_metadata_sha256","diversions","named_triggers","man_db_postinst",
            "apt_hook_hashes","dpkg_config","pending_status_trigger_fields"},"P4_FIELDS")
        req(v["p3_metadata_sha256"]==sha(canonical(P4_METADATA)),"P4_METADATA_PIN")
        rows=p4_rows()
        records=v["diversions"]
        req(type(records) is list and 0<len(records)<=64,"P4_DIVERSION_COUNT")
        triplets=[]
        for item in records:
            req(type(item) is dict and set(item)=={"source","destination","owner","normalized_hits","classification"}
                and all(type(item[k]) is str and "\n" not in item[k] and "\r" not in item[k] for k in ("source","destination","owner")),"P4_DIVERSION_ROW")
            triplets.extend(item[k] for k in ("source","destination","owner"))
        req(records==p4_diversions(("\n".join(triplets)+"\n").encode(),rows)
            and sorted({h for item in records for h in item["normalized_hits"]})==P4_METADATA["diversion_hits"],"P4_DIVERSION_BINDING")
        named=v["named_triggers"]
        req(type(named) is dict and len(named)==P4_METADATA["named_trigger_count"],"P4_NAMED_COUNT")
        for k,item in named.items():
            req(re.fullmatch(r"[A-Za-z0-9_.+:-]{1,200}",k) and type(item) is dict
                and set(item)=={"sha256","owners","registry_text"} and pin(item["sha256"]) and type(item["owners"]) is list
                and all(type(x) is str and re.fullmatch(P4_OWNER,x) for x in item["owners"])
                and item["owners"]==sorted(set(item["owners"])) and type(item["registry_text"]) is str
                and len(item["registry_text"].encode())<=1024*1024
                and sha(item["registry_text"].encode())==item["sha256"]
                and sorted(set(item["registry_text"].splitlines()))==item["owners"],"P4_NAMED_ROW")
        req(sha(canonical({k:item["sha256"] for k,item in named.items()}))==
            P4_METADATA["named_trigger_registry_sha256"],"P4_NAMED_BINDING")
        txt=v["man_db_postinst"]
        req(type(txt) is str and 0<len(txt.encode())<=32768 and all(c in "\t\r\n" or c.isprintable() for c in txt)
            and sha(txt.encode())==P4_METADATA["matched_handler_hashes"]["man-db"],"P4_HANDLER_BINDING")
        hooks=v["apt_hook_hashes"];configs=v["dpkg_config"]
        req(type(hooks) is dict and len(hooks)<=256 and type(configs) is dict and 0<len(configs)<=256,"P4_HOOK_SCOPE")
        for k,values in hooks.items():
            req(re.fullmatch(P4_HOOK,k) and type(values) is list and 0<len(values)<=256
                and all(pin(x) for x in values) and values==sorted(values),"P4_HOOK_HASH")
        req("/etc/dpkg/dpkg.cfg" in configs,"P4_DPKG_MAIN")
        for k,item in configs.items():
            req((k=="/etc/dpkg/dpkg.cfg" or re.fullmatch(r"/etc/dpkg/dpkg.cfg.d/[A-Za-z0-9_.+-]{1,200}",k))
                and type(item) is dict and set(item)=={"sha256","hook_lines"} and pin(item["sha256"])
                and type(item["hook_lines"]) is int and 0<=item["hook_lines"]<=100000,"P4_CONFIG_ROW")
        req(type(v["pending_status_trigger_fields"]) is int and 0<=v["pending_status_trigger_fields"]<=10000,"P4_PENDING")
        base.update(result=P4_RESULT,p4=v,prior_p3_head=P4_PRIOR_HEAD,prior_p3_executor_sha256=P4_PRIOR_CODE,
            host_preservation="REOBSERVED_NO_PACKAGE_ACQUISITION",package_downloads="NONE",
            helper_review="THREE_CAPTURED_HELPERS_MANUAL_REVIEW_NOT_LIVE_GUARD_PROOF",
            trigger_review="MAN_DB_HANDLER_AND_REGISTRY_CAPTURED_MANUAL_REVIEW_PENDING",
            hook_review="HASH_INVENTORY_ONLY_MANUAL_REVIEW_PENDING",
            rollback_proof="PENDING_NOT_CREATED_OR_RESTORED")
        req(len(canonical(base))<=R4_OUTPUT_LIMIT,"P4_REPORT_LIMIT")
        return base


def main(args):
    resource.setrlimit(resource.RLIMIT_CORE,(0,0));os.umask(0o077)
    if len(args)==7 and args[0]=="--native":return native(*args[1:])
    elif len(args)==4 and args[0]=="--remote":remote(*args[1:])
    elif len(args)==4 and args[0]=="--debian":debian(*args[1:])
    else:raise Blocked("R78B1_MODE")
if __name__=="__main__":
    try:exit_code=main(sys.argv[1:])
    except BaseException as exc:
        mode=sys.argv[1:2]
        reason=str(exc) if isinstance(exc,Diagnostic) and str(exc) in STAGES else (
            "R78B1_DIAG_REMOTE" if mode==["--remote"] else "R78B1_DIAG_DEBIAN" if mode==["--debian"]
            else "R78B1_DIAG_NATIVE")
        if mode in (["--remote"],["--debian"]):
            try:sys.stdout.buffer.write(canonical({"reason":reason}));sys.stdout.buffer.flush()
            except Exception:pass
        print("R78B1_REASON="+reason,file=sys.stderr,flush=True);sys.exit(1)
    sys.exit(exit_code or 0)
