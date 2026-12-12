"""Build the M42820 original-schema REVIEW DRAFT from the pinned V2.3 SQL.

No database client, connection, migration runner or output file. The returned
SQL is deliberately non-applicable: unconditional exception before any DDL,
ROLLBACK instead of COMMIT, no new EXECUTE grants. Never use psql on this
draft. Review of original catalog, ownership/RLS, writers and recovery must
precede creation of a separately authorized local migration.
"""
from hashlib import sha1, sha256
from pathlib import Path
import re
import json

ROOT = Path(__file__).resolve().parents[2]
SOURCE = "backend/tests/sql/m41320_v23_candidate_ci_only.sql"
BLOB = "243d7fd1ae841f85f9531118855741956151ad75"
CI_HEADER = "-- M41320 candidate: existing canonical schema, disposable PG18 CI ONLY.\nBEGIN;\nDO $$ BEGIN\n IF current_database()<>'frcaixinha_ci' OR session_user<>'postgres' OR current_user<>'postgres'\n OR inet_server_port()<>5432 OR current_setting('server_version_num')::int NOT BETWEEN 180000 AND 189999\n OR current_setting('frfinance.m41320_ci',true) IS DISTINCT FROM 'DISPOSABLE_ONLY'\n THEN RAISE EXCEPTION 'M41320_DISPOSABLE_ONLY'; END IF;\nEND $$;\n"
CI_GRANTS_START = "GRANT EXECUTE ON FUNCTION public.fr_v23_cycle("
ANNUAL_DDL = "ALTER TABLE public.platform_license_price_versions ALTER COLUMN annual_price DROP EXPRESSION IF EXISTS;\nALTER TABLE public.platform_license_price_versions ALTER COLUMN annual_price SET NOT NULL;\nALTER TABLE public.platform_license_price_versions ADD CHECK(annual_price>0);\n"
ORIGINAL_REVIEW_HEADER = """-- M42820: REVIEW DRAFT, NOT AN APPROVED MIGRATION.
-- Never apply. Source algorithms are retained; ACL and catalog require review.
BEGIN;
DO $m42820$
BEGIN
 IF current_database() <> 'frcaixinha_aistudio_dev'
 OR current_user <> 'frc_ai_owner' OR session_user <> 'frc_ai_owner'
 OR inet_server_addr() IS DISTINCT FROM inet '127.0.0.1'
 OR inet_server_port() IS DISTINCT FROM 5433
 OR current_setting('server_version_num')::int NOT BETWEEN 180000 AND 189999
 OR current_setting('data_directory') <> '/data/data/com.termux/files/usr/var/lib/frcaixinha_aistudio_pg18'
 THEN RAISE EXCEPTION 'M42820_WRONG_ORIGINAL_IDENTITY'; END IF;
 RAISE EXCEPTION 'M42820_REVIEW_ONLY_NOT_AUTHORIZED';
END $m42820$;
"""
ANNUAL_PRECONDITION = """-- SQL112 is a separately reviewed historical migration, never replay it here.
DO $m42820_annual$
BEGIN
 IF NOT EXISTS (
 SELECT 1 FROM pg_catalog.pg_attribute
 WHERE attrelid=pg_catalog.to_regclass('public.platform_license_price_versions')
 AND attname='annual_price' AND attgenerated='' AND attnotnull AND NOT attisdropped
 ) OR NOT EXISTS (
 SELECT 1 FROM pg_catalog.pg_constraint
 WHERE conrelid=pg_catalog.to_regclass('public.platform_license_price_versions')
 AND conname='platform_license_annual_price_positive' AND contype='c' AND convalidated
 ) THEN RAISE EXCEPTION 'M42820_SQL112_CATALOG_REVIEW_REQUIRED'; END IF;
END $m42820_annual$;
"""


class DraftDenied(ValueError):
    pass


def blob(raw):
    return sha1(b"blob " + str(len(raw)).encode("ascii") + b"\0" + raw).hexdigest()


def build_draft(raw):
    if type(raw) is not bytes or blob(raw) != BLOB:
        raise DraftDenied("M42820_PINNED_SQL_CHANGED")
    source = raw.decode("utf-8")
    if not source.startswith(CI_HEADER) or not source.endswith("COMMIT;\n"):
        raise DraftDenied("M42820_SOURCE_ENVELOPE")
    body = source[len(CI_HEADER):-len("COMMIT;\n")]
    if body.count(ANNUAL_DDL) != 1 or body.count(CI_GRANTS_START) != 1:
        raise DraftDenied("M42820_REVIEW_ANCHORS")
    body = body.replace(ANNUAL_DDL, ANNUAL_PRECONDITION)
    start = body.index(CI_GRANTS_START)
    end = body.index(" TO frcaixinha_pg18_app;", start) + len(" TO frcaixinha_pg18_app;")
    body = body[:start] + "-- Runtime EXECUTE grants deferred to independent custody/ACL review." + body[end:]
    # All remaining CI-role occurrences are in REVOKE lists. Keep the
    # existing group-role revocations; also revoke local login roles.
    body = re.sub(r",\s*frcaixinha_pg18_app(?:,frcaixinha_pg18_auth,frcaixinha_pg18_verifier)?", "", body)
    body = body.replace("frcaixinha_verifier_role", "frcaixinha_verifier_role,frc_ai_app,frc_ai_auth,frc_ai_verifier")
    if "frcaixinha_pg18_" in body or re.search(r"(?im)^\s*GRANT\b", body):
        raise DraftDenied("M42820_UNREVIEWED_PRIVILEGES")
    result = ORIGINAL_REVIEW_HEADER + body + "ROLLBACK;\n"
    # This is source review only. Do not remove the hard stop or interpret
    # the draft hash as approval of owner semantics, RLS or legacy writers.
    return result


def report(raw):
    candidate = build_draft(raw)
    return {
        "source_blob": BLOB,
        "source_sha256": sha256(raw).hexdigest(),
        "review_draft_sha256": sha256(candidate.encode("utf-8")).hexdigest(),
        "tables": len(re.findall(r"(?m)^CREATE TABLE public\.fr_v23_", candidate)),
        "functions": len(re.findall(r"(?m)^CREATE FUNCTION public\.fr_v23_", candidate)),
        "runtime_execute_grants": 0,
        "original_database_accessed": False,
        "migration_authorized": False,
        "production": "BLOCKED",
        "status": "REVIEW_DRAFT_NOT_APPLICABLE",
    }


if __name__ == "__main__":
    print(json.dumps(report((ROOT / SOURCE).read_bytes()), sort_keys=True))
