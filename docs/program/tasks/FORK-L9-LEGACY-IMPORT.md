# Task FORK-L9-LEGACY-IMPORT — PDF-proverka's documents and expert decisions in the fork

## Outcome
PDF-proverka's documents and expert decisions are in the fork. PDF-proverka becomes read-only on day X (`R-159a`…`R-159g`, `OWNER_RULINGS_2026-09-17.md` section 3.66).
- **Documents.** Object, section, document and version, each with its source PDF. The PDFs of both stages of objects 272, 313 and Stories enter as ordinary documents.
- **Decisions.** Expert decisions enter decision memory as cases with `origin_kind` `imported`. They are authored by the service account «Импорт из старой системы», and the expert's name is kept in the text.
- **Not imported:** old findings as runs, old comparison results, the Excel reports (they go to the off-disk copy only), work plans, the schedule and patterns.

## Source (measured 2026-11-26, read-only)
- **`/srv/auditmanager/data/projects_v2/objects/*`, on the same machine as the fork (`R-159c`).**
  - Objects 213, 214, 256, 297 and 314 have 963 documents and 1,371 versions. 1,033 of the versions keep a source PDF in `01_input` (14.1 GB); 338 have results only and no PDF.
  - Objects 272, 313 and Stories hold `comparison/` only: 1,136 PDF, about 21 GB, with duplicates across stages and assemblies.
- **`/home/coder/projects/PDF-proverka/knowledge_base/decisions_log.json`:** 28,413 entries (20,238 findings, 8,175 optimisation proposals). Each entry has `expert_decision`, `expert_reason`, `expert_reviewer`, `expert_date`, `summary`, `norm_refs`, `page`, `section` and `primary_block_ids` (present in 14,767).
- **The disk:** 43 GB free of 513 GB. The old data, 218 GB in all, stays until acceptance.

## Owner and paths
The fork's data lane.
- The importer is an operations command that calls the `ingest`, `documents` and `decision_memory` public modules. It does no direct SQL and no direct S3 (`AGENTS.md` section 4).
- The ИРД section is its own slice in `sections` and the section profiles, with no analysis profile.
- A provenance table (legacy key → new identity) is a migration. It takes the head only after `FORK-L8-PRECEDENT-SEARCH`'s wave.

## Depends on
- **`FORK-L6-OFFDISK-BACKUPS`.** This is the first client data (`R-156i`), and the one-off copy of `R-88`/`R-110` precedes the first load.
- **`FORK-LS3-OBJECT-STORAGE` or freed disk (`R-159c`).** Before the import the disk keeps at least the import's footprint (about 35 GB of PDF plus the database) plus a 15 % margin of the disk.
- **`FORK-L2-RESIDENT-EMBEDDER` and `FORK-L8-PRECEDENT-SEARCH`.** The decision cases are embedded on arrival.
- **The ИРД section slice (`R-159e`).**

## Stages
1. **Inventory (dry run).** A manifest of every object, section, document, version, PDF hash and decision link, with its anomalies: versions without a PDF, `.rename_bak`, `_trash`, duplicate PDFs and decisions whose version is unknown. The owner approves the manifest.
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
