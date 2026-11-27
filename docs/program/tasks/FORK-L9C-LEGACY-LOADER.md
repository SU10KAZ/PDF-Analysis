# Task FORK-L9C-LEGACY-LOADER — the loader of PDF-proverka's documents and decisions

**Status:** approved by the owner 2026-11-27 (`R-159n`; the 104 old-format versions of 214: decisions only, `R-159o`).

## Outcome
One operator command loads one PDF-proverka object into the fork, from the inventory of stage 1:
- an «Объект» per old object, its documents and versions with their sections, through the ordinary ingest;
- every expert decision of the object, through `decision_memory.public.import_legacy_case` (`FORK-L9B`).

A repeat changes nothing, and every run ends with a reconciliation report.

## Facts that shape it (measured 2026-11-27)
- **The ingest takes a portal bundle, not a bare PDF.** The bundle must hold `<stem>.pdf`, `<stem>_blocks.json` and `<stem>_results.md`, and may hold `_results.html` and `_stamp_audit.json` (`ingest/bundle_archive.py` `_REQUIRED_ROLES`). Without them the ingest refuses with `portal_bundle_required`.
- **1,350 of the 1,454 versions with a PDF already hold exactly these files** next to the PDF: all 421 comparison stage versions and 929 ordinary ones.
- **104 versions, all in object 214, are in the older format** (`_document.md`, `_ocr.html`, `_result.json` with `pdf_path`/`pages`). The ingest cannot take them as they are. This needs the owner's decision.
- **Entry points:**
  - `IngestService.create_project_under_key`, `upload_bundle(section=…)` and `upload_next_version`, each idempotent under a command key;
  - `import_legacy_case`, idempotent under the legacy key.

## Shape
- **Command and modes.** `scripts/legacy_import/load.py` runs in-process against the stack's database and object store, through the composition root and the contexts' public modules only, like `scripts/recovery`. It has two modes:
  - `--dry-run` (the default) prints the plan;
  - `--apply` loads it.
- **Selection.** `--object <folder>` loads one object per run.
- **Keys.** Each is derived from the legacy key and never from a path or name (`AGENTS.md` section 4):
  - the project key is `pdfp:<object_id>`;
  - the upload key is `pdfp:<object_id>:<kind>:<stage>:<document_code>:<version_id>`.
- **Projects.** One per old object, named after its old display name.
- **Documents and versions.**
  - `v001` is uploaded with `upload_bundle` (the section from `document.json`; ИРД included). Later versions use `upload_next_version`, in version order.
  - The ZIP is assembled in a temporary file from the version's own portal files; nothing is rewritten.
  - A PDF whose hash was already loaded is not loaded twice (`R-159k`); the report names it.
- **Comparison stage documents (`R-159g`, `R-159k`).** They become ordinary documents of their object. The display title gets «· стадия 1» or «· стадия 2», so the same code in two stages stays two documents.
- **Decisions.** After the documents, every decision of the object goes to `import_legacy_case`:
  - the document link is the imported version when there is one, and no link otherwise (`R-159h`, `R-159j`);
  - the text follows `R-159i`, and the author is the service account «Импорт из старой системы» (`R-159d`);
  - the 665 decisions without text are skipped and counted.
- **Report.** `.local/legacy-import/load-<object>-<time>.json` holds, per object, the planned, loaded, already present and refused counts, each refusal with its reason, and the reconciliation against the inventory.
- **Guards.**
  - `--apply` refuses on a stand that holds real data without the one-off copy of `R-88`/`R-110` taken for this load, unless `--rehearsal` names a throwaway database.
  - One run at a time (lock).
  - Nothing is ever deleted; a batch is withdrawn by the memory's withdraw and by archiving documents.
- **Embeddings.** The ordinary precedents backfill picks up the imported cases. About 49,000 cases is several hours on CPU, so it goes better after `FORK-L2`; until then, the night window.

## Order
1. Build it with unit tests and an integration test on a throwaway stack (PostgreSQL and MinIO from the project images).
2. **Rehearsal on object 213** (16 versions with a PDF, 1,963 decisions) on a throwaway stack. Reconcile, then look in the interface.
3. The real loads wait for `FORK-L6` (off-disk backups) and the one-off copy. They follow `FORK-L9-LEGACY-IMPORT` stages 3 to 5.

## Checks
- Unit tests: key derivation, bundle assembly, the plan of the dry run.
- Integration on a throwaway stack: load, repeat (nothing new), duplicate PDF, a decision without a document, and the report counts.
- The rehearsal on 213.

## Enumerator ownership
- enumerated_set_changed: no

## Captured premise evidence
- premise: bundle roles from `src/auditmanager/ingest/bundle_archive.py`; the 1,350/104 split measured on `.local/legacy-import/inventory-2026-11-26` (2026-11-27)

## Historical evidence
- correction_mode: none

## Publication authority
- development_target: a local branch; the fork's `origin` has no `dev`, and `main` deploys by the local timer (`R-158h`)
- origin_main_authority: none; the fork's delegated release integrator publishes main
