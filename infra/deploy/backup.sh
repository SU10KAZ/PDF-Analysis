#!/usr/bin/env bash
# `FORK-L6-OFFDISK-BACKUPS` (`R-156i`, `R-159q`) -- encrypted copies of this stack off the server's disk.
#
#   infra/deploy/backup.sh init    [--env-file <path>]   create the encrypted repository, once
#   infra/deploy/backup.sh run     [--env-file <path>]   one copy: dump, verify, send, thin out
#   infra/deploy/backup.sh drill   [--env-file <path>]   restore the latest copy into a throwaway place and check it
#   infra/deploy/backup.sh status  [--env-file <path>]   the last copy, the last drill, the timers
#   infra/deploy/backup.sh install [--env-file <path>]   write and enable the nightly and monthly timers (root)
#
# WHAT A COPY IS. The same three things `reset.sh` dumps before a wipe, so one restore path serves both:
# `database.dump` (pg_dump, custom format), `objects/` (the bucket's bytes) and `objects.attrs` (the five attributes
# each object must carry back, `D-17`). A `manifest.json` beside them says what was copied, from which checkout and
# at which migration head. The database is dumped first and the bucket mirrored after it, so every object a dumped
# row refers to is in the mirror (objects are added before their rows commit and removed only by erasure).
#
# WHERE IT GOES (`R-159q`). restic encrypts on this host before anything leaves it, and sends to
# `ALPHA_BACKUP_REPOSITORY`: the prefix `backups/` of the one Cloud.ru bucket. The repository must be a prefix, never
# a bucket root, so it can never be the place the working objects live in (`FORK-LS3`).
#
# STAGING IS KEPT. The mirror lives on in `ALPHA_BACKUP_DIR/staging` between runs, so a night copies only the objects
# that are new, and restic sends only what changed. It costs the bucket's size once on this disk. A run refuses to
# start below `ALPHA_BACKUP_MIN_FREE_GIB` free.
#
# SECRETS. The env file is read as data, never sourced. The repository's keys and the restic password reach restic
# through its process environment only (never an argument, which any user of the host can read), and this script
# never prints them. Losing the restic password loses every copy: it must also be kept OFF this server.
#
# GUARDS ARE DELIMITED BY MARKERS -- `# >>> guard: <name>` / `# <<< guard: <name>` -- and
# `tests/integration/composition/test_backup_script.py` deletes each one from a copy of this file to show the copy
# stops refusing, as for `reset.sh`.
#
# Exit status: 0 done; 2 usage; 3 refused before anything was changed; 4 a step failed (named in the output and in
# the state file `last-failure.json`).

set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
COMPOSE_FILE="$HERE/compose.server.yml"
ENV_FILE="${ALPHA_ENV_FILE:-$HERE/env/alpha.env}"
SYSTEMD_DIR="${BACKUP_SYSTEMD_DIR:-/etc/systemd/system}"
RESTIC="${BACKUP_RESTIC:-restic}"
UNIT_BACKUP=auditmanager-backup
UNIT_DRILL=auditmanager-backup-drill

COMMAND=""

refuse() {
    printf 'backup.sh: REFUSED: %s\n' "$1" >&2
    shift
    [ "$#" -eq 0 ] || printf '  %s\n' "$@" >&2
    exit 3
}

usage() {
    cat >&2 <<'USAGE'
usage: backup.sh (init | run | drill | status | install) [--env-file <path>]

  init      create the encrypted repository at ALPHA_BACKUP_REPOSITORY, once
  run       dump the database and the bucket, verify them, send them, thin out old copies
  drill     restore the latest copy into a throwaway directory and database and check it
  status    the last copy, the last drill and the timers
  install   write the systemd units and enable both timers (run as root)
USAGE
    exit 2
}

# >>> guard: known-options
while [ "$#" -gt 0 ]; do
    case "$1" in
        init|run|drill|status|install)
            [ -z "$COMMAND" ] || refuse "two commands were given: $COMMAND and $1." "Choose one."
            COMMAND="$1"; shift ;;
        --env-file) ENV_FILE="${2:-}"; shift 2 ;;
        -h|--help) usage ;;
        *) refuse "unrecognised argument: $1" "Nothing was read and nothing was touched. Run --help." ;;
    esac
