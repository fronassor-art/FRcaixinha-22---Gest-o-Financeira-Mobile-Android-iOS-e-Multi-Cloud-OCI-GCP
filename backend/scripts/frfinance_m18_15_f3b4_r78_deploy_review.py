#!/usr/bin/env python3
"""R78 offline deployment review contract; deliberately no deploy executor.

Only a canonical R77 operator receipt and immutable repository inputs are
accepted. A successful plan is not evidence of current OCI state, not
authorization to install/start services, and not permission to promote E6.
No SSH, database, systemd, package manager, network or file writes.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

R77_HEAD = "d61678749103840e9c166ac75073f1b2c8e6e665"
R77_RECEIPT_SHA = "228f50154a03c16547ed2a521aa65d86fb4bd7ca70fe9b87e557f4eeeccc0bfc"
R77_EXECUTOR = "backend/scripts/frfinance_m18_15_f3b4_r77_private_https.py"
R77_EXECUTOR_SHA = "dcb419959504c160e4188fcbbe77fe62a5943a9c526059aee5017cfa75f84fa0"
TEMPLATE_PINS = {
    "infra/oci/staging-reuse/Caddyfile.template": "0314a859a397a6110d7827748e20b937595a06de",
    "infra/oci/staging-reuse/fr-finance-staging-api.service.template": "7d4f201bc1c77e6a071cac2b52ee00ade2008569",
    "infra/oci/staging-reuse/staging-runtime.env.example": "ba9dc3ff71ec21c389d207a405d24449381ea51d",
    "infra/oci/staging-reuse/iam-instance-principal.review.template": "cfb243b1cbaeca229c9fad1afe8dd27543cffd78",
}
FIXED = {
    "authority": "TERMUX_UNCHANGED",
    "persistent_db_writes": "NONE",
    "production": "BLOCKED",
    "public_listener": "NONE",
    "real_sessions": "NONE",
    "result": "PRIVATE_HTTPS_POOL_VERIFIED_OVERLAY_DISCARDED",
    "service_installations": "NONE",
    "source_head": R77_HEAD,
    "executor_sha256": R77_EXECUTOR_SHA,
    "r75_receipt_sha256": "f6edd9700816e6b2dd3e23731fee1c748141b737cbcad6284d402d8c2f743944",
}
DIGESTS = ("caddy_binary_sha256", "candidate_manifest", "completed_intent_sha256",
           "host_review_sha256", "restore_plan_sha256")
UNITS = ("fr-finance-staging-api.service", "caddy.service",
         "postgresql.service", "postgresql@18-frfinance.service")
LIMIT = 16384


class Blocked(ValueError):
    pass


def require(ok, reason):
    if not ok:
        raise Blocked(reason)


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True, allow_nan=False).encode("ascii")


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def blob(raw):
    return hashlib.sha1(("blob %d\0" % len(raw)).encode("ascii") + raw).hexdigest()


def pin(value, size=64):
    return type(value) is str and re.fullmatch("[0-9a-f]{%d}" % size, value) is not None and value != "0" * size


def parse(raw):
    require(type(raw) is bytes and 0 < len(raw) <= LIMIT, "R78_INPUT_SIZE")
    def unique(pairs):
        out = {}
        for key, value in pairs:
            require(key not in out, "R78_DUPLICATE_KEY")
            out[key] = value
        return out
    try:
        obj = json.loads(raw.decode("ascii"), object_pairs_hook=unique)
        require(type(obj) is dict and canonical(obj) == raw, "R78_CANONICAL")
    except Blocked:
        raise
    except (ValueError, TypeError, RecursionError, OverflowError):
        raise Blocked("R78_JSON") from None
    return obj


def verify_receipt(raw):
    obj = parse(raw)
    require(set(obj) == set(FIXED) | set(DIGESTS) | {"candidate_entries"}, "R78_RECEIPT_SCOPE")
    require(all(obj[k] == v for k, v in FIXED.items()), "R78_RECEIPT_STATE")
    require(type(obj["candidate_entries"]) is int and obj["candidate_entries"] == 1671
            and all(pin(obj[k]) for k in DIGESTS), "R78_RECEIPT_PINS")
    require(sha(raw) == R77_RECEIPT_SHA, "R78_RECEIPT_HASH")
    return obj


def verify_assets(assets):
    require(type(assets) is dict and set(assets) == set(TEMPLATE_PINS) | {R77_EXECUTOR},
            "R78_ASSET_SCOPE")
    require(all(type(v) is bytes and 0 < len(v) <= 256 * 1024 for v in assets.values()),
            "R78_ASSET_SIZE")
    require(sha(assets[R77_EXECUTOR]) == R77_EXECUTOR_SHA
            and all(blob(assets[p]) == digest for p, digest in TEMPLATE_PINS.items()),
            "R78_ASSET_DRIFT")


def build_plan(raw, head, assets):
    verify_receipt(raw)
    verify_assets(assets)
    require(pin(head, 40), "R78_HEAD")
    return {
        "schema": "FR_FINANCE_R78_DEPLOY_REVIEW_V1",
        "review_head": head,
        "r77_head": R77_HEAD,
        "r77_receipt_sha256": sha(raw),
        "templates_git_blob": TEMPLATE_PINS.copy(),
        "r77_executor_sha256": R77_EXECUTOR_SHA,
        "decision": "PLAN_ONLY_NO_APPLY",
        "authority": "TERMUX_UNCHANGED",
        "production": "BLOCKED",
        "flags": {"PIX_REAL": "OFF", "PAGAMENTOS_REAIS": "OFF", "ATIVACAO_REAL": "OFF"},
        "existing_units": list(UNITS),
        "existing_source": "/opt/fr-finance/current/backend",
        "existing_venv": "/opt/fr-finance/venv",
        "existing_runtime_secret_file": "/run/fr-finance/runtime.env",
        "private_ports": {"caddy": 8443, "api": 8000, "pg": 5433},
        "bind": "127.0.0.1",
        "permitted_route": "GET /api/health without query",
        "steps": [
            {"id": "R78-A", "action": "LIVE_READONLY_REVIEW",
             "requires": ["VM_IDENTITY", "FIREWALL", "EXISTING_UNIT_MASKS_AND_PROCESS_ABSENCE",
                          "R59_SOURCE_JOURNAL", "R74_E6_AND_ORIGINAL_MANIFESTS",
                          "R75_HOST_REVIEW", "CAPACITY", "SECRET_CUSTODY"]},
            {"id": "R78-B", "action": "REVIEW_INSTALL_WITHOUT_START",
             "requires": ["SIGNED_ARM64_PACKAGE", "PACKAGE_VERSION_AND_DEPENDENCY_PINS",
                          "MAINTAIN_MASKS_AND_SUPPRESS_PACKAGE_AUTOSTART",
                          "ROOT_OWNED_CONFIG_REVIEW", "EXACT_TARGETS_AND_ROLLBACK",
                          "SEPARATE_OPERATOR_AUTHORIZATION"]},
            {"id": "R78-C", "action": "REVIEW_PRIVATE_RUNTIME",
             "requires": ["INSTALLATION_RECEIPT", "EXPLICIT_E6_TARGET_NOT_ORIGINAL",
                          "RESTORABLE_ROLLBACK_AND_PRESTART_MANIFESTS", "TLS_AND_ROLE_BOUNDARIES",
                          "NO_REAL_SESSIONS", "NO_PUBLIC_LISTENERS",
                          "SEPARATE_START_AUTHORIZATION", "STOP_AND_POSTCHECK_PLAN"]},
            {"id": "R78-D", "action": "REVIEW_PUBLIC_AND_CUTOVER_SEPARATELY",
             "requires": ["PRIVATE_RUNTIME_RECEIPT", "FRESHNESS_AND_WRITE_FREEZE",
                          "OPERATIONAL_BACKUP_WAL_RPO_RTO", "AUTHORITY_TRANSFER_PLAN",
                          "DNS_AND_PUBLIC_CERTIFICATE_REVIEW", "RUNTIME_SHA_AND_RELEASE_APK",
                          "SECURITY_LEGAL_PSP_AND_INDEPENDENT_ACCEPTANCE"]},
        ],
        "live_oci_evidence": "NOT_COLLECTED_BY_R78",
        "install_authorized": False,
        "start_authorized": False,
        "cutover_authorized": False,
        "public_https_authorized": False,
        "rollback_authorized": False,
        "production_authorized": False,
        "matrix_open": ["CP26-0076", "CP26-0215", "CP26-0265", "CP26-0266", "CP26-0267"],
    }


def verify_plan(raw_plan, raw_receipt, head, assets):
    # Canonical exact comparison rejects changed order, inserted fields, false
    # permissions, altered paths, and missing prerequisites. Never execute it.
    require(parse(raw_plan) == build_plan(raw_receipt, head, assets)
            and raw_plan == canonical(build_plan(raw_receipt, head, assets)), "R78_PLAN_DRIFT")


def native(head):
    import frfinance_m18_15_f3b3a_catalog_capture as cap
    cap.preflight(head)
    root = Path.cwd()
    git = str(Path(os.environ["PREFIX"]) / "bin/git")
    env = {"PATH": str(Path(git).parent), "HOME": str(Path.home()),
           "LC_ALL": "C", "GIT_OPTIONAL_LOCKS": "0"}
    def git_read(*args):
        return subprocess.check_output([git, "-C", str(root), *args],
                                       env=env, stderr=subprocess.DEVNULL, timeout=30)
    subprocess.check_call([git, "-C", str(root), "merge-base", "--is-ancestor",
                           R77_HEAD, head], env=env, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL, timeout=30)
    def tracked(rel):
        p = root / rel
        raw = git_read("show", head + ":" + rel)
        require(p.resolve(strict=True) == p and p.is_file()
                and p.read_bytes() == raw, "R78_LOCAL_DRIFT")
        return raw
    tracked("backend/scripts/frfinance_m18_15_f3b4_r78_deploy_review.py")
    assets = {p: tracked(p) for p in (*TEMPLATE_PINS, R77_EXECUTOR)}
    print("Cole apenas o JSON canonico do recibo R77, sem prefixo R77_RECEIPT=:", flush=True)
    raw = sys.stdin.buffer.readline(LIMIT + 2)
    require(raw.endswith(b"\n") and len(raw) <= LIMIT + 1, "R78_INPUT_SIZE")
    raw = raw[:-1]
    plan = canonical(build_plan(raw, head, assets))
    verify_plan(plan, raw, head, assets)
    cap.preflight(head)
    require(all(tracked(p) == v for p, v in assets.items()), "R78_LOCAL_DRIFT")
    print("R78_PLAN=" + plan.decode("ascii"))
    print("R78_PLAN_SHA256=" + sha(plan))
    print("R78_PLAN_ONLY=PASS\nR78_SSH=NOT_DISPATCHED\nR78_DEPLOYMENT=NOT_AUTHORIZED\nR78_DATABASE_AUTHORITY=TERMUX_UNCHANGED\nR78_PRODUCTION=BLOCKED")


if __name__ == "__main__":
    try:
        require(len(sys.argv) == 3 and sys.argv[1] == "--native", "R78_MODE")
        native(sys.argv[2])
    except Blocked as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
    except Exception:
        print("R78_NATIVE_BLOCKED", file=sys.stderr)
        sys.exit(1)
