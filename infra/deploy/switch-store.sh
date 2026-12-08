#!/usr/bin/env bash
# `FORK-LS3` -- switch the site's object store from the in-stack MinIO to the external bucket, and back.
#
#   sudo infra/deploy/switch-store.sh plan       what the switch would write and what compose would make of it;
#                                                changes nothing (the rehearsal, step 4)
#   sudo infra/deploy/switch-store.sh external   the switch (step 5): only after `move-objects.sh verify` said EQUAL
#                                                with the site stopped, and with the site still stopped since
#   sudo infra/deploy/switch-store.sh back       the way back: the env file as it was before the switch
#
# THE SWITCH IS ONE BLOCK appended to the env file (`store_switch.py`): `ALPHA_S3_MODE=external` and the five
# `S3_*` values of the commented block `# S3_...=` the owner wrote in (`R-159m`), the key as `<tenant>:<key>`.
# Compose and every script read the last line of a name, so the block wins and the in-stack lines above it stay as
# they are; `back` removes the block and the file is again byte for byte what it was. Before either one writes, the
# file is copied beside itself as `alpha.before-external-<UTC>.env` / `alpha.before-back-<UTC>.env` (same owner and
# mode; git ignores `env/*.env`, so the deploy's clean-tree check still holds). No value is ever printed.
#
# `plan` and `external` render the stack with `docker compose config` for the file as it is and as it would be, and
# judge the two (`store_switch.py judge`): `s3` and `s3-init` leave the project, `api` and `worker` get exactly the
# target's five values, nothing else changes; and removing the block gives the file as it is.
#
# NEITHER ONE DEPLOYS. After `external` or `back`: `sudo infra/deploy/deploy-local.sh`. In external mode
# `deploy.sh` asks the bucket with the product's client in the new image before it migrates or replaces anything
# (`external-store-answers`); a refusal there leaves the previous containers serving.
#
# GUARDS ARE DELIMITED BY MARKERS -- `# >>> guard: <name>` / `# <<< guard: <name>`;
# `tests/integration/composition/test_switch_store_script.py` deletes each one in a copy and shows the copy no
# longer refuses.

set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
COMPOSE_FILE="$HERE/compose.server.yml"
OVERLAY="$HERE/compose.s3-external.yml"
ENV_FILE="${ALPHA_ENV_FILE:-$HERE/env/alpha.env}"
ENV_DIR="$(dirname "$ENV_FILE")"
DUMP_ROOT="${ALPHA_DUMP_ROOT:-$HERE/dumps}"
NAMES=(S3_ENDPOINT_URL S3_REGION S3_ACCESS_KEY_ID S3_SECRET_ACCESS_KEY S3_BUCKET)
OPEN='# >>> FORK-LS3 external store'

refuse() {
    printf 'switch-store.sh: REFUSED: %s\n' "$1" >&2
    shift
    [ "$#" -eq 0 ] || printf '  %s\n' "$@" >&2
    exit 3
}

COMMAND="${1:-}"
[ "$#" -le 1 ] || refuse "unexpected argument: $2"
case "$COMMAND" in
    plan|external|back) ;;
    *) printf 'usage: switch-store.sh plan|external|back\n' >&2; exit 2 ;;
esac

[ -r "$ENV_FILE" ] || refuse "cannot read the env file $ENV_FILE (run with sudo)"
[ -r "$COMPOSE_FILE" ] && [ -r "$OVERLAY" ] || refuse "no compose file or overlay beside this script"

live_value() {
    sed -n -E "s/^[[:space:]]*(export[[:space:]]+)?$1=(.*)$/\\2/p" "$ENV_FILE" | tail -n 1 \
        | sed -E "s/^([\"'])(.*)\\1[[:space:]]*$/\\2/"
}
commented_value() {
    sed -n -E "s/^[[:space:]]*#[[:space:]]*$1=(.*)$/\\1/p" "$ENV_FILE" | tail -n 1 \
        | sed -E "s/[[:space:]]+$//; s/^([\"'])(.*)\\1$/\\2/"
}
has_block() { grep -q "^$OPEN" "$ENV_FILE"; }
switch_py() { python3 -I "$HERE/store_switch.py" "$@"; }
compose() { docker compose --env-file "$ENV_FILE" --file "$COMPOSE_FILE" "$@"; }

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/switch-store-XXXXXX")"  # 0700: the renders hold the file's values
trap 'rm -rf "$WORK"' EXIT

