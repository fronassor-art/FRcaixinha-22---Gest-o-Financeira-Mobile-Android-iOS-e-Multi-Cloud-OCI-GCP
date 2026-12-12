#!/usr/bin/env bash
# Disposable GitHub runner only. No Oracle mode or real environment.
set -euo pipefail
test "${GITHUB_ACTIONS:-}" = true
test "$(id -u)" != 0
D="$(mktemp -d /tmp/frfinance-f2b-integrated-ci-XXXXXXXX)"
BASELINE=""
ORIGINAL="$D/original"
CID=""
VOLUMES=""
# Genuine offline PG18 fixture, never the Oracle cluster.
original_manifest() {
    sudo /usr/bin/python3 -B -c '
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from frfinance_m18_15_f2b_readonly_supervisor import manifest
print(manifest(Path(sys.argv[2])))
' "$PWD/backend/scripts" "$ORIGINAL"
}
cleanup() {
    rc=$?
    trap - EXIT
    if [ -n "$CID" ]; then
        docker stop -t 15 "$CID" >/dev/null || rc=1
        docker rm -v "$CID" >/dev/null || rc=1
        if docker inspect "$CID" >/dev/null 2>&1; then rc=1; fi
        for vol in $VOLUMES; do
            if docker volume inspect "$vol" >/dev/null 2>&1; then rc=1; fi
        done
    fi
    if [ -n "$BASELINE" ]; then
        if [ "$(original_manifest)" != "$BASELINE" ]; then
            echo F2B_INTEGRATED_ORIGINAL_DRIFT=BLOCKED
            rc=1
        else
            echo F2B_INTEGRATED_ORIGINAL_MANIFEST_AFTER_STOP=PASS
        fi
    fi
    # Only the mktemp-owned CI fixture requires sudo for removal.
    case "$D" in /tmp/frfinance-f2b-integrated-ci-????????) ;;
        *) echo F2B_CI_CLEANUP_SCOPE=BLOCKED; exit 1 ;;
    esac
    if findmnt -rn --mountpoint "$ORIGINAL" >/dev/null; then
        echo F2B_INTEGRATED_HOST_MOUNT_LEAK=BLOCKED
        exit 1
    fi
    sudo rm -rf --one-file-system -- "$D" || rc=1
    if [ "$rc" = 0 ]; then echo F2B_CI_CONTAINER_CLEANUP=PASS; fi
    exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
docker pull postgres:18 >/dev/null
mkdir -m 0700 "$ORIGINAL"
# Synthetic offline fixture, initialised only in the disposable runner.
# The container exits before the candidate starts; original never starts.
docker run --rm --network none --mount "type=bind,src=$ORIGINAL,dst=/f2b-original" \
    --entrypoint bash postgres:18 -ec '
    chown postgres:postgres /f2b-original
    gosu postgres initdb -D /f2b-original --data-checksums --no-locale >/dev/null
    test ! -e /f2b-original/postmaster.pid
'
BASELINE="$(original_manifest)"
test -n "$BASELINE"
echo F2B_INTEGRATED_OFFLINE_PG18_FIXTURE=PASS
# No published ports or network interfaces except lo. Certificate and HBA
# are synthetic and created only inside the disposable container.
CID="$(docker run -d --network none --mount "type=bind,src=$ORIGINAL,dst=/f2b-original,readonly" \
    -e POSTGRES_PASSWORD=ci-bootstrap-not-secret \
    -e POSTGRES_DB=frfinance_f2b_ci --entrypoint bash postgres:18 -ec '
    mkdir /tmp/f2b-tls
    openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=127.0.0.1 \
      -addext subjectAltName=IP:127.0.0.1 -keyout /tmp/f2b-tls/server.key \
      -out /tmp/f2b-tls/server.crt >/dev/null 2>&1
    chown -R postgres:postgres /tmp/f2b-tls
    chmod 600 /tmp/f2b-tls/server.key
    exec docker-entrypoint.sh postgres -c listen_addresses=127.0.0.1 -c port=5433 \
      -c ssl=on -c ssl_cert_file=/tmp/f2b-tls/server.crt -c ssl_key_file=/tmp/f2b-tls/server.key
