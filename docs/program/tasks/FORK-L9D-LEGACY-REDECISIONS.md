# FORK-L9D-LEGACY-REDECISIONS — a repeat pass brings over what PDF-proverka changed

Status: **approved 2026-11-30 (`R-159v`, `R-159w`); built; `a4b360795` published to `origin/main` on 2026-12-01 12:47 MSK with the owner's «да»; its deploy waits for the owner's `l9-release.sh run`.** Owner: the fork's single integrator. Follows `FORK-L9C-LEGACY-LOADER`; precedes the loads of objects that are still under work in PDF-proverka (`FORK-L9-LEGACY-IMPORT`, section «The old system is still in use»).

## Outcome
- A decision of PDF-proverka is one event from one record. The inventory no longer builds a decision out of two.
- A repeat pass of the loader brings over a decision the old system changed after its load: the case gets the later decision beside the earlier one. Nothing is overwritten.
- Another finding shown under an already-loaded number becomes its own case.
- A decision the operator has forgotten is not loaded again.
- Object 213, loaded on 2026-11-30 under the earlier rule, is corrected by an ordinary repeat pass (4 decisions).

## Facts that shape it (measured 2026-11-30, read-only)
- **The decision log stopped on 2026-10-02 15:23** (28,413 entries). The review files (`04_review/expert_review.json`, 47,556 decisions) are written to this day. For a key both hold, the log is the state on or before 2 October and the review file is the live state.
- **The merge of `inventory.py` took the verdict and the reason from the review item, and the text, the time and the reviewer from the log entry.** For keys held by both, by the rule now built (`inventory.relate`, after a log entry without a version has found its version):

  | Relation of the two records | 213 | 214 | 256 | 297 | 314 |
  | --- | --- | --- | --- | --- | --- |
  | One event: the same verdict, and the same finding or times within 2 minutes | 1,563 | 8,269 | 9,594 | 4,074 | 2,549 |
  | Decided again: the same finding, another verdict; the review is the later one every time | 4 | 50 | 6 | 0 | 1 |
  | **Two findings under one number:** different texts and different events | 0 | 69 | 36 | 0 | 0 |

  The old merge gave 175 decisions of 214 and 7 of 256 a verdict the log's text did not hold.
- **5,518 log entries name no version**, and the inventory attached each to its document's current version. For 1,408 of them in 214 the current version holds another finding under that number, and an earlier (or, for 50, another) version holds the log's own text under it: the decision belongs to that version. Attached to the current one, 1,097 of them were a second copy of a decision the earlier version's review file already holds.
- **A drifted row was a chimera.** Example, `13АВ-РД-АР1.1-К1` `F-004`: the log holds «Противоречие назначения помещения 1.МОП.7…», accepted on 2026-05-06, with no version named. The review of `v002` (2026-11-13, after the re-analysis of 2026-11-11) rejects its `F-004`, a finding about fire belts. The merged row was the May text with the November rejection and its reason. `R-159i` settled whose text such a row takes; the verdict and the reason were not asked about and were taken from the other record.
- **A different text alone is not a different finding.** 213 has 2 keys whose texts differ by wording only: the log entry and the review item carry the same verdict, the same reason and the same time to the millisecond. They are one event and stay one row.
- **Corrections of what was first reported to the owner on 2026-11-30:**
  - 213 holds 4 imprecise decisions, not 6. The 2 «merged» ones are the reworded pair above and are correct as loaded.
  - 214 was said to have 1,184 numbers that hold two findings and 205 contradicted verdicts. The contradicted verdicts are 175: the 30 are review items without a verdict yet, where the log decides alone. And the numbers that truly hold two findings on one version are 69: for the rest, the log's decision belongs to another version of the document (above).
- **On the real stack (213):** 4 decisions have the later verdict and reason with the earlier time and reviewer (`su10_registry`, 2026-05-30, instead of Калинина А., 2026-10-27). No decision of 213 carries a verdict that contradicts its text.
- **Changes in four days** (inventories of 2026-11-26 and 2026-11-30): 238 new decisions; in 214 the reason of 98, the verdict of 18 and the reviewer and time of 2 changed under an existing key.
- **A forget did not hold against a repeat** (found while building, shown on a throwaway database). `0072` kept the legacy key only in the provenance row, which a forget removes; the next pass found no key and created the case again. The docstring of `import_legacy_case` said the opposite.
- **The memory's model already has the shape.** Every memory table is append-only. A case may hold several decisions; `decision_memory_case_current` shows the latest by `decided_at`, then by id.