done
# <<< guard: known-options

[ -n "$COMMAND" ] || usage

# >>> guard: env-file-present
if [ ! -r "$ENV_FILE" ]; then
    refuse "the deployment environment $ENV_FILE is missing or unreadable." \
           "It names the instance and the backup repository. See env/alpha.env.example."
fi
# <<< guard: env-file-present

# The file is read as DATA, never sourced (`reset.sh`).
configured() {
    sed -n "s/^[[:space:]]*\(export[[:space:]]\+\)\?$1=//p" "$ENV_FILE" | tail -1 \
        | sed -e 's/^"\(.*\)"$/\1/' -e "s/^'\(.*\)'\$/\1/"
}

INSTANCE="$(configured ALPHA_INSTANCE)"
DATABASE="$(configured POSTGRES_DB)"
DB_USER="$(configured POSTGRES_USER)"
BUCKET="$(configured S3_BUCKET)"
REPOSITORY="$(configured ALPHA_BACKUP_REPOSITORY)"
REPO_KEY_ID="$(configured ALPHA_BACKUP_ACCESS_KEY_ID)"
REPO_SECRET="$(configured ALPHA_BACKUP_SECRET_ACCESS_KEY)"
REPO_REGION="$(configured ALPHA_BACKUP_REGION)"
REPO_PASSWORD="$(configured ALPHA_BACKUP_PASSWORD)"
KEEP_DAILY="$(configured ALPHA_BACKUP_KEEP_DAILY)"; KEEP_DAILY="${KEEP_DAILY:-7}"
KEEP_WEEKLY="$(configured ALPHA_BACKUP_KEEP_WEEKLY)"; KEEP_WEEKLY="${KEEP_WEEKLY:-4}"
KEEP_MONTHLY="$(configured ALPHA_BACKUP_KEEP_MONTHLY)"; KEEP_MONTHLY="${KEEP_MONTHLY:-3}"
SCHEDULE="$(configured ALPHA_BACKUP_SCHEDULE)"; SCHEDULE="${SCHEDULE:-*-*-* 02:30:00}"
DRILL_SCHEDULE="$(configured ALPHA_BACKUP_DRILL_SCHEDULE)"; DRILL_SCHEDULE="${DRILL_SCHEDULE:-*-*-01 05:00:00}"
MIN_FREE_GIB="$(configured ALPHA_BACKUP_MIN_FREE_GIB)"; MIN_FREE_GIB="${MIN_FREE_GIB:-15}"
BACKUP_DIR="$(configured ALPHA_BACKUP_DIR)"; BACKUP_DIR="${BACKUP_DIR:-$HERE/backups}"
STAGING="$BACKUP_DIR/staging"
STATE="$BACKUP_DIR/state"

# >>> guard: instance-configured
if [ -z "$INSTANCE" ] || [ -z "$DATABASE" ] || [ -z "$DB_USER" ] || [ -z "$BUCKET" ]; then
    refuse "$ENV_FILE names no ALPHA_INSTANCE, POSTGRES_DB, POSTGRES_USER or S3_BUCKET." \
           "A half-configured environment is not an instance this script can copy."
fi
# <<< guard: instance-configured

# `FORK-LS3`: the object copy below mirrors the in-stack MinIO through `mc`. With the objects in an external
# bucket it would copy the wrong store and call it a backup. Refused until this script learns that store.
# >>> guard: store-is-in-stack
S3_MODE="$(configured ALPHA_S3_MODE)"
if [ -n "$S3_MODE" ] && [ "$S3_MODE" != local ]; then
    refuse "ALPHA_S3_MODE is '$S3_MODE': the objects are not in the in-stack store this script copies. Nothing was copied."
fi
# <<< guard: store-is-in-stack

# >>> guard: backup-configured
missing=()
[ -n "$REPOSITORY" ] || missing+=(ALPHA_BACKUP_REPOSITORY)
[ -n "$REPO_KEY_ID" ] || missing+=(ALPHA_BACKUP_ACCESS_KEY_ID)
[ -n "$REPO_SECRET" ] || missing+=(ALPHA_BACKUP_SECRET_ACCESS_KEY)
[ -n "$REPO_REGION" ] || missing+=(ALPHA_BACKUP_REGION)
[ -n "$REPO_PASSWORD" ] || missing+=(ALPHA_BACKUP_PASSWORD)
if [ "${#missing[@]}" -gt 0 ]; then
    refuse "the backup repository is not configured: ${missing[*]} unset in $ENV_FILE." \
           "See the FORK-L6 block of env/alpha.env.example. Nothing was touched."