')"
VOLUMES="$(docker inspect -f '{{range .Mounts}}{{if eq .Type "volume"}}{{println .Name}}{{end}}{{end}}' "$CID")"
test "$(docker inspect -f '{{.HostConfig.NetworkMode}}' "$CID")" = none
test "$(docker inspect -f '{{.HostConfig.Privileged}}' "$CID")" = false
test "$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/f2b-original"}}{{.RW}}{{end}}{{end}}' "$CID")" = false
test "$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/f2b-original"}}{{.Source}}{{end}}{{end}}' "$CID")" = "$ORIGINAL"
prove_original() {
    # The actual PG service account must receive EROFS, not mere EACCES.
    docker exec -u postgres "$CID" bash -ec '
        export LC_ALL=C
        test ! -e /f2b-original/postmaster.pid
        pg_controldata /f2b-original | grep -Eq "^Database cluster state:[[:space:]]+shut down$"
        pg_checksums --check -D /f2b-original >/dev/null
        for path in /f2b-original/PG_VERSION /f2b-original/f2b-forbidden; do
            if msg=$(touch "$path" 2>&1); then exit 1; fi
            case "$msg" in *"Read-only file system"*) ;; *) exit 1 ;; esac
        done
        test ! -e /f2b-original/f2b-forbidden
    '
}
for i in $(seq 1 60); do
    if docker exec "$CID" pg_isready -h 127.0.0.1 -p 5433 -U postgres -d frfinance_f2b_ci >/dev/null 2>&1; then break; fi
    sleep 1
done
docker exec "$CID" pg_isready -h 127.0.0.1 -p 5433 -U postgres -d frfinance_f2b_ci >/dev/null
docker exec -i -u postgres "$CID" psql -X -v ON_ERROR_STOP=1 -p 5433 -d frfinance_f2b_ci <<'SQL'
CREATE ROLE frc_ai_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD 'ci-only-password-0-not-secret';
CREATE ROLE frc_ai_auth LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD 'ci-only-password-1-not-secret';
CREATE ROLE frc_ai_verifier LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD 'ci-only-password-2-not-secret';
ALTER SYSTEM SET default_transaction_read_only='on';
SQL
docker exec -i -u postgres "$CID" bash -ec 'cat > "$PGDATA/pg_hba.conf"' <<'HBA'
local all postgres peer
hostssl frfinance_f2b_ci frc_ai_app,frc_ai_auth,frc_ai_verifier 127.0.0.1/32 scram-sha-256
host all all all reject
HBA
docker exec -u postgres "$CID" pg_ctl reload >/dev/null
for i in $(seq 1 15); do
    if [ "$(docker exec -u postgres "$CID" psql -X -At -p 5433 -d frfinance_f2b_ci -c 'SHOW default_transaction_read_only')" = on ]; then break; fi
    sleep 1
