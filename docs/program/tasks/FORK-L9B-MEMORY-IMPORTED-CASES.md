# Task FORK-L9B-MEMORY-IMPORTED-CASES — imported cases in decision memory

**Status:** approved by the owner on 2026-11-27 (`R-159l`, «Утверждаю, делай»); built on branch `docs/fork-l9-legacy-import`.

## Outcome
Decision memory accepts PDF-proverka's 49,241 expert decisions (`R-159a`, `R-159h`…`R-159j`) as **imported cases**:
- no product origin (run, observation, finding), and no document when the source had none;
- authored by the service account «Импорт из старой системы» (`R-159d`);
- embedded like any case, and shown to the precedents pass and the critic as examples (`R-157k`);
- never a decision authority (`ADR-0027` decision 3).

## Why the current memory refuses them (facts, migration `0059`)
- **`decision_memory_case`.** All six origins are NOT NULL: `origin_observation_id`, `origin_finding_uid`, `origin_project_uid`, `origin_document_uid`, `origin_version_uid` and `origin_run_id`.
- **`decision_memory_decision`.** `source_decision_id` (a ledger event `dec_`) is NOT NULL and UNIQUE. A legacy decision has no ledger event.
- **`decision_memory_content`.** `stage_id`, `analysis_profile_id`, `prompt_bundle_id` and `provider_mode` (`live`/`recorded`) are NOT NULL, and `recommendation_text` is 1..4000 characters.
- **`decision_memory_norm_ref`.** It needs a page and a quote; a legacy reference is a bare string («СП 30.13330.2020, п. 13.21»), present on 33,989 decisions.
- **Fabricating a run or finding to fill these is forbidden** (`AGENTS.md` section 4: no fabricated identity; a version without a PDF cannot have a run).

