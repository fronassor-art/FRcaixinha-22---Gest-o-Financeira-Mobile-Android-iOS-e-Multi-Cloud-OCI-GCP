#!/usr/bin/env python3
"""M40600: pinned fast-forward source-only sync on native Termux.

M39800 process-origin denial remains authoritative for runtime actions.
No database, service, signal, app launch, or privileged operation.
"""
from __future__ import annotations

import argparse
import errno
import hashlib
import json
import socket
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
BRANCH = "atualizacao-ai-studio-9b46a63187"
REPO = "fronassor-art/FRcaixinha-22---Gest-o-Financeira-Mobile-Android-iOS-e-Multi-Cloud-OCI-GCP"
ALLOWED_ORIGINS = {
    "https://github.com/" + REPO,
    "https://github.com/" + REPO + ".git",
    "git@github.com:" + REPO,
    "git@github.com:" + REPO + ".git",
}
HEX40 = re.compile(r"[a-f0-9]{40}\Z")
MARKER = re.compile(r"(M39800_[A-Z0-9_]+)=([A-Z0-9_]+)\Z")
RESTRICTED_PROC = {
    "ANDROID_PROC_RESTRICTED",
    "PROC_INSPECTION_RESTRICTED",
    "OWNER_NOT_VISIBLE_ANDROID",
}


def classify_probe(rc: int, markers: dict[str, str]) -> str:
    """Only a specific Android /proc visibility denial can be advisory."""
    if markers.get("M39800_HEALTH") != "FR_FINANCE_ONLINE":
        return "BLOCKED_UNATTESTED_HEALTH"
    if (rc == 0
            and markers.get("M39800_STATUS") == "PASS_ORIGINAL_FASTAPI_OWNER_IDENTIFIED"
            and markers.get("M39800_PROCESS_ORIGIN") == "ORIGINAL_FR_FINANCE_UVICORN_PROCESS"):
        return "SOURCE_SYNC_ALLOWED_RUNTIME_OWNER_ATTESTED_AT_PROBE"
    if (rc == 2
            and markers.get("M39800_STATUS") == "BLOCKED_NO_PROCESS_PROOF"
            and markers.get("M39800_PROC") in RESTRICTED_PROC
            and markers.get("M39800_PROCESS_ORIGIN") == "AMBIGUOUS_OR_NOT_VISIBLE"):
        return "SOURCE_SYNC_ALLOWED_RUNTIME_OWNER_NOT_ATTESTED"
    return "BLOCKED_UNEXPECTED_PROCESS_RESULT"


def git(*args: str) -> str:
    result = subprocess.run(["git", *args], cwd=ROOT, capture_output=True,
                            text=True, timeout=60, check=False)
    if result.returncode != 0:
        raise RuntimeError("M40600_GIT_COMMAND_FAILED")
    return result.stdout.strip()


def native_checkout() -> bool:
    return (
        os.environ.get("PREFIX") == "/data/data/com.termux/files/usr"
        and os.environ.get("HOME") == "/data/data/com.termux/files/home"
        and Path.home() == Path("/data/data/com.termux/files/home")
        and ROOT == Path("/data/data/com.termux/files/home/fr-finance")
        and not ROOT.is_symlink()
        and not (ROOT / ".git").is_symlink()
    )


def verify_checkout(old: str) -> None:
    if not native_checkout():
        raise RuntimeError("M40600_BLOCKED_NOT_NATIVE_TERMUX")
    if git("rev-parse", "--show-toplevel") != str(ROOT):
        raise RuntimeError("M40600_BLOCKED_WRONG_WORKTREE")
    if git("branch", "--show-current") != BRANCH:
        raise RuntimeError("M40600_BLOCKED_WRONG_BRANCH")
    if git("remote", "get-url", "origin") not in ALLOWED_ORIGINS:
        raise RuntimeError("M40600_BLOCKED_WRONG_REPOSITORY")
    if git("rev-parse", "HEAD") != old:
        raise RuntimeError("M40600_BLOCKED_UNEXPECTED_HEAD")
    if git("status", "--porcelain", "--untracked-files=no"):
        raise RuntimeError("M40600_BLOCKED_DIRTY_TRACKED_FILES")


def runtime_probe() -> str:
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    result = subprocess.run(
        [sys.executable, "-B",
         str(ROOT / "backend/scripts/frfinance_m39800_running_process_origin_readonly.py")],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=25,
        check=False,
    )
    markers = {}
    for line in result.stdout.splitlines():
        match = MARKER.fullmatch(line.strip())
        if match:
            markers[match.group(1)] = match.group(2)
    decision = classify_probe(result.returncode, markers)
    print("M40600_RUNTIME_DIAGNOSTIC=" + decision)
    if not decision.startswith("SOURCE_SYNC_ALLOWED_"):
        raise RuntimeError("M40600_BLOCKED_UNEXPECTED_RUNTIME_PROBE")
    return decision



