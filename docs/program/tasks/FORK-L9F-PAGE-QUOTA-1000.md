# FORK-L9F-PAGE-QUOTA-1000 — an upload and its analysis admit 1 000 pages; comparison keeps 500

**Authority:** `R-160c` (measure documents of 700 to 900 pages, then raise the quota for every upload; `R-160b` withdrawn) and `R-160d` (1 000 pages for the upload and its analysis; comparison stays at 500). Owner's message and poll answer of 2026-12-04, `docs/program/OWNER_RULINGS_2026-09-17.md` sections 3.79 and 3.80.

## Outcome
A document of up to 1 000 pages is accepted by the upload envelope, read by a run's precheck, priced by the cost estimate, analysed and exported. Three versions of the legacy objects 297 and 314 that the 500-page quota refused can be loaded. Comparison of versions keeps a quota of 500 pages of its own and names it in its refusal. No time, memory or size limit moved.

## What was measured (2026-12-04, read-only, one-off containers of the stand image, no network)
The five legacy versions over 500 pages, with the page bound lifted for the measurement only (`AUDITMANAGER_INTAKE_RELAXED=1`) and every sandbox limit the product's own.

**The upload envelope** (`inspect_pdf(require_text=True)`; each of its two readers has 2 GiB and 120 s):

| Version | Object | Pages | PDF, MiB | Result | Whole check | PDFium read | Stage read | Peak address space |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `ПД-00542664-АОВ` `v001` | 297 | 770 | 39 | accepted | 10.9 s | 7.2 s | 4.0 s | 159 MiB |
| `ПД-00580716-СР0` `v001` | 314 | 719 | 44 | accepted | 2.3 s | 1.2 s | 1.4 s | 95 MiB |
| `ПД-00580716-ЭОМ_0-3` `v001` | 314 | 865 | 44 | accepted | 9.3 s | 7.2 s | 1.8 s | 246 MiB |
| `005-01._МР-1586-00-П-ПЗ4` `v001` | Stories | 545 | 43 | refused: pages 543 to 545 have no text | 2.6 s | 2.8 s | 1.2 s | 124 MiB |
| `035._MP-1586-00-П-ООС1` `v001` | Stories | 776 | 72 | refused: pages 5 and 6 have no text | 0.2 s | 2.4 s | 1.2 s | 152 MiB |

The two of Stories pass the page rule and then break the text rule (`every_page_has_extractable_text`), so they stay out under `R-160a`; Stories does not wait for this change. **Wrong for the loader's path, corrected 2026-12-06 (the section «Correction» below): both were loaded.**

**A run's deterministic stages**, called as the executor calls them (`run_stage` with the worker's handlers, a throwaway S3):

| Version | Pages | Characters | `source_preparation` | `page_geometry_extraction` | `document_context_build` | Longest silence | Peak resident (process / precheck child) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `ПД-00542664-АОВ` | 770 | 1 560 394 | 177.9 s | 210.4 s | 1.6 s | 6.6 s | 276 / 217 MiB |
| `ПД-00580716-СР0` | 719 | 373 518 | 31.4 s | 32.7 s | 0.2 s | 2.5 s | 236 / 128 MiB |
| `ПД-00580716-ЭОМ_0-3` | 865 | 783 051 | 194.9 s | 208.0 s | 0.8 s | 27.8 s | 289 / 280 MiB |

Against the limits these stages run under: the precheck child's 1 800 s of wall clock and 180 s a page (`PdfPrecheckLimits`), 1 800 s of silence outside model calls (`ATTEMPT_LOCAL_SILENCE_SECONDS`), a 1.5 GiB address space for the child.

**The page images of a v2 run of a PDF without portal blocks** (`prepare_native_page_sources`, every page):

