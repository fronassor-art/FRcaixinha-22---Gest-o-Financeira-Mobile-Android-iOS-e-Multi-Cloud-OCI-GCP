"""R105C382-C read-only host preflight; never reads credential contents.

Invoke as root via existing SSH after source approval. Does not encrypt,
install, restart, change network, connect PostgreSQL or request a provider.
"""
import os
from pathlib import Path
import pwd
import socket
import subprocess
import sys

API="fr-finance-staging-api.service"
PG="postgresql@18-frfinance.service"
CADDY="caddy.service"
UNIT_DIR=Path("/etc/systemd/system")/(API+".d")
CANDIDATE=UNIT_DIR/"95-r105c382-mp-credential.conf"
SEALED=Path("/etc/frfinance-credentials/frfinance-mp-official-tenant-v1.cred")
RUNTIME=Path("/opt/fr-finance/current/backend").resolve()


def ctl(*args):
    return subprocess.check_output(["systemctl",*args],text=True,
                                   stderr=subprocess.DEVNULL,timeout=10).strip()


def need(condition,label):
    print(label+"="+("PASS" if condition else "FAIL"),flush=True)
    if not condition:
        raise RuntimeError("preflight")

def main():
    need(os.geteuid()==0 and socket.gethostname().split(".")[0]
         =="fr-finance-a1-always-free","HOST_IDENTITY")
    need(all(ctl("is-active",s)=="active" for s in (API,PG,CADDY)),"SERVICES_ACTIVE")
    pids={s:ctl("show",s,"-p","MainPID","--value") for s in (API,PG,CADDY)}
    pid=int(pids[API])
    need(pid>1 and Path(f"/proc/{pid}/cwd").resolve()==RUNTIME,"RUNTIME_PATH")
    uid=pwd.getpwnam("frfinance").pw_uid
    status=Path(f"/proc/{pid}/status").read_text()
    effective=int(next(l for l in status.splitlines() if l.startswith("Uid:")).split()[2])
    need(uid>0 and effective==uid and ctl("show",API,"-p","User","--value")=="frfinance",
         "FASTAPI_IDENTITY")
    need(ctl("show",API,"-p","NoNewPrivileges","--value")=="yes","NO_NEW_PRIVILEGES")
    # Inspect only flags; do not print the environment or its values.
    env=dict(item.split(b"=",1) for item in Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
             if b"=" in item)
    required={b"ENVIRONMENT":b"staging",b"PRODUCTION":b"BLOCKED",b"PIX_REAL":b"OFF",
              b"PAGAMENTOS_REAIS":b"OFF",b"ATIVACAO_REAL":b"OFF",
              b"FR_FINANCE_REAL_PAYMENTS":b"OFF",b"FR_FINANCE_PIX_REAL":b"0",
              b"FR_FINANCE_REAL_USER_ACTIVATION":b"0"}
    need(all(env.get(k)==v for k,v in required.items()),"REAL_FLAGS_OFF")
    need(env.get(b"FRCAIXINHA_TEST_AUTH") in (None,b"",b"0",b"OFF"),"TEST_AUTH_DISABLED")
    need(not env.get(b"CREDENTIALS_DIRECTORY") and not os.path.lexists(CANDIDATE)
         and not os.path.lexists(SEALED),"NEW_BINDING_NOT_INSTALLED")
    need(not ctl("show",API,"-p","LoadCredentialEncrypted","--value"),
         "NO_EXISTING_ENCRYPTED_UNIT_CREDENTIAL")
    allow=set(ctl("show",API,"-p","IPAddressAllow","--value").split())
    deny=set(ctl("show",API,"-p","IPAddressDeny","--value").split())
    need(allow=={"127.0.0.0/8","::1/128"} and deny=={"0.0.0.0/0","::/0"},
         "LOOPBACK_NETWORK_POLICY_PRESERVED")
    version=subprocess.check_output(["systemd-creds","--version"],text=True,timeout=10).splitlines()[0]
    help_text=subprocess.check_output(["systemd-creds","--help"],text=True,timeout=10)
    need("encrypt" in help_text and "--with-key" in help_text and "--name" in help_text,
         "SYSTEMD_CREDS_COMMAND_AVAILABLE")
    print("SYSTEMD_VERSION="+version.split()[1])
    need(all(ctl("show",s,"-p","MainPID","--value")==p for s,p in pids.items()),
         "ORIGINAL_SERVICES_PRESERVED")
    print("CREDENTIAL_CONTENT_READ=NONE")
    print("CREDENTIAL_INSTALLED=NO")
    print("IAM_CHANGES=NONE")
    print("NETWORK_CHANGES=NONE")
    print("PROVIDER_REQUESTS=NONE")
    print("DB_CONNECTIONS=NONE_BY_SCRIPT")
    print("SERVICE_RESTARTS=NONE")
    print("R105C382_C_HOST=READ_ONLY_PRECHECK_PASS")

if __name__=="__main__":
    try:
        main()
    except Exception as exc:
        print("ERROR_CLASS="+type(exc).__name__,flush=True)
        print("R105C382_C_HOST=BLOCKED",flush=True)
        sys.exit(1)
