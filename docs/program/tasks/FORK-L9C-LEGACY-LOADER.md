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

## Build record (2026-11-27)
- **Commits on `docs/fork-l9-legacy-import`:**
  - `4b290c459` the loader, `scripts/legacy_import/load.py`, with its unit and integration tests; the inventory's decision rows gain `section`, `severity`, `category` and `recommendation`;
  - `0823b8f02` a zone-less legacy time read as Moscow time, and the Latin look-alikes in a severity word.
- **The service account** is created by the product's own path: `RegistrationRepository.submit`, then `approve` by the administrator named with `--admin-login`, with the role `viewer`. Its password is random and never kept; it only authors imported decisions.
- **Keys:** `pdfp1:prj:<sha256…>` and `pdfp1:ver:<sha256…>` over the legacy key (old object id, kind, stage, document code, version id). The command-key pattern allows only ASCII, so the key is a hash and the Cyrillic codes stay out of it.
- **Deviations from the plan:**
  - **Times.** The old backend wrote `datetime.now().isoformat()` without a zone on this host, whose zone is Europe/Moscow (`date +%Z` is MSK, `/etc/timezone` is Europe/Moscow). A zone-less time is therefore read as Moscow time, and the report counts such times (`zone_less_times_read_as_moscow`: 299 in 213).
  - **Severity spellings.** Two decisions of 214 spell the severity «РЕКОMENDАТЕЛЬНОЕ» with Latin letters. The loader maps Latin look-alikes to Cyrillic before the lookup.
  - **Auto-carried decisions.** The old system's automatic carry-overs («Авто-перенос из V…») are imported as `imported`, with that text as the reviewer. The memory has no carried kind for an imported case.
  - **Duplicates.** A duplicate PDF is detected within one object. The same PDF in two objects is loaded in both, because the objects are separate projects.
  - **The real-load guard** (`--copy-record`) checks only that the record file exists and puts its sha256 in the report. Matching it to the stand's copy record is the integrator's step.
- **Checks:**
  - `tests/unit/scripts/test_legacy_import_load.py` (7) and `test_legacy_import_inventory.py` (4): passed;
  - `tests/integration/legacy_import/test_loader.py` on a throwaway PostgreSQL and MinIO, migrated to `0073`: passed. It covers load, repeat, duplicate PDF, a decision without a document, sections, the stage title and the provenance;
  - `tests/integration/db/test_decision_memory_imported_migration.py`: passed;
  - `tests/unit/scripts` in full: 116 passed, 1 skipped (`shellcheck` is not installed; pre-existing).

## Rehearsal record (2026-11-27, object 213, throwaway stack)
- **Stack:** containers `l9c-pg` (`newauditmanager-postgres-pgvector:17.11-v0.8.6-8ee86c9`) and `l9c-minio`, on 127.0.0.1 ports only. The database `l9c_rehearsal` was migrated fresh to `0073_ird_section`. The production `newauditmanager-*` containers were not touched.
- **Plan** (the inventory of 2026-11-26): 71 versions, of which 16 load and 55 have no PDF; 1,963 decisions, of which 1,957 import and 6 have no text.
- **First `--apply --rehearsal`** (227 s):
  - the project was created and the service account created;
  - 16 versions loaded into 16 documents (sections AR 6, SS 6, EOM 2, OV 2), and 55 were skipped as `no_pdf`;
  - 1,957 decisions were imported: 173 linked to their imported version and 1,784 without a document. 6 were skipped as `no_text`; 0 were refused.
- **Repeat** (223 s): the project replayed, 16 versions replayed and 1,957 decisions were already present. Nothing new was written, and the service account was not created again.
- **Reconciliation against the inventory:** equal on every count (16 + 55 = 71 versions; 1,957 + 6 = 1,963 decisions).
- **In SQL and through the reads:**
  - `MemoryReader.counts` gives 1,957 cases, all `active` and `real`; `list_cases(section='AR')` and `get_case` read imported cases;
  - every case is `origin_source = legacy_import`, `provider_mode`/`stage_id` `legacy`, and its decision `origin_kind = imported` with no ledger event;
  - 1,875 cases carry a recommendation and 1,594 a severity;
  - the author is the approved service account with the role `viewer`.
- **The precedents backfill** (`add_intents_for_new_cases`, looped until it returned 0) queued `finding_v1` for all 1,957 cases, and no case was left without an intent.
- An earlier pass on the same day read zone-less times as UTC. It was redone on a fresh database after the zone fix, and the numbers above are the redone pass.
- **Dry run of 214** (plan only):
  - versions: 261 load into 225 documents (2.82 GB), 104 `old_format` (`R-159o`) and 193 `no_pdf`;
  - decisions: 22,289 import, 594 `no_text` and 2 `unknown_severity`. The 2 are the «РЕКОMENDАТЕЛЬНОЕ» spelling, which the later commit `0823b8f02` reads, so a fresh plan imports them.
