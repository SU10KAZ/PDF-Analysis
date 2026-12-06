# FORK-L9G-BLOCK-CEILINGS — a portal bundle holds 6 000 blocks; IMAGE blocks stay 1 000

**Authority:** `R-160f` (owner's poll answer of 2026-12-04, `docs/program/OWNER_RULINGS_2026-09-17.md` section 3.81): the block ceilings are a step of their own, a measurement first. The scope of the change: `R-160h` (owner's answer of 2026-12-06, section 3.84). **State:** measured, built, published and deployed 2026-12-06 (`f90cd0d85`).

## The ceilings before the change
`ingest/bundle_envelope.py`: at most 3 000 blocks in a bundle (`MAX_BLOCKS`), 1 000 IMAGE blocks (`MAX_IMAGE_BLOCKS`), 100 blocks on a page (`MAX_BLOCKS_PER_PAGE`); `ingest/bundle_archive.py`: `_blocks.json` of at most 4 MiB. They were set in `W55B-FIX` from 674 synthetic bundles and one export of 30 pages. A bundle over one of them is refused `blocks_count` by name.

## Part 1: the block lists of the old system (1 587 lists, every object of PDF-proverka, read 2026-12-06)
- **None is over a ceiling**, and one is past half of one: `ПД-00542664-АОВ` `v001`, 770 pages, 1 838 blocks (61 %), 688 IMAGE blocks (69 %), a list of 1.05 MB. The most blocks on one page: 40; the most IMAGE blocks on one page: 33.
- The 192 lists of 100 pages and more, as a density:

| Density | Blocks a page | IMAGE blocks a page | Carried to 1 000 pages: blocks (ceiling 3 000) | IMAGE blocks (ceiling 1 000) |
| --- | --- | --- | --- | --- |
| median | 1.72 | 0.39 | 1 720 | 390 |
| 90th percentile | 3.05 | 0.88 | 3 050 | 880 |
| 99th percentile | 4.16 | 1.61 | 4 160 | 1 610 |
| the densest (`ПД-00542664-СОУЭ-5` `v002`, 112 pages) | 5.40 | 2.66 | 5 400 | 2 660 |

- Carried to 1 000 pages, 22 of the 192 would be over 3 000 blocks and 15 over 1 000 IMAGE blocks. The dense lists are the short ones (drawings, 100 to 150 pages); the five real documents over 500 pages have 1.0 to 2.4 blocks and 0 to 0.9 IMAGE blocks a page.
- So with the page quota at 1 000 (`FORK-L9F`) the ceiling a long dense bundle meets first is the 3 000 blocks: the densest 11 % of these lists (22 of 192) would be over it at 1 000 pages, and the densest 8 % (15 of 192) over the IMAGE ceiling.

## Part 2: what the crops cost (the run's `source_preparation` and `page_geometry_extraction`, as the executor calls them, with the version's own block list and markdown; a throwaway S3; one process on four cores at low priority)
`×N` is a block list the old system never produced: each IMAGE block made N blocks, every copy a little smaller, so every crop is a distinct image.

| Document | Pages | Blocks | IMAGE blocks | `source_preparation` | `page_geometry_extraction` | Crops stored | Their size | Largest crop | Peak resident | Longest silence |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `ПД-00580716-КЖ0-2.3.С1` `v002` | 81 | 615 | 277 | 49.6 s | 87.1 s | 277 | 66.6 MiB | 0.87 MiB | 301 MiB | 2.4 s |
| `ПД-00542664-СОУЭ-5` `v002` | 112 | 605 | 298 | 116.6 s | 159.5 s | 293 | 100.9 MiB | 2.43 MiB | 427 MiB | 5.0 s |
| `СТ26_01-14-АПС.СОУЭ-РД_V1` `v001` | 416 | 1 326 | 313 | 510.1 s | 600.5 s | 313 | 128.9 MiB | 0.92 MiB | 574 MiB | 9.3 s |
| `ПД-00542664-АОВ` `v001` | 770 | 1 838 | 688 | 164.4 s | 271.5 s | 687 | 153.0 MiB | 1.18 MiB | 541 MiB | 5.8 s |
| `ПД-00542664-АОВ` `v001` ×3 | 770 | 3 214 | 2 064 | 162.2 s | 424.8 s | 2 059 | 456.7 MiB | 1.23 MiB | 766 MiB | 6.1 s |
| `ПД-00542664-СОУЭ-5` `v002` ×6 | 112 | 2 095 | 1 788 | 116.3 s | 387.7 s | 1 761 | 618.1 MiB | 2.67 MiB | 494 MiB | 5.1 s |

