# Task FORK-L9A-IRD-SECTION — the storage-only section ИРД

**Status:** built 2026-11-27 (slice A of `FORK-L9-LEGACY-IMPORT`). Basis: owner ruling `R-159e`.

## Outcome
Documents can be filed, classified and listed under ИРД («ИРД — Исходно-разрешительная документация», code `IRD`).
- They are imported from PDF-proverka (34 versions in the inventory) or uploaded by hand.
- No profile analyses ИРД. A run on a version classified `IRD` is refused with the typed `section_profile_unavailable` and a message naming the storage-only section. Nothing is skipped silently.

## Places that enumerate the section codes (survey of 2026-11-27, base `27688bc6f`)
| Place | What changes |
| --- | --- |
| `contracts/api/v1/openapi.json` `ProjectSection` (27 uses) | Unchanged: the fifteen analysed sections. |
| New `DocumentSection` (`ProjectSection` + `IRD`) | Used by `UploadDocumentRequest.section`, `DocumentVersion.section`, `ClassifyDocumentVersionRequest`, `CorrectVersionClassificationRequest`, `VersionClassification`, `VersionClassificationRevision`, `SectionReviewOption`, `SectionDocumentCount` and `ComparedVersion`, and the `section_code` filter of `listDocuments`. Contract 1.62.0. |
| `0011`, `0024`, `0028` CHECKs | History, not edited. New `0073_ird_section` widens `ck_document_section`, `ck_document_version_classification_section_code` and `ck_document_version_classification_correction_section_code` to sixteen. |
| `0026` price lists, comparison upload sets, vendor lists, specifications | Unchanged: analysis seams keep the fifteen. |
| `src/auditmanager/sections/suggestion_patterns.json` and `suggestion.py` | Sixteen entries; `IRD` carries `storage_only: true`; the catalogue refuses any other storage-only code. |
| `sections.classification` / `sections.public` | `SECTION_CODES` stays the fifteen analysed codes. New `DOCUMENT_SECTION_CODES` (sixteen) and `STORAGE_ONLY_SECTION_CODES` (`IRD`). |
| `sections.routing` | Refuses `section_storage_only` before any profile lookup. `route_classified_version` maps it to `section_profile_unavailable` with its own message. |
| `sections.review` | Sixteen options. |
| `analysis.text.profile_registry` `SECTION_CODES` / `PROJECT_STRUCTURE_ORDER` | Unchanged (fifteen). Its tests compare with the catalogue's non-storage-only codes. |
| `dashboard.repository.PROJECT_SECTIONS` | Sixteen: ИРД documents are counted. |
| `bootstrap/composition.py` version comparison | Takes `DOCUMENT_SECTION_CODES`: an ИРД classification is not an integrity error; with no run the comparison refuses by its own rule. |
| `optimisation.policy.SECTION_ORDER`, `comparison/stage/candidates.py`, `ingest/comparison_pdf/stamp.py` | Unchanged (fifteen). |
| Web `entities/project/model/section.ts`, `section-colour.ts`, `globals.css` | `DocumentSectionCode`, `DOCUMENT_SECTIONS`, `DOCUMENT_STRUCTURE_ORDER` (ИРД last), a sixteenth colour token. The analysis-only lists (`PROJECT_SECTIONS`) stay the fifteen. |
| Web navigation, section page, classification forms, dashboard breakdown | Read the document sections. On ИРД the run actions are replaced by a note. |
| `tests/contract/domain_p02/test_project_section_catalog.py` | Holds `DocumentSection`, `0073`, the dashboard and the catalogue to the sixteen. |

## Checks
Recorded in the build record below.

## Integration and rollback
`0073` downgrades only while no document, classification or correction names `IRD`. The contract change is additive in requests and widens response enums: a minor version with a strict-reading note (`R-154h`).

## Enumerator ownership
- enumerated_set_changed: yes (`DocumentSection`, the section CHECKs, the section catalogue)

## Captured premise evidence
- premise: the survey above on `27688bc6f`; 34 ИРД versions in `.local/legacy-import/inventory-2026-11-26`

## Historical evidence
- correction_mode: none

## Publication authority
- development_target: a local branch; the fork's `origin` has no `dev`, and `main` deploys by the local timer (`R-158h`)
- origin_main_authority: none; the fork's delegated release integrator publishes main

## Build record (2026-11-27)
- **Commits on `docs/fork-l9-legacy-import`:**
  - `69496bcff` contract 1.62.0, `0073`, sections, web and tests;
  - the `FRONTEND_LOCK` reseal;
  - `218214fc5` release note 0.34.0 and `VERSION`.
- **The run refusal reuses `section_profile_unavailable`.** No new error code. The message names the storage-only ИРД; the sections boundary's reason is `section_storage_only`.
- **`SectionReview.options` is bounded at 16** (was 15): the review offers every document section.
- **On ИРД pages there is no optimisation and no run start:**
  - the section page shows no Σ card and no card selection;
  - on the version page «Последний прогон» and «Прогоны» show a note instead of «Запустить»;
  - the dashboard and the project structure show no «Оптимизация раздела»;
  - queue and batch starts skip ИРД versions.
- **Known limit:** the dashboard's «Не запускались» figure counts ИРД documents too, since they are never run. Left as is.
- **Checks.** Throwaway `l9a-pg-test` (project image), MinIO `l9a-minio-test`, `psql` 16 from the Ubuntu package, node 22.23.1.
  - `0073` up, down and up by hand, and `tests/integration/db/test_ird_section_migration.py`: 3 passed (the downgrade refusal included).
  - Schema inventory resealed: constraints digest only.
  - `tests/contract/{api_v1,domain_p02,program,release_notes}`, `tests/unit/{sections,scripts}`: 849 passed and 4 pre-existing failures (`test_cmp_seal_c4`, `test_seal52…evidence…`, `CurrentStateTest` length, `ANALYSIS-REPAIR-*` task files).
  - `tests/unit/analysis` and `tests/unit/dashboard`: the failures are the base `27688bc6f`'s (79 in those files); the rest pass.
  - `tests/integration/{db,sections,documents,dashboard,comparison,releases}`, the section routing tests and recovery coverage/grants:
    - 55 failures at first: 48 the base's (the `db` list and the 31 comparison report/specification failures);
    - 7 sixteen-section pins were then fixed, and the touched files rerun green (367 passed).
  - Web: `tsc` 0, `api:verify` OK, eslint on the changed files 0 errors, vitest 471 files and 8,251 tests passed.
- **Not run:** a browser journey, `next build` and the full `make gate`.
