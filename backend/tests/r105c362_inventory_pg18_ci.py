"""R105C362: disposable PostgreSQL 18 inventory SQL rehearsal, no Oracle access."""
import json
import os
import re
import subprocess
import uuid

from backend.scripts import frfinance_r105c360_fixture_plan as p

ENV = {
    "GITHUB_ACTIONS": "true", "FRCAIXINHA_CI_ISOLATED": "1",
    "PIX_REAL": "OFF", "PAGAMENTOS_REAIS": "OFF", "ATIVACAO_REAL": "OFF",
}
DB = "frcaixinha_ci"
CI_ROLE = "frcaixinha_pg18_app"


def require(condition, label):
    if not condition:
        raise RuntimeError(label)


def service():
    require(all(os.getenv(k) == v for k, v in ENV.items()), "DISPOSABLE_ONLY")
    cid = os.getenv("R105C362_SERVICE_ID", "")
    require(re.fullmatch("[0-9a-f]{64}", cid) is not None, "SERVICE_ID")
    info = json.loads(subprocess.check_output(["docker", "inspect", cid], text=True))
    require(len(info) == 1 and info[0]["Id"] == cid and
            info[0]["State"]["Running"] and info[0]["Config"]["Image"] == "postgres:18",
            "SERVICE_IDENTITY")
    require(not any(info[0]["NetworkSettings"]["Ports"].values()), "NO_HOST_PORT")
    require(all(m["Type"] == "volume" for m in info[0]["Mounts"]), "NO_HOST_BIND")
    require("POSTGRES_DB=frcaixinha_ci" in info[0]["Config"]["Env"], "SERVICE_DATABASE")
    return cid


def sql(cid, source, failure=None):
    # Fixed disposable service and local Unix socket, never an external DSN.
    result = subprocess.run(
        ["docker", "exec", "-i", cid, "psql", "-X", "-qAt", "-w",
         "-h", "/var/run/postgresql", "-p", "5432", "-U", "postgres",
         "-d", DB, "-v", "ON_ERROR_STOP=1"],
        input=source, text=True, capture_output=True, timeout=90,
    )
    if failure is not None:
        require(result.returncode != 0 and failure in result.stderr and
                not result.stdout.strip(), "EXPECTED_FAILURE")
        return
    if result.returncode:
        # Fixture is entirely synthetic; bounded error is needed for CI debugging.
        raise RuntimeError("CI_SQL_FAILED:" + result.stderr[:1000])
    return result.stdout.strip()


def uid():
    return str(uuid.uuid4())


def quote(value):
    return "'" + p.uuid_value(value) + "'::uuid"


def ci_envelope(draft):
    """Only fixed CI identity substitutions, never change shipped production SQL."""
    source = p.inventory_sql(draft)
    substitutions = (
        ("current_database()='frcaixinha_aistudio_dev'", "current_database()='frcaixinha_ci'"),
        ("current_user='frc_ai_owner' AND session_user='frc_ai_owner'",
         "current_user='postgres' AND session_user='postgres'"),
        ("current_setting('port')='5433'", "current_setting('port')='5432'"),
        ("has_function_privilege('frc_ai_app',", "has_function_privilege('frcaixinha_pg18_app',"),
    )
    for old, new in substitutions:
        require(source.count(old) == 1, "EXACT_CI_SUBSTITUTION")
        source = source.replace(old, new, 1)
    require("frcaixinha_aistudio_dev" not in source and "frc_ai_owner" not in source
            and "frc_ai_app" not in source, "NO_ORACLE_IDENTITY")
    return source


def blocked(draft, snapshot, expected):
    try:
        p.review(draft, snapshot)
    except p.Blocked as exc:
        require(str(exc) == expected, "UNEXPECTED_BLOCK_REASON")
    else:
        raise RuntimeError("REVIEW_NOT_BLOCKED")


