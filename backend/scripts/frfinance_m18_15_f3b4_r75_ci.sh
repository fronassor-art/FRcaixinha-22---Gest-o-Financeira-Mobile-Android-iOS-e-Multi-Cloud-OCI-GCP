#!/usr/bin/env bash
# No host ports, real data, project service, or Oracle credentials.
set -euo pipefail
test "$GITHUB_ACTIONS" = true
test "$(id -u)" != 0
D="$(mktemp -d /tmp/frfinance-r75-ci-XXXXXXXX)"
CID=""
cleanup() {
  rc=$?
  trap - EXIT
  if [ -n "$CID" ]; then docker rm -f -v "$CID" >/dev/null || rc=1; fi
  case "$D" in /tmp/frfinance-r75-ci-????????) rm -rf -- "$D";; *) rc=1;; esac
  exit "$rc"
}
trap cleanup EXIT
# Existing signed Ubuntu repository; extract only, never install the service.
(cd "$D" && apt-get download caddy)
dpkg-deb -x "$D"/caddy_*.deb "$D/pkg"
test -x "$D/pkg/usr/bin/caddy"
CID="$(docker run -d --network none -e POSTGRES_PASSWORD=synthetic-ci-not-secret \
  -e POSTGRES_DB=frcaixinha_aistudio_dev --entrypoint bash postgres:18 -ec '
  mkdir /tmp/r75-tls
  openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=127.0.0.1 \
    -addext subjectAltName=IP:127.0.0.1 -keyout /tmp/r75-tls/server.key \
    -out /tmp/r75-tls/server.crt >/dev/null 2>&1
  chown -R postgres:postgres /tmp/r75-tls
  chmod 600 /tmp/r75-tls/server.key
  exec docker-entrypoint.sh postgres -c listen_addresses=127.0.0.1 -c port=5433 \
    -c ssl=on -c ssl_cert_file=/tmp/r75-tls/server.crt -c ssl_key_file=/tmp/r75-tls/server.key
')"
test "$(docker inspect -f '{{.HostConfig.NetworkMode}}' "$CID")" = none
test "$(docker inspect -f '{{.HostConfig.Privileged}}' "$CID")" = false
for i in $(seq 1 60); do
  if docker exec "$CID" pg_isready -h 127.0.0.1 -p 5433 -U postgres -d frcaixinha_aistudio_dev >/dev/null 2>&1; then break; fi
  sleep 1
done
docker exec "$CID" pg_isready -h 127.0.0.1 -p 5433 -U postgres -d frcaixinha_aistudio_dev >/dev/null
docker exec -i -u postgres "$CID" psql -X -v ON_ERROR_STOP=1 -p 5433 -d frcaixinha_aistudio_dev <<'SQL'
CREATE ROLE frcaixinha_app_role NOLOGIN;
CREATE ROLE frcaixinha_auth_role NOLOGIN;
CREATE ROLE frcaixinha_verifier_role NOLOGIN;
CREATE ROLE frc_ai_app LOGIN PASSWORD 'ci-r75-application-not-secret';
CREATE ROLE frc_ai_auth LOGIN PASSWORD 'ci-r75-authentication-not-secret';
CREATE ROLE frc_ai_verifier LOGIN PASSWORD 'ci-r75-verification-not-secret';
GRANT frcaixinha_app_role TO frc_ai_app;
GRANT frcaixinha_auth_role TO frc_ai_auth;
GRANT frcaixinha_verifier_role TO frc_ai_verifier;
ALTER SYSTEM SET default_transaction_read_only='on';
SQL
docker exec -i -u postgres "$CID" bash -ec 'cat > "$PGDATA/pg_hba.conf"' <<'HBA'
local all postgres peer
hostssl frcaixinha_aistudio_dev frc_ai_app,frc_ai_auth,frc_ai_verifier 127.0.0.1/32 scram-sha-256
host all all all reject
HBA
docker exec -u postgres "$CID" pg_ctl reload >/dev/null
for i in $(seq 1 15); do
  if [ "$(docker exec -u postgres "$CID" psql -X -At -p 5433 -d frcaixinha_aistudio_dev -c 'SHOW default_transaction_read_only')" = on ]; then break; fi
  sleep 1
done
test "$(docker exec -u postgres "$CID" psql -X -At -p 5433 -d frcaixinha_aistudio_dev -c 'SHOW default_transaction_read_only')" = on
docker cp "$CID:/tmp/r75-tls/server.crt" "$D/ca.crt"
chmod 644 "$D/ca.crt"
PID="$(docker inspect -f '{{.State.Pid}}' "$CID")"
test "$PID" -gt 1
sudo nsenter -t "$PID" -n /usr/bin/setpriv --reuid="$(id -u)" --regid="$(id -g)" --clear-groups \
  --bounding-set=-all --inh-caps=-all --ambient-caps=-all --no-new-privs \
  /usr/bin/env -i PATH=/usr/bin:/bin LC_ALL=C GITHUB_ACTIONS=true \
  "$(command -v python)" -B -c '
import asyncio,sys,os
from pathlib import Path
assert os.environ["GITHUB_ACTIONS"]=="true" and os.geteuid()!=0
assert os.readlink("/proc/self/ns/net")!=sys.argv[4]
sys.path.insert(0,sys.argv[1])
import frfinance_m18_15_f3b4_r76_https_ci as r
values={role:"postgresql://"+role+":"+password+"@127.0.0.1:5433/frcaixinha_aistudio_dev?sslmode=verify-full"
for role,password in (("frc_ai_app","ci-r75-application-not-secret"),("frc_ai_auth","ci-r75-authentication-not-secret"),
("frc_ai_verifier","ci-r75-verification-not-secret"))}
asyncio.run(r.ci_trial(values,Path(sys.argv[2])/"ca.crt",Path(sys.argv[2]),Path(sys.argv[3]),
    Path(sys.argv[2])/"pkg/usr/bin/caddy",Path(sys.argv[5]),sys.argv[4]))
' "$PWD/backend/scripts" "$D" "$PWD/backend/app" "$(readlink /proc/self/ns/net)" "$PWD/infra/oci/staging-reuse/Caddyfile.template" | tee "$D/result"
for marker in R75_ROLE_TLS_BEFORE=3_OF_3_PASS R75_APPLICATION_POOL=2_PHYSICAL_AND_REUSE_PASS R75_ASGI_HEALTH=PASS R75_ROLE_TLS_AFTER=3_OF_3_PASS R75_POOL_CLOSED=PASS R75_CI_REAL_POOL_ASGI=PASS R76_CI_TLS_NEGATIVES=2_OF_2_PASS R76_CI_NEGATIVE_ROUTES=16_OF_16_PASS R76_CI_REAL_POOL_DURING_HTTPS=PASS R76_CI_TRANSPORT_CLEANUP=PASS; do
  grep -Fx "$marker" "$D/result"
done