| Version | Pages | Time | Slowest page | Images stored | Largest image | Skipped |
| --- | --- | --- | --- | --- | --- | --- |
| `ПД-00542664-АОВ` | 770 | 63.3 s | 0.8 s | 129.7 MiB | 0.61 MiB | 0 |
| `ПД-00580716-СР0` | 719 | 58.0 s | 0.3 s | 110.2 MiB | 0.53 MiB | 0 |
| `ПД-00580716-ЭОМ_0-3` | 865 | 78.3 s | 1.8 s | 161.4 MiB | 1.04 MiB | 0 |

**Not measured:** the model stages. They need paid provider calls and the throwaway stand has no provider. From the code: the text of the three documents is 0.37 to 1.67 million PDFium characters, under twelve windows' worth for the primary model; the v2 estimate grows with the page count (`runs/preflight.py`: one comprehensive call a page), so these documents are estimated at about 1.3 to 1.5 times a 500-page document of the same text. The owner sees the estimate before a run starts.

## Where the bound was
Not in the database (`ck_document_version_page_count` is `page_count >= 1` since migration 0044; the comparison tables since 0045) and not in the OpenAPI schema (every page field has `minimum: 1` only; the two `"maximum": 500` are the price-list `limit`). It was a number repeated in application modules that may not import one another.

## What was built
- **The quota.** `ingest.envelope.MAX_PAGES` and `PdfPrecheckLimits.max_pages` are `quota(1000, …)`; `analysis.extended.core.SECTION_MAX_TEXT_PAGES` (and through it `estimate.MAX_TEXT_PAGES` and the native-page ceiling), the section bound in `runs/cost_policy.py` and `exports.xlsx.source_labels._MAX_PAGES` are 1 000. 1 000 pages are 63 windows of 16 and at most 1 000 native-page sources, so `SECTION_MAX_WINDOWS` and `SECTION_MAX_SOURCES` did not move.
- **Comparison keeps 500, as its own bound.** `ingest.comparison_pdf.envelope.MAX_COMPARISON_PAGES = quota(500, …)` replaces the portal's constant in the comparison policy and in the batch limits' assertion. A comparison upload over it is refused with the portal's field and message and the comparison's bound, `1 <= page_count <= 500` (`_portal._page_count_refusal(minimum, maximum)`); before, the refusal would have named the portal's 1 000. `comparison.version_reader.MAX_VERSION_PAGES` and the limits beside it were already comparison's own and are unchanged: a published version of 501 to 1 000 pages is refused there as `version_page_count_invalid`.
- **The framing of a long document.** A text request allows 12 000 characters for the page banners of 500 pages (`PAGE_FRAMING_ALLOWANCE_CHARACTERS`); 1 000 empty pages frame to 22 974. The allowance is left alone, so every document of at most 500 pages keeps its per-call budget and its windows. `analysis.text.budget.page_framing_reserve(page_count)` is 24 characters for each page past the 500th, and `text_window_policy(page_count=…)` takes it off the call budget, whichever figure that is (the ceiling's, the relaxed sizing or a consent's); the executor passes the text layer's page count. The estimate already counts 32 characters a page.
- **The site.** `PC01_UPLOAD_ENVELOPE.maxPages` is 1000, and the upload panel's rule and summary say so. `comparisonMaxPages: 500` gives a comparison upload's refusal its own sentence: «Число страниц PDF вне допустимых границ для сравнения версий: от 1 до 500.»
- **Fixtures and recorded journeys.** `portal_bundle.generated.bundle_with_pages(count, max_pages=…)` takes the product's quota for the block list and for the generator's own validation (the synthetic corpus keeps its freeze value, 500, and its committed manifests). The browser journey's generated input is `bundle_1001_pages.zip` (`tools/fixtures/build_journey_inputs.py`, `tests/e2e/pc01/journey/manifest.json`). The W13 response baseline's record 20 stays byte for byte as captured: the journey sends 1 001 pages and the comparison projects the record's bound to 1 000 in memory, as it projects the contract version (`tests/characterization/w13_baseline/README.md`, the amendment of 2026-12-04); `test_envelope_differential.py` reads the same record with the same projection.
- **Release note:** `release-notes/0.34.0.json` revision 3, one `improved` item on the object screen.
- No contract, migration, dependency, `VERSION` or time/memory limit changes. `contracts/api/v1/openapi.json` is untouched: its two mentions of 500 pages are the dated history of `W55B` in `info.description`.

