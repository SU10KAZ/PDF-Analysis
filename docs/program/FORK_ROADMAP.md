# Fork roadmap: the work after the first install

This file is the work queue of a **fork** of this repository: the product on its own server. Read it after `AGENTS.md` and before
`docs/program/CURRENT_STATE.md`, which describes the parent's state, not the fork's.

## Where the fork starts

- **The server:** 32 GB RAM, 12 CPU cores, no GPU, at least 200 GB SSD. The development clone and the production checkout
  (`/srv/<instance>`) share one disk (`R-156b`…`R-156e`).
- **The install is one command,** `infra/deploy/first-install.sh` (`infra/deploy/README.md`, `infra/deploy/FIRST-INSTALL-PROMPT.md`).
  - It brings up PostgreSQL 17.11 with pgvector 0.8.6, MinIO, api, worker, web, nginx and `norm-embed`.
  - It imports the norms bundle from the public release named in `infra/norms/bundle-release.lock` (`R-158g`).
  - It turns the semantic norm lookup on after its gates and connects «Этот сервер».
  - It sets up how the fork deploys: a timer on the server pulls `main` within five minutes (`--deploy-mode local`, the default,
    `R-158h`; the owner sets the repository variable `DEPLOY_MODE=local`); `--deploy-mode github` prints the GitHub values instead
    (`R-158f`; `DEPLOYMENT_RUNBOOK.md` section 3).
- **Decisions in force:**
  - `docs/program/OWNER_RULINGS_2026-09-17.md` sections 3.57–3.64: `R-156b`…`R-156o`, `R-157i`…`R-157l`, `R-158f`, `R-158g`;
  - the fork bullets of `ADR-0020` decision 7, `ADR-0021` section 11 and decision 1, `ADR-0022`, `ADR-0006`, and `ADR-0029`
    decisions 4, 8 and 14.
- **The embedding profile for the beta is `bge-m3-dense-v1`** (BGE-M3 F32, 1024 dimensions, `R-156o`). There is no new profile, no migration and no
  corpus rebuild. A larger model is a decision after the beta.

## The order