ORACLE_BASELINE = 'f24c0726796a2a45e156a2068877f97743444bde'
ORACLE_INITIAL_HEAD = 'e313a4609af4741c1bc6fcab20a55f6d3a9780e9'
ORACLE_REQUIRED_WORKFLOWS = frozenset(['FR Finance CP20261117 — 330 requirements offline checkpoint no VM', 'FR Finance M18-15 HTTPS privado - ensaio executavel', 'FR Finance M37693 auditoria contratual e producao (offline)', 'FR Finance M37974 seguranca de origem da API', 'FR Finance M37979 TypeScript Termux compatibility', 'FR Finance M37980 diagnostic mobile API sem credenciais', 'FR Finance M37987 sinais de inadimplencia sem sancao', 'FR Finance M38001 identidade unica e vinculos seguros', 'FR Finance M38013-M38029 identity consent review scope', 'FR Finance M38030 prova de conta existente CI-only', 'FR Finance M38050 email verification challenge quota CI', 'FR Finance M38070 outbox persisted receipt resend gate', 'FR Finance M38090 Master onboarding session and tenant fence', 'FR Finance M38110 invitation contract notice binding CI', 'FR Finance M38140 administrative invite notice correlation CI', 'FR Finance M38170 public API health attestation offline CI', 'FR Finance M38210 OCI VNIC NSG read-only perimeter offline CI', 'FR Finance M38250 sender DNS SPF DMARC DKIM offline CI', 'FR Finance M38290 Brevo-specific DNS validation CI', 'FR Finance M38330 Brevo DKIM TXT parser and live-path mock CI', 'FR Finance M38370 staged public mail DNS diagnostics offline CI', 'FR Finance M38410 Brevo TXT delimiters and diagnostics CI', 'FR Finance M38450 public DNS transport diagnostic CI', 'FR Finance M38490 explicit public DNS resolver for Brevo CI', 'FR Finance M38530 Brevo account domain GET-only attestation CI', 'FR Finance M38570 Brevo SMTP STARTTLS AUTH no-send offline CI', 'FR Finance M38650 Termux regression clock and isolated DB safety', 'FR Finance M38651 quota R150 and Termux regression hardening', 'FR Finance M38701 local 043-044 catalog read-only synthetic CI', 'FR Finance M39010 - Credito Especial e Canais (CI offline)', 'FR Finance M39100 — 330 requisitos e 2310 etapas imutáveis', 'FR Finance M39500 M39501 — SQL110-113 e FastAPI READ ONLY', 'FR Finance M39700 — FastAPI runtime & credit 404 fail closed', 'FR Finance M39800 — Native Termux FastAPI owner provenance (no restart)', 'FR Finance M39900 — Caixas Master e Administrador (no real money)', 'FR Finance M39910 — Historico documental dos caixas (read only)', 'FR Finance M39920 — Cashbox journal preflight and disposable PG18', 'FR Finance M39930 — Immutable ledger and RLS disposable PG18', 'FR Finance M39940 — Cashbox documentary proof without real money', 'FR Finance M39950 — Documentary review chain and disposable RLS catalog', 'FR Finance M39960 — Verified session read-only cashbox readiness', 'FR Finance M39970 — Session-pair review preflight (no approval)', 'FR Finance M39980 — Unapproved review policy and segregation checks', 'FR Finance M39990 — Draft mandate lifecycle and replay safety', 'FR Finance M40000 — Disposable review receipts idempotency and RLS', 'FR Finance M40010 — Ephemeral committed audit across three PG18 sessions', 'FR Finance M40020 — Concurrent review and proposed stop PG18 CI', 'FR Finance M40030 — Crash rollback, replay and proposed stop recovery CI', 'FR Finance M40040 — Commit response uncertainty and read-only reconciliation CI', 'FR Finance M40050 — Loopback HTTP lost reply and PG18 idempotent retry CI', 'FR Finance M40060 — Authenticated read-only reviewer policy gaps', 'FR Finance M40070 — Original FastAPI auth and RLS on disposable PG18', 'FR Finance M40080 — Imported source runtime and revocation isolation CI', 'FR Finance M40090 — Diagnostic old FastAPI runtime no process changes', 'FR Finance M40100 — exact HTTP statuses and same-UID process candidates', 'FR Finance M40110 — Correlation read-only listener', 'FR Finance M40120 — HTTP-only health diagnosis', 'FR Finance M40130 — Local TCP and HTTP no-control diagnostics', 'FR Finance M40140 — Original launcher static/read-only preflight', 'FR Finance M40150 — Original PG18 status and readiness only', 'FR Finance M40160 — Original PG18 offline control-state review', 'FR Finance M40170 — Post Android WAL recovery preflight', 'FR Finance M40180 — Safe original Termux FastAPI launch gates', 'FR Finance M40190 — Local operational read-only smoke without process owner', 'FR Finance M40200 — Role feature route inventory read only', 'FR Finance M40210 — Hidden M40060 routes OpenAPI classification', 'FR Finance M40220 — Anonymous role boundary and hidden GET checks', 'FR Finance M40230 — Synthetic role tenant and ownership boundaries', 'FR Finance M40240 — Original PG18 RLS catalog read-only contract', 'FR Finance M40300 - Four fronts single-repo no-VM package', 'FR Finance M40320 - Existing M39034 RLS negative role contexts', 'FR Finance M40330 - Two-tenant data-plane RLS on disposable PG18', 'FR Finance M40340 - Authenticated bearer and six real SQL110 RLS tables', 'FR Finance M40530 — guarded original runtime offline CI', 'FR Finance M40540 SQL112-113 catalog-only CI', 'FR Finance M40550 SaaS security catalog-only CI', 'FR Finance M40560 SaaS roles/RLS real SQL112-113 disposable PG18', 'FR Finance M40570 user-settable SQL GUC trust-boundary negative test', 'FR Finance M40580 critical SQL origin/static query guard CI', 'FR Finance M40590 financial role-scoped static SQL and disposable PG18 CI', 'FR Finance M40600 guarded Termux source-only sync policy', 'FR Finance M40610 verified session before financial RLS pool', 'FR Finance M40620 all router SQL literal provenance CI', 'FR Finance M40630 synthetic SQL role privilege and GUC adversarial audit', 'FR Finance M40650 opaque token SQL gateway synthetic proof', 'FR Finance M40670 synthetic HTTP Bearer to SQL token gateway', 'FR Finance M40680 digest-bound one-time financial SQL gateway CI', 'FR Finance M40690 concurrent SQL ticket and digest-equivalence negative proof', 'FR Finance M40700 signed request-bound proof isolated PG18 CI', 'FR Finance M40710 signer capture, HMAC secret boundary and no-go proof', 'FR Finance M40720 client Ed25519 HTTP PoP and disposable PG18 CI', 'FR Finance M40730 no DB signer key, SQL role split and NO-GO adversarial CI', 'FR Finance M40740 Pix adapter real network NO-GO offline CI', 'FR Finance M40750 OAuth token real egress NO-GO offline CI', 'FR Finance M40760 provider GET no-network offline CI', 'FR Finance M40800 supermacropacote DSN and migration NO-GO offline CI', 'FR Finance M40810 ambiguous Bearer offline CI', 'FR Finance M40820 SMTP real network NO-GO offline CI', 'FR Finance M40830 off-DB encryption, SQL GUC negative CI', 'FR Finance M40840 financial SQL production hard NO-GO CI', 'FR Finance M40850 DSN downgrade and cached pool NO-GO', 'FR Finance M40880 Android safe inset and SQL113 GUC NO-GO', 'FR Finance M40900 SQL113 revoke table-column-definer disposable PG18', 'FR Finance M40910 SQL113 token-only SaaS read broker disposable PG18', 'FR Finance M40920 Master SaaS token writes disposable PG18', 'FR Finance M40921 SaaS broker read-write split PG18 disposable', 'FR Finance M40922 independent SaaS session custody PG18 disposable', 'FR Finance M40923 signed Master command and compromised issuer PG18 CI', 'FR Finance M40924 SQL one-time approval fence PG18 disposable', 'FR Finance M40925 signed Master + one-use SQL approval PG18 synthetic CI', 'FR Finance M40926 dual SQL custody Master Ed25519 PG18 disposable CI', 'FR Finance M40927 guardian isolated process ASGI/PG18 CI NO-GO', 'FR Finance M40928 peer credentials guardian UID separation PG18 CI', 'FR Finance M40929 same-UID SO_PEERCRED NO-GO offline CI', 'FR Finance M40930 Master SQL mutation NO-GO offline CI', 'FR Finance M40931 Master mutation route inventory NO-GO', 'FR Finance M40932 Master SQL read-only transaction NO-GO', 'FR Finance M40934 real FastAPI Master route registry NO-GO', 'FR Finance M40936 SQL011/112/113 price promotion ACL disposable PG18', 'FR Finance M40937 Master SQL trust NO-GO Android/web and API', 'FR Finance M40938 Master HTTP SQL NO-GO real FastAPI contract', 'FR Finance M40939 supermacropacote release gates source-only CI', 'FR Finance M40940 supermacropacote plan in Master application', 'FR Finance M40941 native Termux post-sync read-only checkpoint', 'FR Finance M40961 V2.2 pool binding and document integrity', 'FR Finance M40962 independent contract models and review binding', 'FR Finance M40963 V2.2 model integrity manifest', 'FR Finance M40965 Capital-Dias V2.2 source-only', 'FR Finance M40966 Capital-Dias tenant/cycle scope fence', 'FR Finance M40967 Capital-Dias canonical preview envelope', 'FR Finance M40968 Capital-Dias preview nonce binding', 'FR Finance M40969 Capital-Dias explicit reversal lineage', 'FR Finance M40970 realized net-profit basis source-only', 'FR Finance M40971 cycle distribution preview CI', 'FR Finance M40972 preview fingerprint optional fields CI', 'FR Finance M40973 dual-role entitlement and canonical input CI', 'FR Finance M41000 primeira caixinha calendar draft', 'FR Finance M41010 explicit cycle window V2.2 CI', 'FR Finance M41020 first caixinha cutoff review CI', 'FR Finance M41030 first caixinha closing interval CI', 'FR Finance M41050 signed SQL session context PG18 disposable', 'FR Finance M41060 scoped write RLS and idempotency PG18 disposable', 'FR Finance M41070 transaction-bound capability PostgreSQL 18 disposable', 'FR Finance M41150 FastAPI ledger RLS capability PG18 disposable', 'FR Finance M41180 legacy GUC GET HEAD read guard', 'FR Finance R105B48 contingency evidence offline CI', 'FR Finance R105B51 public installer template CI', 'FR Finance R105B60 DPKG correction offline CI', 'FR Finance R105B69 private composition offline CI', 'FR Finance R105B76 readiness and safe diagnostics offline CI', 'FR Finance R105B79 offline custody and TLS readiness', 'FR Finance R105C70 sandbox offline regression', 'FR Finance R51 Android release fixture only', 'Validação da atualização AI Studio'])
ORACLE_REQUIRED_JOBS = frozenset(['API sem banco configurado', 'Compilar APK debug', 'Empacotar codigo-fonte para AI Studio', 'Frontend e regras locais', 'M37500 SQL 066-068 PostgreSQL 18 descartavel', 'Migrações e testes de RLS em PostgreSQL descartável', 'PostgreSQL 18 preflight — transacao unica e RLS Master'])
ORACLE_REVIEWED_SQL = {'backend/migrations/candidates/r105c175_member_admission_capacity_v23.sql': {'sha256': '21a56b7bde68706359f0687e0e7e0d9c90e39170b007fc754fbd7c44baf30c4e', 'blob': '04a375d6c6ee9074ac41a07c32962492204c8017'}, 'backend/migrations/candidates/r105c175_member_admission_capacity_v23_rollback.sql': {'sha256': '6d23912786f399fd9add1284a625af7ed4607d79735a2e2ddba5331976ad571c', 'blob': 'ea85fc7189ffe3aabee232241fa2203c89a7ff72'}}
# R105C243: exact source-only delta attested in R105C239/R105C241.1/R105C242-C.
# These pins authorize copying source via fast-forward, never applying SQL.
ORACLE_R105C243_PREDECESSOR = "87375e99c3cf8ba3c84734a52961a4903863343a"
ORACLE_R105C243_REVIEWED_SQL = {
    "backend/migrations/candidates/r105c238_owner_read_columns.sql": {
        "sha256": "07c0ebb9415a701b7e5895978361c264fa6bd429ab9b03b9c471f64fd728b260",
        "blob": "16b469d6cbf700b0e3adce3c4b0daf6e7d0bb194",
    },
    "backend/migrations/candidates/r105c238_owner_read_columns_rollback.sql": {
        "sha256": "41d08b98fac47ad6b4e97bfd6fa98daa3a6002d8444a0493f0d5ecc642ce4f3a",
        "blob": "7e0c50a580e4289c5f753bb7114198048a8a215f",
    },
    "backend/migrations/candidates/r105c242_member_loan_read_operational.sql": {
        "sha256": "0e012aee7b407daf6bb8423026b1fe3a7a46f1e5ee14bd46d2228fb04d165485",
        "blob": "39bbbef8f080ea0dfe5eed48ada25f93d12240e7",
    },
    "backend/migrations/candidates/r105c242_member_loan_read_operational_rollback.sql": {
        "sha256": "569dc86ca46d8fbe57751e55f1ddcb9c6b48515b22c328b0a74f4c41c7361d6c",
        "blob": "026169703dce931ff88124e1290705d175203dd1",
    },
}