- **Reports:** `.local/legacy-import/load-213_…-apply-20261127T210140Z.json` and `…-20261127T210527Z.json` (the repeat). They hold client names and stay in git-ignored `.local/`.

## The wrapper for the stack (2026-11-30, `R-159u`)
- **Why.** On the stack neither PostgreSQL nor MinIO is published, so the loader cannot run on the host as it did in the rehearsal.
- **What.** `infra/deploy/legacy-import.sh` runs it in a one-off `api` container inside the stack's network, as the application role:
  - the two loader files, the old objects and the old decisions log are mounted read-only;
  - reports go to `infra/deploy/legacy-import/` (git-ignored).
- **Guards.** A dry run is the default. `--apply` is refused unless the copy record is a full copy, attested for `import`, and still open (`R-88`).
- **Checks:**
  - `tests/integration/composition/test_legacy_import_script.py`: 20 passed. Each guard refuses before any `docker` call and is shown able to fail; the container's mounts, arguments and empty standard input are held.
  - **On a throwaway stack `l9wrap`** (the images of `9d2775d27`, migrated to `0073`, `apply-grants.sh` applied), object 213:
    - the plan: 16 to load, 55 without a PDF, 1,957 decisions, 6 without text;
    - `--apply` without a record: refused;
    - `--apply` under an open import record, 4 min 20 s: 16 versions loaded and 1,957 decisions imported (173 with a document, 1,784 without), 0 refusals, the service account created;
    - a repeat: 16 `replayed`, 1,957 `already_present`;
    - in SQL: 1 project, 16 documents, 16 versions, 1,957 cases, 1,957 legacy origins.
  - This is the first run of the loader as the application role (`l9wrap_app`); the earlier rehearsal ran as the owner.
- **Not proved here:** the copy itself (`copy-serve.sh` run locally) and the load on the real stack.

## The copy and the load, rehearsed end to end (2026-11-30, throwaway stack `l9wrap`)
- **What ran.** The owner's helper `.local/handoff/l9-copy.sh` (git-ignored) calls only the project's tools: `copy-serve.sh` run locally with the verb in `SSH_ORIGINAL_COMMAND`, `scripts/stand-copy/restore-test.sh` and `legacy-import.sh`.
- **`check`:** `status` and `capacity` answered. No record and no marker were present.
- **`copy`, 5 s on the empty stack:**
  - `dump-db`, then `inventory-s3`;
  - the dump fetched and restored into a `--network none` container, with the fingerprint reproduced;
  - `attest … import`, which wrote the `real_data` marker.
