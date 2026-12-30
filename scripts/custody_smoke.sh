#!/bin/sh
set -eu
export COMPOSE_DISABLE_ENV_FILE=1
unset DRILL_PIN
project="shield-custody-$$-$(date +%s)"
stack() {
    docker compose -p "$project" -f compose.restore-test.yaml -f compose.custody-test.yaml "$@"
}
docker image inspect postgres:17-alpine scamshield-vault:local >/dev/null
trap 'stack down -v' EXIT
stack up --pull never --no-build --wait --wait-timeout 90 -d original
for action in init rotate revoke; do
    if [ "$action" != init ]; then stack stop -t 2 signer; fi
    pin=$(stack run --pull never --rm -T --no-deps admin python drill.py admin "$action")
    printf '%s\n' "$pin" | grep -Eq '^[a-f0-9]{64}$'
    export DRILL_PIN="$pin"
    stack up --pull never --no-build -d --force-recreate signer
    stack run --pull never --rm -T --no-deps checker python drill.py check "$action"
done