# R105C245: source-only pair tested by PG18 job 161007105786.
ORACLE_R105C245_PREDECESSOR = "39186d4d4f4e07f77f19b98545c0a1929720a8ed"
ORACLE_R105C245_REVIEWED_SQL = {
    "backend/migrations/candidates/r105c244_loan_directory_operational.sql": {
        "sha256": "2c89563177901cc650bc6d70d8c23ad6bbee3f8df2ac4656affb2629848f86f8",
        "blob": "13369029ed65f8b2ea74c814efd93983def890f9"
    },
    "backend/migrations/candidates/r105c244_loan_directory_operational_rollback.sql": {
        "sha256": "b88fd59ad039a855492a421d0e677902da8677f12321c15c44673246a78367d6",
        "blob": "ceb62a6dca1eaadc039f095a53aa02c7e8a92a73"
    }
}

# R105C258: only source transfer; isolated PG18 rehearsal and separate authorization still required.
ORACLE_R105C258_PREDECESSOR = "b105af8e09867766d2357afe9a2aa97b81b2ac43"
ORACLE_R105C258_REVIEWED_SQL = {
    "backend/migrations/candidates/r105c258_member_readonly_pilot_acl.sql": {"sha256": "14f4e0cfc98d1da14f95d626762f6f604e5fbd2a1591483ffb5aea65da765204", "blob": "20318e6991fb34ccfaedf003030ba4bfb4dea738"},
    "backend/migrations/candidates/r105c258_member_readonly_pilot_acl_rollback.sql": {"sha256": "09485d487d3db9a6b280d38e2d0d5e1aeeebc3da5312423b688ef79edc521213", "blob": "9a15ddd4be26749fd500120013cb19aa28433e52"},
}

