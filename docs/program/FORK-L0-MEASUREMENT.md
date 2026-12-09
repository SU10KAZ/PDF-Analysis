# FORK-L0-MEASURE — what the fork server takes, measured

Task: `docs/program/tasks/FORK-L0-MEASURE.md`. This note replaces the thesis numbers of `docs/program/FORK_ROADMAP.md`
(«Memory budget», «Latency targets») with measured figures. Each figure names its command, its date and the tree it ran on.

- **The site's tree:** `8e48d3030` (`main`, deployed 2026-12-08 14:55 MSK), object store Cloud.ru (`ALPHA_S3_MODE=external`).
- **The tools' tree:** `72a11e1c3` (`infra/deploy/measure_load.py`, `infra/deploy/embed-probe.sh`, `infra/deploy/embed_probe.py`).
- **Raw output:** `infra/deploy/dumps/measure-l0/` on the host (git ignores it); the summaries are quoted below.

## 1. The host

Measured 2026-12-08 15:12–15:45 MSK, read-only.

| Fact | Value | Command |
|---|---|---|
| CPU | 12 cores | `nproc` |
| RAM | 48 GiB; 30.6 GB available with the stack idle | `infra/deploy/capacity-probe.sh --path root=/` |
| Swap | 4 GiB of **zram** (compressed RAM, not disk), 2.1 GiB used | `swapon --show`; `vm.swappiness` 30 |
| Disk `/` | 512 GiB, 104 GB available | `capacity-probe.sh` |
| Processes outside the stack | about **23 GB** under the account `coder`: editor servers 10.2 GB, the old system's `uvicorn` 3.6 GB, a browser 3.3 GB, agent sessions 3.2 GB | `ps -eo rss,user,comm` summed by user and command |

**Two premises of the older documents are wrong for this host.** `R-146ad` and the comments of `compose.server.yml`,
`alpha.env.example` and the runbook (section 19) speak of a 4 GB host; this one has 48 GiB. The roadmap's budget gives
development on the same host 5 GB; it takes about 23 GB.

**The LLM executor runs outside the containers.** It is the host unit `pdf-analysis-agent.service` (user `coder`); the model
clients it starts are processes in its cgroup, so its cgroup is measured beside the containers.

## 2. Memory and CPU of each service

The source is each service's cgroup (`/sys/fs/cgroup/system.slice/docker-<id>.scope`): `memory.peak` is the kernel's own
highest value since the container started, so no spike between two samples is lost; `memory.current` includes the page cache,
which the kernel takes back before it kills; `anon` is what a limit must clear. `memory.events` `max` counts how often a group
was at its limit, `oom_kill` the processes killed.

### 2.1 Idle, and the peaks so far

`python3 -I infra/deploy/measure_load.py run --out … --unit pdf-analysis-agent.service --interval 10`, 2026-12-08 12:41 UTC:

| Service | Now (MiB) | Anon (MiB) | Swap (MiB) | Kernel peak (MiB) | Peak since | Limit now |
|---|---|---|---|---|---|---|
| postgres | 223 | 33 | 14 | **2 475** | 2026-11-23 — covers the eight legacy loads | none |
| norm-embed | 15 | 6 | **830** | 920 | 2026-11-23 | 1 200 MiB, never reached (`max` 0) |
| api | 207 | 199 | 0 | 212 | 2026-12-08 11:31 (deploy) | none |
| worker | 158 | 151 | 0 | 231 | 2026-12-08 11:31 (deploy) | none |
| web | 177 | 124 | 0 | 188 | 2026-12-08 11:31 (deploy) | none |
| proxy | 19 | 8 | 0 | 32 | 2026-11-30 | none |
| pdf-analysis-agent (host unit) | 140 | 5 | 12 | 680 | 2026-12-04 | none |

No group has an out-of-memory kill.

### 2.2 Seven idle hours

The sampler ran 2026-12-08 12:48–19:48 UTC (2 520 samples, `load-run1/summary.txt`); no analysis ran in that window:

```
name               max current  max anon  max swap  peak*  swap peak*  CPU s  max cores  mean cores  at limit*  oom kills*   (MiB)
api                        211       202         0    214           0    391       0.06        0.02          0           0
norm-embed                 340       331       521    920         830    191       0.03        0.01          0           0
pdf-analysis-agent         246       110        12    680          12    177       0.18        0.01          0           0
postgres                   239        37        14   2475         113    940       0.06        0.04          0           0
proxy                       19         8         0     32           0      1       0.00        0.00          0           0
web                        183       129         0    188           0    183       0.02        0.01          0           0
worker                     229       221         0    231           0   3789       0.36        0.15          0           0
host: min MemAvailable 29247 MiB, min SwapFree 463 of 4095 MiB, max load1 4.89
```

