#!/usr/bin/env bash
# `FORK-L9C-LEGACY-LOADER` on the stack (`R-159u`) -- load one PDF-proverka object through `scripts/legacy_import/load.py`.
#
#   infra/deploy/legacy-import.sh --object <folder> --objects-root <dir> --decisions-log <file>            the plan (dry run)
#   infra/deploy/legacy-import.sh --object <folder> --objects-root <dir> --decisions-log <file> \
#                                 --apply --admin-login <login>                                            the load
#
# WHY A WRAPPER. The loader reaches the database and the object store through the product's own modules, and on this stack
# neither is published, not even on loopback. So it runs the way `memory-forget.sh` runs its module: in a one-off container of
# the `api` image inside the stack's network, with the stack's own environment (the application role, the stack's bucket). The
# image does not carry `scripts/`, so the two files are mounted read-only from this checkout.
#
# WHAT IT MOUNTS. The loader's two files; the old objects' root and the old decisions log, both READ-ONLY (the old system is
# never written); the output directory, where the plan and the report land; and, for a load, the copy record, read-only.
#
# A LOAD FOLLOWS THE ONE-OFF COPY (`R-88`, `R-110`, `R-159u`). `--apply` is refused unless the copy record
# (`/srv/auditmanager-copy/record.json`, or `STAND_COPY_RECORD`) is a full copy, attested for `import`, and still OPEN: the
# writers are stopped, so what the dump holds is exactly what the load starts from. Several objects may be loaded in one such
# window. `copy-serve.sh resume` closes it afterwards.
#
# GUARDS ARE DELIMITED BY MARKERS -- `# >>> guard: <name>` / `# <<< guard: <name>` -- and
# `tests/integration/composition/test_legacy_import_script.py` deletes each from a copy of this file to show the copy stops
# refusing. Exit status: the loader's own (0 done, 2 refused by the loader, 3 another load is running); 2 usage; 3 refused here.

set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
COMPOSE_FILE="$HERE/compose.server.yml"
ENV_FILE="${ALPHA_ENV_FILE:-$HERE/env/alpha.env}"
LOADER_DIR="${LEGACY_IMPORT_LOADER_DIR:-$HERE/../../scripts/legacy_import}"
OUTPUT_DIR="${LEGACY_IMPORT_OUTPUT_DIR:-$HERE/legacy-import}"
COPY_RECORD="${STAND_COPY_RECORD:-/srv/auditmanager-copy/record.json}"

OBJECT=""
OBJECTS_ROOT=""
DECISIONS_LOG=""
ADMIN_LOGIN=""
APPLY=no

refuse() {
    printf 'legacy-import.sh: REFUSED: %s\n' "$1" >&2
    shift
    [ "$#" -eq 0 ] || printf '  %s\n' "$@" >&2
    exit 3
}

usage() {
    cat >&2 <<'USAGE'
usage: legacy-import.sh --object <folder> --objects-root <dir> --decisions-log <file>
                        [--apply --admin-login <login>] [--env-file <path>]

  --object <folder>       the old object's folder name under the objects root
  --objects-root <dir>    PDF-proverka's objects directory (mounted read-only)
  --decisions-log <file>  PDF-proverka's decisions_log.json (mounted read-only)
  --apply                 load. Without it the run prints and saves the plan only
  --admin-login <login>   the administrator who approves the service account (needed with --apply)
USAGE
    exit 2
}

# >>> guard: known-options
while [ "$#" -gt 0 ]; do
    case "$1" in
        --object) OBJECT="${2:-}"; shift 2 ;;
        --objects-root) OBJECTS_ROOT="${2:-}"; shift 2 ;;
        --decisions-log) DECISIONS_LOG="${2:-}"; shift 2 ;;
        --admin-login) ADMIN_LOGIN="${2:-}"; shift 2 ;;
        --env-file) ENV_FILE="${2:-}"; shift 2 ;;
        --apply) APPLY=yes; shift ;;
        -h|--help) usage ;;
        *) refuse "unrecognised argument: $1" "Nothing was read and nothing was touched. Run --help." ;;
    esac