## Paths
`src/auditmanager/ingest/{envelope,bundle_envelope}.py`, `src/auditmanager/ingest/comparison_pdf/{envelope,limits}.py`, `src/auditmanager/analysis/stages/pdf_precheck.py`, `src/auditmanager/analysis/extended/core.py`, `src/auditmanager/analysis/text/{budget,windows}.py`, `src/auditmanager/runs/{cost_policy,executor}.py`, `src/auditmanager/exports/xlsx/source_labels.py`, `src/auditmanager/comparison/version_reader.py` (a comment), `web/src/entities/document-version/model/upload-envelope.ts`, `web/src/shared/ui/states.tsx` (a comment), `tools/fixtures/build_journey_inputs.py`, `tools/fixtures/portal_bundle/generated.py`, `release-notes/0.34.0.json`, the tests named under «Checks», this file, `docs/program/FORK_ROADMAP.md`, `docs/program/OWNER_RULINGS_2026-09-17.md`.

## Checks run (2026-12-04)
Run one process at a time on four cores at low priority (the owner's limit for the shared host, 2026-12-04), against a throwaway PostgreSQL and S3 for the tests that need them. Whole directories were not run; the selection is the tests that pin the changed numbers and the tests that import the changed modules.

| Check | Result |
| --- | --- |
| `tests/unit/ingest/test_page_quota.py` (new) | 20 passed |
| Unit tests that pin the quota: `test_intake_mode`, `comparison_pdf/test_reading`, `test_pdf_precheck_limits`, `test_section_run_bounds`, `test_text_windows`, `test_recognised_input`, `test_cost_policy`, `test_cost_preflight`, comparison's `test_page_limits`, `test_page_bound`, `test_comparison_records_migration_text` | 264 passed, 1 failed; the failure was a test still pinned at 501 pages, rewritten, its file then 20 passed |
| The other 23 unit files that import the changed modules (`analysis_extended`, `runs`, `jobs`, `test_pdf_precheck`) | 489 passed, 1 failed: `test_v3_bundle_digest_is_what_it_was_before_the_original_review_was_added`, red on the base too (below) |
| Integration, upload: `test_negative_envelope`, `test_bundle_envelope`, `test_envelope_through_the_service` | 129 passed after a fix of the bundle generator (its own validation ran under 500 pages) |
| Integration: `test_envelope_differential`, `test_input_budget_calibration`, `test_xlsx_source_labels` | 101 passed after record 20 was bound to the 1 001-page hand case |
| Integration: `qa_w55b/test_p1_upload_to_version`, `p02_journey/test_explicit_failures` | 27 passed |
| `tests/characterization/w13_baseline` | record 20 and the new projection test pass; 83 passed and 16 failed, the same 16 as on the base (below) |
| `tests/e2e/test_pc01_journey_conformance.py` | passed |
| `tests/contract/test_alpha_acceptance_command.py` | passed on the commit `b7bd58772` (84 passed together with the release-note form and `test_page_quota.py`); on the uncommitted tree one test failed because the command refuses a checkout with uncommitted changes |
| `tests/contract/release_notes`, `tests/contract/program`, `test_doc_prose_facts`, `test_object_streams` | 113 passed, 2 failed, both red on the base too (below) |
| `tools/fixtures/build_portal_bundles.py --check`, `build_ar_corpus.py --check`, `build_journey_inputs.py --check` | OK |
| Web: `upload-envelope`, `upload-failure`, `widgets`, `version-upload-screen`, `envelope-encoding-and-delivery`, the rendered-language guard; `tsc`, `eslint` | 143 passed; no output from either tool |
| `git diff --check` | clean |

**Mutations, each seen red in `test_page_quota.py`:** the reserve dropped from `text_window_policy`; the comparison refusal handed back to the portal's wording; 500 put back in `envelope.MAX_PAGES`; 1 000 put in `MAX_COMPARISON_PAGES` (the batch limits' assertion stops the import); the frame taken as 20 characters instead of 24. In the W13 suite: the projection of record 20 dropped, and both the record's comparison and the projection's own test went red.