# R105C264: exact repaired SQL pair; source-only, no migration permission.
ORACLE_R105C264_PREDECESSOR = "b8a882783ddc4983d0f95efd718292f3a21d39ae"
ORACLE_R105C264_REVIEWED_SQL = {
    "backend/migrations/candidates/r105c258_member_readonly_pilot_acl.sql": {"sha256": "c8d06bf3d1221c94757db8aa6ee1662f34de8efa8523c0303ee7a9ebc2bec350", "blob": "b182494168c7e8427f4d8d2d5e2818796a3f7180"},
    "backend/migrations/candidates/r105c258_member_readonly_pilot_acl_rollback.sql": {"sha256": "c5582531caaa97714e8a74dce0fccfd7d29e2d4ce0bc49a22a170728f5fcf298", "blob": "9c9184c97992e108e077d4b1007653c98463b470"},
}

# R105C265: rollback restores predecessor column ACLs removed by PostgreSQL REVOKE.
ORACLE_R105C265_PREDECESSOR = "c88fc822b6447ae361f35221b85999ffdd75c6a9"
ORACLE_R105C265_REVIEWED_SQL = {
    "backend/migrations/candidates/r105c258_member_readonly_pilot_acl_rollback.sql": {"sha256": "c5582531caaa97714e8a74dce0fccfd7d29e2d4ce0bc49a22a170728f5fcf298", "blob": "755be89951fbc9a115d4746d2dd386728211520c"},
}