done
test "$(docker exec -u postgres "$CID" psql -X -At -p 5433 -d frfinance_f2b_ci -c 'SHOW default_transaction_read_only')" = on
test "$(docker exec -u postgres "$CID" psql -X -At -p 5433 -d frfinance_f2b_ci -c 'SELECT count(*) FROM pg_hba_file_rules WHERE error IS NOT NULL')" = 0
test "$(docker exec -u postgres "$CID" psql -X -At -p 5433 -d frfinance_f2b_ci -c 'SHOW data_directory')" = "$(docker exec "$CID" bash -ec 'printf "%s" "$PGDATA"')"
test "$(docker exec -u postgres "$CID" psql -X -At -p 5433 -d frfinance_f2b_ci -c 'SHOW listen_addresses')" = 127.0.0.1
test "$(docker exec -u postgres "$CID" psql -X -At -p 5433 -d frfinance_f2b_ci -c 'SHOW ssl')" = on
ORIGINAL_SYSTEM_ID="$(docker exec -u postgres "$CID" bash -ec 'LC_ALL=C pg_controldata /f2b-original | sed -n "s/^Database system identifier:[[:space:]]*//p"')"
CANDIDATE_SYSTEM_ID="$(docker exec -u postgres "$CID" psql -X -At -p 5433 -d frfinance_f2b_ci -c 'SELECT system_identifier FROM pg_control_system()')"
[[ "$ORIGINAL_SYSTEM_ID" =~ ^[0-9]+$ && "$CANDIDATE_SYSTEM_ID" =~ ^[0-9]+$ ]]
test "$ORIGINAL_SYSTEM_ID" != "$CANDIDATE_SYSTEM_ID"
echo F2B_INTEGRATED_DISTINCT_CLUSTER_ID=PASS
prove_original
echo F2B_INTEGRATED_PG_ORIGINAL_READONLY_BEFORE=PASS
docker cp "$CID:/tmp/f2b-tls/server.crt" "$D/ca.crt"
chmod 644 "$D/ca.crt"
(cd "$D" && apt-get download caddy)
dpkg-deb -x "$D"/caddy_*.deb "$D/pkg"
PID="$(docker inspect -f '{{.State.Pid}}' "$CID")"
test "$PID" -gt 1
# Enter only the disposable container network namespace; the worker uses
# a separate PID namespace and has no capabilities, no host credentials.
sudo nsenter -t "$PID" -n unshare --mount --pid --fork --kill-child=SIGKILL --mount-proc --propagation private \
    /bin/bash -ec '
        mount --bind "$7" "$7"
        mount -o remount,bind,ro,nosuid,nodev,noexec "$7"
        exec /usr/bin/setpriv --reuid="$1" --regid="$2" --clear-groups --bounding-set=-all \
            --inh-caps=-all --ambient-caps=-all --no-new-privs \
            /usr/bin/env -i PATH=/usr/bin:/bin LC_ALL=C GITHUB_ACTIONS=true \
            "$3" -B "$4" --ci-protected "$5" "$6" "$8" "$7"
    ' _ "$(id -u)" "$(id -g)" "$(command -v python)" \
    "$PWD/backend/scripts/frfinance_m18_15_f2b_readonly_supervisor.py" \
    "$D/pkg/usr/bin/caddy" "$D/ca.crt" "$ORIGINAL" "$(readlink /proc/self/ns/net)" | tee "$D/f2b.txt"
grep -Fx 'F2B_INTEGRATED_ASGI_ORIGINAL_MOUNT=PASS_BEFORE_AFTER' "$D/f2b.txt"
prove_original
echo F2B_INTEGRATED_PG_ORIGINAL_READONLY_AFTER=PASS
test "$(original_manifest)" = "$BASELINE"
echo F2B_INTEGRATED_ORIGINAL_MANIFEST_LIVE=PASS
grep -Fx 'F2B_TLS_READONLY_3_OF_3_BEFORE=PASS' "$D/f2b.txt"
grep -Fx 'F2B_TLS_READONLY_3_OF_3_AFTER=PASS' "$D/f2b.txt"
grep -Fx 'F2B_PG_NEGATIVES=12_OF_12_PASS' "$D/f2b.txt"
grep -Fx 'F2B_ASGI_HEALTH=PASS_DATABASE_CONFIGURED' "$D/f2b.txt"
grep -Fx 'F2_NEGATIVE_ROUTES=16_OF_16_PASS' "$D/f2b.txt"
grep -Fx 'F2B_DISPOSABLE_TRANSPORT=PASS' "$D/f2b.txt"

