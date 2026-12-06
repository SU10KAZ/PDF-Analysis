# Task FORK-L9-LEGACY-IMPORT — PDF-proverka's documents and expert decisions in the fork

## Outcome
PDF-proverka's documents and expert decisions are in the fork. PDF-proverka becomes read-only on day X (`R-159a`…`R-159g`, `OWNER_RULINGS_2026-09-17.md` section 3.66).
- **Documents.** Object, section, document and version, each with its source PDF. The PDFs of both stages of objects 272, 313 and Stories enter as ordinary documents.
- **Decisions.** Expert decisions enter decision memory as cases with `origin_kind` `imported`. They are authored by the service account «Импорт из старой системы», and the expert's name is kept in the text.
- **Not imported:** old findings as runs, old comparison results, the Excel reports (they go to the off-disk copy only), work plans, the schedule and patterns.

## Source (measured 2026-11-26 by the stage-1 inventory, read-only)
- **`/srv/auditmanager/data/projects_v2/objects/*`, on the same machine as the fork (`R-159c`).**
  - 1,325 documents and 1,792 versions: 963 ordinary documents and 362 stage documents of the comparisons of 256, 272, 313 and Stories (`R-159g`, `R-159k`).
  - 1,454 versions have a PDF, 18.5 GB without duplicates.
  - 338 versions have no PDF. Their decisions still go to memory (`R-159h`).
  - 34 versions are in ИРД (`R-159e`); 107 PDFs duplicate another.
- **Decisions: 49,241** (43,914 rejected, 5,327 accepted). They are the union of each version's `04_review/expert_review.json` and the partial global log `PDF-proverka/knowledge_base/decisions_log.json`.
  - 1,541 have a display number that points to a different finding after a re-run; the log's text wins (`R-159i`).
  - 1,028 belong to deleted documents; they go to memory with no document (`R-159j`).
  - 665 have no finding text in either source. The session's default is to skip them, because a case without text teaches nothing.
  - 176 are the old system's automatic carry-overs («Авто-перенос из V…»). The importer maps them by `ADR-0027`'s `carried` rather than as fresh decisions.
- **The inventory:** `python3 scripts/legacy_import/inventory.py --objects-root … --decisions-log … --output .local/legacy-import/inventory-<date> [--verify-hashes]`. It writes `versions.jsonl`, `decisions.jsonl` and `summary.json`. Its output holds client names and stays in git-ignored `.local/`.
- **The disk:** 121 GB free of 513 GB after the owner's cleanup (2026-11-26).

## Owner and paths
The fork's data lane.
- The importer is an operations command that calls the `ingest`, `documents` and `decision_memory` public modules. It does no direct SQL and no direct S3 (`AGENTS.md` section 4).
- The ИРД section is its own slice in `sections` and the section profiles, with no analysis profile.
- A provenance table (legacy key → new identity) is a migration. It takes the head only after `FORK-L8-PRECEDENT-SEARCH`'s wave.

## Build slices (found 2026-11-26)
- **A. Section ИРД (`R-159e`). Built 2026-11-27 (`FORK-L9A-IRD-SECTION`, commits `69496bcff`, `218214fc5`):** contract 1.62.0 (`DocumentSection`), migration `0073_ird_section`, a storage-only catalogue entry refused at run start, the web's sixteenth section, product 0.34.0.
- **B. Imported cases in decision memory (`R-159a`, `R-159h`, `R-159j`).**
  - `decision_memory_case` (`0059`) makes every origin NOT NULL: observation, finding, project, document, version and run.
  - `decision_memory_content` makes `stage_id`, `analysis_profile_id`, `prompt_bundle_id` and `provider_mode` NOT NULL.
  - A legacy decision has none of these, and about 15,400 of them have no document at all. Fabricating runs or findings to fill them is forbidden.
  - B therefore adds an imported kind of case: the origins are null only for that kind, it carries a legacy provenance (source, legacy key, import batch), and `crop_state` is `none_available`.
  - The readers and the precedents pass must accept such a case. This amends `ADR-0027`, needs a migration and a contract note, and the precedents lanes (`FORK-L3`, `FORK-L8`) must be told.
- **C. The importer.** An operations command over the public modules of `ingest`, `documents` and `decision_memory`, with batches, idempotence and the reconciliation report.
- A and B both take the migration head, in one wave with one owner, after or outside `FORK-L8`'s wave.

