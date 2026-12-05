# FORK-L9G-BLOCK-CEILINGS — the block ceilings of a portal bundle, measured; the change waits for the owner's scope

**Authority:** `R-160f` (owner's poll answer of 2026-12-04, `docs/program/OWNER_RULINGS_2026-09-17.md` section 3.81): the block ceilings are a step of their own, a measurement first. **State:** measured 2026-12-06; nothing in the product is changed yet.

## The ceilings today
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
- The ingest of a `_blocks.json` larger than 4 MiB (the real maximum is 1.05 MB; 3 214 blocks were 1.37 MB).

## Options for the owner (asked by poll, 2026-12-06)
1. Raise the total of blocks to 6 000 (the densest real list carried to 1 000 pages is 5 400), with `_blocks.json` to 8 MiB and the export's ceiling; IMAGE blocks stay 1 000, the analysis' own bound.
2. The same, and IMAGE blocks to 2 000 with the analysis bounds (sources 2 000, windows 125): a change of the paid part, with its own measurement.
3. Leave the ceilings: no real document is over them.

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