The idle worker spends 0.15 of a core on its polling. The host's swap came within 463 MiB of full in the window; the pressure
is the development processes', not the stack's (the stack's swap is the embedder's 521 MiB).

### 2.3 Under an analysis: not measured, estimated (`R-160n`)

The owner chose not to run an analysis for the measurement (`R-160n`). The worker's peak under a run is estimated from the
deterministic stages already measured on the largest loaded documents, run as the executor runs them:

| Source | What | Peak resident |
|---|---|---|
| `FORK-L9F` | `source_preparation` … `document_context_build`, 719–865 pages | 236–289 MiB the process, 128–280 MiB the PDF precheck child |
| `FORK-L9G` | the crops of a portal bundle: 81–770 pages, real block lists | 301–574 MiB |
| `FORK-L9G` | 2 064 crops of a synthetic ×3 list (beyond the 1 000 IMAGE ceiling) | 766 MiB |

The estimate is the synthetic worst case plus the precheck child, **about 1.05 GiB**. The model stages are not in it: they
hold the windows of text and the answers in the worker while the model runs in the host agent's processes, and nobody has
measured them. For the `api`, an upload of 1 000 pages runs the envelope's two PDF readers, 95–246 MiB each (`FORK-L9F`),
over its 214 MiB: about 0.7 GiB.

## 3. The run-time embedder `norm-embed`

`infra/deploy/embed-probe.sh` sends the worker's own request (`POST /v1/embed`, one text) and times it. The texts are made
from sentences in the register of findings and norm queries and cut by the model's tokenizer to the exact count with its two
special tokens: 128 tokens (the most a norm query has) and 512 tokens (a finding view; the service truncates there).

**The series go to a copy** (owner 2026-12-08): the exact image of the site's container (`afbf22b1d7b2`), its memory limit
(1 200 MiB), its two inference threads, no network, cores 0–3; the site's own embedder is asked **exactly one** request, to
measure the first request after it sat idle.

### 3.1 Alone

`infra/deploy/embed-probe.sh copy --label alone` (200 of each, 5 batches), 2026-12-08 12:44 UTC, load average 1.24:

| Operation | p50 | p95 | max | Target (roadmap) |
|---|---|---|---|---|
| A norm query, 128 tokens | 0.109 s | **0.126 s** | 0.154 s | p95 ≤ 0.5 s — met |
| A finding view, 512 tokens | 0.485 s | **0.541 s** | 0.584 s | p95 ≤ 2 s — met |
| 20 finding views, one after another (as the worker sends them) | 9.05 s | 9.61 s | 9.61 s | — |
| 20 finding views, sent at once | 9.16 s | 9.36 s | 9.36 s | — (the service runs one inference at a time) |

The copy's memory: anon **951 MiB** after the series; it was at its 1 200 MiB limit 475 times — the kernel taking back page
cache — with no out-of-memory kill and no swap.

### 3.2 The first request after idle

`infra/deploy/embed-probe.sh once --label cold`, 2026-12-08 12:44 UTC, the site's embedder idle since its last run:

```
one request of 128 tokens: 0.671s
site norm-embed before: memory 15 MiB, swap 830 MiB
site norm-embed after:  memory 328 MiB, swap 521 MiB
```

The host had moved 830 MiB of the idle embedder to zram; the first query of a run pays about 0.55 s to bring back what it
touches. Once per idle period, well inside the client's 20 s timeout.

### 3.3 Beside LLM workers: not measured (`R-160n`)

No analysis ran, so the series beside LLM workers was not taken. `embed-probe.sh copy --label beside-run` during any later
large run gives it; the alone series leaves room (the query's p95 is a quarter of its target, the view's a quarter).

## 4. Limits (`R-160n`, the owner's choice of 2026-12-09: a margin of about ×3)

