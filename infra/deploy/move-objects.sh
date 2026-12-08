#!/usr/bin/env bash
# `FORK-LS3` -- copy the in-stack store's objects into the external bucket, and prove the copy.
#
#   sudo infra/deploy/move-objects.sh fingerprint
#   sudo infra/deploy/move-objects.sh copy   [--jobs N]
#   sudo infra/deploy/move-objects.sh verify [--jobs N] [--read-back N|all] [--while-running]
#   sudo infra/deploy/move-objects.sh rehearse [--sample N] [--seed S] [--rounds N] [--write-mib N]
#
# THE SOURCE is the store the `api` service is configured for: its live `S3_*` lines, which must
# still name the in-stack MinIO (`ALPHA_S3_MODE` local). THE TARGET is the commented block
# `# S3_ENDPOINT_URL=` ... `# S3_SECRET_ACCESS_KEY=` (and `# S3_TENANT=`) of the same env file,
# the values the owner wrote in for the move (`R-159m`). The values travel to the container as
# environment, never on a command line, and nothing prints them.
#
# The copy runs in a one-off `api` container on the stack's network (`infra/deploy/object_move.py`,
# mounted read-only), so it reaches `s3:9000` and the internet. It never deletes an object.
# `copy` can run while the site works and be repeated; it copies only what is absent or differs.
# `verify` is the move's proof and refuses while `api` or `worker` runs, because a running site
# can write an object between the two fingerprints; `--while-running` lifts that for a rehearsal
# and marks the result as not final.
#
# `rehearse` is step 4 (`infra/deploy/store_rehearsal.py`): the product's own client, with its own settings (one
# attempt), against the target, with the key in the form the switch writes. It reads a seeded sample of the
# documents the database lists, writes as the product writes and removes what it wrote, and counts every failure.
# It changes nothing in the database and leaves nothing in either store; the site keeps running.
#
# The report of each run lands in `${ALPHA_DUMP_ROOT:-infra/deploy/dumps}/move-<UTC time>/`.
#
# GUARDS ARE DELIMITED BY MARKERS -- `# >>> guard: <name>` / `# <<< guard: <name>`;
# `tests/integration/composition/test_move_objects_script.py` deletes each one in a copy and
# shows the copy no longer refuses.

set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
COMPOSE_FILE="$HERE/compose.server.yml"
ENV_FILE="${ALPHA_ENV_FILE:-$HERE/env/alpha.env}"
DUMP_ROOT="${ALPHA_DUMP_ROOT:-$HERE/dumps}"
NAMES=(S3_ENDPOINT_URL S3_REGION S3_ACCESS_KEY_ID S3_SECRET_ACCESS_KEY S3_BUCKET)

refuse() {
    printf 'move-objects.sh: REFUSED: %s\n' "$1" >&2
    exit 3
}

COMMAND="${1:-}"
[ "$#" -eq 0 ] || shift
PASS=()
WHILE_RUNNING=no
while [ "$#" -gt 0 ]; do
    case "$1" in
        --jobs|--read-back|--part-mib|--sample|--seed|--rounds|--write-mib) PASS+=("$1" "${2:-}"); shift 2 ;;
        --while-running) WHILE_RUNNING=yes; shift ;;
        *) refuse "unknown argument: $1" ;;
    esac
done
case "$COMMAND" in
    fingerprint|copy|verify) MODULE=object_move.py ;;
    rehearse) MODULE=store_rehearsal.py ;;
    *) printf 'usage: move-objects.sh fingerprint|copy|verify|rehearse [--jobs N] [--read-back N|all] [--while-running]\n' >&2
       exit 2 ;;
esac

[ -r "$ENV_FILE" ] || refuse "cannot read the env file $ENV_FILE (run with sudo)"
[ -r "$COMPOSE_FILE" ] || refuse "no compose file at $COMPOSE_FILE"