- **`load 213`, 4 min 23 s under that record:** 16 versions loaded and 1,957 decisions imported (173 with a document, 1,784 without), 0 refusals.
- **`resume`:** the record closed. A further `load` was then refused («it is not open»).
- **Not rehearsed:** stopping and starting `web`, `api` and `worker` (the throwaway stack ran none; that is `copy-serve.sh`'s own tested behaviour), and a database of the real stack's size.
- **Release `8950f607b`** reached the server by the timer at 12:05 MSK; the new files came out 0755/0644, so the umask fix of `9d2775d27` holds on a real deploy.

## The first attempt on the real stack (2026-11-30, 12:15 MSK): refused, nothing loaded
- **What happened.** The owner ran `copy`, `load` and `resume` in one paste.
  - `dump-db` (384 MB) and `inventory-s3` (28,920 objects) completed.
  - `restore-test.sh` refused `[fingerprint-reproduced]` and named every table as differing.
  - `legacy-import.sh --apply` then refused, because the record was not attested. Nothing was loaded and no marker was written.
  - `resume` started `web`, `api` and `worker` and closed the record.
- **Cause: a defect of `restore-test.sh`, not of the copy.** It kept the fingerprint query's output in `LINES`. That name is bash's own: with `checkwinsize` (on by default since bash 5.0) a shell whose standard error is a terminal rewrites it with the window's height after every external command.
  - The value printed as «here» is the SHA-256 of `9`, the height of the owner's window: `2e6d31a5…6b8a`.
  - Every earlier run had no terminal (tests, the rehearsal of this session), so the defect never showed.
- **Second defect found with it.** The script removed its `--rm` container with `docker rm --force`, which leaves the image's anonymous data volume behind: 2.4 GB, a whole copy of the stand's database. That volume and the rehearsal's (75 MB) were verified as PostgreSQL data directories used by no container, and removed by id.
- **Fix:** the variable is `FINGERPRINT_LINES`, and the removal names `--volumes`.
- **Tests:**
  - `test_the_restore_test_reproduces_the_fingerprint_when_an_operator_runs_it_in_a_terminal` runs the script with a nine-line terminal on standard error. A copy of the script with the old name is refused there with the same `2e6d31a5…` value, and passes without a terminal.
  - `test_the_restore_test_removes_its_container_with_the_volume_the_image_declares`.
  - `tests/contract/test_shell_reserved_names.py`: no shell script under `infra`, `scripts` or `tools` assigns `LINES` or `COLUMNS`.
  - `test_stand_copy_refusals.py`, `test_stand_copy_fresh.py` and the new contract test: 204 passed, 2 skipped.
- **Rehearsed again on a throwaway stack under a nine-line terminal** (`script`, `stty rows 9`), with `api` running. The owner's helper now has one command, `run <object>`:
  - it asks for the administrator's login and checks that the account exists, then asks for the word «да», all before anything stops;
  - a wrong login and a declined confirmation both stop before the site does;
  - a full `run`: `api` stopped, the fingerprint reproduced, the copy attested, 213 loaded (16 versions; on the second pass 16 `replayed` and 1,957 `already_present`), `api` started again, 4 min 23 s of downtime, and no volume left behind;
  - a failure after the stop starts the writers again by itself.

## Object 213 on the real stack (2026-11-30)
- **Release `a297e6141`** reached the server by the timer at 13:35 MSK; the fixed `restore-test.sh` was confirmed there.
- **The run the owner sent (14:58–15:05 MSK, copy `20261130T115837Z`):**
  - `dump-db` (385 MB), then `inventory-s3` (28,968 objects, 5.25 GB);
  - `restore-test.sh` in the owner's terminal: «restored here and its fingerprint reproduced», 1 min 13 s. The fix of `a297e6141` holds on the real stack, and no anonymous volume was left behind;
  - `attest … import`: the `real_data` marker is written;
  - the load: `project_replayed: true`, 16 versions `replayed`, 1,957 decisions `already_present` (173 with a document, 1,784 without), 0 refusals;
  - `resume`: `web`, `api` and `worker` started; 6 min 28 s of downtime.
- **This was the second run.** The load itself happened earlier the same day:
  - the project's id `prj_01M8P3H8E7…` carries the time 14:30:38 MSK;
  - against the read-only check of 12:10, the bucket holds 48 more objects (16 versions of three files) and 196 MB more, and the dump is 1 MB larger, all before this run's load step;
  - the earlier run's own output was not sent; its report was read afterwards (below).
- **The first run's report** (`l9-copy.sh report`, sent by the owner at 18:41 MSK), `load-213_…-apply-20261130T113005Z.json`:
  - the copy `20261130T112757Z` was attested at 11:30:04Z (the `real_data` marker carries this stamp), and the load ran from 11:30:05Z to 11:34:25Z, 260 s;
  - `project_replayed: false`, `service_account_created: true`, the same project id as the repeat;
  - 16 versions `loaded` into 16 documents and 55 skipped as `no_pdf`;
  - 1,957 decisions `imported` (173 with a document, 1,784 without), 6 skipped as `no_text`, `refusals: []`, 299 zone-less times read as Moscow;
  - **equal on every count** to the rehearsal report of 2026-11-27 (`…-apply-20261127T210140Z.json`) and to the inventory (16 + 55 = 71 versions; 1,957 + 6 = 1,963 decisions);
  - `status` afterwards: the record `20261130T115837Z` is closed and attested, `import_lock: free`, the deployed tree is `a297e6141`.
- **Consequence of the second run.** `copy-serve.sh` keeps only the latest copy, so the copy taken before the load was replaced by one taken after it. The dump-based way back to «before 213» no longer exists. What remains is the withdrawal of the batch (archive its documents, forget its cases, runbook section 21). The owner's helper did not guard against a repeat; it now names an earlier apply report of the same object and asks for the word «повтор» before it stops anything.
- **From now on** a migrating release needs a fresh attested copy (`R-93`, `R-146t`): the marker exists.
- **Not yet done:** the owner's look at object 213 in the interface (16 documents in AR, SS, EOM and OV).
- **For object 214, not measured:** the load runs inside the copy window, with `web`, `api` and `worker` stopped. 213 took 260 s for 16 documents (196 MB) and 1,957 decisions; 214 is 225 documents (2.82 GB) and about 22,289 decisions, 11 to 14 times as much. By proportion that is 50 to 65 minutes of downtime; it is an estimate until 214 is rehearsed on a throwaway stack.