**Red before this task and not repaired by it** (each reproduced on the base `35e05c9f5` with the same command):
- `tests/characterization/w13_baseline`: the journey stops at `appendDecision` with `dependency_credential_refused`. `decisions.ledger._DECISION_RECORDED` is one per process and the journey builds its second application, the one with the wrong storage secret, last, so the decision-memory port reads the block index with that secret. With the good application built last (a verification-only plug-in, not committed) the journey completes and 16 comparisons differ, on the base and on this tree alike (records 03 to 07, 13, 32, 34 and their controls).
- `test_original_deterministic.py::test_v3_bundle_digest_is_what_it_was_before_the_original_review_was_added`: its pinned digest was already stale.
- `test_process_acceleration.py::CurrentStateTest::test_archive_is_the_exact_base_document_and_live_entry_is_short` (122 lines against 120) and `test_wave_governance.py::test_task_files_added_after_process_reform_satisfy_the_rules` (twelve older task files; this file satisfies the rules).
- `test_portal_policy_unchanged::test_the_set_policy_is_not_wired_into_the_portal_path`.

**Not run:** `make gate`, whole test directories, the browser journey, and the model stages on a long document.

## Known limits
- **The model stages of a run are not measured on such documents** (above). A volume of more than twelve windows' worth of text is refused at the start without a cost consent, as before, whatever its page count (`MAX_ANALYSIS_WINDOWS` did not move).
- **A portal bundle is also bounded by its blocks.** `bundle_envelope.MAX_BLOCKS` (3 000) and `MAX_IMAGE_BLOCKS` (1 000) did not move. At the density of the owner's export (about 2 150 blocks and 783 IMAGE blocks at 500 pages, `W55B-JUDGE-X` X-12) a bundle passes them up to about 640 to 700 pages; a denser or longer one is refused `blocks_count`, by name. Raising them is a separate decision with its own measurement (the crops of a run: `D-171`, `D-175`). ~~The three legacy versions are bare PDFs loaded by the legacy loader and are not affected.~~ Wrong, corrected 2026-12-06: the loader uploads every version as the portal bundle it is on disk, so the ceilings applied to the five long versions too, and all five were under them (the section «Correction» below).
- **Comparison is at 500 pages** by the ruling, until it is measured on long pairs.
- **A v3 run whose cost consent was taken before this release must be estimated again.** `analysis/extended/core.py` is one of the files `workflow.review_bundle_digest` hashes, so its `rules_sha256` moves with this change, as with any edit of that file; such a run is refused `extended_rules_changed_requires_consent` at its start, and a saved v3 workflow is not resumed (`extended_saved_workflow_source_changed`). Nothing stored is altered.
- The column comment of `document_version.page_count` (migration 0021: «at most 500 pages») is stale since 0044 and is not rewritten here: no migration.
- The synthetic corpus' own envelope (`tools/fixtures/ar_corpus/envelope.py`, `portal_bundle/portal_format.py`) keeps 500 pages, the value its committed manifests were built with.

## Enumerator ownership
- enumerated_set_changed: no

## Captured premise evidence
- premise: on the base the upload envelope's page quota is 500, an application constant

### P-01 — the quota on the base
- captured_at: 2026-12-04
- command: `git show 35e05c9f5:src/auditmanager/ingest/envelope.py | grep -n "^MAX_PAGES"`
- captured_output:
  ```text
  168:MAX_PAGES: Final[int] = quota(500, 2**31 - 1)
  ```
- interpretation: the complete output; one constant, lifted only by the relaxed intake mode

## Historical evidence
- correction_mode: none

The W13 record `20-uploadDocument.refusal.page_count` is not edited; the suite projects its bound in memory (`tests/characterization/w13_baseline/README.md`, the amendment of 2026-12-04).