# F3B2: reuse the existing network-isolated disposable database after
# all original F2B checks. No real database or extra service.
test "$(docker inspect -f '{{.HostConfig.NetworkMode}}' "$CID")" = none
docker exec -i -u postgres "$CID" psql -X -q -v ON_ERROR_STOP=1 -p 5433 -d frfinance_f2b_ci <<'SQL'
BEGIN READ WRITE;
CREATE TABLE public.f3b2_ci_fixture (id integer PRIMARY KEY, value text NOT NULL);
INSERT INTO public.f3b2_ci_fixture VALUES (1,'alpha'),(2,'beta');
ALTER TABLE public.f3b2_ci_fixture ENABLE ROW LEVEL SECURITY;
CREATE POLICY f3b2_ci_read ON public.f3b2_ci_fixture FOR SELECT TO frc_ai_app USING (true);
GRANT SELECT ON public.f3b2_ci_fixture TO frc_ai_app;
COMMIT;
SQL
F3B2="$PWD/backend/scripts/frfinance_m18_15_f3b2_semantic_review.py"
python -B "$F3B2" --ci-sql > "$D/f3b2.sql"
snapshot() {
    docker exec -i -u postgres "$CID" psql -X -qAt -v ON_ERROR_STOP=1 -p 5433 -d frfinance_f2b_ci < "$D/f3b2.sql"
}
snapshot > "$D/f3b2-a.jsonl"
snapshot > "$D/f3b2-b.jsonl"
python -B "$F3B2" --ci-compare "$D/f3b2-a.jsonl" "$D/f3b2-b.jsonl" match
docker exec -i -u postgres "$CID" psql -X -q -v ON_ERROR_STOP=1 -p 5433 -d frfinance_f2b_ci <<'SQL'
BEGIN READ WRITE;
UPDATE public.f3b2_ci_fixture SET value='changed' WHERE id=1;
COMMIT;
SQL
snapshot > "$D/f3b2-c.jsonl"
python -B "$F3B2" --ci-compare "$D/f3b2-b.jsonl" "$D/f3b2-c.jsonl" data
docker exec -i -u postgres "$CID" psql -X -q -v ON_ERROR_STOP=1 -p 5433 -d frfinance_f2b_ci <<'SQL'
BEGIN READ WRITE;
REVOKE SELECT ON public.f3b2_ci_fixture FROM frc_ai_app;
ALTER POLICY f3b2_ci_read ON public.f3b2_ci_fixture USING (false);
COMMIT;
SQL
snapshot > "$D/f3b2-d.jsonl"
python -B "$F3B2" --ci-compare "$D/f3b2-c.jsonl" "$D/f3b2-d.jsonl" catalog
echo F3B2_CI_SEMANTIC_FIXTURE=3_OF_3_PASS

# F3B3A: same disposable PG, metadata capture only; prove row-only changes
# do not change catalog fingerprint, and ACL/policy changes do.
F3B3A="$PWD/backend/scripts/frfinance_m18_15_f3b3a_catalog_capture.py"
python -B "$F3B3A" --ci-sql > "$D/f3b3a.sql"
catalog_snapshot() {
    docker exec -i -u postgres "$CID" psql -X -qAt -v ON_ERROR_STOP=1 -p 5433 -d frfinance_f2b_ci < "$D/f3b3a.sql"
}
catalog_snapshot > "$D/f3b3a-a.jsonl"
catalog_snapshot > "$D/f3b3a-b.jsonl"
python -B "$F3B3A" --ci-compare "$D/f3b3a-a.jsonl" "$D/f3b3a-b.jsonl" match
docker exec -i -u postgres "$CID" psql -X -q -v ON_ERROR_STOP=1 -p 5433 -d frfinance_f2b_ci <<'SQL'
BEGIN READ WRITE;
UPDATE public.f3b2_ci_fixture SET value='synthetic row only' WHERE id=2;
COMMIT;
SQL
catalog_snapshot > "$D/f3b3a-c.jsonl"
python -B "$F3B3A" --ci-compare "$D/f3b3a-b.jsonl" "$D/f3b3a-c.jsonl" match
docker exec -i -u postgres "$CID" psql -X -q -v ON_ERROR_STOP=1 -p 5433 -d frfinance_f2b_ci <<'SQL'
BEGIN READ WRITE;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO frc_ai_app;
ALTER POLICY f3b2_ci_read ON public.f3b2_ci_fixture USING (true);
COMMIT;
SQL
catalog_snapshot > "$D/f3b3a-d.jsonl"
python -B "$F3B3A" --ci-compare "$D/f3b3a-c.jsonl" "$D/f3b3a-d.jsonl" acl_policy
echo F3B3A_CI_CATALOG_FIXTURE=3_OF_3_PASS

# F3B3B: compare the same synthetic snapshots through protected receipts.
F3B3B="$PWD/backend/scripts/frfinance_m18_15_f3b3b_catalog_compare.py"
python -B "$F3B3B" --ci-compare "$D/f3b3a-a.jsonl" "$D/f3b3a-c.jsonl" match
python -B "$F3B3B" --ci-compare "$D/f3b3a-c.jsonl" "$D/f3b3a-d.jsonl" acl_policy
echo F3B3B_CI_COMPARISON=2_OF_2_PASS