## What was built
### Part 1 — the loader reads one decision from one record (`scripts/legacy_import/inventory.py`)
For a key held by both the log and a review file (`relate`):
- **One event** (the same verdict, and the same finding or times within two minutes): as before. The log gives the text, time and reviewer; the review gives the reason when it has one.
- **Decided again** (the same finding, another verdict): the later record whole: verdict, reason, reviewer and time. The text stays the log's (`R-159i`). The reason of the earlier, opposite decision is never lent. The earlier decision is counted `superseded_in_source` and not loaded.
- **Two findings** (different texts and different events): two rows, each whole. `split_log` is the log's decision with the log's text. `split_review` is the review's decision with the text and attributes of the latest analysis under that number.
- **A log entry that names no version** stays on the document's current version unless that version holds another finding under the number. Then it goes to the newest version that holds the log's own text under the number (`matched_version`), and relates to that version's review item as above. It never takes the place of a log entry that names that version. When no version holds its text it stays on the current one, as the first of two rows.
- The latest analysis lends its norm references and page only where its text agrees with the log's (it lent them unconditionally before).
- A zone-less time is Moscow time, as in the loader.
- Every row carries its `relation`; the plan and the summary count them.

Real data by the rule: 49,299 decisions (49,479 by the old merge). The rows of 213, 256, 297 and 314 are byte for byte what they were before the version rule was added; against the old merge, the only rows of 213 that change are the 4 decided again. The plan of 214 is 22,131 decisions to import and 594 without a text.

### Part 2 — the memory takes a later decision of the same finding (migration `0074_legacy_redecisions`)
`decision_memory.public.import_legacy_case`, under a key already loaded:
- **the same decision:** nothing is written (`unchanged`);
- **the same finding, another decision** (verdict, reason, reviewer or time): a decision row of `origin_kind` `imported` and its text are appended and become current (`revised`). Its provenance goes to `decision_memory_legacy_decision`: the batch, the expert's name (`R-159d`) and the whole reason when longer than 4,000 characters. An equal time is won by the appended decision;
- **a decision dated earlier than the current one:** `conflict` (`legacy_decision_not_later`); it could not become current;
- **another finding** (the text differs): `conflict` (`legacy_finding_differs`), never an overwrite;
- **a forgotten case:** nothing is written (`forgotten`).

A finding is its text. Its other attributes (recommendation, proposed severity, category, section, norm references, page, text source, document) stay as first written; a repeat that brings other ones gets `attributes_differ` and changes nothing.

`decision_memory_legacy_key` holds the SHA-256 of the legacy key, one row per imported case, append-only, and is what the write path now looks a key up by. A forget leaves it, so a forgotten decision stays forgotten. The migration gives every existing imported case its key.

The loader (`load.py`), on `legacy_finding_differs`, loads the fact as its own case under the item id «number~first 16 hex of the SHA-256 of the finding's text». It is derived from the old data alone, so a repeat finds it. This loads the `split_review` row of a drifted number, and a finding that a later re-analysis puts under a loaded number.

Report counts: `imported`, `already_present`, `revised`, `separate_finding`, `attributes_kept`, `forgotten`, `refused`.

### What stays
- No case, decision or provenance row is updated or deleted. A forget stays the operator's tool.
- No API shape changes and the contract version does not move: a case already lists its decisions.
- The author stays the service account «Импорт из старой системы» (`R-159d`).

## Paths
- `scripts/legacy_import/{inventory,load}.py`; `tests/unit/scripts/test_legacy_import_inventory.py`, `tests/integration/legacy_import/test_loader.py`.
- `src/auditmanager/decision_memory/{legacy_import,public}.py`; `tests/unit/decision_memory/test_legacy_import.py`.
- `db/migrations/versions/20261130_0074_legacy_redecisions.py`; `tests/integration/db/test_legacy_redecisions_migration.py`.
- The places that enumerate memory tables, as `0072` did: `scripts/recovery/{schema_coverage,grant_classification,memory_forget,product_purge}.py`, `infra/deploy/apply-grants.sh`, and the tests that hold them.
- The migration head's pins: `scripts/recovery/schema_coverage.py`, `tests/support/expected_facts.json`, `docs/manual-tests/PC-01_prototype.md`, `docs/program/CURRENT_STATE.md`.
- `docs/architecture/adr/ADR-0027-decision-memory.md` (addendum 2026-11-30), `docs/program/P02_SEAMS.md`, `docs/program/OWNER_RULINGS_2026-09-17.md` (section 3.75).