fi
# <<< guard: backup-configured

# >>> guard: repository-is-a-prefix
# `R-159q`: the copies share the one bucket with what `FORK-LS3` will put there. A repository at a bucket root would
# put restic's files among the working objects, and a purge of the working objects among the copies.
case "$REPOSITORY" in
    s3:*://*/*/*) : ;;
    *) refuse "ALPHA_BACKUP_REPOSITORY is not an S3 bucket prefix (s3:https://<host>/<bucket>/<prefix>)." \
              "R-159q: the copies live under a prefix of the bucket, never at its root. Nothing was touched." ;;
esac
# <<< guard: repository-is-a-prefix

# >>> guard: password-strong
if [ "${#REPO_PASSWORD}" -lt 24 ]; then
    refuse "ALPHA_BACKUP_PASSWORD is shorter than 24 characters." \
           "It is the only key to every copy. Generate one: openssl rand -base64 33"
fi
# <<< guard: password-strong

# >>> guard: retention-numeric
for value in "$KEEP_DAILY" "$KEEP_WEEKLY" "$KEEP_MONTHLY" "$MIN_FREE_GIB"; do
    case "$value" in
        ''|*[!0-9]*) refuse "ALPHA_BACKUP_KEEP_* and ALPHA_BACKUP_MIN_FREE_GIB are whole numbers; one is '$value'." ;;
    esac
done
if [ "$KEEP_DAILY" -lt 1 ]; then
    refuse "ALPHA_BACKUP_KEEP_DAILY is 0: the copy just taken would be thinned out at once."
fi
# <<< guard: retention-numeric

# >>> guard: compose-file-present
if [ ! -r "$COMPOSE_FILE" ]; then
    refuse "$COMPOSE_FILE is missing." "Every step reaches the stack through it."
fi
# <<< guard: compose-file-present

compose() { docker compose --env-file "$ENV_FILE" --file "$COMPOSE_FILE" "$@"; }
mc_run() { compose run --rm --no-deps --entrypoint sh "$@"; }
MC_ALIAS='mc --quiet alias set local http://s3:9000 "$MINIO_ROOT_USER" "$MINIO_ROOT_PASSWORD" >/dev/null'

# restic with the repository's secrets in its environment only. A subshell, so they never reach any other command.
restic_() {
    (
        export RESTIC_REPOSITORY="$REPOSITORY" RESTIC_PASSWORD="$REPO_PASSWORD"
        export AWS_ACCESS_KEY_ID="$REPO_KEY_ID" AWS_SECRET_ACCESS_KEY="$REPO_SECRET"
        unset RESTIC_PASSWORD_FILE RESTIC_PASSWORD_COMMAND
        exec "$RESTIC" -o s3.region="$REPO_REGION" -o s3.bucket-lookup=path --quiet "$@"
    )
}

stamp() { date -u +%Y-%m-%dT%H:%M:%SZ; }

# A failure after the guards: recorded, then exit 4. The message names steps and counts, never a value.
fail() {
    mkdir -p "$STATE"
    printf '{"command": "%s", "failed_at": "%s", "reason": "%s"}\n' "$COMMAND" "$(stamp)" "${1//\"/\'}" \
        >"$STATE/last-failure.json"
    printf 'backup.sh: FAILED: %s\n' "$1" >&2
    shift
    [ "$#" -eq 0 ] || printf '  %s\n' "$@" >&2
    exit 4
}

need_restic() {
# >>> guard: restic-present
    if ! command -v "$RESTIC" >/dev/null 2>&1; then
        refuse "restic is not installed on this host." "Install it: sudo apt install restic"
    fi
# <<< guard: restic-present
}

free_gib() { df -P -k "$1" | awk 'NR == 2 { printf "%d", $4 / 1048576 }'; }

