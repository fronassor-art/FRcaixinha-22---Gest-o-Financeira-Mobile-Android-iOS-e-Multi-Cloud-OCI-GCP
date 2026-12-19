#!/usr/bin/env bash
# R26: signed encrypted base + authenticated WAL recovery, CI only.
# No host binds, network, real database, credentials or operational mode.
set -euo pipefail
test "${GITHUB_ACTIONS:-}" = true
test -f /.dockerenv
test "$(id -u)" != 0
export LC_ALL=C
unset PGHOST PGPORT PGUSER PGDATABASE PGSERVICE PGSERVICEFILE PGPASSWORD PGOPTIONS
umask 077
D="$(mktemp -d /tmp/frfinance-r24-ci-XXXXXXXX)"
P="$D/primary"
R="$D/recovery"
A="$D/archive"
S="$D/socket"
PORT=55432
CODE=/tmp/frfinance-r24-code/frfinance_m18_15_f3b4_r24.py
INDEX=/tmp/frfinance-r24-code/frfinance_m18_15_f3b4_r26.py
test -f "$INDEX"
test -f "$CODE"
export GITHUB_ACTIONS=true
cleanup() {
    rc=$?
    trap - EXIT
    for data in "$R" "$P"; do
        if [ -f "$data/postmaster.pid" ]; then
            pg_ctl -D "$data" -m immediate -w -t 20 stop >/dev/null 2>&1 || rc=1
        fi
    done
    # Container and its tmpfs are discarded by the CI runner.
    exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
mkdir "$A" "$S"
initdb -D "$P" --auth=trust --no-locale --data-checksums >/dev/null
cat >> "$P/postgresql.conf" <<EOF
listen_addresses = ''
unix_socket_directories = '$S'
port = $PORT
wal_level = replica
archive_mode = on
archive_command = 'if test -f $A/%f; then cmp -s %p $A/%f; else cp %p $A/%f.partial && mv $A/%f.partial $A/%f; fi'
hot_standby = on
EOF
pg_ctl -D "$P" -w -t 30 -l "$D/primary.log" start >/dev/null
sql() {
    psql -X -w -qAt -v ON_ERROR_STOP=1 -h "$S" -p "$PORT" -U postgres -d postgres "$@"
}
test "$(sql -c 'SHOW server_version_num')" -ge 180000
test "$(sql -c 'SHOW server_version_num')" -lt 190000
test "$(sql -c 'SHOW archive_mode')" = on
test "$(sql -c 'SHOW data_directory')" = "$P"
sql -c 'CREATE TABLE public.r22_ci_ledger (id integer PRIMARY KEY, cents integer NOT NULL CHECK(cents>0));'
sql -c 'INSERT INTO public.r22_ci_ledger VALUES (1,15000);'
pg_basebackup -h "$S" -p "$PORT" -U postgres -D "$R" --checkpoint=fast --wal-method=stream --manifest-checksums=SHA256
pg_verifybackup "$R" >/dev/null
echo R22_CI_BASE_BACKUP_MANIFEST=PASS
# Real negative: manifest must reject altered file contents.
cp "$R/PG_VERSION" "$D/version.original"
printf 'tampered\n' >> "$R/PG_VERSION"
if pg_verifybackup "$R" >"$D/tampered.log" 2>&1; then
    echo R22_CI_MANIFEST_TAMPER=UNEXPECTED_PASS
    exit 1
fi
cat "$D/version.original" > "$R/PG_VERSION"
pg_verifybackup "$R" >/dev/null
echo R22_CI_MANIFEST_TAMPER=REJECTED
# The target must be in WAL not present in the streamed base backup.
sql -c 'SELECT pg_switch_wal();' >/dev/null
sql -c 'INSERT INTO public.r22_ci_ledger VALUES (2,25000);'
segment="$(sql -c "SELECT pg_walfile_name(pg_create_restore_point('frfinance_r22_ci_target'));")"
[[ "$segment" =~ ^[0-9A-F]{24}$ ]]
test ! -e "$R/pg_wal/$segment"
sql -c 'INSERT INTO public.r22_ci_ledger VALUES (3,35000);'
test "$(sql -c 'SELECT count(*) FROM public.r22_ci_ledger')" = 3
sql -c 'SELECT pg_switch_wal();' >/dev/null
for i in $(seq 1 45); do
    if [ -s "$A/$segment" ]; then break; fi
    sleep 1
done
test -s "$A/$segment"
pg_ctl -D "$P" -m fast -w -t 30 stop >/dev/null
test ! -e "$P/postmaster.pid"
echo R22_CI_TARGET_WAL=ARCHIVED_OUTSIDE_BASE
system_id="$(LC_ALL=C pg_controldata "$P" | sed -n 's/^Database system identifier:[[:space:]]*//p')"
[[ "$system_id" =~ ^[0-9]+$ ]]
python3 -B "$CODE" --ci-export "$D" "$system_id" "$segment"
recipient="$(age-keygen -y "$D/recovery.key")"
# Only synthetic PG18 base; stream directly into encrypted file.
tar -C "$R" -cf - . | age -r "$recipient" -o "$D/base.tar.age"
chmod 600 "$D/base.tar.age" "$R/backup_manifest"
python3 -B "$INDEX" --ci-create "$D" "$system_id" "$segment"
pin="$(sha256sum "$D/inventory.pub" | cut -d " " -f1)"
python3 -B "$INDEX" --ci-review "$D" "$system_id" "$segment" "$pin"
# Tamper with the disposable signed inventory and verify rejection.
cp "$D/inventory.json" "$D/inventory.original"
printf x >> "$D/inventory.json"
if python3 -B "$INDEX" --ci-review "$D" "$system_id" "$segment" "$pin"; then exit 1; fi
cat "$D/inventory.original" > "$D/inventory.json"
echo R26_CI_SIGNATURE_TAMPER=REJECTED
python3 -B "$INDEX" --ci-review "$D" "$system_id" "$segment" "$pin"
# Remove only the synthetic base and restore exclusively from ciphertext.
rm -r -- "$R"
mkdir -m 700 "$R"
age -d -i "$D/recovery.key" "$D/base.tar.age" | tar -C "$R" -xf - --no-same-owner
python3 -B "$INDEX" --ci-restored "$D" "$system_id" "$segment" "$pin"
pg_verifybackup "$R" >/dev/null
echo R26_CI_ENCRYPTED_BASE_RESTORED=PASS
# Remove only CI-owned plaintext archive after verified encrypted conversion.
rm -r -- "$A"
test ! -e "$A"
# Never copy a primary postmaster.pid or promote the recovery instance.
cat >> "$R/postgresql.conf" <<EOF
archive_mode = off
restore_command = 'python3 -B $CODE --ci-restore $D $system_id %f %p'
recovery_target_name = 'frfinance_r22_ci_target'
recovery_target_action = 'pause'
EOF
touch "$R/recovery.signal"
pg_ctl -D "$R" -w -t 45 -l "$D/recovery.log" start >/dev/null
for i in $(seq 1 30); do
    if [ "$(sql -c 'SELECT pg_get_wal_replay_pause_state()')" = paused ]; then break; fi
    sleep 1
done
test "$(sql -c 'SHOW data_directory')" = "$R"
test "$(sql -c 'SELECT pg_is_in_recovery()')" = t
test "$(sql -c 'SELECT pg_get_wal_replay_pause_state()')" = paused
test "$(sql -c 'SELECT id,cents FROM public.r22_ci_ledger ORDER BY id')" = "$(printf '1|15000\n2|25000')"
test "$(sql -c 'SELECT count(*) FROM public.r22_ci_ledger WHERE id=3')" = 0
echo R22_CI_PITR_EXACT_TARGET=PASS
echo R24_CI_PITR_FROM_AUTHENTICATED_CIPHERTEXT=PASS
echo R26_CI_BASE_AND_WAL_PITR=PASS
# The target must remain read-only and must not be promoted.
if sql -c 'INSERT INTO public.r22_ci_ledger VALUES (4,1);' >"$D/write.log" 2>&1; then
    echo R22_CI_RECOVERY_WRITE=UNEXPECTED_PASS
    exit 1
fi
grep -Fq 'read-only transaction' "$D/write.log"
test "$(sql -c 'SELECT count(*) FROM public.r22_ci_ledger')" = 2
test "$(sql -c 'SELECT pg_is_in_recovery()')" = t
echo R22_CI_RECOVERY_WRITE=REJECTED
pg_ctl -D "$R" -m fast -w -t 30 stop >/dev/null
test ! -e "$R/postmaster.pid"
echo R22_CI_DISPOSABLE_ONLY=PASS
echo R22_OPERATIONAL_RPO_RTO=NOT_ATTESTED
echo R22_PRODUCTION=BLOCKED
echo R24_OPERATIONAL_ARCHIVER=NOT_INSTALLED
echo R24_PRODUCTION=BLOCKED
echo R26_OPERATIONAL_CUSTODY=NOT_ATTESTED
echo R26_PRODUCTION=BLOCKED