## Checks run (2026-11-30, throwaway PostgreSQL 17.11 and MinIO from the stack images, loopback only)
- `tests/unit/scripts/test_legacy_import_inventory.py` (9), `test_legacy_import_load.py`, `tests/unit/decision_memory` (128): pass.
- `tests/integration/db/test_legacy_redecisions_migration.py` (6): pass. It holds the key against the write path's digest, the guards of both tables, every outcome of a repeat, the forget (shown able to fail: without the key's row the same fact is a new case) and the downgrade.
- `tests/integration/legacy_import/test_loader.py` (2): pass. The second loads, changes the old data and repeats twice.
- `tests/integration/db/` memory, shape and lifecycle suites: the same 5 failures before and after the change, all of them pins of this fork older than this task (4 expect the head `0067`; 1 is the identity-format sweep with 3 older columns).
- Constraint and index counts of `schema_coverage.py` were measured at `0074`: c 1621, f 422, p 173, t 9, u 145; 552 indexes.
- `tests/integration/recovery/test_memory_forget.py` (46): pass. The new case runs the operator's tool on an imported case that holds an appended decision: the provenance, the texts and the content go; the case, its two decisions and the key's digest stay; a repeat of `import_legacy_case` writes nothing.
- `tests/integration/db/test_schema_invariant_inventory.py`, resealed from a fresh database at `0074`: columns 1956 → 1965, relations 186 → 188, constraints 2357 → 2370, indexes 547 → 552, triggers 306 → 309; every other family is unchanged.
- `tests/integration/db/test_application_role_grants.py` and `tests/integration/recovery/test_grant_classification.py` (with `psql` on `PATH`): 139 pass. The application role inserts into and reads both new tables and can neither update nor delete in them. The 2 failures are the dump-and-restore shapes, which fail the same way before the change.
- `tests/integration/recovery/test_product_purge.py`, `test_schema_coverage.py`: the same 2 failures before and after (`test_every_event_type_and_command_type…`, `test_a_dry_run_prints…`).

