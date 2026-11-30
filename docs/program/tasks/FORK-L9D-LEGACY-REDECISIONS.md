# FORK-L9D-LEGACY-REDECISIONS — a repeat pass brings over what PDF-proverka changed

Status: **proposed 2026-11-30, waiting for the owner's approval.** Owner: the fork's single integrator. Follows `FORK-L9C-LEGACY-LOADER`; precedes the loads of objects that are still under work in PDF-proverka (`FORK-L9-LEGACY-IMPORT`, section «The old system is still in use»).

## Outcome
- A decision of PDF-proverka is one event from one source. The inventory no longer builds a decision out of two.
- A repeat pass of the loader brings over a decision the old system changed after its load: the case gets the later decision beside the earlier one. Nothing is overwritten.
- Another finding shown under an already-loaded number becomes its own case.
- Object 213, loaded on 2026-11-30 under the earlier rule, is corrected by an ordinary repeat pass.

## Facts that shape it (measured 2026-11-30, read-only)
- **The decision log stopped on 2026-10-02 15:23** (28,413 entries, the file's own time). The review files (`04_review/expert_review.json`, 47,556 decisions) are written to this day. For a key both hold, the log is the state on or before 2 October and the review file is the live state.
- **The merge of `inventory.py` takes the verdict and the reason from the review item, and the text, the time and the reviewer from the log entry.** For keys held by both sources:

  | Relation of the two records | 213 | 214 | 256 | 297 | 314 |
  | --- | --- | --- | --- | --- | --- |
  | Same verdict, times within 2 minutes: one event | 1,559 | 6,489 | 9,561 | 4,004 | 2,509 |
  | Same verdict, times apart (a carry-over or a re-affirmation) | 2 | 411 | 33 | 70 | 40 |
  | Same finding text, **different verdicts**; the review is the later one every time | 4 | 49 | 6 | 0 | 1 |
  | **Different finding texts** (the number drifted): two findings merged into one row | 2 | 1,184 | 36 | 0 | 0 |
  | of these, with different verdicts | 0 | 205 | 7 | 0 | 0 |

- **A drifted row is a chimera.** Example, `13АВ-РД-АР1.1-К1` `F-004`: the log holds «Противоречие назначения помещения 1.МОП.7…», accepted on 2026-05-06, with no version named. The review of `v002` (2026-11-13, after the re-analysis of 2026-11-11) rejects its `F-004`, which is a finding about fire belts. The merged row is the May text with the November rejection and its reason. `R-159i` settled whose text such a row takes; the verdict and the reason were not asked about and were taken from the other record.
  - 1,134 of the 1,184 in 214 are log entries without a version, attached to the current version by assumption.
- **On the real stack (213):** 2 drifted rows (verdicts equal; the reason shown belongs to the other finding) and 4 rows with the later verdict but the earlier time and reviewer. No row of 213 carries a verdict that contradicts its text.
- **Changes in four days** (inventories of 2026-11-26 and 2026-11-30): 238 new decisions; in 214 the reason of 98, the verdict of 18 and the reviewer and time of 2 changed under an existing key. Part are real re-decisions (an expert replacing an auto-carried decision by their own), part are the drift above appearing when a review file is written.
- **The memory's model already has the shape.** Every memory table is append-only. A case may hold several decisions; `decision_memory_case_current` shows the latest by `decided_at`, then by id. `import_legacy_case` today refuses any difference under a loaded key as `conflict`.

## Shape
### Part 1 — the loader reads one decision from one source (`scripts/legacy_import/`, no product change)
For a key held by both the log and a review file:
- **One event** (same verdict): as today. The log gives the text, the time and the reviewer (the original decision); the review gives the reason when it has one.
- **Re-decided** (same finding, different verdicts): the later record whole. The verdict, reason, reviewer and time come from the review item; the text stays the log's (`R-159i`). The earlier log decision is counted as `superseded_in_source` and not loaded.
- **Drifted** (different finding texts): two rows.
  - the log's decision whole (text, verdict, reason, reviewer, time), under the key as today;
  - the review's decision whole, with the text of the latest analysis under that number.
- A log entry without a version keeps today's attachment to the current version.
- The plan and the report count each of the three.

### Part 2 — the memory takes a later decision of the same finding (product, migration `0074`)
`decision_memory.public.import_legacy_case`, under a key already loaded:
- **the same fact:** nothing is written (as today);
- **the same finding, another decision** (verdict, reason, reviewer or time): a new decision row of `origin_kind` `imported` and its text are appended to the case, and it becomes the current one. Its provenance (the expert's name of `R-159d`, the whole reason when longer than 4,000 characters, the batch, the fact's digest) goes to a new table `decision_memory_legacy_decision`, one row per appended decision, KEEP under the forget guard like `decision_memory_legacy_origin`. A decision whose time is earlier than the case's current one is refused and reported: it could not become current;
- **another finding** (text, recommendation, proposed severity, category, section, norm references, page, text source or document differ): `conflict` with `conflict_reason: legacy_finding_differs`, as today never an overwrite;
- a forgotten case accepts nothing, as today.

The loader, on `legacy_finding_differs`, loads the fact as its own case under the key «number ~ hash of the finding», derived from the old data alone. A repeat finds it there. This is what loads the second row of a drifted pair, and what a later re-analysis of a loaded version needs.

Report counts: `imported`, `already_present`, `revised`, `separate_finding`, `refused`.

### What stays
- No case, decision or provenance row is updated or deleted. A forget stays the operator's tool.
- No API shape changes: a case already lists its decisions. The contract version does not move unless a reader needs the new provenance; none does.
- The author stays the service account «Импорт из старой системы» (`R-159d`).

## Paths
- `scripts/legacy_import/{inventory,load}.py`, their unit and integration tests.
- `src/auditmanager/decision_memory/{legacy_import,public}.py`.
- `db/migrations/versions/…_0074_decision_memory_legacy_decision.py` and the places that enumerate memory tables, as `0072` did for `decision_memory_legacy_origin`: the schema shape and invariant inventories, `apply-grants.sh` and the grant classification, `memory_forget.py`, `product_purge.py`, `schema_coverage.py`, `docs/program/P02_SEAMS.md`.
- `docs/architecture/adr/ADR-0027-decision-memory.md` (a dated addendum), `docs/program/OWNER_RULINGS_2026-09-17.md` (the ruling), this file.

## Order
1. Part 1 with its tests; a fresh plan of every object reconciled against the table above.
2. Part 2: the migration, the write path, the readers' tests, the recovery tools.
3. Rehearsal on a throwaway stack: 213 loaded under the old rule, then a repeat under the new one (expected: 2 separate findings, 6 revised, the rest already present); then 214 whole, and a second pass that changes nothing.
4. Release. It carries a migration, so the deploy needs a fresh copy attested for `publish` (`R-146t`): a window of several minutes with the site stopped.
5. A repeat pass of 213 on the real stack inside a copy window, then the next objects.

## Checks
- Unit: every relation of the table above, on synthetic data; the digests and the derived key are stable.
- Integration on PostgreSQL: append, refusal of an earlier time, refusal after a forget, the forget and the purge remove the new table's rows, upgrade and downgrade of `0074` (the downgrade refuses while the table holds rows).
- The loader's integration test: load, change the old data, repeat.
- Rehearsal numbers recorded here.

## Integration and rollback
- The migration adds one table and changes no existing row. Its downgrade is refused once the table is populated, like `0072`.
- Until the release, nothing changes on the real stack. A repeat pass of today's loader on 213 changes nothing.
- A wrongly appended decision is not removed; a later pass appends the right one, and the case can be withdrawn or forgotten by the existing operations.

## Known limits
- The earlier log decision of a re-decided finding is not loaded (60 over all objects).
- A finding reworded by a re-analysis is indistinguishable from another finding under the same number and becomes a separate case; the earlier case stays, with its decision.
- The estimate of the change rate rests on four days.
