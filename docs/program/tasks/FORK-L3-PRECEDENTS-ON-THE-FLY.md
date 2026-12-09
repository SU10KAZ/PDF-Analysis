# Task FORK-L3-PRECEDENTS-ON-THE-FLY — precedent vectors at decision and run time

## Outcome
- **At capture:** the resident embedder encodes a case when the expert decides it.
- **At probe time:** the flow's observations are encoded once, in one batch, before the critic stage and outside the locked section (`R-157k`).
  - The vectors are kept as the run's probes, and the precedent pass reuses them.
  - `candidate_context.py` takes the probe vector, so the critic gets examples for every observation, not only for word-for-word repeats.
  - An embedder failure gives `query_vector_unavailable` with its reason, and the critic runs without examples.
- **The night window is removed:** the code, the timer, the exchange volume and the UI texts. The «Векторы» pause stays.

## Owner and paths
The fork's precedents lane: `src/auditmanager/precedents/**`, `src/auditmanager/runs/extended_review.py` (the flow before the critic), `src/auditmanager/decision_memory/**` capture hooks, the web texts of the pause, and the tests.

## Depends on
- `FORK-L2-RESIDENT-EMBEDDER`.
- `FORK-L8-PRECEDENT-SEARCH`: both touch `precedents/vectors/intents.py`.

## Inputs
`ADR-0029` decisions 8 and 14 (the fork bullets and the amendments of 2026-11-19); `R-157k`, `R-157l`.

## Checks
- The precedents and runs tests.
- The web unit tests and `tsc` for the changed texts.
- A run on the server whose critic shows examples for new texts.

## Integration and rollback
The switch `critic_context` stays off by default. If the embedder is down, the stack keeps working without vectors.

## Enumerator ownership
- enumerated_set_changed: no

## Captured premise evidence
- premise: none

## Historical evidence
- correction_mode: none

## Publication authority
- development_target: origin/dev
- origin_main_authority: none; the fork's delegated release integrator publishes main

## Design (2026-12-09, started after FORK-L8's release)

Found (map of the night window: `precedents/vectors/{window,window_pass,exchange,wait,control,intents,repository}.py`; the worker's
housekeeping loop `bootstrap/composition.py` ~:440; the host timer `infra/deploy/embed-window.sh` and its systemd units; the compose
service `embedder` and volume `embed-exchange`; the claim gate in `jobs/repository.py` ~:275 and `comparison/work/gates.py`; the run
wait cause `vector_window`; the web lines in `entities/decision-memory/model/precedents.ts` and `run-wait-cells.ts`):
- No intent is written at capture: the window pass backfills intents (`add_intents_for_new_cases`) and the vector lands only through
  `repository.import_vectors`. Probes are made only by the precedent pass after publication (`run_pass/store.ensure_probes`), keyed by
  `finding_uid`; the flow critic's inputs are keyed by observation id.
- `bge-embed` truncates a text over 512 tokens; the night encoder sets it aside and the worker poisons it (`ADR-0029` decision 8).
- The worker reaches `bge-embed` through `AUDITMANAGER_NORM_EMBED_URL`; `norms/semantic.embed_text` sends one text and is not public.

