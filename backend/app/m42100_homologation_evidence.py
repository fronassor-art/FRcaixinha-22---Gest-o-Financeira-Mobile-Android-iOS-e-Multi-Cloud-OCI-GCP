"""M42100: offline AT dossier candidate validator; not a release authority.

Binds records to one target, contract and build. No network, DB, artifact
retrieval or signature attestation. Valid syntax is not proof of execution.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from .m39100_full_traceability import ROOT, CHECKPOINT, source, workplan

CONTRACT = "docs/FR_Finance_Contrato_Tecnico_Mestre_V2_3_2026-11-26.md"
SHA = re.compile(r"[0-9a-f]{40}")
DIGEST = re.compile(r"[0-9a-f]{64}")
ROW = re.compile(r"^\| \*\*(AT-\d{2})\*\* \| (.*?) \|(?: (.*?) \|)?$")
PHYSICAL = (
    "UPGRADE_WITHOUT_UNINSTALL", "LOGIN_LOGO_KEYBOARD_LOGOUT",
    "MASTER_ADMIN_MEMBER_ISOLATION", "TWO_TENANT_DENIAL",
    "BIOMETRIC_REENTRY", "AVATAR_OWNER_REMOVE", "SESSION_LOGOUT_REVOCATION",
    "API_ORIGIN_TLS_NEGATIVE", "PUSH_DISABLED_NO_SEND",
)
CONTRACT_REVIEW = frozenset(("AT-05", "AT-13", "AT-35", "AT-44"))
CERT = "ab003bfd9a496e211370ff4dfcc5044ec19e1151b69ad488d7ec1b0f34ce31c7"

class EvidenceBlocked(ValueError):
    """Return fixed error codes only, not user-provided content."""

def require(condition, code):
    if not condition:
        raise EvidenceBlocked("M42100_" + code)

def digest(value, pattern):
    return type(value) is str and pattern.fullmatch(value) is not None and any(c != "0" for c in value)

def exact(obj, keys, code):
    require(type(obj) is dict and set(obj) == set(keys), code)

def scenario_catalog(root=ROOT):
    raw = source(Path(root), CONTRACT)
    lines = raw.decode("utf-8").splitlines()
    found = []
    for index, line in enumerate(lines):
        match = ROW.fullmatch(line)
        if not match:
            continue
        at, scenario, expected = match.groups()
        if expected is None:
            require(index+1 < len(lines), "MISSING_EXPECTED")
            expected = lines[index+1].strip()
            require(not expected.startswith("| **AT-") and not expected.startswith("**"), "MISSING_EXPECTED")
            expected = expected.removeprefix("|").removesuffix("|").strip()
        require(bool(scenario.strip() and expected.strip()), "EMPTY_SCENARIO")
        found.append((at, index+1, scenario, expected))
    require([x[0] for x in found] == [f"AT-{i:02d}" for i in range(1,51)], "AT_INVENTORY_DRIFT")
    tasks = workplan(root)
    grouped = {}
    for task in tasks:
        if task["family"] == "ACCEPTANCE_SCENARIO":
            grouped.setdefault(task["requirement_id"], []).append(task)
    result = []
    for at, line, scenario, expected in found:
        stages = grouped.get(at, [])
        require(len(stages) == 7, "AT_STAGE_DRIFT")
        result.append({"id": at, "check_id": stages[0]["check_id"],
                       "task_ids": [t["task_id"] for t in stages],
                       "source_line": line, "scenario": scenario,
                       "expected": expected,
                       "contract_review_required": at in CONTRACT_REVIEW,
                       "acceptance": "PENDING_INDEPENDENT_EVIDENCE"})
    return {"contract": CONTRACT, "contract_sha256": hashlib.sha256(raw).hexdigest(),
            "scenarios": result, "physical_checks": list(PHYSICAL),
            "production": "BLOCKED"}

def validate_candidate(payload, expected_sha, expected_apk_sha256,
                       expected_version, root=ROOT):
    """Returns candidate counts only. Caller must establish trusted target.

    Hashes are references to privately held, sanitized evidence. This function
    does not read those artifacts, establish actor identity or certify results.
    """
    require(digest(expected_sha, SHA) and digest(expected_apk_sha256, DIGEST)
            and type(expected_version) is int and expected_version > 0, "INVALID_TARGET")
    catalog = scenario_catalog(root)
    exact(payload, ("schema", "context", "observations"), "MANIFEST_FIELDS")
    require(payload["schema"] == "FR_FINANCE_M42100_CANDIDATE_V1", "SCHEMA")
    context = payload["context"]
    exact(context, ("source_sha", "runtime_sha", "apk_sha256", "version_code",
                    "certificate_sha256", "environment", "contract_sha256",
                    "data_class", "real_flags"), "CONTEXT_FIELDS")
    require(context["source_sha"] == expected_sha and
            context["runtime_sha"] == expected_sha and
            context["apk_sha256"] == expected_apk_sha256 and
            type(context["version_code"]) is int and
            context["version_code"] == expected_version and
            context["certificate_sha256"] == CERT and
            context["contract_sha256"] == catalog["contract_sha256"], "TARGET_MISMATCH")
    require(context["environment"] in ("LOCAL_DEBUG", "OCI_STAGING_DEBUG")
            and context["data_class"] == "SYNTHETIC_ONLY", "ENVIRONMENT")
    flags = context["real_flags"]
    exact(flags, ("PIX_REAL", "PAGAMENTOS_REAIS", "ATIVACAO_REAL",
                  "PUSH_REAL", "EMAIL_REAL", "WHATSAPP_REAL", "SMS_REAL"), "FLAG_FIELDS")
    require(all(v == "OFF" for v in flags.values()), "REAL_FLAG")
    observations = payload["observations"]
    valid_ids = {x["id"] for x in catalog["scenarios"]} | set(PHYSICAL)
    require(type(observations) is list and len(observations) <= len(valid_ids), "OBSERVATIONS")
    seen, hashes = set(), set()
    counts = {"PASS_REPORTED": 0, "FAIL_REPORTED": 0, "BLOCKED_REPORTED": 0}
    for row in observations:
        exact(row, ("id", "outcome", "positive_sha256", "negative_sha256"), "OBSERVATION_FIELDS")
        key, outcome = row["id"], row["outcome"]
        require(type(key) is str and key in valid_ids and key not in seen, "OBSERVATION_ID")
        require(type(outcome) is str and outcome in counts, "OUTCOME")
        if outcome == "PASS_REPORTED":
            require(key not in CONTRACT_REVIEW, "CONTRACT_REVIEW_PENDING")
            require(context["environment"] == "OCI_STAGING_DEBUG" or key in PHYSICAL,
                    "LOCAL_NOT_STAGING_AT")
        for field in ("positive_sha256", "negative_sha256"):
            value = row[field]
            if outcome == "BLOCKED_REPORTED" and value is None:
                continue
            require(digest(value, DIGEST) and value not in hashes, "EVIDENCE_DIGEST")
            hashes.add(value)
        seen.add(key)
        counts[outcome] += 1
    return {"mode": "CANDIDATE_STRUCTURE_ONLY", "observations": counts,
            "missing": sorted(valid_ids-seen), "artifact_bytes_verified": False,
            "runtime_attested": False, "independent_acceptances": 0,
            "AT_e2e_verified": 0, "technical_gates_verified": 0,
            "provider_gates_verified": 0, "production": "BLOCKED"}