# The value of a live line (`NAME=value`) or of a commented one (`# NAME=value`); the last wins, as
# compose reads a live one. Surrounding quotes are dropped. A value is never printed.
live_value() {
    sed -n -E "s/^[[:space:]]*$1=(.*)$/\\1/p" "$ENV_FILE" | tail -n 1 | sed -E "s/^([\"'])(.*)\\1[[:space:]]*$/\\2/"
}
commented_value() {
    sed -n -E "s/^[[:space:]]*#[[:space:]]*$1=(.*)$/\\1/p" "$ENV_FILE" | tail -n 1 \
        | sed -E "s/[[:space:]]+$//; s/^([\"'])(.*)\\1$/\\2/"
}

MODE="$(live_value ALPHA_S3_MODE)"
# >>> guard: source-is-in-stack
if [ -n "$MODE" ] && [ "$MODE" != local ]; then
    refuse "ALPHA_S3_MODE is '$MODE': the site already uses the external store, so the in-stack one is no longer its source"
fi
if [ "$(live_value S3_ENDPOINT_URL)" != "http://s3:9000" ]; then
    refuse "the live S3_ENDPOINT_URL is not the in-stack store http://s3:9000; this tool copies from it only"
fi
# <<< guard: source-is-in-stack

for name in "${NAMES[@]}"; do
    value="$(commented_value "$name")"
    # >>> guard: target-configured
    [ -n "$value" ] || refuse "the commented line '# $name=' of the target is missing or empty in $ENV_FILE"
    # <<< guard: target-configured
    export "DST_$name=$value"
done
export DST_S3_TENANT="$(commented_value S3_TENANT)"
# >>> guard: target-is-tls
case "$DST_S3_ENDPOINT_URL" in
    https://*) ;;
    *) refuse "the target endpoint is not https://" ;;
esac
# <<< guard: target-is-tls

compose() { docker compose --env-file "$ENV_FILE" --file "$COMPOSE_FILE" "$@"; }

if [ "$COMMAND" = verify ] && [ "$WHILE_RUNNING" = no ]; then
    running="$(compose ps --status running --services 2>/dev/null | grep -E '^(api|worker)$' || true)"
    # >>> guard: site-stopped
    [ -z "$running" ] || refuse "verify is the move's proof and $(echo $running | tr ' ' ',') still runs: stop it, or pass --while-running for a rehearsal"
    # <<< guard: site-stopped
fi

OUT="$DUMP_ROOT/move-$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -p "$OUT"
[ "$WHILE_RUNNING" = no ] || printf 'NOT FINAL: verified while the site was running\n' >"$OUT/NOT-FINAL"
printf 'move-objects.sh: %s; source the in-stack store, target bucket %s at %s; report in %s\n' \
    "$COMMAND" "$DST_S3_BUCKET" "$DST_S3_ENDPOINT_URL" "$OUT"

# `object_move.py` takes the command as its first word; `store_rehearsal.py` does one thing and takes none.
ARGS=("${PASS[@]+"${PASS[@]}"}")
[ "$COMMAND" = rehearse ] || ARGS=("$COMMAND" "${ARGS[@]+"${ARGS[@]}"}")

status=0
compose run --rm --no-deps -T --user root \
    -e DST_S3_ENDPOINT_URL -e DST_S3_REGION -e DST_S3_ACCESS_KEY_ID -e DST_S3_SECRET_ACCESS_KEY \
    -e DST_S3_BUCKET -e DST_S3_TENANT -e MOVE_OUT=/out -e PYTHONDONTWRITEBYTECODE=1 \
    -v "$HERE/object_move.py:/move/object_move.py:ro" -v "$HERE/store_rehearsal.py:/move/store_rehearsal.py:ro" \
    -v "$OUT:/out" --entrypoint python api "/move/$MODULE" "${ARGS[@]+"${ARGS[@]}"}" 2>&1 | tee "$OUT/output.txt" \
    || status=$?
chmod -R a+rX "$OUT" 2>/dev/null || true
exit "$status"
