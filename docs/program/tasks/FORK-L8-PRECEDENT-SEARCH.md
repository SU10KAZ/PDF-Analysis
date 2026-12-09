# Task FORK-L8-PRECEDENT-SEARCH — keep the precedent scan exact and make it cheap

## Outcome
`R-157i` and `R-157j` are implemented as written in `ADR-0029` decision 8 (the fork amendment of 2026-11-19):
- `decision_memory_embedding.embedding` and `decision_memory_probe.embedding` are `halfvec(1024)`, with a unit-norm CHECK of 5e-4 on those columns;
- the encoder still runs fp32, and the worker rounds values only when it writes them;
- the distance stays cosine `<=>`; never `<#>` on half vectors;
- the run pass's `_SCAN` (`src/auditmanager/precedents/run_pass/reads.py`) reads only cases with `current_decided_at` inside the 24-month window, which is a superset of the cases that vote;
- the counter `EXCLUDED_OUTSIDE_WINDOW` stays truthful;
- `candidate_context.py` keeps reading all active cases, with no window;
- an index serves selecting a section's cases (section, data class, status, latest decision);
- `EXPLAIN (ANALYZE, BUFFERS)` shows each section's vectors read once per pass; TOAST is checked, using `SET STORAGE PLAIN` if needed.

## Owner and paths
The fork's precedents lane:
- `db/migrations/**` (this lane owns the migration head during its wave);
- `src/auditmanager/precedents/run_pass/reads.py`, `precedents/candidate_context.py`, `precedents/vectors/intents.py` (literals and casts);
- their tests.

## Depends on
- `FORK-L0-MEASURE`.

## Inputs
- Measured on the 61,573 fp32 vectors of the norms bundle: the cosine error after half rounding is ≤ 6.3e-5, and 0 of 1,298 pairs near the thresholds cross them.
- The inner product on half vectors erred by up to 1.16e-4 and crossed 0.85 twice.
- Thresholds 0.85 / 0.75 / 0.92 are unchanged.
- Volume: at most about 240,000 cases in the window, about 0.5 GB of half vectors (`R-157j`).

## Checks
- Migration upgrade and downgrade on a throwaway database.
- The precedents tests: votes, card, P5, critic input.
- A synthetic run: 240,000 unit vectors in one section and 150 findings; the pass takes ≤ 30 s.

## Integration and rollback
The downgrade migration returns the columns to `vector(1024)`. Approximate search (HNSW or a prefilter) stays rejected unless the owner decides otherwise, with a recall check on the replay.

## Enumerator ownership
- enumerated_set_changed: no

## Captured premise evidence
- premise: none

## Historical evidence
- correction_mode: none

## Publication authority
- development_target: origin/dev
- origin_main_authority: none; the fork's delegated release integrator publishes main

## Design as found (2026-12-09, started after FORK-L2)

- The tables (`0064_precedents_seal`): `decision_memory_embedding.embedding vector(1024) NOT NULL` and
  `decision_memory_probe.embedding vector(1024) NULL`, each with `CHECK (abs(vector_norm(embedding) - 1.0) <= 0.0001)`; no vector index.
- Writes cast `CAST(:vector AS vector)` in `precedents/vectors/repository.py` (lines ~119, ~150); `candidate_context.py` casts the
  query the same way (~53, ~55). The SQL cast to `halfvec` happens in the database, so the worker still holds fp32 and rounds only
  on write (`R-157i`).
- The scan `_SCAN` (`run_pass/reads.py`) already filters section, data class, active status and `cosine >= floor` in SQL, so the
  Python counters only ever see what it returns. The window: `votes.months_before(as_of, 24)` (calendar months); a case whose
  `current_decided_at` (`decision_memory_case_current`, the latest decision) is before it can have no vote in the window, so
  `current_decided_at >= window_start` is a superset of the voters and `EXCLUDED_OUTSIDE_WINDOW` stays truthful for what is returned.
- `decision_memory_case_current` computes the latest decision and status per case with `DISTINCT ON` over all rows; indexes
  today: `decision_memory_case (section_code, category)`, `decision_memory_decision (case_id, decided_at)`,
  `decision_memory_status_event (case_id, created_at)`.