## Publication authority
- development_target: none
- origin_main_authority: none; the fork has only `main`, and its integrator pushes there after the owner's «да» for the exact SHA

## Integration and rollback
A fast-forward of `main` after the owner's «да» for the exact SHA; no migration, so the host timer deploys it with no copy and no stop for one. Then the owner loads 297 and 314 with `l9-copy.sh run <object>`. Rollback is a revert of the commit: a version of more than 500 pages stored meanwhile stays stored and readable (the database has no upper bound), is refused by a reverted run's precheck (`pdf_precheck_limits`) and by a reverted estimate, and nothing else depends on it.

## Published and deployed (2026-12-04)
- The owner's «Да, отправляй (Рекомендую)» for `fa5689dce938e71c96767cd053289a459bae3058` (`R-160e`). Rechecked before the push: clean tree, remote `main` = `2d7b4328a`, fast-forward. Pushed at 10:49 MSK. No dress rehearsal on a stand and no local web build (the owner's load limit; named in the poll).
- The host timer deployed it by 10:52 MSK: the `api` and `web` images were built at 10:50, `api`, `worker` and `web` were recreated and are healthy, `migrate` and `release-notes` exited 0, the site answers (`/login` 200).
- Read from the new `api` image in a one-off container without network: upload 1 000, precheck 1 000, section 1 000, comparison 500, `page_framing_reserve(1000)` 12 000; `release-notes/0.34.0.json` revision 3. The service run of the note loader printed `inserted=0 appended=0 unchanged=90 older=0`: the database already held what the image carries, after the owner-role run that `deploy.sh` makes before `up`.
- Not read: the timer's log, the owner-role run's own output and `verify-deployed.sh` (root-only; the owner's `l9-release.sh check`).
- `R-160f`: the block ceilings of a portal bundle are a separate measured task.
- Open: the owner's load of 297 and 314 (`l9-copy.sh run 297_Sobytie_6_2_Donstroy`, `l9-copy.sh run 314_Sobytie_6_1_Donstroy`).

## The owner's loads of 297 and 314 (2026-12-04 and 2026-12-05)
From the owner's pasted output of `l9-copy.sh run`; the reports under `/srv/newauditmanager/infra/deploy/legacy-import` are root-only and were not read.

| Object | Loaded | Planned | Versions loaded | Refused | Without a PDF | Decisions imported (with / without a document) | Load step | Site stopped |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `297_Sobytie_6_2_Donstroy` | 2026-12-04, copy `20261204T193907Z` | 144 | 142 | 2 | 42 | 7 318 (5 061 / 2 257) | 13 min 31 s | 15 min 44 s |
| `314_Sobytie_6_1_Donstroy` | 2026-12-05, copy `20261205T161422Z` | 120 | 119 | 1 | 17 | 5 429 (4 496 / 933) | 7 min 57 s | 10 min 15 s |

- Every planned version is loaded or refused by name, and the three refusals are the versions with a page without text (`ПД-ОО542664-ВК0-1` and `СТУ_ПБ_Изм.№2` of 297, `СТУ_Изм.№2_соглас.МЧС_Событие_6.1_Раменки_03.12.25` of 314; `R-160a`). So the three versions of 719 to 865 pages are loaded.
- Against the rehearsal of 2026-12-04 (`FORK-L9E-PDF-OBJECT-STREAMS.md`): 297 has one more version loaded (141 to 142) and 98 more decisions with a document (4 963 to 5 061), the decisions of `ПД-00542664-АОВ`; 314 has two more versions (117 to 119) and 107 fewer decisions without a document (1 040 to 933), the 18 and 89 of `ПД-00580716-СР0` and `ПД-00580716-ЭОМ_0-3`. 314 has 26 more decisions than at the rehearsal (5 403 to 5 429): PDF-proverka is in use.
- After the second load: `api`, `worker` and `web` healthy, `/login` 200 (read 2026-12-05, 21:54 MSK).

## Correction (2026-12-06): the two long documents of Stories were loadable, and the long versions are bundles
The measurement above judged the five PDFs alone, with `inspect_pdf(require_text=True)`. The legacy loader does not upload a PDF alone: `scripts/legacy_import/load.py` uploads each version as its portal bundle (`upload_bundle`, `upload_next_version`), and the bundle envelope reads the PDF with `require_text=False` and accepts a page without text when a text block of the bundle covers it (`ingest/bundle_envelope.py`). Two statements made from that measurement were therefore wrong:

- **«The two of Stories stay out under `R-160a`; Stories does not wait for this change».** `005-01._МР-1586-00-П-ПЗ4` (545 pages) and `035._MP-1586-00-П-ООС1` (776 pages) were loaded on 2026-12-06 with the rest of Stories: 110 of 110 planned versions, no refusal. At the rehearsal of 2026-12-04 they were the two refusals of Stories, for the page quota. Stories did wait for this release; it was loaded after it.
- **«The three legacy versions are bare PDFs and are not affected by the block ceilings».** They are bundles and the ceilings applied. Their block lists, counted on 2026-12-06 from the old system's files:

| Version | Pages | Blocks (ceiling 3 000) | IMAGE blocks (ceiling 1 000) |
| --- | --- | --- | --- |
| `ПД-00542664-АОВ` `v001` | 770 | 1 838 | 688 |
| `ПД-00580716-СР0` `v001` | 719 | 722 | 0 |
| `ПД-00580716-ЭОМ_0-3` `v001` | 865 | 989 | 33 |
| `005-01._МР-1586-00-П-ПЗ4` | 545 | 795 | 51 |
| `035._MP-1586-00-П-ООС1` | 776 | 1 007 | 172 |

What stays true of the measurement: the times and the memory of reading and preparing these PDFs, and the refusal of a PDF alone with a page without text. The estimate «about 640 to 700 pages at the owner's export density» is the density of one export (`W55B-JUDGE-X` X-12); these five are less dense, and the first of them is at 69 % of the IMAGE ceiling. `R-160f` takes these counts as its first data.

## The loads under `R-160g` (2026-12-05 and 2026-12-06)
The owner ran `l9-access.sh grant`; the agent then ran `sudo -n /usr/local/sbin/l9-copy run <object>` for the five objects not yet loaded, one at a time, each under a copy of its own with a restore test. Read from each run's own output and from `l9-copy report`.

| Object | Planned | Versions loaded | Refused | Skipped | Decisions imported (with / without a document) | Site stopped |
| --- | --- | --- | --- | --- | --- | --- |
| `214_Alia_ASTERUS` | 276 | 275 | 1 | 104 old format, 193 without a PDF | 22 290 (9 139 / 13 151), 69 separate findings | 15 min 13 s |
| `272_Sadovnicheskaya_76_Balchug_Esteyt` | 52 | 50 | 2 | 46 duplicate PDFs | none | 4 min 44 s |
| `313_LOT_31_LSR` | 106 | 103 | 3 | 6 duplicate PDFs | none | 8 min 41 s |
| `Stories` | 110 | 110 | 0 | 16 duplicate PDFs | none | 6 min 25 s |
| `256_Primavera_K14_Spartak` | 464 | 450 | 14 | 36 duplicate PDFs, 31 without a PDF | 13 368 (9 119 / 4 249), 36 separate findings | 39 min 55 s |

- Every refusal is a version with a page without text and no block for it, the same versions as at the rehearsals (`13АВ-РД-НВ` `v002` of 214; two of 272; three of 313; fourteen of 256). None for the page quota, the block ceilings or the reader's limits.
- With 213, 297 and 314 all eight objects are loaded: 1 265 versions, 23 refused, 50 362 decisions imported. 256 has 503 more decisions than at the rehearsal of 2026-12-04 (12 865 to 13 368): PDF-proverka is in use.
- After the last load (2026-12-06, 01:02 MSK): `api`, `worker` and `web` healthy, `/login` 200, the copy `20261205T212239Z` closed and attested, the import lock free.
- The narrow access is still installed; the owner removes it with `l9-access.sh revoke`.