# R105C322 two-phase review: predecessor must already contain the immutable
# manifest, neither SQL file may exist there, and both new blobs must match.
# This is source transfer only; no authority to apply either artifact.
ORACLE_R105C322_MANIFEST = "docs/FR_FINANCE_R105C322_SOURCE_PAIR.json"
ORACLE_R105C322_MANIFEST_SHA256 = "7cb1952771f0a2592419972236536575feabcf980b158b40a6919cd3077a91eb"
ORACLE_R105C322_REVIEWED_SQL = {
    "backend/migrations/candidates/r105c322_manual_receipt_owner_acl.sql": {
        "blob": "56e4c67d52fa427c38a897032a08328ea259410a",
        "sha256": "e6d7bf0b6d8e89ff9309878413c41ebd990fca725ffa9afeaab7c106a3ef09b7"
    },
    "backend/migrations/candidates/r105c322_manual_receipt_owner_acl_rollback.sql": {
        "blob": "f2f50b073b8c2087e4e88f1e71a6d611cc143140",
        "sha256": "0232671f759d89b28a4ec6b2c87e8971d466be316d6bda2d0c7dd0026c562ab2"
    }
}

# R105C328 syntax repair: replace only the exact previously reviewed pair.
ORACLE_R105C328_MANIFEST = "docs/FR_FINANCE_R105C328_REPLACEMENT_PAIR.json"
ORACLE_R105C328_MANIFEST_SHA256 = "49805323f210602e79525b239f343883564c5ef1db6246930835099ec442e35f"
ORACLE_R105C328_REVIEWED_SQL = {
    "backend/migrations/candidates/r105c322_manual_receipt_owner_acl.sql": {
        "blob": "02be5b1b92dbf17bf17544f3a1244e7238bca738",
        "sha256": "be2dd10c9fdfba16d0ab59df139db8da5520baac68a19fec9e1e99c73810510f"
    },
    "backend/migrations/candidates/r105c322_manual_receipt_owner_acl_rollback.sql": {
        "blob": "ded532571271cf37b02f170c05117b0bc6d6de9a",
        "sha256": "bc1ee92ac86bfb6c369d9be6bc91284b88d88dd1cce3683b7a14438a0e3d2199"
    }
}