# Replaces the env file in one rename, keeping its owner and mode: the new text is first written beside it under a
# name git ignores (`env/*.env`), so a crash leaves either the old file or the new one, never half of one.
replace_env() {
    local next="$ENV_DIR/.alpha.switching-$STAMP.env"
    cp -p "$ENV_FILE" "$next"
    cat "$1" >"$next"
    mv -f "$next" "$ENV_FILE"
}

if [ "$COMMAND" = back ]; then
    # >>> guard: env-is-switched
    has_block || refuse "$ENV_FILE carries no switch block: the site is not switched by this tool, so there is no way back to take"
    # <<< guard: env-is-switched
    instance="$(live_value ALPHA_INSTANCE)"
    # >>> guard: in-stack-volume-kept
    # `R-160m`: the volume of the in-stack store may be removed after the move. Without it the way back would start an
    # empty store, and every document would be missing; that is no way back.
    docker volume inspect "$instance-s3-data" >/dev/null 2>&1 || refuse "the volume $instance-s3-data of the in-stack store is gone (R-160m)" \
        "Switching back would start an empty store: every document would be missing. Nothing was changed."
    # <<< guard: in-stack-volume-kept
    switch_py back "$ENV_FILE" "$WORK/back.env" || refuse "the switch block could not be removed (above); nothing was changed"
    cp -p "$ENV_FILE" "$ENV_DIR/alpha.before-back-$STAMP.env"
    replace_env "$WORK/back.env"
    before="$(ls -1 "$ENV_DIR"/alpha.before-external-*.env 2>/dev/null | tail -n 1 || true)"
    if [ -n "$before" ] && cmp -s "$before" "$ENV_FILE"; then
        printf 'switch-store.sh: back: the env file is again byte for byte %s\n' "$(basename "$before")"
    else
        printf 'switch-store.sh: back: the block is removed; the file is NOT the copy taken before the switch (%s):\n' "${before:-none}"
        printf '  a line was changed after the switch; compare the two by hand\n'
    fi
    printf 'the copy of the switched file: %s\n' "$ENV_DIR/alpha.before-back-$STAMP.env"
    printf 'objects the site wrote while it ran on the external store are in that store only.\n'
    printf 'next: sudo %s/deploy-local.sh\n' "$HERE"
    exit 0
fi

# >>> guard: env-is-local
if has_block; then
    refuse "$ENV_FILE already carries the switch block: run 'switch-store.sh back' first"
fi
MODE="$(live_value ALPHA_S3_MODE)"
if [ -n "$MODE" ] && [ "$MODE" != local ]; then
    refuse "ALPHA_S3_MODE is '$MODE' in a line of its own: the file was switched by hand; this tool switches a local one only"
fi
if [ "$(live_value S3_ENDPOINT_URL)" != "http://s3:9000" ]; then
    refuse "the live S3_ENDPOINT_URL is not the in-stack store http://s3:9000"
fi
# <<< guard: env-is-local

for name in "${NAMES[@]}"; do
    # >>> guard: target-configured
    [ -n "$(commented_value "$name")" ] || refuse "the commented line '# $name=' of the target is missing or empty in $ENV_FILE"
    # <<< guard: target-configured
    :
done
# >>> guard: target-is-tls
case "$(commented_value S3_ENDPOINT_URL)" in
    https://*) ;;
    *) refuse "the target endpoint is not https://" ;;
esac
# <<< guard: target-is-tls