done
# <<< guard: known-options

# >>> guard: sources-named
if [ -z "$OBJECT" ] || [ -z "$OBJECTS_ROOT" ] || [ -z "$DECISIONS_LOG" ]; then
    refuse "--object, --objects-root and --decisions-log are all required, even for the plan." \
           "The old system's paths are typed, never assumed."
fi
# <<< guard: sources-named

# >>> guard: object-is-a-name
# The object is a folder NAME under the objects root. A path would let one argument choose another directory.
case "$OBJECT" in
    */*|.|..|-*) refuse "--object is a folder name under the objects root, not a path: '$OBJECT'." ;;
esac
# <<< guard: object-is-a-name

# >>> guard: sources-present
if [ ! -d "$OBJECTS_ROOT/$OBJECT" ]; then
    refuse "the objects root holds no folder '$OBJECT': $OBJECTS_ROOT/$OBJECT is not a directory." "Nothing was touched."
fi
if [ ! -r "$DECISIONS_LOG" ] || [ ! -f "$DECISIONS_LOG" ]; then
    refuse "the decisions log $DECISIONS_LOG is missing or unreadable." \
           "It is readable by its owner only: run this with sudo. Nothing was touched."
fi
# <<< guard: sources-present
OBJECTS_ROOT="$(cd "$OBJECTS_ROOT" && pwd)"
DECISIONS_LOG="$(cd "$(dirname "$DECISIONS_LOG")" && pwd)/$(basename "$DECISIONS_LOG")"

# >>> guard: env-file-present
if [ ! -r "$ENV_FILE" ]; then
    refuse "the deployment environment $ENV_FILE is missing or unreadable." "It names the stack this loads into."
fi
# <<< guard: env-file-present

configured() {
    sed -n "s/^[[:space:]]*\(export[[:space:]]\+\)\?$1=//p" "$ENV_FILE" | tail -1 \
        | sed -e 's/^"\(.*\)"$/\1/' -e "s/^'\(.*\)'\$/\1/"
}
INSTANCE="$(configured ALPHA_INSTANCE)"

# >>> guard: instance-configured
if [ -z "$INSTANCE" ]; then
    refuse "$ENV_FILE names no ALPHA_INSTANCE." "A half-configured environment is not a stack this script can load into."
fi
# <<< guard: instance-configured

# >>> guard: compose-file-present
if [ ! -r "$COMPOSE_FILE" ]; then
    refuse "$COMPOSE_FILE is missing." "The loader reaches the stack through it."
fi
# <<< guard: compose-file-present

# >>> guard: loader-present
for module in load.py inventory.py; do
    if [ ! -r "$LOADER_DIR/$module" ]; then
        refuse "scripts/legacy_import/ lacks $module under $LOADER_DIR." "The api image does not carry it; it is mounted from this checkout."
    fi
done
# <<< guard: loader-present
LOADER_DIR="$(cd "$LOADER_DIR" && pwd)"

# The copy record's top-level members, read as data (the layout `copy-serve.sh` writes: one `  "name": value,` per line).
record() {
    local lines
    lines="$(LC_ALL=C sed -n "s/^  \"$1\": \(.*\)\$/\1/p" "$COPY_RECORD" 2>/dev/null)" || return 1
    [ -n "$lines" ] && [ "$(printf '%s\n' "$lines" | wc -l)" -eq 1 ] || return 1
    printf '%s\n' "${lines%,}"
}

COPY_MOUNT=()
APPLY_ARGS=()
if [ "$APPLY" = yes ]; then
# >>> guard: apply-names-the-administrator
    if [ -z "$ADMIN_LOGIN" ]; then
        refuse "--apply needs --admin-login: the administrator who approves the service account «Импорт из старой системы»."
    fi
# <<< guard: apply-names-the-administrator
# >>> guard: apply-follows-the-copy
    if [ ! -r "$COPY_RECORD" ] || [ ! -f "$COPY_RECORD" ]; then
        refuse "there is no readable copy record at $COPY_RECORD." \
               "R-88: a real load follows the one-off copy (copy-serve.sh dump-db, inventory-s3, the restore test, attest … import)." \
               "Nothing was loaded."
    fi
    RECORD_KIND="$(record kind || true)"
    RECORD_STATE="$(record state || true)"
    RECORD_PURPOSE="$(record purpose || true)"
    RECORD_ATTESTATION="$(record attestation || true)"
    PROBLEMS=()
    [ "$RECORD_KIND" = '"copy"' ] || PROBLEMS+=("it is not a full copy (kind ${RECORD_KIND:-<unreadable>}); a test-data waiver carries no dump")
    [ "$RECORD_STATE" = '"open"' ] || PROBLEMS+=("it is not open (state ${RECORD_STATE:-<unreadable>}): the writers are running again, so the dump is no longer what this load starts from")
    [ "$RECORD_PURPOSE" = '"import"' ] || PROBLEMS+=("it is not attested for an import (purpose ${RECORD_PURPOSE:-<unreadable>})")
    case "$RECORD_ATTESTATION" in
        *'"dump_sha256": "'*) : ;;
        *) PROBLEMS+=("it is not attested: the dump was never bound to a restore test") ;;
    esac
    if [ "${#PROBLEMS[@]}" -gt 0 ]; then
        refuse "the copy record $COPY_RECORD is not the receipt of this load:" "${PROBLEMS[@]}" "Nothing was loaded."
    fi
# <<< guard: apply-follows-the-copy
    COPY_MOUNT=(-v "$COPY_RECORD:/legacy/copy-record.json:ro")
    APPLY_ARGS=(--apply --copy-record /legacy/copy-record.json --admin-login "$ADMIN_LOGIN")
fi

# >>> guard: output-dir-writable
( umask 077; mkdir -p "$OUTPUT_DIR" ) 2>/dev/null || true
if [ ! -d "$OUTPUT_DIR" ] || [ ! -w "$OUTPUT_DIR" ]; then
    refuse "$OUTPUT_DIR is not a writable directory of this operator's." \
           "The plan and the report of the load are written there; they hold client names. Nothing was touched."
fi
# <<< guard: output-dir-writable
OUTPUT_DIR="$(cd "$OUTPUT_DIR" && pwd)"

compose() { docker compose --env-file "$ENV_FILE" --file "$COMPOSE_FILE" "$@"; }

echo "legacy-import.sh: instance $INSTANCE, object $OBJECT, $([ "$APPLY" = yes ] && echo 'LOAD' || echo 'plan only (dry run)')"
[ "$APPLY" = no ] || echo "legacy-import.sh: under the copy $(record stamp || echo '<unnamed>') (open, attested for import)"

# The container runs as the operator's uid, so the report is the operator's and the owner-only decisions log is readable. Standard
# input is /dev/null: `docker compose run` would otherwise forward the terminal to the container.
STATUS=0
compose run --rm --no-deps -T --user "$(id -u):$(id -g)" \
    -e PYTHONPATH=/app/src -e HOME=/tmp \
    -v "$LOADER_DIR/load.py:/app/scripts/legacy_import/load.py:ro" \
    -v "$LOADER_DIR/inventory.py:/app/scripts/legacy_import/inventory.py:ro" \
    -v "$OBJECTS_ROOT:/legacy/objects:ro" \
    -v "$DECISIONS_LOG:/legacy/decisions_log.json:ro" \
    -v "$OUTPUT_DIR:/legacy/out" \
    "${COPY_MOUNT[@]+"${COPY_MOUNT[@]}"}" \
    --entrypoint python api /app/scripts/legacy_import/load.py \
    --object "$OBJECT" --objects-root /legacy/objects --decisions-log /legacy/decisions_log.json --output-dir /legacy/out \
    "${APPLY_ARGS[@]+"${APPLY_ARGS[@]}"}" </dev/null || STATUS=$?

echo "legacy-import.sh: the loader exited $STATUS; its plan or report is under $OUTPUT_DIR"
exit "$STATUS"