ORACLE_MAIN_CI = "Validação da atualização AI Studio"
ORACLE_POLICY_CI = "FR Finance M40600 guarded Termux source-only sync policy"


def oracle_ci_approved(runs, target):
    if not isinstance(runs, list) or not runs:
        return False
    for run in runs:
        if not isinstance(run, dict):
            return False
        if (
            run.get("headSha") != target
            or run.get("status") != "completed"
            or run.get("conclusion") != "success"
        ):
            return False

    pr = {
        r.get("workflowName") for r in runs
        if r.get("event") == "pull_request"
    }
    push = {
        r.get("workflowName") for r in runs
        if r.get("event") == "push"
    }
    return (
        ORACLE_REQUIRED_WORKFLOWS <= pr
        and ORACLE_MAIN_CI in push
        and ORACLE_POLICY_CI in push
    )


def oracle_jobs_approved(report, target):
    if not isinstance(report, dict):
        return False
    if report.get("headSha") != target:
        return False
    jobs = report.get("jobs")
    if not isinstance(jobs, list):
        return False
    if len(jobs) != len(ORACLE_REQUIRED_JOBS):
        return False
    if not all(isinstance(j, dict) for j in jobs):
        return False
    return (
        {j.get("name") for j in jobs}
        == ORACLE_REQUIRED_JOBS
        and all(
            j.get("status") == "completed"
            and j.get("conclusion") == "success"
            for j in jobs
        )
    )


def github_json(*args):
    result = subprocess.run(
        ["gh", *args, "--repo", REPO],
        cwd=ROOT, capture_output=True,
        text=True, timeout=120, check=False,
    )
    if result.returncode != 0:
        raise RuntimeError("M40600_BLOCKED_CI_QUERY")
    try:
        return json.loads(result.stdout)
    except ValueError:
        raise RuntimeError("M40600_BLOCKED_CI_JSON")


def verify_oracle_ci(target):
    runs = github_json(
        "run", "list", "--commit", target,
        "--limit", "500",
        "--json",
        "databaseId,workflowName,event,status,conclusion,headSha",
    )
    if not oracle_ci_approved(runs, target):
        raise RuntimeError("M40600_BLOCKED_CI_INVENTORY")

    for run in runs:
        if run["workflowName"] == ORACLE_MAIN_CI:
            report = github_json(
                "run", "view", str(run["databaseId"]),
                "--json", "jobs,headSha",
            )
            if not oracle_jobs_approved(report, target):
                raise RuntimeError("M40600_BLOCKED_MAIN_JOBS")

    print("M40600_ORACLE_CI=PASS")