| Variable | Value | Against | Margin |
|---|---|---|---|
| `ALPHA_MEM_LIMIT_POSTGRES` | `6g` | the kernel's peak 2 475 MiB over the eight legacy loads; room for `FORK-L5-PG-TUNING` (`shared_buffers` 3 GB in its thesis) | ×2.5 |
| `ALPHA_MEM_LIMIT_API` | `2g` | about 0.7 GiB, an upload of 1 000 pages (estimate, 2.3) | ×2.9 |
| `ALPHA_MEM_LIMIT_WORKER` | `3g` | about 1.05 GiB (**estimate**, 2.3) | ×2.9 |
| `ALPHA_MEM_LIMIT_WEB` | `512m` | 188 MiB, the kernel's peak | ×2.7 |
| `ALPHA_MEM_LIMIT_PROXY` | `256m` | 32 MiB, the kernel's peak | ×8 |
| `ALPHA_MEM_LIMIT_NORM_EMBED` | `1200m`, unchanged | 951 MiB anon on the copy after the series; never at its limit on the site in 15 days | ×1.26 |
| `AUDITMANAGER_WORKER_SLOTS` | `1`, unchanged | one executor connection runs one run at a time; a second slot would need about 1 GiB more for the worker | — |

The sum is 12.9 GiB. The host has 48 GiB, of which development takes about 23 GB and the system about 1.5 GB. A limit is a
ceiling, not a reservation: it takes nothing from the host until a service grows into it, and then only that service is
killed, not the database or the editor.

**How it is applied.** The five values are appended to `alpha.env` as one marked block (`# >>> FORK-L0 memory limits`);
compose reads the last line of a name, and removing the block gives the file back. The owner's helper (outside git) checks
that compose renders exactly these bytes, takes a copy `alpha.before-l0-limits-<UTC>.env`, asks «да» and deploys the running
tree with `deploy-local.sh --sha <HEAD>`, which recreates `postgres`, `api`, `worker`, `web` and `proxy` and runs
`verify-deployed.sh`. Rollback: remove the block and deploy again.

## 5. The roadmap's thesis against these figures

| Thesis | Measured or estimated |
|---|---|
| The host's RAM is the budget (32 GB in `FORK-L5`'s line, 4 GB in `R-146ad`) | 48 GiB |
| Development on the host: 5 GB | about 23 GB |
| api / worker: 1.5 GB / 2.5 GB | 214 MiB idle, about 0.7 GiB with an upload / 231 MiB idle, about 1.05 GiB in a run (estimate); limits 2g / 3g |
| A norm query p95 ≤ 0.5 s, a finding view p95 ≤ 2 s | 0.126 s and 0.541 s alone; beside LLM workers not measured |
| A run of 150 findings and 300 norm queries ≤ 5 min | the embedder's share: 150 × 0.48 s + 300 × 0.11 s ≈ 105 s alone |

**Applied 2026-12-09 07:36 MSK** by the owner (`l0-limits.sh apply`): the running tree `8e48d3030` deployed again,
`verify-deployed.sh` «the deployed stack IS this tree», `DEPLOY OK`. Read afterwards with `docker inspect`
(`HostConfig.Memory`): postgres 6442450944, api 2147483648, worker 3221225472, web 536870912, proxy 268435456, norm-embed
1258291200 (not recreated); every service with a health check healthy, `/login` 200, the worker registered with one slot.

## 6. PostgreSQL's memory settings (`FORK-L5-PG-TUNING`)

`compose.server.yml` starts PostgreSQL with `-c` settings read from `ALPHA_PG_*`; unset, each is PostgreSQL 17's own default,
so other stands are unchanged. The fork's values, from the task card, with one setting and `/dev/shm` added:

| Variable | Value | Why |
|---|---|---|
| `ALPHA_PG_SHARED_BUFFERS` | `3GB` | the database is 2.0 GB (`docker system df -v`, 2026-12-09) and grows with `FORK-L8`'s vectors; a buffer page is taken only when read |
| `ALPHA_PG_WORK_MEM` | `32MB` | per sort or hash of a query |
| `ALPHA_PG_MAINTENANCE_WORK_MEM` | `1GB` | an index build (the HNSW indexes of `FORK-L8`) |
| `ALPHA_PG_AUTOVACUUM_WORK_MEM` | `256MB` | **added**: unset it is `maintenance_work_mem`, and three autovacuum workers at 1 GB each would put the worst case over the 6g limit |
| `ALPHA_PG_EFFECTIVE_CACHE_SIZE` | `12GB` | a planner hint, no memory taken |
| `ALPHA_PG_MAX_CONNECTIONS` | `100` | PostgreSQL's default; one worker slot and the api's pool are far below it |
| `ALPHA_PG_SHM_SIZE` | `1g` | **added**: Docker's 64m `/dev/shm` fails a parallel hash join once `work_mem` is raised |

Worst case under the 6g limit: 3 GB of buffers + 1 GB for one index build + 3 × 256 MB + work_mem for a few dozen sorts ≈
5.4 GB; page cache above it is taken back before anything is killed.