| Task | Outcome | Depends on |
|---|---|---|
| `FORK-L0-MEASURE` | Measured memory and CPU per service under a 500-page run; embedder p95 alone and beside LLM workers; final limits | the install |
| `FORK-LS3-OBJECT-STORAGE` | Objects move from MinIO to Cloud.ru Object Storage (`R-159m`) | `FORK-L0-MEASURE` |
| `FORK-L5-PG-TUNING` | PostgreSQL tuned for 32 GB; memory limits from L0 | `FORK-L0-MEASURE` |
| `FORK-L8-PRECEDENT-SEARCH` | Exact precedent scan made cheap: `halfvec(1024)`, the 24-month window in SQL | `FORK-L0-MEASURE` |
| `FORK-L2-RESIDENT-EMBEDDER` | A resident BGE-M3 F32 embedder replaces `norm-embed` and the night encoder | `FORK-L0-MEASURE` |
| `FORK-L3-PRECEDENTS-ON-THE-FLY` | Precedent vectors at decision and run time; the night window removed; critic examples for every observation. **A1 released (2026-12-09): the encode pass through `bge-embed` replaces the night window. B built: the flow encodes the critic's observations as the run's probes. A2 (contract, with C's texts) remains** | `FORK-L2-RESIDENT-EMBEDDER`, `FORK-L8-PRECEDENT-SEARCH` |
| `FORK-L6-OFFDISK-BACKUPS` | Encrypted off-disk copies with a restore drill. **Built (`51804eb88`), not enabled: the owner ruled no off-disk copies (`R-159r`); a disk loss loses everything** | — |
| `FORK-L9-LEGACY-IMPORT` | PDF-proverka's documents and expert decisions in the fork; the old system frozen on day X (`R-159a`…`R-159g`) | `FORK-LS3-OBJECT-STORAGE` or freed disk, `FORK-L2-RESIDENT-EMBEDDER`, `FORK-L8-PRECEDENT-SEARCH`, the ИРД section slice (built, `FORK-L9A-IRD-SECTION`) |

- LS3, L5 and L8 run in parallel. L8 owns the migration head during its wave.
- L3 comes after L8 because both touch `src/auditmanager/precedents/vectors/intents.py`.
- L9 brings PDF-proverka's data, the first client data. It therefore starts only after L6, with the one-off copy of `R-88`/`R-110`. It needs a migration only for a provenance table, and it takes the migration head only after L8's wave.
- `FORK-L9D-LEGACY-REDECISIONS` (`R-159v`, `R-159w`, approved 2026-11-30) lets an object be loaded while PDF-proverka still works on it: a repeat pass appends a changed decision instead of refusing it. It takes the migration head (`0074`). Deployed on 2026-12-03 (`a4b360795`).
- `FORK-L9E-PDF-OBJECT-STREAMS` (`R-159x`…`R-159z`, approved 2026-12-03) comes before the load of 214: nine of its versions were refused `pdf_reader_limits` because the readers parsed an object stream again for every lookup. Each is now parsed once; the reading limit is unchanged. No migration.
- `FORK-L9F-PAGE-QUOTA-1000` (`R-160c`, `R-160d`, approved 2026-12-04) comes before the load of 297 and 314: three of their versions have 719 to 865 pages and the upload refused more than 500. After a measurement of how they are read and prepared for analysis, the page quota is 1 000 for an upload, its analysis and its export; comparison keeps 500 pages of its own. No migration and no contract change. Task file: `docs/program/tasks/FORK-L9F-PAGE-QUOTA-1000.md`. **Published:** `fa5689dce` pushed to `main` on 2026-12-04 at 10:49 MSK with the owner's «да» (`R-160e`). **Next, its own task (`R-160f`):** the block ceilings of a portal bundle (3 000 blocks, 1 000 IMAGE blocks; about 640 to 700 pages at the owner's export density) are measured and raised separately. **Loaded (2026-12-04 to 2026-12-06):** all eight objects of PDF-proverka are in the fork, 1 265 versions and 50 362 decisions, 23 versions refused for a page without text; the five versions over 500 pages are among the loaded, the two of Stories included (the task file's «Correction»). The last five loads were run by the agent under `R-160g`.
- `FORK-LS3-OBJECT-STORAGE` **is done (2026-12-08)**: the site runs on Cloud.ru (`ALPHA_S3_MODE=external`) after a stop of 10 minutes; the move fingerprint of 32 706 objects was equal on both sides; the in-stack MinIO and its volume are removed (`R-160m`), which freed 23 GB (the disk 81 % used, 98 GB free). The objects now exist only in the bucket `auditmanager` (no off-disk copy, `R-159r`). The bucket stays as issued: versioning `Suspended`, the erasure tools delete by version id (`R-160k`); the key, which lists 23 buckets, is used as issued (`R-160l`). The rehearsal from the site's image passed 2 070 calls with one attempt, so `max_attempts` stays 1. The task file has the evidence.
- `FORK-L0-MEASURE` (2026-12-08/09): the host is 48 GiB and 12 cores, development on it takes about 23 GB; the embedder answers a norm query in 0.126 s and a finding view in 0.541 s at p95 alone. **No analysis was run (`R-160n`)**: the worker's peak is an estimate (about 1.05 GiB) and the embedder beside LLM workers is not measured. Limits chosen: postgres 6g, api 2g, worker 3g, web 512m, proxy 256m; norm-embed 1200m and one worker slot unchanged. Applied on the server 2026-12-09 07:36 MSK (verify-deployed passed). Note: `docs/program/FORK-L0-MEASUREMENT.md`.
- `FORK-L5-PG-TUNING` **is done (2026-12-09)**: compose passes PostgreSQL's memory settings from `ALPHA_PG_*` (unset = PostgreSQL's defaults); on this server shared_buffers 3GB, work_mem 32MB, maintenance_work_mem 1GB, autovacuum_work_mem 256MB, effective_cache_size 12GB, max_connections 100, `/dev/shm` 1g under the 6g limit. `a457e9f22` in `main`. The measurement under a run waits for a run (`R-160n`). Note: `docs/program/FORK-L0-MEASUREMENT.md` section 6.
- `FORK-L2-RESIDENT-EMBEDDER` **in service (2026-12-09)**: `bge-embed` (the corpus' own fp32 BGE-M3, 4g, 8 CPUs) answers the worker's norm queries since 09:40 MSK; quality gate PASS (mean 1.0, self-recall@10 0.992); query p95 0.286 s, view p95 0.856 s on a copy. Fixed on the way: the norms-worker image could not load its model as its own user. `norm-embed` stays as the way back; its removal and the night encoder's follow once `bge-embed` has served real runs. Note: `docs/program/FORK-L0-MEASUREMENT.md` section 7.
- `FORK-L8-PRECEDENT-SEARCH` **deployed (2026-12-09)**: migration `0075_precedent_halfvec` stores the precedent vectors as `halfvec(1024)` read in the row (plain storage, `toast_tuple_target = 8160`); the run pass's scan keeps only cases last decided inside the 24 months. Synthetic 240 000 cases × 150 findings on 4 cores: 9.7 s (was 24.6 s with the old scan text), the vectors read once, no temporary file. The timer's deploy of `821038555` was refused `[stand_copy_fresh]`, and after `FORK-LS3` the copy's `inventory-s3` could not list the external bucket; fixed in `2106af669`, released by the owner's copy run (copy `20261209T135138Z`, 4 min 45 s down). Record: `docs/program/tasks/FORK-L8-PRECEDENT-SEARCH.md`.
- `FORK-L9G-BLOCK-CEILINGS` (`R-160f`, `R-160h`): the block ceilings of a portal bundle. **Measured 2026-12-06:** no block list of the old system is over a ceiling; carried to 1 000 pages, 22 of the 192 lists of a hundred pages or more would pass 3 000 blocks and 15 would pass 1 000 IMAGE blocks; 2 000 crops cost a run 4 to 5 minutes and 0.5 to 0.7 GiB; more than 1 000 IMAGE blocks would also need the analysis bounds raised. **Built 2026-12-06 (`R-160h`):** a bundle holds 6 000 blocks (3 000 before) in a `_blocks.json` of up to 8 MiB, and the Excel export reads as many; IMAGE blocks stay 1 000. No migration and no contract version. **Published:** `f90cd0d85` pushed to `main` on 2026-12-06 at 15:20 MSK with the owner's «да», deployed by 15:26 MSK. Task file: `docs/program/tasks/FORK-L9G-BLOCK-CEILINGS.md`.

## Memory budget (a thesis; the figures of FORK-L0-MEASURE are in `docs/program/FORK-L0-MEASUREMENT.md`)

| Consumer | Limit |
|---|---|
| OS, docker, journald, sshd | 1.5 GB |
| PostgreSQL | 6 GB (`shared_buffers` 3 GB) |
| MinIO | 0 (removed by LS3, 2026-12-08) |
| api / worker | 1.5 GB / 2.5 GB |
| web + proxy | 0.75 GB |
| embedder (after L2) | 4 GB hard, at most 8 of 12 cores, `oom_score_adj` 1000 |
| image builds at deploy | 3 GB |
| development on the same host | 5 GB |
| page cache | the rest |

## Latency targets (FORK-L0-MEASURE checks them)

| Operation | Target |
|---|---|
| A norm query (up to 128 tokens) | p95 ≤ 0.5 s |
| A finding view (up to 512 tokens) | p95 ≤ 2 s |
| A run of 150 findings and 300 norm queries | ≤ 5 min, beside LLM workers |
| A precedent pass at 240,000 cases in one section | ≤ 30 s |

## Open decisions of the fork's owner (ask by poll, `AGENTS.md` section 7.2)

| Question | When |
|---|---|
| Who is the fork's release integrator for `main` | before the first `main` publication |
| Day X, when PDF-proverka becomes read-only (`R-159b`) | **answered: 2026-12-06 (`R-160i`)**; no last pass was needed, the difference was nil |
| The embedding model after the beta | after the beta |

## Rules that matter most here

- A push to `main` is a deployment.
- Secrets live only in `infra/deploy/env/*.env` on the server.
- Nothing is put by hand into `/srv/<instance>`.
- One heavy run at a time; measure disk and RAM first.
- Never stop processes by name; stop them by confirmed PID.
- A full `make gate` runs only on the owner's direct order.