def verify_oracle_sql(old, target):
    paths = git(
        "diff", "--no-renames", "--name-only",
        old, target,
    ).splitlines()

    sql = {
        p for p in paths
        if p.lower().endswith(".sql")
    }

    if not sql:
        print("M40600_SQL_DELTA=NONE")
        return

    reviewed = {
        ORACLE_INITIAL_HEAD: ORACLE_REVIEWED_SQL,
        ORACLE_R105C243_PREDECESSOR: ORACLE_R105C243_REVIEWED_SQL,
        ORACLE_R105C245_PREDECESSOR: ORACLE_R105C245_REVIEWED_SQL,
        ORACLE_R105C258_PREDECESSOR: ORACLE_R105C258_REVIEWED_SQL,
        ORACLE_R105C264_PREDECESSOR: ORACLE_R105C264_REVIEWED_SQL,
        ORACLE_R105C265_PREDECESSOR: ORACLE_R105C265_REVIEWED_SQL,
    }.get(old)
    if reviewed is None and sql == set(ORACLE_R105C322_REVIEWED_SQL):
        # Review is pinned in the already-synchronized predecessor, not in
        # untrusted incoming SQL. The pair must be new and the manifest unchanged.
        for ref in (old, target):
            manifest = target_source(ref, ORACLE_R105C322_MANIFEST)
            if hashlib.sha256(manifest.encode("utf-8")).hexdigest() != ORACLE_R105C322_MANIFEST_SHA256:
                raise RuntimeError("M40600_BLOCKED_R105C322_MANIFEST")
        predecessor_paths = set(git("ls-tree", "--name-only", old, "--", *sorted(sql)).splitlines())
        if not predecessor_paths:
            reviewed = ORACLE_R105C322_REVIEWED_SQL
        elif predecessor_paths == sql:
            for ref in (old, target):
                manifest = target_source(ref, ORACLE_R105C328_MANIFEST)
                if hashlib.sha256(manifest.encode("utf-8")).hexdigest() != ORACLE_R105C328_MANIFEST_SHA256:
                    raise RuntimeError("M40600_BLOCKED_R105C328_MANIFEST")
            for path in sorted(sql):
                previous = ORACLE_R105C322_REVIEWED_SQL[path]
                if (git("rev-parse", old + ":" + path) != previous["blob"]
                    or hashlib.sha256(target_source(old, path).encode("utf-8")).hexdigest() != previous["sha256"]):
                    raise RuntimeError("M40600_BLOCKED_R105C328_PREDECESSOR")
            reviewed = ORACLE_R105C328_REVIEWED_SQL
        else:
            raise RuntimeError("M40600_BLOCKED_R105C322_NOT_NEW_PAIR")
    if reviewed is None:
        raise RuntimeError("M40600_BLOCKED_NEW_SQL_REVIEW")

    if sql != set(reviewed):
        raise RuntimeError("M40600_BLOCKED_SQL_INVENTORY")

    for path in sorted(sql):
        expected = reviewed[path]

        result = subprocess.run(
            ["git", "show", target + ":" + path],
            cwd=ROOT, capture_output=True,
            timeout=30, check=False,
        )

        if result.returncode != 0:
            raise RuntimeError("M40600_BLOCKED_SQL_READ")

        digest = hashlib.sha256(result.stdout).hexdigest()
        blob = git("rev-parse", target + ":" + path)

        if (
            digest != expected["sha256"]
            or blob != expected["blob"]
        ):
            raise RuntimeError("M40600_BLOCKED_SQL_HASH")

    print("M40600_SQL_DELTA=REVIEWED_SOURCE_ONLY")


def classify_oracle_port(code):
    if code == errno.ECONNREFUSED:
        return "SOURCE_SYNC_ALLOWED_ORACLE_RUNTIME_NOT_ATTESTED"
    if code == 0:
        return "LOCAL_LISTENER_REQUIRES_IDENTITY"
    return "BLOCKED_UNKNOWN_LOCAL_TRANSPORT"


def oracle_runtime_probe():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(4)
        code = sock.connect_ex(("127.0.0.1", 8000))

    decision = classify_oracle_port(code)

    if decision == "LOCAL_LISTENER_REQUIRES_IDENTITY":
        return runtime_probe()

    if not decision.startswith("SOURCE_SYNC_ALLOWED_"):
        raise RuntimeError("M40600_BLOCKED_LOCAL_TRANSPORT")

    print("M40600_RUNTIME_DIAGNOSTIC=" + decision)
    return decision



def target_source(target, path):
    result = subprocess.run(
        ["git", "show", target + ":" + path],
        cwd=ROOT, capture_output=True,
        timeout=30, check=False,
    )
    if result.returncode != 0:
        raise RuntimeError("M40600_BLOCKED_TARGET_SOURCE")
    try:
        return result.stdout.decode("utf-8")
    except UnicodeError:
        raise RuntimeError("M40600_BLOCKED_SOURCE_ENCODING")


