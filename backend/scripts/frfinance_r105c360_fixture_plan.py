"""R105C360: offline review planner; never connects to a database or provisions data."""
import argparse
import hashlib
import json
import re
import sys
import uuid
from pathlib import Path

RELEASE = "R105C360"
HOST = "fr-finance-a1-always-free"
IDS = ("tenant", "admin", "member", "admin_membership", "member_membership",
       "cycle_request", "record_request", "confirm_request", "contest_request",
       "reverse_request")
POLICY = dict(mode="MANUAL", quota_cents=15000, admin_bps=1500, member_bps=8500,
              late_days=90, late_competences=3, quotas=1, receipt_cents=100,
              method="DINHEIRO", real_payments=False)
TABLES = ("tenants", "users", "memberships", "cycles", "quotas", "contributions",
          "fr_v23_policy", "fr_v23_admission", "fr_v23_receipts", "fr_v23_events",
          "ledger_accounts", "ledger_transactions", "ledger_entries",
          "pix_payment_intents")
EXPECTED_EXECUTE = frozenset("""
fr_v23_capital_days_scenario(text,uuid,uuid,uuid,date)
fr_v23_closing_basis(text,uuid,uuid,date)
fr_v23_contribution_position(text,uuid,uuid,uuid,date)
fr_v23_cycle_directory(text,uuid,integer)
fr_v23_cycle_summary(text,uuid,uuid)
fr_v23_dashboard(text,uuid)
fr_v23_exit_position(text,uuid,uuid,uuid)
fr_v23_expense_summary(text,uuid,uuid)
fr_v23_financial_integrity_preview(text,uuid,integer)
fr_v23_form_options(text,uuid,uuid,text,integer)
fr_v23_loan_directory(text,uuid)
fr_v23_member_cycle_preview(text,uuid,integer,uuid)
fr_v23_member_loan_simulation_inputs(text,uuid,uuid)
fr_v23_member_obligations(text,uuid,integer,uuid,uuid)
fr_v23_member_summary(text,uuid,uuid)
fr_v23_own_contracts(text,uuid)
fr_v23_quota_directory(text,uuid)
fr_v23_read_policy(text,uuid,uuid)
fr_v23_receipt(text,uuid,uuid)
fr_v23_reconciliation_position(text,uuid,uuid,uuid)
fr_v23_reserves(text,uuid,uuid)
fr_v23_workspace(text,uuid,uuid,integer)
fr_v23_record(text,uuid,uuid,uuid,bigint,text,date,text,text)
fr_v23_review(text,uuid,uuid,text,uuid,date,text)
""".split())
HEX = re.compile(r"[0-9a-f]{64}\Z")


class Blocked(ValueError):
    pass


def require(condition, label):
    if not condition:
        raise Blocked(label)


def keys(value, expected):
    require(type(value) is dict and set(value) == set(expected), "EXACT_FIELDS")


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True,
                      separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def uuid_value(value, v4=False):
    require(type(value) is str, "UUID_TYPE")
    try:
        parsed = uuid.UUID(value)
    except ValueError:
        raise Blocked("UUID_FORMAT") from None
    require(str(parsed) == value and parsed.int != 0, "UUID_CANONICAL")
    require(not v4 or parsed.version == 4, "CANDIDATE_UUID_V4")
    return value


def calendar(year):
    require(type(year) is int and 2027 <= year <= 2099, "SYNTHETIC_YEAR")
    return dict(start=f"{year}-01-10", first_due=f"{year}-01-10",
                last_due=f"{year}-12-10", closing=f"{year}-12-20")


def proposed(official, year):
    uuid_value(official)
    return validate_draft(dict(release=RELEASE, official=official, year=year,
                               ids={k: str(uuid.uuid4()) for k in IDS},
                               policy=POLICY.copy(), calendar=calendar(year)))