need_space() {
    local where="$1" want="$2" have
    mkdir -p "$where"
    have="$(free_gib "$where")"
# >>> guard: free-space
    if [ "$have" -lt "$want" ]; then
        refuse "$where has $have GiB free; this needs at least $want GiB." \
               "Free disk, or lower ALPHA_BACKUP_MIN_FREE_GIB knowingly. Nothing was touched."
    fi
# <<< guard: free-space
}

take_lock() {
    mkdir -p "$STATE"
    exec 9>"$STATE/lock"
# >>> guard: one-at-a-time
    if ! flock --nonblock 9; then
        refuse "another backup.sh run or drill holds $STATE/lock." "Wait for it to end; two copies at once help nobody."
    fi
# <<< guard: one-at-a-time
}

# ------------------------------------------------------------------------------------------------------ init

do_init() {
    need_restic
    if restic_ cat config >/dev/null 2>&1; then
        echo "backup.sh: the repository already exists; nothing to do"
        return 0
    fi
    restic_ init >/dev/null || fail "restic init failed at the configured repository." \
        "Check the repository URL, the key and that the bucket is reachable from this host."
    echo "backup.sh: the encrypted repository is created."
    echo "backup.sh: keep ALPHA_BACKUP_PASSWORD somewhere OFF this server: without it no copy can be read."
}

# ------------------------------------------------------------------------------------------------------ run

do_run() {
    need_restic
    take_lock
    need_space "$BACKUP_DIR" "$MIN_FREE_GIB"
    restic_ cat config >/dev/null 2>&1 || refuse "the repository is not initialised or not reachable." \
        "Run 'backup.sh init' once. Nothing was dumped."

    local started
    started="$(stamp)"
    mkdir -p "$STAGING/objects"
    echo "backup.sh: instance $INSTANCE, copying into $STAGING"

    # 1. The database, first (see the header). Written beside the old dump and moved over it only once it reads back.
    # `--compress=0`: a compressed dump differs in every byte from last night's, so restic would send all of it each
    # time. Uncompressed, its unchanged tables are chunks restic already holds; restic compresses what it sends.
    compose exec -T postgres pg_dump --format=custom --compress=0 --no-owner --no-privileges \
        --username "$DB_USER" --dbname "$DATABASE" >"$STAGING/database.dump.new" \
        || fail "pg_dump failed." "The previous copy in staging is untouched."
    [ -s "$STAGING/database.dump.new" ] || fail "pg_dump wrote an empty file."
    compose exec -T postgres pg_restore --list <"$STAGING/database.dump.new" >/dev/null 2>&1 \
        || fail "the new database dump could not be read back." "A dump nobody read is not a backup."
    mv -f "$STAGING/database.dump.new" "$STAGING/database.dump"
    local head
    head="$(compose exec -T postgres psql --quiet --no-align --tuples-only --username "$DB_USER" --dbname "$DATABASE" \
        --command 'SELECT version_num FROM alembic_version' 2>/dev/null | tr -d '\r[:space:]' || true)"

    # 2. The bucket, mirrored incrementally into the kept staging copy, then its attributes.
    local live mirrored recorded
    live="$(mc_run s3-init -c "$MC_ALIAS; mc --quiet ls --recursive \"local/$BUCKET\" | wc -l" | tr -d '\r[:space:]')"
    mc_run -v "$STAGING/objects:/out" s3-init \
        -c "$MC_ALIAS; mc --quiet mirror --overwrite --remove \"local/$BUCKET\" /out >/dev/null; chmod -R a+rX /out" \
        >/dev/null || fail "mirroring the bucket failed."
    if [ "${live:-x}" = 0 ]; then
        : >"$STAGING/objects.stat.json"
    else
        mc_run s3-init -c "$MC_ALIAS; mc --json stat --recursive \"local/$BUCKET\"" >"$STAGING/objects.stat.json" \
            || fail "reading the objects' attributes failed."
    fi
    compose run --rm --no-deps --user root \
        -v "$STAGING:/dump" -v "$HERE/object_attrs.py:/object_attrs.py:ro" \
        --entrypoint python api /object_attrs.py /dump >/dev/null \
        || fail "object_attrs.py could not turn the attributes into objects.attrs."

    # 3. Verified before anything is sent (`reset.sh`'s checks).
    mirrored="$(find "$STAGING/objects" -type f | wc -l | tr -d '[:space:]')"
    if [ -e "$STAGING/objects.attrs" ]; then recorded="$(grep -c . "$STAGING/objects.attrs" || true)"; else recorded=absent; fi