def main():
    cid = service()
    identity = sql(cid, """SELECT current_database()='frcaixinha_ci'
        AND current_user='postgres' AND session_user='postgres'
        AND inet_server_addr() IS NULL AND current_setting('port')='5432'
        AND current_setting('server_version_num')::int BETWEEN 180000 AND 189999
        AND NOT pg_is_in_recovery();""")
    require(identity == "t", "PG18_IDENTITY")
    require(sql(cid, "SELECT count(*) FROM pg_tables WHERE schemaname='public';") == "0",
            "EMPTY_DISPOSABLE_SCHEMA")
    official, admin, member, cycle = uid(), uid(), uid(), uid()
    draft = p.proposed(official, 2027)
    # Production SQL must reject this database. No shadow of the Oracle identity.
    sql(cid, p.inventory_sql(draft), failure="division by zero")
    print("R105C362_PRODUCTION_GUARD_DENIES_CI=PASS")
    # Minimal schema-shaped fixtures, not copies of authoritative records.
    ddl = [
        "CREATE ROLE frcaixinha_pg18_app NOLOGIN NOSUPERUSER NOBYPASSRLS;",
        "CREATE TABLE public.tenants(id uuid PRIMARY KEY, admin_user_id uuid NOT NULL, note text);",
        "CREATE TABLE public.users(id uuid PRIMARY KEY, note text);",
        "CREATE TABLE public.memberships(id uuid PRIMARY KEY, tenant_id uuid, user_id uuid, note text);",
        "CREATE TABLE public.fr_v23_admission(cycle_id uuid, membership_id uuid, note text);",
    ]
    for table in p.TABLES:
        if table in ("tenants", "users", "memberships", "fr_v23_admission"):
            continue
        extra = ", request_id uuid" if table in ("fr_v23_policy", "fr_v23_receipts", "fr_v23_events") else ""
        ddl.append(f"CREATE TABLE public.{table}(id uuid PRIMARY KEY, tenant_id uuid, note text{extra});")
    for sig in sorted(p.EXPECTED_EXECUTE):
        require(re.fullmatch(r"fr_v23_[a-z_]+\([a-z,]+\)", sig) is not None,
                "SIGNATURE")
        ddl.extend([f"CREATE FUNCTION public.{sig} RETURNS integer LANGUAGE sql AS 'SELECT 1';",
                    f"REVOKE ALL ON FUNCTION public.{sig} FROM PUBLIC;",
                    f"GRANT EXECUTE ON FUNCTION public.{sig} TO {CI_ROLE};"])
    sql(cid, "BEGIN;\n" + "\n".join(ddl) + "\nCOMMIT;")
    inserts = [
        f"INSERT INTO public.tenants VALUES ({quote(official)},{quote(admin)},'CI_OFFICIAL');",
        f"INSERT INTO public.users VALUES ({quote(admin)},'CI_ADMIN'),({quote(member)},'CI_MEMBER');",
        f"INSERT INTO public.memberships VALUES ({quote(uid())},{quote(official)},{quote(member)},'CI_LINK');",
        f"INSERT INTO public.fr_v23_admission VALUES ({quote(cycle)},{quote(uid())},'CI_ADMISSION');",
    ]
    for table in p.TABLES:
        if table in ("tenants", "users", "memberships", "fr_v23_admission"):
            continue
        extra = "," + quote(uid()) if table in ("fr_v23_policy", "fr_v23_receipts", "fr_v23_events") else ""
        inserts.append(f"INSERT INTO public.{table} VALUES ({quote(cycle if table == 'cycles' else uid())},"
                       f"{quote(official)},'CI_ROW'{extra});")
    sql(cid, "BEGIN;\n" + "\n".join(inserts) + "\nCOMMIT;")

    def snapshot(plan=draft):
        return json.loads(sql(cid, ci_envelope(plan)))

    before = snapshot()
    require(before == snapshot(), "READ_REPEATABILITY")
    require(all(v["rows"] > 0 for v in before["official_fingerprints"].values()),
            "ALL_TABLES_EXERCISED")
    require(before["official_fingerprints"]["users"]["rows"] == 2, "ADMIN_MEMBER_SCOPE")
    require(p.review(draft, before)["provisioning"] == "BLOCKED", "REVIEW_ONLY")
    print("R105C362_14_TABLES_AND_24_EXECUTE=PASS")
    # Same read-only transaction cannot accept even a synthetic mutation.
    sql(cid, "BEGIN READ ONLY;\nUPDATE public.tenants SET note='DENIED';\nROLLBACK;",
        failure="read-only transaction")
    require(snapshot() == before, "READ_ONLY_PRESERVED")
    print("R105C362_READ_ONLY_PRESERVATION=PASS")

    # Create a collision outside the official membership scope; original hashes unchanged.
    colliding = draft["ids"]["member"]
    sql(cid, f"INSERT INTO public.users VALUES ({quote(colliding)},'CI_COLLISION');")
    collision = snapshot()
    require(collision["collisions"] == 1, "COLLISION_COUNT")
    blocked(draft, collision, "COLLISIONS")
    p.compare_official(before["official_fingerprints"], collision["official_fingerprints"])
    sql(cid, f"DELETE FROM public.users WHERE id={quote(colliding)};")

    # A second tenant (including exact proposed ID) must deny the initial review.
    second = draft["ids"]["tenant"]
    sql(cid, f"INSERT INTO public.tenants VALUES ({quote(second)},{quote(admin)},'CI_OTHER');")
    other = snapshot()
    require(other["candidate_count"] == 1 and other["tenant_count"] == 2, "TENANT_COUNTS")
    blocked(draft, other, "TENANT_COUNT")
    p.compare_official(before["official_fingerprints"], other["official_fingerprints"])
    sql(cid, f"DELETE FROM public.tenants WHERE id={quote(second)};")
    print("R105C362_COLLISION_AND_TENANT_ISOLATION=PASS")

    sig = sorted(p.EXPECTED_EXECUTE)[0]
    sql(cid, f"REVOKE EXECUTE ON FUNCTION public.{sig} FROM {CI_ROLE};")
    blocked(draft, snapshot(), "EXECUTE_PROFILE")
    sql(cid, f"CREATE FUNCTION public.fr_v23_unexpected() RETURNS integer LANGUAGE sql AS 'SELECT 1';"
             "REVOKE ALL ON FUNCTION public.fr_v23_unexpected() FROM PUBLIC;"
             f"GRANT EXECUTE ON FUNCTION public.fr_v23_unexpected() TO {CI_ROLE};")
    drift = snapshot()
    require(len(drift["execute"]) == 24, "DRIFT_SAME_COUNT")
    blocked(draft, drift, "EXECUTE_PROFILE")
    sql(cid, f"DROP FUNCTION public.fr_v23_unexpected();"
             f"GRANT EXECUTE ON FUNCTION public.{sig} TO {CI_ROLE};")
    print("R105C362_EXECUTE_DRIFT_DENIED=PASS")

    # Controlled changes to synthetic official rows prove hash sensitivity in every table.
    for table in p.TABLES:
        sql(cid, f"UPDATE public.{table} SET note='CI_CHANGED';")
        modified = snapshot()
        try:
            p.compare_official(before["official_fingerprints"], modified["official_fingerprints"])
        except p.Blocked as exc:
            require(str(exc) == "OFFICIAL_FINGERPRINT_CHANGED", "COMPARE_REASON")
        else:
            raise RuntimeError("CHANGE_NOT_DETECTED:" + table)
        require(modified["official_fingerprints"][table] !=
                before["official_fingerprints"][table], "TABLE_HASH_SENSITIVITY")
        old_note = {"tenants":"CI_OFFICIAL","memberships":"CI_LINK",
                    "fr_v23_admission":"CI_ADMISSION"}.get(table, "CI_ROW")
        if table == "users":
            sql(cid, f"UPDATE public.users SET note=CASE WHEN id={quote(admin)} THEN 'CI_ADMIN' ELSE 'CI_MEMBER' END;")
        else:
            sql(cid, f"UPDATE public.{table} SET note='{old_note}';")
        require(snapshot() == before, "EXACT_FIXTURE_RESTORE:" + table)
    print("R105C362_14_HASH_DRIFT_AND_RESTORE=PASS")
    require(snapshot() == before, "FINAL_FIXTURE_INTEGRITY")
    print("R105C362=PG18_DISPOSABLE_REHEARSAL_PASS")


if __name__ == "__main__":
    main()
