#!/bin/sh
set -eu
export COMPOSE_DISABLE_ENV_FILE=1
project="shield-promotion-$$-$(date +%s)"
stack() {
    docker compose -p "$project" -f compose.tls-test.yaml -f compose.failover-test.yaml "$@"
}
umask 077
temp=$(mktemp -d)
cleanup() {
    stack down -v
    rm -f "$temp/server.key" "$temp/server.crt"
    rmdir "$temp"
}
trap cleanup EXIT
(cd "$temp" && MSYS_NO_PATHCONV=1 openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=test-state -addext subjectAltName=DNS:test-state,DNS:standby -keyout server.key -out server.crt 2>/dev/null)
if [ "${OFFLINE_DRILL:-0}" = 1 ]; then
    docker image inspect redis:7.4-alpine "${FAILOVER_TEST_IMAGE:-scamshield-failover-check:local}" >/dev/null
else
    unset FAILOVER_TEST_IMAGE
    stack build backend
fi
tar -C "$temp" -cf - server.crt server.key | stack run --rm -T provision
stack up --wait --wait-timeout 60 test-state standby
stack run --no-deps --rm -T --pull never backend