# F3B3B-R2: exercise the actual PostgreSQL 18 -C representation on the
# same existing network-isolated fixture, no startup/reload or SQL changes.
test "$(docker inspect -f '{{.HostConfig.NetworkMode}}' "$CID")" = none
for mode in 0700 0750 0777; do
    docker exec -u postgres "$CID" bash -ec 'LC_ALL=C postgres -D "$PGDATA" -c "unix_socket_permissions=$1" -C unix_socket_permissions' _ "$mode" > "$D/f3b3b-mode.txt"
    if [ "$mode" = 0700 ]; then expected=accept; else expected=reject; fi
    python -B "$F3B3B" --ci-socket-mode "$expected" < "$D/f3b3b-mode.txt"
done
echo F3B3B_R2_REAL_PG18_MODE=3_OF_3_PASS

# F3B3C: reuse the exact existing network-none PG18 CI fixture only.
test "$(docker inspect -f '{{.HostConfig.NetworkMode}}' "$CID")" = none
F3B3C="$PWD/backend/scripts/frfinance_m18_15_f3b3c_catalog_diagnosis.py"
python -B "$F3B3C" --ci-sql > "$D/f3b3c.sql"
object_snapshot() {
    docker exec -i -u postgres "$CID" psql -X -qAt -v ON_ERROR_STOP=1 -p 5433 -d frfinance_f2b_ci < "$D/f3b3c.sql"
}
object_snapshot > "$D/f3b3c-a.jsonl"
object_snapshot > "$D/f3b3c-b.jsonl"
python -B "$F3B3C" --ci-compare "$D/f3b3c-a.jsonl" "$D/f3b3c-b.jsonl" match
docker exec -i -u postgres "$CID" psql -X -q -v ON_ERROR_STOP=1 -p 5433 -d frfinance_f2b_ci <<'SQL'
BEGIN READ WRITE;
UPDATE public.f3b2_ci_fixture SET value='synthetic F3B3C row only' WHERE id=1;
COMMIT;
SQL
object_snapshot > "$D/f3b3c-c.jsonl"
python -B "$F3B3C" --ci-compare "$D/f3b3c-a.jsonl" "$D/f3b3c-c.jsonl" match
docker exec -i -u postgres "$CID" psql -X -q -v ON_ERROR_STOP=1 -p 5433 -d frfinance_f2b_ci <<'SQL'
BEGIN READ WRITE;
ALTER TABLE public.f3b2_ci_fixture FORCE ROW LEVEL SECURITY;
ALTER TABLE public.f3b2_ci_fixture ADD CONSTRAINT f3b3c_ci_positive CHECK (id>0);
CREATE INDEX f3b3c_ci_value_idx ON public.f3b2_ci_fixture(value);
ALTER POLICY f3b2_ci_read ON public.f3b2_ci_fixture USING (false);
GRANT SELECT ON public.f3b2_ci_fixture TO frc_ai_app;
COMMIT;
SQL
object_snapshot > "$D/f3b3c-d.jsonl"
python -B "$F3B3C" --ci-compare "$D/f3b3c-c.jsonl" "$D/f3b3c-d.jsonl" five
echo F3B3C_CI_OBJECT_DIAGNOSIS=3_OF_3_PASS

# F3B3C operational protocol using only the existing synthetic snapshots.
F3B3COP="$PWD/backend/scripts/frfinance_m18_15_f3b3c_operational.py"
python -B "$F3B3COP" --ci-wire "$D/f3b3c-c.jsonl" "$D/f3b3c-d.jsonl"

# F3B4: encrypted shared-snapshot archive and transactional restore, ONLY
# in the same existing disposable PG18 container after all prior checks.
AGE_BIN="$(command -v age || true)"
AGE_KEYGEN="$(command -v age-keygen || true)"
if [ -z "$AGE_BIN" ] || [ -z "$AGE_KEYGEN" ]; then
    mkdir -m 0700 "$D/agepkg"
    (cd "$D/agepkg" && apt-get download age)
    dpkg-deb -x "$D/agepkg"/age_*.deb "$D/agepkg/extracted"
    AGE_BIN="$D/agepkg/extracted/usr/bin/age"
    AGE_KEYGEN="$D/agepkg/extracted/usr/bin/age-keygen"
fi
python -B "$PWD/backend/scripts/frfinance_m18_15_f3b4_backup.py" --ci "$CID" "$D" "$(git rev-parse HEAD)" "$AGE_BIN" "$AGE_KEYGEN"
