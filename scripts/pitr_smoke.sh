#!/bin/sh
set -eu
export COMPOSE_DISABLE_ENV_FILE=1
project="shield-pitr-$$-$(date +%s)"
stack() {
    if [ "${OFFLINE_DRILL:-0}" = 1 ]; then
        docker compose -p "$project" -f compose.restore-test.yaml -f compose.pitr-test.yaml -f compose.recovery-offline.yaml "$@"
        return
    fi
    docker compose -p "$project" -f compose.restore-test.yaml -f compose.pitr-test.yaml "$@"
}
trap 'stack down -v' EXIT
if [ "${OFFLINE_DRILL:-0}" = 1 ]; then
    stack up --pull never --no-build -d --wait original verifier
else
    stack up --build -d --wait original verifier
fi
sql() { stack exec -T original psql -X -qAt -v ON_ERROR_STOP=1 -U postgres -c "$1"; }
stack exec -T original chown postgres:postgres /wal /base
stack exec -T -u postgres original pg_basebackup -U postgres -D /base/target -X stream -c fast
stack exec -T verifier python restore_fixture.py physical
test "$(sql 'SELECT count(*) FROM incidents')" = 1
target=$(sql "SELECT to_char(clock_timestamp() AT TIME ZONE 'UTC','YYYY-MM-DD HH24:MI:SS.US') || '+00'")
test -n "$target"
sql "DELETE FROM incidents"
test "$(sql 'SELECT count(*) FROM incidents')" = 0
segment=$(sql 'SELECT pg_walfile_name(pg_current_wal_lsn())')
sql 'SELECT pg_switch_wal()' >/dev/null
# Wait for the archiver to finish, not merely for a partially copied file.
for i in $(seq 1 60); do
    if stack exec -T original test -f "/var/lib/postgresql/data/pg_wal/archive_status/$segment.done"; then break; fi
    sleep 1
done
stack exec -T original test -f "/var/lib/postgresql/data/pg_wal/archive_status/$segment.done"
stack exec -T -u postgres original sh -ec 'cat >> /base/target/postgresql.auto.conf; touch /base/target/recovery.signal' <<EOF
restore_command = 'cp /wal/%f %p'
recovery_target_time = '$target'
recovery_target_action = 'promote'
EOF
stack stop original
started=$(date +%s)
stack up --pull never -d --wait --wait-timeout 90 restored
test "$(stack exec -T restored psql -XAt -U postgres -c 'SELECT NOT pg_is_in_recovery() AND count(*)=1 FROM incidents')" = t
stack exec -T verifier python restore_fixture.py verify
echo "PASS point-in-time recovery before deletion, startup and verification seconds: $(($(date +%s)-started))"