def validate_draft(draft):
    keys(draft, ("release", "official", "year", "ids", "policy", "calendar"))
    require(draft["release"] == RELEASE, "RELEASE")
    official = uuid_value(draft["official"])
    keys(draft["ids"], IDS)
    values = [uuid_value(draft["ids"][k], True) for k in IDS]
    require(official not in values, "OFFICIAL_COLLISION")
    require(len(set(values)) == len(values), "CANDIDATE_COLLISION")
    require(canonical(draft["policy"]) == canonical(POLICY), "POLICY")
    require(draft["calendar"] == calendar(draft["year"]), "CALENDAR")
    return draft


def inventory_sql(draft):
    """Text only, for independent future approval and operator execution."""
    validate_draft(draft)
    official = "'" + draft["official"] + "'::uuid"
    candidate = "'" + draft["ids"]["tenant"] + "'::uuid"
    ids = ",".join("'" + v + "'::uuid" for v in draft["ids"].values())
    collisions = " + ".join(
        f"(SELECT count(*) FROM public.{t} WHERE {col} IN ({ids}))"
        for t, col in (("tenants", "id"), ("users", "id"), ("memberships", "id"),
                       ("cycles", "id"), ("contributions", "id"), ("quotas", "id"),
                       ("fr_v23_policy", "request_id"), ("fr_v23_receipts", "request_id"),
                       ("fr_v23_events", "request_id")))
    fingerprints = []
    for table in TABLES:
        if table == "users":
            source = (f"public.users t WHERE EXISTS (SELECT 1 FROM public.memberships m "
                      f"WHERE m.tenant_id={official} AND m.user_id=t.id) OR EXISTS "
                      f"(SELECT 1 FROM public.tenants ca WHERE ca.id={official} "
                      "AND ca.admin_user_id=t.id)")
        elif table == "fr_v23_admission":
            source = (f"public.{table} t JOIN public.cycles c ON c.id=t.cycle_id "
                      f"WHERE c.tenant_id={official}")
        else:
            column = "id" if table == "tenants" else "tenant_id"
            source = f"public.{table} t WHERE t.{column}={official}"
        fingerprints.append(
            f"'{table}', (SELECT jsonb_build_object('rows',count(*),"
            "'sha256',encode(sha256(convert_to(coalesce("
            "string_agg(h,'' ORDER BY h COLLATE \"C\"),''),'UTF8')),'hex')) "
            "FROM (SELECT encode(sha256(convert_to(to_jsonb(t)::text,'UTF8')),"
            f"'hex') h FROM {source}) q)")
    return (
        "\\set ON_ERROR_STOP on\n"
        "BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;\n"
        "SET LOCAL search_path=pg_catalog,pg_temp;\n"
        "SET LOCAL statement_timeout='60s';\n"
        "SET LOCAL lock_timeout='3s';\n"
        "SET LOCAL timezone='UTC';\n"
        "SET LOCAL DateStyle='ISO,YMD';\n"
        "SELECT 1 / CASE WHEN current_database()='frcaixinha_aistudio_dev' "
        "AND current_user='frc_ai_owner' AND session_user='frc_ai_owner' "
        "AND current_setting('port')='5433' AND inet_server_addr() IS NULL "
        "AND current_setting('transaction_read_only')='on' "
        "AND NOT pg_is_in_recovery() "
        "AND current_setting('server_version_num')::int BETWEEN 180000 AND 189999 "
        "THEN 1 ELSE 0 END AS identity_guard \\gset\n"
        "SELECT jsonb_build_object('identity','PASS',"
        f"'draft_sha256','{digest(draft)}',"
        "'tenant_count',(SELECT count(*) FROM public.tenants),"
        f"'official_count',(SELECT count(*) FROM public.tenants WHERE id={official}),"
        f"'candidate_count',(SELECT count(*) FROM public.tenants WHERE id={candidate}),"
        f"'collisions',({collisions}),"
        "'execute',(SELECT coalesce(jsonb_agg(s ORDER BY s),'[]'::jsonb) FROM "
        "(SELECT p.proname||'('||replace(oidvectortypes(p.proargtypes),' ','')||')' s "
        "FROM pg_proc p WHERE p.pronamespace='public'::regnamespace "
        "AND p.prokind='f' AND starts_with(p.proname::text,'fr_v23_') "
        "AND has_function_privilege('frc_ai_app',p.oid,'EXECUTE')) f),"
        "'official_fingerprints',jsonb_build_object(" + ",".join(fingerprints) + "));\n"
        "ROLLBACK;\n")