Stages (one task, separate commits):
- **A. The encode pass replaces the night window.** A worker housekeeping pass, every tick unless «Векторы» is paused: backfill
  intents, take pending intent and probe texts, encode them through `bge-embed` in batches of at most 32, poison a text over 512
  tokens (the server returns each text's token count), store through `import_vectors`, then run the precedent pass. Removed: the window
  state machine, the exchange, the `embedder` service and volume, `embed-window.sh` and its units, `ALPHA_EMBEDDER*`, the claim gate
  and the run wait cause `vector_window`, the night texts of the web. No schema change: `vector_control.window_state` stays `closed`
  and the `vector_window` setting is no longer read (a later migration may drop them).
- **B. Examples for every observation.** The flow encodes its observations' `finding_v1` views once, in one batch, before the critic
  stage and outside the locked section; the vectors are stored so `candidate_context` uses them as the query vector and the precedent
  pass reuses them by `input_sha256`; an embedder failure is `query_vector_unavailable` with its reason.
- **C. Texts of temporary decision 2** (the critic's «до переезда» line, `until_move`) go with B.

Stage A is split so that the contract moves in a commit of its own:
- **A1 (no contract change):** the encode pass, the client, the removal of the night window's code, deployment and web texts.
- **A2 (contract):** `VectorControl`'s window fields, the run wait cause `vector_window`, the `vector_window` setting, `wait.py`, the claim
  gates and `window.py`, with a contract version bump and the web regenerated.

## Stage A1 — result (2026-12-09)

- **The encode pass** `precedents/vectors/encode_pass.py` (`VectorEncodePass`) rides the worker's housekeeping pass whenever
  `AUDITMANAGER_NORM_EMBED_URL` is set (the server's worker has `http://bge-embed:8080`). A round runs in a thread of its own, so connection
  probes never wait for the encoder. Each round: backfill intents; unless paused, take up to 32 texts (probes first), deduplicated by digest;
  encode; store with `import_vectors`. The hooks run in the loop's thread at its next call: `PrecedentPass.after_probes` after probes,
  `after_import` (fresh runs again) after case vectors, at most hourly. The next round starts after max(15 s, the last round's time), so
  `bge-embed` is busy about half the time during a backlog. A night window left `draining`/`encoding` is closed.
- **The client** `precedents/vectors/embedder.py` (`HttpEmbedder`):
  - checks `/healthz` identity each round, so the int8 `norm-embed` is refused, ERROR-logged, with a 5-minute backoff;
  - posts batches of 8; a text over 512 tokens (by the server's `token_counts`) is poisoned `token_limit_exceeded`;
  - a batch answered HTTP 5xx, 400 or 413 is asked again text by text, and only a text failing alone counts an attempt, so one text
    never holds the queue;
  - a transport or identity fault, or a path the service does not serve, counts nothing.
  - `intents.vector_from_values` holds the numbers to the night encoder's bytes (float32 big-endian, unit norm, digest of the bytes).
- **`bge-embed`** answers `token_counts` (`infra/norms-worker/embed_server.py`). `deploy.sh` puts the server file's digest into the service's
  environment (`EMBED_SERVER_SHA256`), so a deploy recreates it when the file changes.
- **Removed:**
  - `window_pass.py`, `exchange.py`, `infra/norms-worker/embed_intents.py`, `infra/deploy/embed-window.sh` and its systemd units;
  - the compose service `embedder`, the volume `embed-exchange`, the worker's `AUDITMANAGER_EMBED_DIR` and mount;
  - `ALPHA_EMBEDDER*` in `deploy.sh`, `verify-deployed.sh` (section 6 kept as a retired number) and `alpha.env.example`;
  - the exchange functions of `intents.py`, and their tests.
  - The README section is rewritten.
- **Web:** the line under the list reads «Прецеденты считаются и появятся через несколько минут» (or the pause, or a failed pass). The run's
  precedents are asked for again each minute while absent. Release note `0.34.1`.
- **Host facts (read-only, 2026-12-09):**
  - The embed-window timer was never installed on the server, so the window never encoded there.
  - The volume `newauditmanager-embed-exchange` is left orphaned by compose; removing it is the owner's.
  - The image `newauditmanager-embedder` is **in use by `bge-embed`** and must stay.
- **Checks run** (nice + taskset 0-3, a throwaway PG at head `0075`):
  - `tests/unit/precedents`, `tests/unit/norms/test_bge_embed_server.py`, `tests/unit/bootstrap/test_precedents_wiring.py`, the
    `tests/integration/jobs` vector suites and `tests/integration/precedents`: 468 passed. 1 failed, pre-existing:
    `test_advice::test_the_core_imports_no_other_bounded_context` on `candidate_context.py`.
  - Compose tests: `test_compose_log_and_memory_limits`, `test_session_register_volume`, `test_worker_composition` pass.
    `test_session_register_volume` and `test_worker_composition` were already red at the base (`norm-embed`/`bge-embed` missing from the
    block set, `AUDITMANAGER_NORM_EMBED_URL` worker-only) and are fixed in the lines this change touched.
  - `test_compose_flag_forwarding`: the new tests pass. 8 tests fail, pre-existing: `AUDITMANAGER_V2_FLOW_REPAIR` and `AUDITMANAGER_V2_QUALITY`
    are read by `runs/preflight.py` since 2026-11-13 and are not forwarded.
  - Deploy scripts: `test_deploy_script_refusals`, `test_deploy_s3_mode`, the verify-deployed suites and `test_deployed_stack_probe` pass.
    `test_settings_defaults` and `test_composition_root` pass with S3 variables set. `test_deploy_image_identity` cannot run here: `deploy.sh`
    stops at `stand_dir_unsearchable` (the host's `/srv/auditmanager-copy` is root-only), so the build path without the removed
    `1-embedder` step is proved by `bash -n` only.
  - The client against the real `embed_server.py` handler on localhost (a fake model): identity accepted and a foreign one refused, batches,
    the over-limit count, the exact float32 bytes (`tests/unit/norms/test_bge_embed_server.py`, 12 passed).
  - Release notes form and loader pass.
  - Web: 33 vitest cases, `tsc`, eslint on the touched files.
  - Not run: ruff and mypy (not installed in `.venv`).
- **Rollback:** revert the commit. The night window's states and setting are still in the schema and the contract (A2 removes them), so
  the reverted code finds them as it left them.

## Stage A1 — release (2026-12-09)

- `3e4321d2c` was pushed to `origin/main` with the owner's «да»: a fast-forward from `2106af669`, together with the docs commit `1766b61da`.
  No migration, so the timer deployed it itself. `worker`, `api`, `web` and `bge-embed` were recreated at 17:51:50 and are healthy. The
  worker registered as `0.34.1`; it has no `AUDITMANAGER_EMBED_DIR`, and `bge-embed` carries `EMBED_SERVER_SHA256`.
- **Found after the release:** for 6 minutes the worker logged no line about the vectors, and `bge-embed` got no `POST /v1/embed`, only its
  own health checks. A paused pass and an empty queue were silent by design, so the log could not tell them from a pass that does not run.
  **Fix:** the worker logs at start which address encodes the vectors, and the pass logs one INFO line when its state changes (paused,
  queue empty).
- `0daa030d4` (the fix) was pushed with the owner's «да» and deployed at 18:05 (worker restarted 15:05:31Z). The worker log:
  `precedents' vectors: encoded as the queue fills, through http://bge-embed:8080`, then
  `precedents' vectors: paused («Векторы»); the queue still fills and nothing is encoded until they are resumed`.
  **«Векторы» are paused on the server.** The pass is wired and waits. Resuming is the administrator's action (the pause menu of the top
  strip); about 49,000 imported cases are then encoded over hours.
