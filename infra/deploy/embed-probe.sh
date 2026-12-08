#!/usr/bin/env bash
# `FORK-L0-MEASURE` -- how fast the run-time embedder `norm-embed` answers, measured without changing the site.
#
#   infra/deploy/embed-probe.sh copy --label <label> [--count N] [--batches N]
#       starts a COPY of the site's embedder -- the exact image the site's container runs, its memory limit, no network
#       at all -- and sends it the series of `embed_probe.py` from a second container that shares only the copy's
#       loopback; then stops the copy by its id. The site's own embedder is not asked anything.
#   infra/deploy/embed-probe.sh once --label <label>
#       EXACTLY ONE request of 128 tokens to the site's own embedder, from a one-off container on the stack's network:
#       the first request after it sat idle, as the worker's first query of a run meets it. Its memory and swap are read
#       from its cgroup before and after (owner 2026-12-08).
#
# Needs the docker group, not root; reads nothing of the env file. Both containers are pinned to cores 0-3 (the shared
# host's rule); the copy keeps the site's two inference threads. The results go to `$OUT` (default
# `infra/deploy/dumps/measure-l0`, which git ignores): `<label>-latency.tsv`, `<label>-summary.txt`.

set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INSTANCE="${ALPHA_INSTANCE:-newauditmanager}"
OUT="${OUT:-$HERE/dumps/measure-l0}"
CPUS="${PROBE_CPUSET:-0-3}"

refuse() { printf 'embed-probe.sh: REFUSED: %s\n' "$1" >&2; exit 3; }

MODE="${1:-}"; shift || true
LABEL=""; PASS=()
while [ "$#" -gt 0 ]; do
    case "$1" in
        --label) LABEL="${2:-}"; shift 2 ;;
        --count|--batches) PASS+=("$1" "${2:-}"); shift 2 ;;
        *) refuse "unexpected argument: $1" ;;
    esac
done
case "$MODE" in copy|once) ;; *) printf 'usage: embed-probe.sh copy|once --label <label> [--count N] [--batches N]\n' >&2; exit 2 ;; esac
[[ "$LABEL" =~ ^[a-z0-9-]{1,40}$ ]] || refuse "--label is 1..40 of a-z, 0-9 and '-'"
[ "$MODE" = copy ] || [ "${#PASS[@]}" -eq 0 ] || refuse "once takes no --count or --batches: it sends one request"

site="$(docker ps -q --no-trunc --filter "label=com.docker.compose.project=$INSTANCE" \
    --filter label=com.docker.compose.service=norm-embed)"
[ "$(printf '%s' "$site" | grep -c .)" -eq 1 ] || refuse "not exactly one running norm-embed of the project $INSTANCE"
IMAGE="$(docker inspect --format '{{.Image}}' "$site")"
MEMORY="$(docker inspect --format '{{.HostConfig.Memory}}' "$site")"
mkdir -p "$OUT"
probe() {  # the probe in a container of the same image, as this user, writing only to $OUT
    docker run --rm --cpuset-cpus "$CPUS" --memory 512m --user "$(id -u):$(id -g)" \
        -v "$HERE/embed_probe.py:/probe/embed_probe.py:ro" -v "$OUT:/out" --entrypoint python "$@"
}
cgroup_mib() { printf '%s' $(( $(cat "/sys/fs/cgroup/system.slice/docker-$1.scope/$2") / 1048576 )); }

if [ "$MODE" = once ]; then
    network="$(docker inspect --format '{{range $name, $_ := .NetworkSettings.Networks}}{{$name}} {{end}}' "$site" | awk '{print $1}')"
    before="memory $(cgroup_mib "$site" memory.current) MiB, swap $(cgroup_mib "$site" memory.swap.current) MiB"
    probe --network "$network" "$IMAGE" -I /probe/embed_probe.py once --url http://norm-embed:8080 --out /out --label "$LABEL"
    after="memory $(cgroup_mib "$site" memory.current) MiB, swap $(cgroup_mib "$site" memory.swap.current) MiB"
    printf 'site norm-embed before: %s\nsite norm-embed after:  %s\n' "$before" "$after" | tee -a "$OUT/$LABEL-summary.txt"
    exit 0
fi

copy="$(docker run -d --rm --network none --cpuset-cpus "$CPUS" --memory "$MEMORY" --label fork-l0-probe=copy "$IMAGE")"
trap 'docker stop "$copy" >/dev/null 2>&1 || true' EXIT
probe --network "container:$copy" "$IMAGE" -I /probe/embed_probe.py series --url http://127.0.0.1:8080 \
    --out /out --label "$LABEL" --wait 180 "${PASS[@]+"${PASS[@]}"}"
G="/sys/fs/cgroup/system.slice/docker-$copy.scope"
printf 'copy: image %s, memory limit %s MiB, peak %s MiB (anon now %s MiB), swap peak %s MiB; events: %s\n' "${IMAGE:7:12}" \
    $(( MEMORY / 1048576 )) "$(cgroup_mib "$copy" memory.peak)" $(( $(awk '$1 == "anon" {print $2}' "$G/memory.stat") / 1048576 )) \
    "$(cgroup_mib "$copy" memory.swap.peak)" "$(tr '\n' ' ' <"$G/memory.events")" | tee -a "$OUT/$LABEL-summary.txt"
