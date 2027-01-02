#!/usr/bin/env python3
"""Print exact AT catalog or validate a bounded redacted candidate via stdin."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
from app.m42100_homologation_evidence import scenario_catalog, validate_candidate

def unique_pairs(pairs):
    result = {}
    for k, v in pairs:
        if k in result:
            raise ValueError("DUPLICATE_JSON_KEY")
        result[k] = v
    return result

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("catalog", "candidate"))
    parser.add_argument("--expected-sha")
    parser.add_argument("--expected-apk-sha256")
    parser.add_argument("--expected-version", type=int)
    args = parser.parse_args()
    try:
        if args.mode == "catalog":
            value = scenario_catalog()
        else:
            raw = sys.stdin.buffer.read(131073)
            if len(raw) > 131072:
                raise ValueError("INPUT_TOO_LARGE")
            payload = json.loads(raw, object_pairs_hook=unique_pairs)
            value = validate_candidate(payload, args.expected_sha,
                                       args.expected_apk_sha256, args.expected_version)
        print(json.dumps(value, ensure_ascii=False, sort_keys=True))
        return 0
    except (ValueError, OSError, KeyError, TypeError, IndexError, RecursionError):
        print("M42100_STATUS=BLOCKED_INVALID_OR_UNBOUND_EVIDENCE", file=sys.stderr)
        print("M42100_PRODUCTION=BLOCKED", file=sys.stderr)
        return 2

if __name__ == "__main__":
    raise SystemExit(main())
