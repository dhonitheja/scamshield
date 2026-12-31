#!/bin/sh
set -eu
umask 077
export COMPOSE_DISABLE_ENV_FILE=1
stack() {
    if [ "${OFFLINE_DRILL:-0}" = 1 ]; then
        docker compose -p "$project" -f compose.restore-test.yaml -f compose.recovery-offline.yaml "$@"
        return
    fi
    docker compose -p "$project" -f compose.restore-test.yaml "$@"
}
backup=$(mktemp)
project="shield-recovery-$$-$(date +%s)"
trap 'rm -f "$backup"; stack down -v' EXIT
if [ "${OFFLINE_DRILL:-0}" = 1 ]; then
    stack up --pull never --no-build -d --wait --wait-timeout 120
else
    stack up --build -d --wait --wait-timeout 120
fi
stack exec -T verifier python restore_fixture.py seed
stack exec -T original pg_dump -U postgres --format=custom --data-only --table=incidents postgres > "$backup"
test -s "$backup"
stack stop original
started=$(date +%s)
stack exec -T restored pg_restore --exit-on-error --single-transaction --data-only -U postgres -d postgres < "$backup"
stack exec -T verifier python restore_fixture.py verify
echo "Restore and verification seconds: $(($(date +%s)-started))"