def target_static_sql_scan(target):
    scanner_path = (
        "backend/scripts/frfinance_m40580_sql_static_guard.py"
    )

    baseline = target_source(ORACLE_BASELINE, scanner_path)
    candidate = target_source(target, scanner_path)

    if baseline != candidate:
        raise RuntimeError("M40600_BLOCKED_SCANNER_CHANGE")

    namespace = {
        "__name__": "m40600_pinned_static_scanner",
        "__file__": str(ROOT / scanner_path),
    }

    exec(compile(baseline, scanner_path, "exec"), namespace)

    class GitSource:
        def __init__(self, path):
            self.path = path
            self.name = Path(path).name

        def read_text(self, encoding="utf-8"):
            return target_source(target, self.path)

        def __str__(self):
            return self.path

    paths = namespace["SENSITIVE_PATHS"]

    if len(paths) != 7 or len(set(paths)) != 7:
        raise RuntimeError("M40600_BLOCKED_SCANNER_SCOPE")

    for path in paths:
        count, issues = namespace["audit_source"](
            GitSource(path)
        )
        if count <= 0 or issues:
            raise RuntimeError("M40600_BLOCKED_TARGET_STATIC_SQL")

    print("M40600_TARGET_STATIC_SQL=PASS_7_FILES")


def sync(old: str, target: str, oracle=False) -> None:
    git("fetch", "--no-tags", "origin", BRANCH)
    if git("rev-parse", "FETCH_HEAD") != target:
        raise RuntimeError("M40600_BLOCKED_UNAPPROVED_REMOTE_COMMIT")
    # No forced moves, merges or commits, and no execution of local git hooks.
    ancestor = subprocess.run(
        ["git", "merge-base", "--is-ancestor", old, "FETCH_HEAD"],
        cwd=ROOT, capture_output=True, timeout=20, check=False,
    )
    if ancestor.returncode != 0:
        raise RuntimeError("M40600_BLOCKED_NON_FAST_FORWARD")
    if oracle:
        git("merge-base", "--is-ancestor", ORACLE_BASELINE, target)
        verify_oracle_ci(target)
        verify_oracle_sql(old, target)
        target_static_sql_scan(target)
        verify_checkout(old)
        oracle_runtime_probe()
        if git("rev-parse", "FETCH_HEAD") != target:
            raise RuntimeError("M40600_BLOCKED_FETCH_HEAD_CHANGED")
    git("-c", "core.hooksPath=/dev/null", "merge", "--ff-only", "FETCH_HEAD")
    if git("rev-parse", "HEAD") != target:
        raise RuntimeError("M40600_BLOCKED_POST_SYNC_SHA_MISMATCH")


def static_sql_scan() -> None:
    result = subprocess.run(
        [sys.executable, "-B",
         str(ROOT / "backend/scripts/frfinance_m40580_sql_static_guard.py")],
        cwd=ROOT, capture_output=True, text=True, timeout=20, check=False,
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
    )
    if (result.returncode != 0
            or "M40580_STATUS=PASS_STATIC_LITERAL_SQL_ONLY"
            not in result.stdout.splitlines()):
        raise RuntimeError("M40600_BLOCKED_STATIC_SQL_SCAN")
    print("M40600_STATIC_SQL=PASS_SOURCE_ONLY")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Pinned source-only FR Finance fast-forward")
    parser.add_argument("--expected-old", required=True)
    parser.add_argument("--target", required=True)
    parser.add_argument("--oracle-source-only", action="store_true")
    args = parser.parse_args(argv)
    print("=== FR FINANCE M40600 — SOURCE SYNC ONLY ===")
    try:
        old, target = args.expected_old, args.target
        if not HEX40.fullmatch(old) or not HEX40.fullmatch(target):
            raise RuntimeError("M40600_BLOCKED_INVALID_SHA")
        verify_checkout(old)
        decision = (oracle_runtime_probe()
                    if args.oracle_source_only else runtime_probe())
        sync(old, target, oracle=args.oracle_source_only)
        static_sql_scan()
        print("M40600_SOURCE=SYNCED")
        print("M40600_HEAD=" + target[:12])
        print("M40600_RUNTIME_OWNER=" +
              ("NOT_ATTESTED" if "NOT_ATTESTED" in decision else "ATTESTED_AT_PROBE_ONLY"))
        return 0
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
        print("M40600_STATUS=" + (str(exc) if isinstance(exc, RuntimeError)
                                   else "BLOCKED_RUNTIME_ERROR"))
        return 2
    finally:
        print("M40600_PROCESS_RESTART=NONE")
        print("M40600_RUNTIME_RELOAD=NONE")
        print("M40600_DB_CONNECTIONS=NONE")
        print("M40600_DB_WRITES=NONE")
        print("M40600_MIGRATIONS=NONE")
        print("M40600_PIX_REAL=OFF")
        print("M40600_PAGAMENTOS_REAIS=OFF")
        print("M40600_ATIVACAO_REAL=OFF")
        print("M40600_PRODUCTION=BLOCKED")


if __name__ == "__main__":
    raise SystemExit(main())