## Depends on
- **The one-off copy of `R-88`/`R-110`** precedes the first load. `FORK-L6-OFFDISK-BACKUPS` is no longer a dependency: the owner ruled no off-disk copies (`R-159r`), and the copy stays on this disk.
- **`FORK-LS3-OBJECT-STORAGE` or freed disk (`R-159c`).** Before the import the disk keeps at least the import's footprint (about 35 GB of PDF plus the database) plus a 15 % margin of the disk.
- **`FORK-L2-RESIDENT-EMBEDDER` and `FORK-L8-PRECEDENT-SEARCH`.** The decision cases are embedded on arrival.
- **The ИРД section slice (`R-159e`).**

## Stages
1. **Inventory (dry run). Done 2026-11-26, owner points answered (`R-159h`…`R-159k`).** A manifest of every object, section, document, version, PDF hash and decision link, with its anomalies: versions without a PDF, `.rename_bak`, `_trash`, duplicate PDFs and decisions whose version is unknown. The owner approves the manifest.
2. **Rehearsal on object 213** (0.2 GB of PDF). Counts, hashes and a look in the interface; a second run creates nothing.
3. **The other objects,** one at a time, then the decisions.
4. **Reconciliation per object:** manifest against the new system.
5. **Day X (`R-159b`).** PDF-proverka goes read-only, a last pass brings over the difference, and a final reconciliation follows.
6. **After acceptance,** the old data goes to the off-disk copy and its disk space is freed by the owner's word.

## Checks
- Unit tests of the manifest reader on a fixture tree.
- An idempotency test: a second run changes nothing.
- An integration test of the import into a throwaway stack.
- The reconciliation report of each stage.

## Integration and rollback
- Each imported item carries its import batch. A batch can be withdrawn, documents through archive and decision cases through the memory's forget.
- The one-off copy of `R-88` is the full rollback.

## Enumerator ownership
- enumerated_set_changed: yes (the section ИРД)

## Captured premise evidence
- premise: the counts above, measured 2026-11-26 on this machine

## Historical evidence
- correction_mode: none

## Publication authority
- development_target: a local branch; the fork's `origin` has no `dev`, and its `main` deploys by the local timer (`R-158h`)
- origin_main_authority: none; the fork's delegated release integrator publishes main

## Deployment record (2026-11-29/30)
- **Release.** `R-159t`; the owner's «да» for each SHA. `origin/main` moved `f27434b61 → 6e4f52ceb → 9d2775d27`, each a fast-forward without force. It carries slices A (ИРД), B (imported cases), C (the loader), `FORK-L6`'s `backup.sh` (not enabled, `R-159r`) and product 0.34.0.
- **Candidate checks (`6e4f52ceb`):**
  - migrations `0071 → 0073 → 0071 → 0073` on a throwaway PostgreSQL;
  - web: typecheck, lint, `api:verify`, vitest 8,252/8,252, `next build`;
  - backend: about 20,400 tests passed. Each remaining failure was compared with a worktree of `main`, and one stale pin was fixed (dashboard 16 → 17 rows).
  - The record is `.local/handoff/release-candidate-6e4f52ceb.md`.
- **First timer deploy failed, with no outage.** `deploy-local.sh`'s `umask 077` reached `git checkout`, so the release's files were written 0600, and the image's non-root `migrate` could not read `0072` (`PermissionError`). The previous containers kept serving and the database was unchanged.
- **The fix, `9d2775d27`:** the checkout runs under umask 022. Its test fails without the fix.
- **Host repair by the owner (sudo):** `git ls-files -z | xargs -0 chmod go+rX` and the two new directories, then a manual `deploy-local.sh`.
- **Result (2026-11-30 10:33 MSK):** `DEPLOY OK 9d2775d27`. `verify-deployed.sh` says the deployed stack is this tree; every service is healthy, the database is at head, and the schema conforms. No tracked file is left unreadable, and `alpha.env`/`provider.env` stay 0600.
- **Next (stages 2–3):** the one-off copy of `R-88`/`R-110`, then the real load of object 213.

## The old system is still in use (measured 2026-11-30, read-only)
Found while preparing the rehearsal of 214: its plan held 56 more decisions than the plan of 2026-11-27.
- **A fresh inventory against the one of 2026-11-26** (four days): 49,241 → 49,479 decisions.
  - 238 new: 178 in 214 and 60 in 314. None disappeared.
  - Already-decided ones changed, all in 214: the reason of 98, the verdict of 18 (14 `rejected → accepted`, 4 the reverse), the reviewer and time of 2. The files are `expert_review.json` of five versions, written on 2026-11-27 and 2026-11-30 (the latest at 17:02 MSK).
  - The text of no decision changed. 2 of the 56 are the spelling fix of `0823b8f02`, not new work.