- On this server the night encoder was never installed, so the tables are most likely empty: the migration's rewrite costs nothing
  now. Not verified (no database access from the agent).

## Result (2026-12-09)

What changed:
- `0075_precedent_halfvec`: both embedding columns `halfvec(1024)`, `SET STORAGE PLAIN`, the unit-norm CHECK `abs(l2_norm(embedding) - 1) <= 5e-4`
  under the same names; both tables `toast_tuple_target = 8160`; three indexes: `decision_memory_case (section_code, data_class)`, the
  latest status event and the latest decision of a case in the order of `decision_memory_case_current`. Downgrade: `vector(1024)` with every
  vector renormalised, the 1e-4 CHECK, default storage and TOAST target, indexes dropped.
- **Found while measuring, beyond the design above:** a plain 2 KB vector still leaves the row over PostgreSQL's 2 KB TOAST threshold, so
  the toaster moved the row's *other* values out of line: on the synthetic corpus every row had `case_id`, both digests and `model_revision`
  in TOAST (90 MB), and the scan's join on `case_id` read TOAST for each case. `toast_tuple_target = 8160` keeps the ~2.2 KB row whole (TOAST
  8 KB, the table 671 MB instead of 803 MB).
- `run_pass/reads.py` `_SCAN`: `c.current_decided_at >= :window_start` (`months_before(now, 24)`, passed from `evaluation.evaluate_run`), and
  the latest content revision as `NOT EXISTS (a newer revision)` instead of the `max(revision)` join. The join was estimated at 50 rows
  instead of 240 000, so the planner put the probes outside and re-read all 240 000 vectors from a temporary file once per probe (temp read
  9.2 M blocks). Rewritten, the vectors are scanned once and the probes kept in memory. The two forms return the same pairs (checked by
  `EXCEPT` on the corpus; the embedding's foreign key holds the content row of its revision).
- Casts `CAST(:vector AS halfvec(1024))` in `vectors/repository.py` and `candidate_context.py` (the implicit `vector → halfvec` cast
  already made them work; explicit, the comparison does not depend on operator resolution). `candidate_context.py` keeps no window.
- `EXCLUDED_OUTSIDE_WINDOW` and the other exclusion counters are read only by tests; hints and the card take the votes. The scan's
  superset therefore changes no answer.

Measured on a throwaway PostgreSQL 17 / pgvector 0.8.6, 4 cores (cpuset 0-3), shared_buffers 1 GB, work_mem 32 MB; 240 000 active cases of
one section, decisions spread over 700 days, random unit vectors; 150 done probes; floor 0.75:

| Scan | Time | Temp read | Note |
|---|---|---|---|
| the old text + window | 24.6 s / 23.7 s | 9.2 M blocks | vectors materialised and re-read per probe |
| `NOT EXISTS` (committed) | 10.0 s / 9.7 s | 0 | one parallel pass over the vectors; probes memoised |

Of the 9.7 s, about 8 s are the 36 M cosine computations in the leader process (the distance sits above the `Gather`): the scan grows
linearly with cases × findings. The migration on that corpus: down 7 s, up 5 s; after the round trip every vector's cosine to the original
is 1 and the largest norm error 3.6e-5.

Checks run (throwaway database):
- `tests/integration/db/test_precedent_halfvec_migration.py` (new): a stored fp32 vector converted, plain, not toasted, the 5e-4 bound
  refuses 1e-3, downgrade and upgrade again — passed.
- `tests/integration/precedents`, `tests/unit/precedents`, `test_precedents_seal_migration.py`, `test_memory_forget_precedent_tables.py`,
  `test_schema_invariant_inventory.py` (resealed: indexes 552 → 555; the column and constraint digests move), `test_schema_coverage.py` —
  539 passed; 1 failed `test_advice.py::test_the_core_imports_no_other_bounded_context`, which fails the same without this change.
- `tests/integration/recovery`, `test_migration_lifecycle.py`: passed except `test_product_purge::…event_type…` and
  `test_synthetic_drill_compare::…two_clones…`, both failing the same without this change; S3- and `psql`-dependent tests cannot run on this
  host (errors at setup).
- Not run: ruff and mypy (not installed in the virtual environment).

Not done here: deployment (needs the owner's «да» for the SHA; the migration runs in the deploy step); `EXPLAIN` on the server's real data.

## Release (2026-12-09)

- `821038555` was pushed to `origin/main` with the owner's «да». The timer's deploy ended with status 3 before the build: the
  checkout moved to `821038555`, every container kept running the previous images, the database stayed at `0074`. The
  deploy log is root-only; the reason follows from the code: `deploy.sh`'s guard `stand-copy-fresh` refuses a deploy that migrates
  a stand holding real data (the `real_data` marker, written on 2026-11-30 by `FORK-L9C`'s import attestation) without an open copy
  attested `publish <this SHA>` and dumped at most 24 hours before (`R-146t`). `FORK-L9D` met the same refusal and released through
  the owner's `.local/handoff/l9-release.sh run` (copy, restore test, `attest … publish`, `deploy-local.sh --sha`, `resume`).
- That way was closed by `FORK-LS3`: with `ALPHA_S3_MODE=external`, `copy-serve.sh inventory-s3` refused (it listed only the
  in-stack MinIO), and both `attest` (`inventory-taken`) and `restore-test.sh` (`inventory-matches-record`) need the inventory.
  No migration could be released on this server.
- Fix (owner's poll, 2026-12-09: «Достроить опись»): in `external` mode `list_bucket` runs a read-only program in a one-off `api`
  container (`--no-deps`) with the site's own `S3StorageSettings.from_env()`, prints `<key>\t<size>\t<etag>` (the ETag unquoted, as
  mc's), ends with a line saying the listing is whole, and the shell refuses a listing without it or with any other line
  (`inventory-read`). `capacity` counts the external bucket the same way. An unknown `ALPHA_S3_MODE` word still refuses.
- Checked, and not: `docker compose start api` with the base file only (as `copy-serve.sh resume` calls it) starts `api` although its
  `s3` dependency has no container -- shown on a throwaway compose project with compose 2.40.3, so `resume` needs no overlay.
  The listing against Cloud.ru itself is not run from here (no access to the server's environment); the program is checked against a
  stand-in client, and the shell against the `docker` stub.
- Tests: `tests/integration/composition/test_stand_copy_refusals.py` (the external inventory; five ways a listing is not whole; an
  unknown mode; the program against a stand-in client; the cut-short case shown able to fail by deleting the completeness check)
  175 passed, 2 skipped; `test_stand_copy_fresh.py`, `test_default_credential_gate.py`, `norms/bundle/test_copy_record.py` 166 passed.
- The release: the fix's commit is pushed (its own deploy is refused the same way, which moves the checkout to the fixed
  `copy-serve.sh`), then the owner runs `sudo bash .local/handoff/l9-release.sh run`: the site stops for the dump, the restore test runs,
  the copy is attested for the published SHA, `deploy-local.sh` deploys it, the site resumes.
- **Released 2026-12-09.** `2106af669` pushed with the owner's «да»; its timer deploy was refused the same way, moving the checkout
  to the fixed `copy-serve.sh`. The owner's `sudo bash .local/handoff/l9-release.sh run` then took copy `20261209T135138Z`, restored it,
  attested it for `2106af669`, deployed and resumed: «Простой: 4 мин 45 с. Версия базы: была 0074_legacy_redecisions, стала
  0075_precedent_halfvec. ГОТОВО: выпуск 2106af669693 развёрнут.» The script prints ГОТОВО only after `deploy-local.sh` returned 0, whose
  remote block ends with `verify-deployed.sh` for the same tree. Read from here afterwards: `/srv/newauditmanager` HEAD `2106af669`;
  `api`, `web`, `worker` recreated and healthy, `/healthz` 200; `migrate` exited 0. Not read from here: the column types and the plan on
  the real data (no database access from the agent).
