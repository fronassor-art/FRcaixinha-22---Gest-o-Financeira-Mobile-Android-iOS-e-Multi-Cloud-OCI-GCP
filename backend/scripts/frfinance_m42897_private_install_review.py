#!/usr/bin/env python3
"""Exact private-install review envelope; never connects to a database.

No executable original migration is emitted. CI rehearses the same composed
body using the existing disposable database and always rolls back.
"""
import argparse
import hashlib
import ipaddress
import json
import re
import runpy
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FENCE = runpy.run_path(str(ROOT / "backend/scripts/frfinance_m42896_private_catalog_fence.py"))
PRIVATE = FENCE["PRIVATE"]
DEP = PRIVATE["DEP"]
HEADER = "-- M42897 private installation REVIEW ONLY; not authorized.\n"
GUARD = "DO $$ BEGIN RAISE EXCEPTION 'M42897_REVIEW_ONLY_NOT_AUTHORIZED'; END $$;\n"


def compose(raw, *, ci, ci_address=None):
    roles = DEP["CI_ROLES"] if ci else DEP["LOCAL_ROLES"]
    owner = PRIVATE["CI_OWNER"] if ci else PRIVATE["LOCAL_OWNER"]
    database, port = ("frcaixinha_ci", 5432) if ci else ("frcaixinha_aistudio_dev", 5433)
    if ci:
        # CI caller has already attested the Docker service via M42856.
        # Pin the SQL identity to that exact address, not a subnet.
        if not isinstance(ci_address, str):
            raise ValueError("M42898_CI_ADDRESS_REQUIRED")
        address = ipaddress.ip_address(ci_address)
        if address.is_unspecified or address.is_multicast or address.is_loopback:
            raise ValueError("M42898_CI_ADDRESS_INVALID")
        network_check = f"inet_server_addr() IS DISTINCT FROM '{address}'::inet"
    else:
        if ci_address is not None:
            raise ValueError("M42898_LOCAL_ADDRESS_OVERRIDE")
        network_check = "(inet_server_addr() IS NOT NULL AND inet_server_addr() NOT IN ('127.0.0.1'::inet,'::1'::inet))"
    body, verify = PRIVATE["build"](raw, roles, owner)
    names = sorted(re.findall(r"(?m)^CREATE TABLE public\.(fr_v23_\w+)\s*\(", raw.decode()))
    affected = sorted(set(names) | set(DEP["VERSION_TABLES"]) |
                      {"ledger_accounts", "ledger_transactions", "cycles"})
    if len(affected) != 30:
        raise ValueError("M42897_LOCK_INVENTORY")
    identity = f"""DO $m42897$
BEGIN
 IF current_database()<>'{database}'
 OR current_setting('server_version_num')::integer NOT BETWEEN 180000 AND 189999
 OR current_setting('port')::integer<>{port}
 OR NOT EXISTS(SELECT 1 FROM pg_roles WHERE rolname=current_user AND rolsuper)
 OR current_user<>session_user
 OR {network_check}
 THEN RAISE EXCEPTION 'M42897_DATABASE_IDENTITY'; END IF;
END $m42897$;
"""
    # DDL touches nine legacy relations; lock the whole checked envelope in
    # deterministic order before catalog checks to exclude concurrent table DDL.
    # Role and function administration still require an exclusive change window.
    ddl_tables = set(DEP["VERSION_TABLES"]) | {"ledger_accounts", "ledger_transactions"}
    locks = "".join("LOCK TABLE public." + name + " IN " +
                    ("ACCESS EXCLUSIVE" if name in ddl_tables else "SHARE ROW EXCLUSIVE") +
                    " MODE;\n" for name in affected)
    return ("SET LOCAL search_path=pg_catalog,pg_temp;\n"
            "SET LOCAL lock_timeout='5s';\nSET LOCAL statement_timeout='120s';\n"
            + identity + locks
            + FENCE["catalog_fence"](raw, roles, owner, installed=False)
            + body + verify + FENCE["catalog_fence"](raw, roles, owner, installed=True))


def review(raw):
    return HEADER + "BEGIN;\n" + GUARD + compose(raw, ci=False) + "ROLLBACK;\n"


def validate(raw, sql):
    expected = review(raw)
    if type(sql) is not str or sql != expected:
        raise ValueError("M42897_EXACT_REVIEW_MISMATCH")
    if not sql.startswith(HEADER + "BEGIN;\n" + GUARD) or not sql.endswith("ROLLBACK;\n"):
        raise ValueError("M42897_REVIEW_BOUNDARY")
    if re.search(r"(?im)^\s*(COMMIT|DROP|TRUNCATE)\b", sql):
        raise ValueError("M42897_DESTRUCTIVE_OR_COMMIT")
    counts = (len(re.findall(r"(?m)^CREATE FUNCTION public\.", sql)),
              len(re.findall(r"(?m)^ALTER FUNCTION public\..* OWNER TO frc_ai_v23_owner;$", sql)),
              len(re.findall(r"(?m)^CREATE TRIGGER ", sql)),
              len(re.findall(r"(?m)^LOCK TABLE public\.", sql)))
    if counts != (45, 41, 9, 30):
        raise ValueError("M42897_INVENTORY")
    data = sql.encode("utf-8")
    return {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data),
            "functions": 45, "private_definers": 41, "dependency_triggers": 9,
            "locked_relations": 30, "legacy_rewrite_candidates": 7,
            "runtime_grants": 0, "database_accessed": False,
            "migration_authorized": False, "production": "BLOCKED"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="New review-only SQL file; never overwrite")
    args = parser.parse_args()
    raw = DEP["SOURCE"].read_bytes()
    sql = review(raw)
    manifest = validate(raw, sql)
    if args.output is not None:
        # Exclusive creation prevents replacement, including symlink targets.
        if args.output.suffix != ".sql":
            raise ValueError("M42897_SQL_SUFFIX")
        with args.output.open("x", encoding="utf-8", newline="\n") as handle:
            handle.write(sql)
        manifest["review_file"] = args.output.name
    print(json.dumps(manifest, sort_keys=True))


if __name__ == "__main__":
    main()