- **A crop costs 0.11 to 0.16 s and 0.22 to 0.35 MiB** (the difference between a document and its ×N: 153 s for 1 372 more crops, 228 s for 1 468 more). 2 000 crops add about 4 to 5 minutes to the stage and store 0.5 to 0.7 GiB. Against the limits: the crop budget of a version is 2 GiB (`runs/crop_budget.MAX_CROP_BYTES`); a stage may be silent for 1 800 s outside a model call and was silent for at most 9.3 s.
- **The stage does not refuse 2 064 IMAGE blocks or 3 214 blocks**: the ceilings live in the upload envelope alone.
- Without the block list the same stage took 210.4 s on `ПД-00542664-АОВ` (`FORK-L9F`, measured on the PDF alone): the 687 crops are about a minute of the 271.5 s.
- A fact outside the question: `СТ26_01-14-АПС.СОУЭ-РД_V1`, 416 pages, takes 510 s and 600 s in the two stages whatever its crops; its pages are heavy to read.

## What else an IMAGE block is
A crop is a source of the analysis: `analysis/extended/core.py` orders the crops and windows them, 16 a window, under `SECTION_MAX_SOURCES` (1 000) and `SECTION_MAX_WINDOWS` (63); `workflow.MAX_WORKFLOW_WINDOWS` (63) and the section bound of `runs/cost_policy.py` are the same numbers. A bundle of more than 1 000 IMAGE blocks would be admitted by a raised envelope and then refused by a run's bounds. Raising `MAX_IMAGE_BLOCKS` past 1 000 is therefore a change of the analysis bounds and of the cost of a run (each crop is an image sent to the model), and the model stages are not measured (paid). The total of blocks has no such tie: TEXT and STAMP blocks are stored, labelled in the Excel export (`exports/xlsx/source_labels._MAX_BLOCKS`, 3 000) and read as text.

## Not measured
- The model stages. No provider on the measuring host, and they are paid.
- A real block list over the ceilings: the old system has none; the ×N lists stand in for it.
- At the time of the measurement, the ingest of a `_blocks.json` larger than 4 MiB (the real maximum is 1.05 MB; 3 214 blocks were 1.37 MB). The change's own test admits a list of 4.66 MiB.

## Options for the owner (asked by poll, 2026-12-06)
1. Raise the total of blocks to 6 000 (the densest real list carried to 1 000 pages is 5 400), with `_blocks.json` to 8 MiB and the export's ceiling; IMAGE blocks stay 1 000, the analysis' own bound. **Chosen (`R-160h`).**
2. The same, and IMAGE blocks to 2 000 with the analysis bounds (sources 2 000, windows 125): a change of the paid part, with its own measurement.
3. Leave the ceilings: no real document is over them.

