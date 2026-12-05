#!/usr/bin/env bash
# Disposable GitHub runner only. No Oracle mode or real environment.
set -euo pipefail
test "${GITHUB_ACTIONS:-}" = true
test "$(id -u)" != 0
D="$(mktemp -d)"
CID=""
VOLUMES=""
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
    rm -rf -- "$D"
    if [ "$rc" = 0 ]; then echo F2B_CI_CONTAINER_CLEANUP=PASS; fi
    exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
docker pull postgres:18 >/dev/null
# No published ports or network interfaces except lo. Certificate and HBA
# are synthetic and created only inside the disposable container.
CID="$(docker run -d --network none -e POSTGRES_PASSWORD=ci-bootstrap-not-secret \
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
docker cp "$CID:/tmp/f2b-tls/server.crt" "$D/ca.crt"
chmod 644 "$D/ca.crt"
(cd "$D" && apt-get download caddy)
dpkg-deb -x "$D"/caddy_*.deb "$D/pkg"
PID="$(docker inspect -f '{{.State.Pid}}' "$CID")"
test "$PID" -gt 1
# Enter only the disposable container network namespace; the worker uses
# a separate PID namespace and has no capabilities, no host credentials.
sudo nsenter -t "$PID" -n unshare --pid --fork --kill-child=SIGKILL --mount-proc --propagation private \
    /usr/bin/setpriv --reuid="$(id -u)" --regid="$(id -g)" --clear-groups --bounding-set=-all \
    --inh-caps=-all --ambient-caps=-all --no-new-privs \
    /usr/bin/env -i PATH=/usr/bin:/bin LC_ALL=C GITHUB_ACTIONS=true \
    "$(command -v python)" -B "$PWD/backend/scripts/frfinance_m18_15_f2b_readonly_supervisor.py" \
    --ci "$D/pkg/usr/bin/caddy" "$D/ca.crt" "$(readlink /proc/self/ns/net)" | tee "$D/f2b.txt"
grep -Fx 'F2B_TLS_READONLY_3_OF_3_BEFORE=PASS' "$D/f2b.txt"
grep -Fx 'F2B_TLS_READONLY_3_OF_3_AFTER=PASS' "$D/f2b.txt"
grep -Fx 'F2B_PG_NEGATIVES=12_OF_12_PASS' "$D/f2b.txt"
grep -Fx 'F2B_ASGI_HEALTH=PASS_DATABASE_CONFIGURED' "$D/f2b.txt"
grep -Fx 'F2_NEGATIVE_ROUTES=16_OF_16_PASS' "$D/f2b.txt"
grep -Fx 'F2B_DISPOSABLE_TRANSPORT=PASS' "$D/f2b.txt"