## Shape
**Migration `0072_decision_memory_imported`** (the next free number; it takes the head outside `FORK-L8`'s wave):
- `decision_memory_case.origin_source`, `product` | `legacy_import`, default `product`.
  - The six origins become NULL-able. A CHECK holds that `product` has all six; `legacy_import` has no observation, finding or run, and has a project, document and version together or none of them.
  - Every existing row stays `product` and unchanged.
- **New table `decision_memory_legacy_origin`** (KEEP, immutable):
  - `case_id` (PK, FK), `source_system` (`pdf-proverka`), the legacy object id, document code, version id and item id (UNIQUE together, the idempotency key), `import_batch_id`;
  - `legacy_reviewer`: the expert's name, which `R-159d` keeps;
  - `legacy_norm_refs text[]` and `legacy_page`;
  - `text_source` (`log`/`latest`, `R-159i`) and `full_reason` for the 10 reasons over 4,000 characters.
- `decision_memory_decision.source_decision_id` may be NULL only when `origin_kind = 'imported'` (CHECK).
- `decision_memory_content.provider_mode += 'legacy'`. `analysis_profile_id`, `prompt_bundle_id` and `recommendation_text` may be NULL only with `legacy`, and `stage_id` is `legacy`.
- The forget guard and the guard on INSERT (`0061`, `0064`) cover the new table, and `scripts/recovery` classifies it KEEP. The schema inventory and the grants are resealed.

**Write path:** `decision_memory.public.import_legacy_case(...)`, the only writer of the new kind.
- It is idempotent on the legacy key: a repeat returns the existing case. It refuses a key whose content differs.
- It creates the case, its content revision 1, the decision (`origin_kind` `imported`, author the service account, `decided_at` the legacy date) and its text (the reason), with `crop_state` `none_available` and no evidence rows.
- It queues an encoder intent like a captured case. `data_class` is `real`.
- Mapping: legacy severity to the five codes one to one (two misspellings normalised). The category is kept as written, cut to 64 characters; 2,748 distinct values were measured. An empty section becomes NULL.

**Readers:**
- `precedents/candidate_context.py`: `k.origin_run_id <> :run_id` becomes `IS DISTINCT FROM`. With NULL the current text silently drops every imported case.
- `_CURRENT_CASE`, `run_pass/reads.py` and their models accept NULL origins and a NULL `source_decision_id`.
- `reads.py` and `listDecisionMemoryCases`: `origin_project_uid` becomes nullable, and `origin_source` is added. This is a minor contract version (an additive member plus one requirement relaxed, with a strict-reading note as in `R-154h`), with the client regenerated and the web pins updated.

## Proposed addendum to `ADR-0027` (applied only after the owner's approval)
> **2026-11-26 — imported cases (`R-159a`…`R-159k`, `FORK-L9-LEGACY-IMPORT`).** A case may come from PDF-proverka instead of a product decision: `origin_source = legacy_import`.
> - It has no observation, finding or run, and a document only when one was imported. Its provenance (legacy key, the expert's name, the norm strings, the import batch) is a KEEP table.
> - Its decision has no ledger event; it is `origin_kind` `imported`, authored by the service account «Импорт из старой системы».
> - It is real data (`data_class` `real`), embedded and offered as an example like any case, and, like any case, it is never a decision authority (decision 3).
> - Decisions 2, 5 and 6 hold unchanged: the erase leaves it, its content is append-only with forget, and the context's boundary is the same.
> - Revisit trigger «real client data is about to enter the memory (`D-291`)» is met by this addendum.

## Checks
- Migration `0072` up, down and up on a throwaway PostgreSQL, with the existing rows unchanged.
- Unit and integration tests of `import_legacy_case`: idempotence, a refused conflict, the CHECKs, and forget on an imported case.
- The candidate scan returns an imported case; this test is red on the current `<>`.
- The contract suites, `api:verify` and the web `tsc` for the nullable `origin_project_uid`.
- The purge, schema coverage and blob audit classification.

## Integration and rollback
- Migration `0072` downgrades only while no `legacy_import` case exists.
- An import batch is withdrawn through the memory's own withdraw, which is append-only; a full rollback is the one-off copy of `R-88` taken before the first load.

## Enumerator ownership
- enumerated_set_changed: yes (`provider_mode`, `origin_source`)

## Captured premise evidence
- premise: migration `0059` NOT NULL origins and content fields; `candidate_context.py` line 40 `<>`; legacy counts from `.local/legacy-import/inventory-2026-11-26` (2026-11-26)

## Historical evidence
- correction_mode: none

## Publication authority
- development_target: a local branch; the fork's `origin` has no `dev`, and `main` deploys by the local timer (`R-158h`)
- origin_main_authority: none; the fork's delegated release integrator publishes main

## Build record (2026-11-27)
- **Commits on `docs/fork-l9-legacy-import`:**
  - `8d65ee44d` the records;
  - `b4fbf56b6` migration `0072` with its registries;
  - `a4339e5c6` `import_legacy_case` and the readers;
  - `cb8f8eb8d` contract `1.61.0` and the web client;
  - `496c46803` `FRONTEND_LOCK`.
- **Deviation: no encoder intent in the write path.** The precedents backfill (`add_intents_for_new_cases`) queues an imported case like any case, and the memory imports nothing of the precedents core (`ADR-0027` decision 6).
- **Readers fixed beyond the plan:**
  - votes: an imported case is never "the same run", and cases without a version are not one version for the cap;
  - the critic's comment locks skip a case without an observation;
  - `COALESCE(recommendation_text, '')` in the vectors and the critic.
- **Verified 2026-11-27 (after the owner gave this account Docker access).** Throwaway containers from the project images were used: `newauditmanager-postgres-pgvector:17.11-v0.8.6-8ee86c9` and MinIO. The production containers were not touched.
  - `test_decision_memory_imported_migration.py`: 8 passed.
  - Fixes from that run (`6c9fa801a`, `e73e9757a`):
    - the schema inventory resealed at `0072`: relations +1, columns +14, constraints +18, indexes +3, triggers +2;
    - the four legacy key columns listed as non-identity;
    - `infra/deploy/apply-grants.sh` regenerated (SELECT and INSERT on the new table);
    - the table counts of the grant and purge classifications set to 172, KEEP 71, memory 16 and append-only 99.
  - `tests/integration/{db,decisions,precedents,recovery}`: 2,013 passed, 23 failed, 7 errors. All 30 fail identically on the base `2de17a6bc`; no new failure. This run used `psql` 16.15 extracted from the Ubuntu package into the session folder.
  - The unit and contract suites of the build: 1,204 passed and 5 pre-existing failures (see above).
  - Web with node 22.23.1 (the official tarball, checksum checked) after `npm ci`:
    - `tsc --noEmit` 0;
    - `api:verify` OK, 333 operations;
    - eslint on the changed files: 0 errors;
    - vitest 471 files and 8,250 tests passed.
  - Not run: a browser journey, `next build` and the full `make gate`.