## What was built (`R-160h`)
| Where | Before | Now |
| --- | --- | --- |
| `ingest/bundle_envelope.MAX_BLOCKS` | 3 000 | 6 000 |
| `ingest/bundle_archive.BLOCKS_MEMBER_BYTES` (and `DEFAULT_LIMITS.blocks_member_bytes`) | 4 MiB | 8 MiB |
| `exports/xlsx/source_labels._MAX_BLOCKS`, `_MAX_BLOCKS_BYTES` | 3000, 4 MiB | 6000, 8 MiB |
| `tools/fixtures/portal_bundle/portal_format.MAX_BLOCKS` (the generator's own check) | 3 000 | 6 000 |
| the site's sentence for `blocks_count` (`web/src/entities/document-version/model/upload-envelope.ts`) | «…3000 во всём комплекте…» | «…6000 во всём комплекте…» |
| the note of `validation_failed` in `contracts/domain/v1/error-codes.json` (prose) | «more than 3 000 in all», «bound at 4 MiB» | «more than 6 000 in all», «bound at 8 MiB» |

Unchanged: `MAX_IMAGE_BLOCKS` (1 000), `MAX_BLOCKS_PER_PAGE` (100), the analysis bounds, the crop budget, the page quota, the relaxed deployment's figures, the contract version (1.62.0), the migration head (`0074`), `VERSION` (0.34.0). No file of the v3 rules digest is touched, so a cost consent taken before the release stays good.

- **Why 8 MiB.** In the old system's lists of a hundred blocks or more a block takes 577 bytes at the median, 699 at the 99th percentile and 815 at the most: 6 000 blocks take 3.3 to 4.7 MiB, so the ceiling of 6 000 could not be reached inside 4 MiB.
- **The contract file.** The catalogue is frozen at 1.62.0 and stays so: only the two figures in the prose of one note moved, in the commit that moves the code, as `PDF-READER-ROOM-01` (`eb5e148b3`, 2026-11-11) did for the owner's earlier raised limits. `test_the_ceilings_the_note_states_are_the_codes` holds the note to the code. No hash of the file is pinned anywhere in the tree.
- **Release note:** `release-notes/0.34.0.json` revision 4, one `improved` item (five items of seven); the revision map of the form test.
- **New test file:** `tests/unit/ingest/test_block_quota.py` holds the figures of the modules, the fixture generator, the site's sentence and the contract note to each other.

## Checks run (2026-12-06; one process at a time on four cores at low priority)
| Check | Result |
| --- | --- |
| `tests/unit/ingest/test_block_quota.py`, `test_intake_mode.py`, `test_page_quota.py`, `comparison_zip/test_portal_policy_unchanged.py`, `tests/contract/api_v1/test_w55b_fix_constraints.py`, `test_contract_seal.py`, `tests/contract/shared_kernel/test_error_kernel.py` | 124 pass, 1 fails: `test_the_set_policy_is_not_wired_into_the_portal_path`, red on `main` too |
| `tests/integration/ingest/test_block_ceilings.py` (with a bundle of 6 000 blocks through the archive reader and the whole envelope, 6 001 refused `blocks_count`; a list of 4.66 MiB admitted, and refused `bundle_member_size` under the earlier 4 MiB), `tests/integration/exports/test_xlsx_source_labels.py` (6 000 blocks read, 6 001 refused) | 33 pass; neither needs a database |
| `tests/integration/ingest/test_bundle_archive.py`, `tests/contract/fixtures_ar/test_portal_bundles.py` | 342 pass |
| `tests/contract/release_notes` | 30 pass |
| Web: `upload-failure`, `upload-envelope`, `version-upload-screen`, the rendered-language guard; `tsc --noEmit`; `eslint` on the changed file | 113 pass; nothing printed |
| `tools/fixtures/build_portal_bundles.py --check`, `build_ar_corpus.py --check`, `build_journey_inputs.py --check` | OK |
| `git diff --check` | clean |

**Mutations** (each alone, bytecode cache off, the same four test files before and after: 56 pass): `MAX_BLOCKS` back to 3 000: 9 fail; `BLOCKS_MEMBER_BYTES` back to 4 MiB: 6 fail; the export's `_MAX_BLOCKS` back to 3000: 2 fail; its `_MAX_BLOCKS_BYTES` back to 4 MiB: 1 fails; `MAX_IMAGE_BLOCKS` to 2 000: 5 fail.

## Known limits
- **The parse of a list built to cost memory.** `json.loads` of 8 MiB of empty objects peaks at 221 MiB of process memory (117 MiB for 4 MiB), measured here. The `api` and `worker` containers have no memory limit, and an upload needs a signed-in user.
- **A bundle of more than 1 000 IMAGE blocks is still refused** `blocks_count`: carried to 1 000 pages, 15 of the 192 real lists of a hundred pages or more would be. Raising it is the option not chosen.
- **Not run:** `make gate` (the owner's direct order); the web production build and a browser journey (one sentence changed); a dress rehearsal of the deploy on a stand; whole test directories; a real bundle of more than 3 000 blocks (the old system has none: the generated bundle of 6 000 stands in at ingest, the ×3 list of 3 214 at the geometry stage); the model stages.
- **Stale prose left alone:** the description of the API document (`contracts/api/v1/openapi.json`, the history of `W55B`) still says «the limits become 500 pages and 250 MiB»; the page quota has been 1 000 since `FORK-L9F`. That file is copied into `web/` under a lock, so it is a contract owner's edit, not part of this change.

## Published and deployed (2026-12-06)
- The owner's «Да, отправляй (Рекомендую)» for `f90cd0d85667ae79d052851d87ef79bf7f971759` (poll of 2026-12-06, under `R-159t`). Rechecked before the push: clean tree, remote `main` = `fa5689dce`, fast-forward. Pushed at 15:20 MSK with the six docs commits before it.
- Deployed by the host timer: the image built at 15:25 MSK, `api`, `worker` and `web` recreated at 15:26 MSK and healthy, `migrate` and `release-notes` exited 0. A one-off container of the new image, without a network, printed 6 000 blocks, 1 000 IMAGE blocks, 100 a page, 8 MiB for the member and for the export, and the note at revision 4 with five items; `/login` answers 200. The timer's log and `verify-deployed.sh` are root-only and were not read.
- On the exact commit, clean tree, before the push: 453 tests pass (the block quota, the intake mode, the page quota, the block ceilings, the Excel labels, the bundle archive, the constraints of the note, the contract seal, the release notes, the acceptance command). `tests/contract/test_validate_bootstrap.py` cannot run under the runtime interpreter (no `jsonschema`; 28 of 33 fail for that reason; the gate ignores the file).

## Enumerator ownership
- enumerated_set_changed: no

## Captured premise evidence
- premise: no block list of the old system is over a ceiling of the upload envelope

### P-01 — the census of the old system's block lists
- captured_at: 2026-12-06
- command: `python3 -I census.py /srv/auditmanager/data/projects_v2/objects census.jsonl`
- captured_output:
  ```text
  files 1587 read 1587 errors 0
  over a ceiling today: 0
  at or over 50 % of a ceiling: 1
  at or over 80 % of a ceiling: 0
  bundles of 100+ pages: 192
  their density carried to 1000 pages, IMAGE over 1000: 15 blocks over 3000: 22
  ```
- interpretation: the lines of the output that carry the premise; the script (a session file, not committed) counts blocks by type in every `*_blocks.json` and compares them with 3 000, 1 000, 100 a page and 4 MiB

## Historical evidence
- correction_mode: none

## Publication authority
- development_target: none
- origin_main_authority: none; the fork has only `main`, and its integrator pushes there after the owner's «да» for the exact SHA