# >>> guard: copy-verified
    if [ "${live:-x}" != "$mirrored" ] || [ "${live:-x}" != "$recorded" ]; then
        fail "the copy is incomplete: the bucket holds ${live:-?} objects, $mirrored were mirrored, $recorded have attributes." \
             "Nothing was sent. A copy whose bytes lack their attributes restores into an instance that refuses them (D-17)."
    fi
    local tab
    tab="$(printf '\t')"
    if [ "$recorded" != 0 ] && grep -qvE "^[^$tab]+($tab[^$tab]+){5}\$" "$STAGING/objects.attrs"; then
        fail "a row of objects.attrs is missing an attribute." "Nothing was sent."
    fi
# <<< guard: copy-verified
    rm -f "$STAGING/objects.stat.json"

    local commit dump_sha bytes
    commit="$(git -c safe.directory="$(cd "$HERE/../.." && pwd)" -C "$HERE/../.." rev-parse HEAD 2>/dev/null || echo unknown)"
    dump_sha="$(sha256sum "$STAGING/database.dump" | cut -d' ' -f1)"
    bytes="$(du -sb "$STAGING/objects" | cut -f1)"
    cat >"$STAGING/manifest.json" <<JSON
{
  "instance": "$INSTANCE",
  "taken_at": "$started",
  "checkout": "$commit",
  "migration_head": "${head:-unknown}",
  "database_dump_sha256": "$dump_sha",
  "objects": $live,
  "objects_bytes": $bytes
}
JSON

    # 4. Sent, then thinned out. `--host` and the tag pin both to this instance.
    local summary snapshot added
    summary="$(restic_ backup --json --host "$INSTANCE" --tag "$INSTANCE" "$STAGING" | tail -1)" \
        || fail "restic backup failed." "The staging copy is intact; the next run sends it."
    snapshot="$(printf '%s' "$summary" | sed -n 's/.*"snapshot_id":"\([0-9a-f]*\)".*/\1/p')"
    added="$(printf '%s' "$summary" | sed -n 's/.*"data_added":\([0-9]*\).*/\1/p')"
    [ -n "$snapshot" ] || fail "restic backup reported no snapshot."
    restic_ forget --host "$INSTANCE" --tag "$INSTANCE" --keep-daily "$KEEP_DAILY" --keep-weekly "$KEEP_WEEKLY" \
        --keep-monthly "$KEEP_MONTHLY" --prune >/dev/null \
        || fail "restic forget --prune failed after snapshot $snapshot was sent." "The new copy is safe; old ones were not thinned."

    cat >"$STATE/last-backup.json" <<JSON
{
  "instance": "$INSTANCE",
  "started_at": "$started",
  "finished_at": "$(stamp)",
  "snapshot": "$snapshot",
  "migration_head": "${head:-unknown}",
  "objects": $live,
  "objects_bytes": $bytes,
  "data_added_bytes": ${added:-0},
  "keep": {"daily": $KEEP_DAILY, "weekly": $KEEP_WEEKLY, "monthly": $KEEP_MONTHLY}
}
JSON
    rm -f "$STATE/last-failure.json"
    echo "backup.sh: copy $snapshot sent: $live objects, migration head ${head:-unknown}, ${added:-0} new bytes"
}

# ------------------------------------------------------------------------------------------------------ drill

DRILL_CONTAINER=""
DRILL_DIR=""
drill_cleanup() {
    # `-v`: the image declares its data directory a volume, so without it every drill would leave a full anonymous copy
    # of the database (client data) behind on this disk. Measured on the rehearsal, 2026-11-28.
    if [ -n "$DRILL_CONTAINER" ]; then docker rm -f -v "$DRILL_CONTAINER" >/dev/null 2>&1 || true; fi
    if [ -n "$DRILL_DIR" ] && [ -d "$DRILL_DIR" ]; then rm -rf "$DRILL_DIR"; fi
}