## Rehearsal (2026-11-30, throwaway PostgreSQL and MinIO, the loader on the host with `--rehearsal`)
- **213 as on the real stack, then the repeat.** Loaded with the code of `6419882f3` on a database at `0073` (214 s): 16 versions, 1,957 decisions, 173 with a document and 1,784 without, the numbers of the real load. The database was then moved to `0074` with the code of `eefc27d20` (every one of the 1,957 cases got its key) and the load repeated (211 s): 16 versions replayed, 1,953 decisions already present, **4 revised**, nothing refused. The four are `133_23-ГК-ОВ1.1` `F-006`, `F-017`, `REG-…-1` and `REG-…-4`: each now holds two decisions, and the current one is Калинина А.'s rejection of 2026-10-27 18:47 MSK; the first (`su10_registry`, 2026-05-30) stays.
- **A third pass of 213** (209 s): 1,957 already present, nothing written.
- **214 whole, before the version rule** (code of `eefc27d20`): 2,437 s (40 min 37 s). 250 versions loaded and 11 refused by the product's ingest (below); 23,501 decisions imported, of them 1,154 as separate findings under «number~hash»; no decision refused. **The second pass** (2,408 s): 250 versions replayed, 23,501 decisions already present, the 1,154 found again under their keys, nothing written. In the database: 23,501 cases, decisions and keys.
- **What that load showed.** `13АВ-РД-АР1.1-К1` `F-004` held the log's finding twice, on `v001` (from its review file) and on `v002` (the log's entry, attached to the current version). The version rule above is the answer, and it is what remains to be rehearsed on 214: its plan is now 22,131 decisions with 69 separate findings. The write path and the loader's apply are unchanged by it.
- **214 whole under the final rule** (code of `a4b360795`, with the version match): 2,483 s (41 min 23 s). 251 versions loaded and 10 refused by the product's ingest; 22,131 decisions imported, the plan's number, of them 69 as separate findings; no decision refused. **The second pass** (2,406 s): 251 versions replayed, 22,131 decisions already present, the 69 found again, nothing written. In the database: 22,131 cases, decisions and keys.
- **The ingest's refusals move with the host's load.** The first rehearsals refused 11 versions (10 by the reader's limits), this one 10 (9): one document near the 120-second limit was read this time. A version refused in one pass and read in a later one leaves its decisions without a document link (below, known limits).

## Dress rehearsal of the release (2026-11-30, instance `l9rel`, the real `deploy.sh`, every owner command under a pty of 9 rows)
The stand was brought to the server's state with the server's own steps, then released.
1. **The server's state.** A worktree at `a297e6141`, an environment from `first_install_env.py create` (loopback port only), `deploy.sh` (148 s, ending `[default_credential]` as a fresh stack must), the administrator's password changed through `POST /auth/password`, `deploy.sh` again (exit 0) and `verify-deployed.sh` («the deployed stack IS this tree»). Then the owner's `l9-copy.sh run 213_…`: the copy, the restore test, `attest … import` (the `real_data` marker), the load of 213 by the wrapper (16 versions, 1,957 decisions), `resume`. Database at `0073_ird_section`.
2. **What the timer does after the push.** `deploy.sh` at the candidate with no copy: exit 3, `[stand_copy_fresh] this deploy migrates the database (checkout 0074_legacy_redecisions, database 0073_ird_section) and the stand holds real data, and there is no fresh copy receipt … Nothing was built or started.` The same containers kept running, the site answered 200, the database stayed at `0073`. The checkout was left at the candidate, as `deploy-local.sh` leaves it.
3. **The owner's release command** (`.local/handoff/l9-release.sh run`, the word «да»): `dump-db`, `inventory-s3`, `fetch`, the restore test («restored here and its fingerprint reproduced»), `attest <stamp> <dump> <report> publish <sha>`, then `deploy.sh`: «under the open copy …, attested for this commit», «migrating 0073_ird_section -> 0074_legacy_redecisions under the copy», the grants, `verify-deployed.sh` («the deployed stack IS this tree»), `resume`. Exit 0; 1 min 10 s with the writers stopped on this small stand.
4. **The repeat pass of 213 on the released stand** (`l9-copy.sh run 213_…`, the words «повтор» and «да»), the loader in the one-off `api` container as the application role: 16 versions replayed, 1,953 decisions already present, 4 revised, nothing refused; 1,957 keys in `decision_memory_legacy_key`, written by the migration.

Not rehearsed, and why it is covered: `deploy-local.sh` itself (the stand-in ran what its remote block runs after the fetch: the checkout, `deploy.sh`, `verify-deployed.sh`). It ran on the real server on 2026-11-30 (`9d2775d27`, by hand) and by the timer since; its `--sha` form and the guard `stand-copy-fresh` are held by `tests/unit/deploy/test_deploy_local.py` and `tests/integration/composition/test_stand_copy_fresh.py` (60 pass). The server's restore test takes 1 min 13 s and its build is longer than the stand's cached one, so the real window is longer than 1 min 10 s; it was not measured.

## Publication (2026-12-01)
- The owner's answer to the poll «Отправлять a4b360795 в main?»: «Да, отправляй (Рекомендую)» (`R-159t`).
- Before the push: the candidate tree clean, `origin/main` and the remote `main` both `a297e6141`, an ancestor of the candidate. Pushed `a297e6141..a4b360795` at 12:47 MSK, a fast-forward. The release record is `.local/handoff/release-candidate-a4b360795.md`.
- Eight minutes later the seven `newauditmanager-*` containers were the same ones, all healthy; the timer's service had last exited with status 0. The deploy log and the server's checkout are readable by root only, so the refusal itself was not read from here; the owner's command shows the checkout and the database head before it stops anything.
- Nothing else is pushed to `main` until the owner has run the release command: it deploys the tip of `main`, and the approval names this SHA.

## Deployed (2026-12-03)
The owner ran both commands on 2026-12-03. The first tries of the release command (2026-12-01 and 2026-12-03) stopped at its confirmation and changed nothing: the word «да» arrived as `lf`, typed on the Latin layout. Both helpers take `lf` and `gjdnjh` since.

Read from here (the container list, the `migrate` log, the image; no secret, nothing changed):
- The image `newauditmanager-api:latest` (`sha256:d2ead559…`) was built at 12:09:49 MSK and holds `20261130_0074_legacy_redecisions.py` and the import code that reads the key table (`legacy_key_digest`). `api`, `worker`, `migrate` and `release-notes` were created from it at 12:09:56; `api`, `worker` and `web` are healthy.
- `newauditmanager-migrate-1` runs `alembic upgrade head` from that image. It ran at 12:09:58, 12:10:48 and 12:21:40 MSK and its last run exited 0, so the database is at the image's head, `0074_legacy_redecisions`. Its log carries no «Running upgrade» line, as on the stand `l9rel`: `deploy.sh` migrates in a one-off `compose run --rm migrate`, and the service's own run finds nothing to do.
- The repeat pass of 213 (`l9-copy.sh run 213_…`): the copy `20261203T091510Z` closed, the site stopped for 6 min 35 s, the last line «ГОТОВО: объект … загружен», which the helper prints only when the loader exits 0.

Not read from here, and owed by the owner's two read-only commands (`l9-release.sh check`, `l9-copy.sh report`): the release command's own output and its `verify-deployed.sh` line, the server checkout's `HEAD`, `alembic_version` itself, and the counts of the repeat pass (expected: 1,953 already present, 4 revised, nothing refused). Until the report is read the 4 corrections are expected, not shown.

A launch of `l9-copy.sh run 213_…` from 2026-11-30 14:25 MSK is still in the process list (PIDs 307743, 307992, 307993): stopped (`T`), no children, its terminal gone. It holds nothing and cannot take input.

## Release
It carries a migration, and the stand holds real data, so the deploy needs a fresh copy attested for `publish` and still open (`R-146t`, `deploy.sh` guard `stand-copy-fresh`): a window of several minutes with the site stopped. `l9-copy.sh` attests `import` and is not that receipt. Publishing to `origin/main` needs the owner's «да» for the SHA (`R-159t`).

The order, as rehearsed:
1. The push to `origin/main`. The timer's deploy is refused `[stand_copy_fresh]` before the build; the site keeps running the previous images, and the timer does not try that SHA again.
2. The owner runs `sudo bash .local/handoff/l9-release.sh run`: the copy, the restore test, `attest … publish <the published SHA>`, `deploy-local.sh --deploy-path /srv/newauditmanager --sha <SHA>`, `resume`. On any failure after the stop it resumes the site itself.
3. The owner runs `sudo bash .local/handoff/l9-copy.sh run 213_Mosfilmovskaya_31A_KingSons` (the word «повтор»): the repeat pass that corrects the 4 decisions.
Between steps 1 and 2 the checkout holds the new loader and the `api` image the old code, so no load is run in that interval.

## Integration and rollback
- The migration adds two tables and changes no existing row. Its downgrade is refused once a decision has been appended or an imported case forgotten.
- Until the release nothing changes on the real stack. The released loader must not run against a stack below `0074`: the write path reads the key table.
- A wrongly appended decision is not removed; a later pass appends the right one, and the case can be withdrawn or forgotten by the existing operations.

## Known limits
- The earlier log decision of a finding decided again is not loaded (60 over all objects).
- A finding reworded by a re-analysis under the same number, with a decision of another time, cannot be told from another finding: it becomes a separate case, and the earlier case stays with its decision.
- A log entry without a version is matched to a version only when the current version refutes the assumption. Where the current version has no finding under the number at all, the entry stays on the current version, as on 213, whose loaded keys must not move.
- A case's document link and other attributes are fixed at its first import. A decision loaded without a document does not gain one when its version is loaded later; the report counts it (`attributes_kept`).
- A case forgotten before `0074` has no key. None exists on the real stack: 213 was loaded on 2026-11-30 and nothing was forgotten.
- The estimate of the change rate rests on four days.

## Found on the way, not part of this task
The rehearsal of 214 under the old rule (2026-11-30, 40 min 50 s, 250 of 261 versions loaded, 22,347 decisions) met 11 versions the product's own ingest refuses: 10 with `pdf_reader_limits` («Reading the document needed more memory or time than the accepted envelope allows») and 1 with a page that has no text layer (`13АВ-РД-НВ` `v002`). Their decisions load without a document. Whether the limits are the same in the stack's `api` container is not measured.

Under the final rule (2026-11-30, both passes) the refused set was the same 10 versions, 9 by `pdf_reader_limits` and `13АВ-РД-НВ` `v002` by the page without a text layer; their PDFs are 9 to 46 MB. Counted from the inventory on 2026-12-03: 464 decisions of 214 name five of them (`13АВ-РД-АР4.1-К5` `v004` 125, `13АВ-РД-АК2-ПА` `v001` 121, `13АВ-РД-АСКУЭ` `v001` 82, `13АВ-РД-НВ` `v002` 76, `13АВ-РД-ОСПД-К3-К6.ПА` `v001` 60); the other five (`13АВ-РД-АК1-ПА_(Книга_1)` `v001` and `v002`, `13АВ-РД-АПЗ.АПС-К2` `v001`, `13АВ-РД-АСКУВТ_(Книга_3)` `v002`, `13АВ-РД-АСКУЭ` `v002`) carry none. Of the 22,131 decisions loaded, 13,491 have no document by the owner's earlier rulings (versions without a PDF, the old format); these 464 are among them. A refused version is tried again on every pass, so its document enters on a later pass once the ingest takes it; the link of a decision already loaded does not follow (see «Known limits»). What to do with the ten is the owner's choice before 214 is loaded.