**Checked 2026-12-09** on a throwaway container of the site's PostgreSQL image (no network, `-m 6g --shm-size 1g`): the
server started and `pg_settings` read back 3 GB, 32 MB, 1 GB, 256 MB, 12 GB and 100; `/dev/shm` 1.0G. `docker compose
config` renders the defaults with nothing set and the values with them set.

**Applied 2026-12-09.** `a457e9f22` pushed to `main` with the owner's «да» and deployed by the timer at 07:50 MSK (only
`postgres` recreated, with the defaults). The owner's helper then appended the values to `alpha.env` (block
`# >>> FORK-L5 postgres settings`) and deployed the same tree at 08:05 MSK: `verify-deployed.sh` «the deployed stack IS this
tree (a457e9f22)». Read afterwards: `postgres -c shared_buffers=3GB -c work_mem=32MB -c maintenance_work_mem=1GB -c
autovacuum_work_mem=256MB -c effective_cache_size=12GB -c max_connections=100`, `/dev/shm` 1073741824, limit 6442450944;
every service healthy, `/login` 200, no error in PostgreSQL's log; the worker's LISTEN connection dropped with the restart and
was re-established within a second. Not yet done: the card's «measurement under a run after the change» (no run, `R-160n`).

## 7. The resident embedder `bge-embed` (`FORK-L2-RESIDENT-EMBEDDER`)

`infra/norms-worker/embed_server.py` in the norms-worker image: the corpus' own encoder (`BgeM3Encoder`, `bge-m3-dense-v1`, fp32)
behind `norm-embed`'s protocol. Measured 2026-12-09 05:29 UTC on a copy with no network, `--cpus 8 -m 4g`, 8 threads (the owner
allowed 8 cores once, above the host's 4-core rule for development work), with the same probe and texts as section 3:

```
query 128 tokens: n=200 p50=0.255s p95=0.286s max=0.303s mean=0.255s
view 512 tokens: n=200 p50=0.776s p95=0.856s max=0.920s mean=0.774s
batch of 20 views, one after another: n=5 p50=15.453s p95=15.869s max=15.869s mean=15.153s
batch of 20 views, sent at once: n=5 p50=15.306s p95=15.845s max=15.845s mean=15.324s
copy: peak 2176 MiB, anon 1937 MiB; low 0 high 0 max 0 oom 0 oom_kill 0 oom_group_kill 0
```

Both latency targets are met (p95 0.286 s ≤ 0.5 s, 0.856 s ≤ 2 s), at about 1.6 to 2.3 times the int8 copy's times. The embedder's
share of a run of 150 findings and 300 norm queries is about 150 × 0.77 + 300 × 0.26 ≈ 193 s, under the 5-minute target. The model
loads in about 12 s to 1.7 GiB; the 4g limit leaves ×1.9 over the anon peak.

**A defect found on the way:** the norms-worker image could not load its model as its own user. `ADD --chmod=0444` gave the
directories it created 0444 too, so user 10001 could not enter `/opt/norms-worker/hf`; both build self-checks ran as root. The
night encoder (same image, same user) would have failed the same way; it has never run on this server. Fixed in the Dockerfile
(`chmod -R a+rX`) with a third self-check as the image's user.

**Enabled on the server 2026-12-09** (`63aa0cae4`, the owner's `l2-embed.sh`): `bge-embed` started 09:18 MSK, healthy, limit
4294967296 bytes, 8 CPUs. Quality gate (`python -m auditmanager.norms.semantic_check --url http://bge-embed:8080 --windows 500`,
run in the worker):

```
{"chunking_profile": "characters-v2:1200", "mean_inner_product": 1.0, "min_mean_inner_product": 0.97, "min_self_recall_at_10": 0.9, "p05_inner_product": 1.0, "self_recall_at_10": 0.992, "snapshot": "ns_01M59N8QNBVN91ACA2HCE6VE74", "verdict": "PASS", "windows": 500}
```

The query vectors equal the corpus' (the same model); the 4 windows of 500 outside their own top ten come from the index's
approximate search, not from the model. The worker was switched at 09:40 MSK (`AUDITMANAGER_NORM_EMBED_URL=http://bge-embed:8080`,
read with `docker inspect`), healthy, `/login` 200. `norm-embed` still runs as the way back (`l2-embed.sh back`).

**Left of the card:** removing `norm-embed` and the night encoder (`ALPHA_NORM_EMBED`, `ALPHA_EMBEDDER`, `embed-window.sh` and its
timer) once `bge-embed` has served real runs; the first-install defaults; the latency beside LLM workers (`R-160n`).