do_drill() {
    need_restic
    take_lock
    restic_ cat config >/dev/null 2>&1 || refuse "the repository is not initialised or not reachable."

    local started snapshot_json snapshot path size need
    started="$(stamp)"
    snapshot_json="$(restic_ snapshots --json --host "$INSTANCE" --tag "$INSTANCE" --latest 1)" \
        || fail "restic could not list the snapshots."
    snapshot="$(printf '%s' "$snapshot_json" | sed -n 's/.*"short_id":"\([0-9a-f]*\)".*/\1/p' | tail -1)"
    path="$(printf '%s' "$snapshot_json" | sed -n 's/.*"paths":\["\([^"]*\)"\].*/\1/p' | tail -1)"
    [ -n "$snapshot" ] && [ -n "$path" ] || fail "there is no copy of $INSTANCE to drill."
    size="$(restic_ stats --json --mode restore-size "$snapshot" | sed -n 's/.*"total_size":\([0-9]*\).*/\1/p')"
    need=$(( ${size:-0} / 1073741824 + MIN_FREE_GIB ))
    need_space "$BACKUP_DIR" "$need"

    trap drill_cleanup EXIT
    DRILL_DIR="$BACKUP_DIR/drill-$(date -u +%Y%m%dT%H%M%SZ)"
    mkdir -p "$DRILL_DIR"
    echo "backup.sh: drilling copy $snapshot into $DRILL_DIR"

    # 1. The repository's own check, reading a sample of the data back from the remote.
    restic_ check --read-data-subset=5% >/dev/null || fail "restic check found a damaged repository."
    # 2. The copy, restored.
    restic_ restore "$snapshot:$path" --target "$DRILL_DIR" >/dev/null || fail "restic restore of $snapshot failed."
    local d="$DRILL_DIR"
    for required in "$d/database.dump" "$d/objects.attrs" "$d/objects" "$d/manifest.json"; do
        [ -e "$required" ] || fail "the restored copy has no ${required#"$d/"}."
    done
    # 3. Every object's bytes against the sha256 recorded beside it.
    local rows bad
    rows="$(grep -c . "$d/objects.attrs" || true)"
    bad="$(awk -F'\t' -v root="$d/objects/" '{ print $4 "  " root $1 }' "$d/objects.attrs" | sha256sum --check --quiet 2>/dev/null | grep -c . || true)"
    [ "$(find "$d/objects" -type f | wc -l | tr -d '[:space:]')" = "$rows" ] || fail "the restored objects and objects.attrs disagree in number."
    [ "$bad" = 0 ] || fail "$bad restored objects do not match their recorded sha256."
    # 4. The database, restored into a throwaway PostgreSQL of the stack's own image, with no network.
    local image password head expected tables
    image="$(sed -n 's/^[[:space:]]*image: \${ALPHA_INSTANCE[^}]*}\(-postgres-pgvector:.*\)$/\1/p' "$COMPOSE_FILE" | head -1)"
    [ -n "$image" ] || fail "the compose file names no postgres image."
    image="$INSTANCE$image"
    password="$(head -c 18 /dev/urandom | od -An -tx1 | tr -d ' \n')"
    DRILL_CONTAINER="$(docker run -d --network none -e POSTGRES_PASSWORD="$password" -e POSTGRES_DB=drill "$image")" \
        || fail "the throwaway PostgreSQL could not start."
    local tries=0
    until docker exec "$DRILL_CONTAINER" pg_isready --quiet --host=127.0.0.1 --username=postgres --dbname=drill >/dev/null 2>&1; do
        tries=$((tries + 1)); [ "$tries" -lt 60 ] || fail "the throwaway PostgreSQL did not become ready."
        sleep 1
    done
    docker exec -i "$DRILL_CONTAINER" pg_restore --exit-on-error --clean --if-exists --no-owner --username=postgres --dbname=drill \
        <"$d/database.dump" >/dev/null || fail "pg_restore of the copy into a throwaway database failed."
    head="$(docker exec "$DRILL_CONTAINER" psql --quiet --no-align --tuples-only --username=postgres --dbname=drill \
        --command 'SELECT version_num FROM alembic_version' | tr -d '\r[:space:]')"
    tables="$(docker exec "$DRILL_CONTAINER" psql --quiet --no-align --tuples-only --username=postgres --dbname=drill \
        --command "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public' AND table_type = 'BASE TABLE'" | tr -d '\r[:space:]')"
    expected="$(sed -n 's/.*"migration_head": "\([^"]*\)".*/\1/p' "$d/manifest.json")"
    [ "$head" = "$expected" ] || fail "the restored database is at '$head', the copy's manifest says '$expected'."
    local taken
    taken="$(sed -n 's/.*"taken_at": "\([^"]*\)".*/\1/p' "$d/manifest.json")"
    drill_cleanup
    DRILL_CONTAINER=""; DRILL_DIR=""
    trap - EXIT

    cat >"$STATE/last-drill.json" <<JSON
{
  "instance": "$INSTANCE",
  "started_at": "$started",
  "finished_at": "$(stamp)",
  "snapshot": "$snapshot",
  "copy_taken_at": "$taken",
  "migration_head": "$head",
  "tables": $tables,
  "objects_verified": $rows,
  "restore_size_bytes": ${size:-0},
  "result": "restored and verified"
}
JSON
    cp "$STATE/last-drill.json" "$STATE/drill-$(date -u +%Y%m%dT%H%M%SZ).json"
    rm -f "$STATE/last-failure.json"
    echo "backup.sh: drill passed: copy $snapshot of $taken restores at $head with $tables tables; $rows objects match their sha256"
}

# ------------------------------------------------------------------------------------------------------ status

do_status() {
    local unit enabled active record
    echo "instance      $INSTANCE"
    echo "repository    $REPOSITORY"
    echo "keep          daily $KEEP_DAILY, weekly $KEEP_WEEKLY, monthly $KEEP_MONTHLY"
    for unit in "$UNIT_BACKUP" "$UNIT_DRILL"; do
        enabled="$(systemctl is-enabled "$unit.timer" 2>/dev/null)" || true
        active="$(systemctl is-active "$unit.timer" 2>/dev/null)" || true
        echo "timer         $unit: enabled=${enabled:-no} active=${active:-no}"
    done
    for record in last-backup last-drill last-failure; do
        if [ -r "$STATE/$record.json" ]; then echo "--- $record"; cat "$STATE/$record.json"; else echo "--- $record: none"; fi
    done
}

# ------------------------------------------------------------------------------------------------------ install

do_install() {
# >>> guard: install-as-root
    [ "$(id -u)" -eq 0 ] || [ -n "${BACKUP_SYSTEMD_DIR:-}" ] || refuse "install writes to $SYSTEMD_DIR and enables timers: run it as root."
# <<< guard: install-as-root
    need_restic
    local repo env unit
    repo="$(cd "$HERE/../.." && pwd)"
    env="$(cd "$(dirname "$ENV_FILE")" && pwd)/$(basename "$ENV_FILE")"
    mkdir -p "$SYSTEMD_DIR"
    for unit in "$UNIT_BACKUP.service" "$UNIT_BACKUP.timer" "$UNIT_DRILL.service" "$UNIT_DRILL.timer"; do
        [ -r "$HERE/systemd/$unit" ] || refuse "$HERE/systemd/$unit is missing."
        sed -e "s|@REPO@|$repo|g" -e "s|@ENV_FILE@|$env|g" \
            -e "s|@SCHEDULE@|$SCHEDULE|g" -e "s|@DRILL_SCHEDULE@|$DRILL_SCHEDULE|g" \
            "$HERE/systemd/$unit" >"$SYSTEMD_DIR/$unit"
        echo "backup.sh: wrote $SYSTEMD_DIR/$unit"
    done
    if [ -z "${BACKUP_SYSTEMD_DIR:-}" ]; then
        systemctl daemon-reload
        systemctl enable --now "$UNIT_BACKUP.timer" "$UNIT_DRILL.timer"
        echo "backup.sh: both timers are enabled (copies: $SCHEDULE; drill: $DRILL_SCHEDULE)."
        echo "backup.sh: to stop them: systemctl disable --now $UNIT_BACKUP.timer $UNIT_DRILL.timer (copies are kept)."
    fi
}

case "$COMMAND" in
    init) do_init ;;
    run) do_run ;;
    drill) do_drill ;;
    status) do_status ;;
    install) do_install ;;
esac