def validate_fingerprints(value):
    keys(value, TABLES)
    for item in value.values():
        keys(item, ("rows", "sha256"))
        require(type(item["rows"]) is int and item["rows"] >= 0, "ROW_COUNT")
        require(type(item["sha256"]) is str and HEX.fullmatch(item["sha256"]),
                "FINGERPRINT")
    require(value["tenants"]["rows"] == 1, "OFFICIAL_FINGERPRINT_COUNT")


def review(draft, snapshot):
    validate_draft(draft)
    keys(snapshot, ("identity", "draft_sha256", "tenant_count", "official_count",
                    "candidate_count", "collisions", "execute", "official_fingerprints"))
    require(snapshot["identity"] == "PASS", "DB_IDENTITY")
    require(snapshot["draft_sha256"] == digest(draft), "DRAFT_BINDING")
    for name, expected in (("tenant_count", 1), ("official_count", 1),
                           ("candidate_count", 0), ("collisions", 0)):
        require(type(snapshot[name]) is int and snapshot[name] == expected,
                name.upper())
    signatures = snapshot["execute"]
    require(type(signatures) is list and all(type(x) is str for x in signatures)
            and len(signatures) == 24 and set(signatures) == EXPECTED_EXECUTE,
            "EXECUTE_PROFILE")
    validate_fingerprints(snapshot["official_fingerprints"])
    return dict(release=RELEASE, status="PLAN_REVIEW_READY",
                provisioning="BLOCKED", authorization="NONE",
                draft_sha256=digest(draft), inventory_sha256=digest(snapshot),
                official_fingerprints=snapshot["official_fingerprints"],
                steps=["approve separate lifecycle candidate and backup",
                       "provision synthetic identities and tenant via reviewed product path",
                       "accept policy, open synthetic cycle, admit member via reviewed path",
                       "resolve generated cycle and contribution ids inside synthetic tenant",
                       "verify cross-tenant denial in both directions",
                       "separate authorization for scoped manual permit and financial tests",
                       "revoke permit, retain synthetic audit history, compare official fingerprints"],
                real_payments="OFF", production="BLOCKED")


def compare_official(before, after):
    validate_fingerprints(before)
    validate_fingerprints(after)
    require(before == after, "OFFICIAL_FINGERPRINT_CHANGED")
    return "OFFICIAL_SCOPED_FINGERPRINTS_MATCH"


def no_duplicates(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "DUPLICATE_JSON_KEY")
        result[key] = value
    return result


def read_json(path):
    with Path(path).open("rb") as file:
        data = file.read(262145)
    require(len(data) <= 262144, "INPUT_SIZE")
    return json.loads(data, object_pairs_hook=no_duplicates)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    new = sub.add_parser("new")
    new.add_argument("--official", required=True)
    new.add_argument("--year", type=int, required=True)
    sql = sub.add_parser("inventory-sql")
    sql.add_argument("--draft", required=True)
    check = sub.add_parser("review")
    check.add_argument("--draft", required=True)
    check.add_argument("--inventory", required=True)
    compare = sub.add_parser("compare-official")
    compare.add_argument("--before", required=True)
    compare.add_argument("--after", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "new":
            result = proposed(args.official, args.year)
        elif args.command == "inventory-sql":
            print(inventory_sql(read_json(args.draft)), end="")
            return 0
        elif args.command == "review":
            result = review(read_json(args.draft), read_json(args.inventory))
        else:
            result = compare_official(read_json(args.before), read_json(args.after))
        print(canonical(result))
        return 0
    except (Blocked, ValueError, OSError, TypeError, RecursionError) as exc:
        print("R105C360=BLOCKED:" + (str(exc) if type(exc) is Blocked else
                                    type(exc).__name__), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