- **Files changed since 2026-11-23:** 214 (1,423, the latest today), 314 (3,467, today), 256 (3,056, the latest 2026-11-26), Stories (805, 2026-11-23). Untouched: 213 since 2026-11-02, 297 since 2026-11-20, 313 since 2026-11-02, 272 since 2026-09-05.
- **What a load before the freeze does** (`load.py`, `import_legacy_case`):
  - a decision made later comes over on the next pass, and so does a later version of a document;
  - a decision **changed** after its load does not. Its key is the object, document, version and item; its digest covers the verdict, reason, reviewer and time. The next pass refuses it as a `conflict` and the imported case keeps the earlier value («never overwritten»). No tool replaces an imported case: a forget leaves its rows, so a repeat returns the same case.
- **So stage 3's order is not free.** An object under work in PDF-proverka is loaded after work on it there has stopped (its own freeze, or day X), or the last pass needs a replace rule for imported cases, which is a product change that does not exist. Objects nobody touches (297, 272, 313) carry no such risk. The owner chooses (asked 2026-11-30).
- The earlier wording «the next object is 214» was written without this check.

## Day X: 2026-12-06 (`R-160i`)
The owner's poll answer «Сегодня (Рекомендую)». Stage 5 without a last pass, because there is no difference to bring over.

- **Nothing was written in the old system after a load.** Read 2026-12-06, 15:38 MSK: the old object tree (`/srv/auditmanager/data/projects_v2/objects`) holds 451 810 files; its latest write is 2026-12-04 15:48 MSK (214), and every object was loaded after its own latest write.

| Object | Files | Latest write (MSK) | Loaded (MSK) |
| --- | --- | --- | --- |
| 213 | 17 245 | 2026-11-02 13:06 | 2026-12-03 12:17 (the third pass) |
| 214 | 210 551 | 2026-12-04 15:48 | 2026-12-05 23:45 |
| 256 | 128 525 | 2026-12-04 15:32 | 2026-12-06 00:24 |
| 272 | 1 451 | 2026-09-05 14:26 | 2026-12-06 00:01 |
| 297 | 52 374 | 2026-12-02 15:29 | 2026-12-04 22:41 |
| 313 | 2 285 | 2026-11-02 14:01 | 2026-12-06 00:06 |
| 314 | 33 511 | 2026-12-04 10:48 | 2026-12-05 19:16 |
| Stories | 5 867 | 2026-11-23 12:19 | 2026-12-06 00:16 |

- **Final reconciliation: today's plan of each object against its load report.** The plans are the loader's dry runs of 2026-12-06 (five through `l9-copy plan`, three run locally: a plan reads the old tree only); the reports are the server's, read through `l9-copy report`.

| Object | Versions to load today | Loaded + refused | Decisions to import today | Imported |
| --- | --- | --- | --- | --- |
| 213 | 16 | 16 (replayed) | 1 957 | 1 953 already present + 4 revised |
| 214 | 276 | 275 + 1 | 22 290 | 22 290 |
| 256 | 464 | 450 + 14 | 13 368 | 13 368 |
| 272 | 52 | 50 + 2 | 0 | 0 |
| 297 | 144 | 142 + 2 | 7 318 | 7 318 |
| 313 | 106 | 103 + 3 | 0 | 0 |
| 314 | 120 | 119 + 1 | 5 429 | 5 429 |
| Stories | 110 | 110 | 0 | 0 |
| **All** | **1 288** | **1 265 + 23** | **50 362** | **50 362** |

- **What stays out, as ruled:** the 23 versions refused for a page without text (`R-160a`; their decisions are loaded without a document), the versions without a PDF (338), in the old format (104) and with a PDF already loaded (104), and the decisions without a text (603).
- **The limit of this reconciliation:** it compares counts and file dates. It does not read the fork's database (root-only for the agent) and does not compare each decision's content; the loader did that at each load, and a repeat pass would do it again at the price of a stop of the site.
- **The freeze has no lock.** PDF-proverka has no read-only mode and its service (`auditmanager-backend.service`) stays up; the freeze is the owner's instruction. It is checked by a fingerprint: for each object the number of files, the latest write and a sha256 over the sorted path, size and modification time of its files (`.local/handoff/l9-freeze-check.py`, the record of day X in `.local/handoff/l9-freeze-20261206.txt`; a second run on 2026-12-06 gave the same output). A later run that differs names the object that was written to.
- **Still open:** the owner's look at the loaded objects; stage 6 (the old data and its disk space, by the owner's word, after acceptance); the narrow access of `R-160g`, no longer needed, is the owner's to revoke.