if [ "$COMMAND" = external ]; then
    # >>> guard: move-proven
    report=""
    for dir in "$DUMP_ROOT"/move-*/; do
        [ -e "$dir/verify-differences.txt" ] && report="${dir%/}"
    done
    [ -n "$report" ] || refuse "no verify report in $DUMP_ROOT" \
        "Stop the site, run 'move-objects.sh copy', then 'move-objects.sh verify', and switch after an EQUAL."
    [ ! -e "$report/NOT-FINAL" ] || refuse "the newest verify ($(basename "$report")) ran while the site was running" \
        "Stop the site and run 'move-objects.sh verify' without --while-running."
    grep -qx 'EQUAL' "$report/output.txt" 2>/dev/null || refuse "the newest verify ($(basename "$report")) did not end EQUAL"
    services="$(compose ps --status running --services 2>&1)" || refuse "docker compose ps failed, so whether the site runs is unknown" \
        "$(printf '%s\n' "$services" | head -n 3)"
    running="$(printf '%s\n' "$services" | grep -E '^(api|worker)$' || true)"
    [ -z "$running" ] || refuse "$(echo $running | tr ' ' ',') runs: it can write an object the verify has not seen" \
        "Stop it, run 'move-objects.sh copy' and 'verify' again, then switch."
    stamp="$(basename "$report")"; stamp="${stamp#move-}"
    proved="$(date -u -d "${stamp:0:4}-${stamp:4:2}-${stamp:6:2} ${stamp:9:2}:${stamp:11:2}:${stamp:13:2}" +%s)"
    ids="$(compose ps -aq api worker 2>&1)" || refuse "docker compose ps failed, so when api and worker stopped is unknown" \
        "$(printf '%s\n' "$ids" | head -n 3)"
    for id in $ids; do
        finished="$(docker inspect --format '{{.State.FinishedAt}}' "$id")"
        [ "$(date -u -d "$finished" +%s)" -le "$proved" ] || refuse "a container of api or worker stopped after the verify ($(basename "$report")) began" \
            "It ran after the proof and may have written an object. Run 'move-objects.sh copy' and 'verify' again, then switch."
    done
    # <<< guard: move-proven
    :
fi

switch_py switch "$ENV_FILE" "$WORK/switched.env" "$STAMP" || refuse "the switched file could not be built (above); nothing was changed"
switch_py back "$WORK/switched.env" "$WORK/back.env"
compose config --format json >"$WORK/current.json" 2>"$WORK/current.err" \
    || refuse "docker compose config failed for the env file as it is" "$(head -n 3 "$WORK/current.err")"
docker compose --env-file "$WORK/switched.env" --file "$COMPOSE_FILE" --file "$OVERLAY" config --format json \
    >"$WORK/switched.json" 2>"$WORK/switched.err" \
    || refuse "docker compose config failed for the switched env file" "$(head -n 3 "$WORK/switched.err")"
printf 'switch-store.sh: %s; what compose makes of the switch:\n' "$COMMAND"
verdict=0
switch_py judge "$WORK/current.json" "$WORK/switched.json" "$ENV_FILE" || verdict=$?
# >>> guard: renders-as-planned
[ "$verdict" -eq 0 ] || refuse "the switched stack is not the planned one (above); nothing was changed"
cmp -s "$ENV_FILE" "$WORK/back.env" || refuse "removing the block would not give the file as it is; nothing was changed"
# <<< guard: renders-as-planned
printf '  the way back (the block removed) gives the file as it is, byte for byte\n'
printf 'the lines the switch appends: ALPHA_S3_MODE %s (values not shown)\n' "${NAMES[*]}"

if [ "$COMMAND" = plan ]; then
    printf 'PLAN OK: nothing was changed\n'
    exit 0
fi
cp -p "$ENV_FILE" "$ENV_DIR/alpha.before-external-$STAMP.env"
replace_env "$WORK/switched.env"
printf 'SWITCHED: %s now names the external store; the copy from before is alpha.before-external-%s.env\n' "$ENV_FILE" "$STAMP"
printf 'next: sudo %s/deploy-local.sh   (the way back: sudo %s/switch-store.sh back, then the same deploy)\n' "$HERE" "$HERE"
