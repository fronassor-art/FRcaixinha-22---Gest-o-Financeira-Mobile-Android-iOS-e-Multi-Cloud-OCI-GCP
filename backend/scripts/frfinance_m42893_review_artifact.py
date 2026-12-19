#!/usr/bin/env python3
"""M42893: publish the exact private-install SQL as a CI review-only artifact.

This script has no database client and never executes SQL. The emitted SQL
begins with the M42891 authorization hard stop and ends in ROLLBACK.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import sys

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "backend/scripts/frfinance_m42891_private_install_bundle.py"
OUT_NAME = "frfinance_m42893_review_only.sql"
EXPECTED_REVIEW_SHA256 = "9616e5b7f6f9520e72e4ba8c232b3e33ced51993fdfa775bf47f2fe0c8cd42c1"
HEADER = "-- M42891 review only; original authorization not issued.\n"
GUARD = "DO $$ BEGIN RAISE EXCEPTION 'M42891_REVIEW_ONLY_NOT_AUTHORIZED'; END $$;"


def validate_review_sql(sql: str) -> tuple[str, int]:
    if not sql.startswith(HEADER + "BEGIN;\n" + GUARD + "\n"):
        raise ValueError("M42893_MISSING_UNCONDITIONAL_AUTHORIZATION_HARD_STOP")
    if not sql.endswith("ROLLBACK;\n"):
        raise ValueError("M42893_MISSING_FINAL_ROLLBACK")
    if re.search(r"(?im)^\s*COMMIT\s*;", sql):
        raise ValueError("M42893_COMMIT_FORBIDDEN")
    if re.search(r"(?im)^\s*(DROP|TRUNCATE)\b", sql):
        raise ValueError("M42893_DESTRUCTIVE_DDL_FORBIDDEN")
    counts = {
        "functions": len(re.findall(r"(?m)^CREATE FUNCTION public\.", sql)),
        "owners": len(re.findall(r"(?m)^ALTER FUNCTION public\..* OWNER TO frc_ai_v23_owner;$", sql)),
        "dependency_triggers": len(re.findall(r"(?m)^CREATE TRIGGER ", sql)),
        "roles": len(re.findall(r"(?m)^CREATE ROLE frc_ai_v23_owner ", sql)),
    }
    if counts != {"functions": 45, "owners": 41, "dependency_triggers": 9, "roles": 1}:
        raise ValueError("M42893_REVIEW_INVENTORY_MISMATCH")
    if re.search(r"(?im)^\s*GRANT\b.*\bTO\s+(frcaixinha_pg18_app|frcaixinha_pg18_v23_private_ci)\b", sql):
        raise ValueError("M42893_RUNTIME_GRANT_FORBIDDEN")
    return hashlib.sha256(sql.encode("utf-8")).hexdigest(), len(sql.encode("utf-8"))


def render_review_sql() -> str:
    if os.environ.get("GITHUB_ACTIONS") != "true":
        raise RuntimeError("M42893_CI_ONLY")
    if os.environ.get("FRCAIXINHA_CI_ISOLATED") != "1":
        raise RuntimeError("M42893_ISOLATED_CI_MARKER_REQUIRED")
    module = runpy.run_path(str(SOURCE))
    raw = module["DEP"]["SOURCE"].read_bytes()
    sql = module["review"](raw)
    digest, _ = validate_review_sql(sql)
    if digest != EXPECTED_REVIEW_SHA256:
        raise RuntimeError("M42893_REVIEW_SHA256_DRIFT")
    # Negative guards: removing the leading hard stop or final rollback must fail.
    for candidate in (
        sql.replace(GUARD + "\n", "", 1),
        sql[: -len("ROLLBACK;\n")],
    ):
        try:
            validate_review_sql(candidate)
        except ValueError:
            continue
        raise RuntimeError("M42893_NEGATIVE_GUARD_ACCEPTED")
    return sql


def main() -> int:
    try:
        sql = render_review_sql()
        runner_temp = os.environ.get("RUNNER_TEMP")
        if not runner_temp:
            raise RuntimeError("M42893_RUNNER_TEMP_REQUIRED")
        out_dir = Path(runner_temp)
        if not out_dir.is_absolute() or not out_dir.is_dir() or out_dir.is_symlink():
            raise RuntimeError("M42893_INVALID_RUNNER_TEMP")
        out = out_dir / OUT_NAME
        if out.exists() or out.is_symlink():
            raise RuntimeError("M42893_REFUSE_OVERWRITE")
        out.write_text(sql, encoding="utf-8", newline="\n")
        digest, byte_count = validate_review_sql(sql)
        print(json.dumps({
            "M42893_MODE": "CI_REVIEW_ONLY",
            "M42893_REVIEW_SQL_SHA256": digest,
            "M42893_REVIEW_SQL_BYTES": byte_count,
            "M42893_FUNCTIONS": 45,
            "M42893_PRIVATE_DEFINERS": 41,
            "M42893_DEPENDENCY_TRIGGERS": 9,
            "M42893_RUNTIME_GRANTS": 0,
            "M42893_OPERATIONAL_TRIGGERS": "DEFERRED",
            "M42893_DB_CONNECTIONS": "NONE",
            "M42893_SQL_EXECUTION": "NONE",
            "M42893_GUARD_NEGATIVES": "2_PASS",
            "M42893_PRODUCTION": "BLOCKED",
        }, sort_keys=True))
        return 0
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
        print("M42893_STATUS=BLOCKED_" + str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
