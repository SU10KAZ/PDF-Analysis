# FORK-L9E-PDF-OBJECT-STREAMS — a PDF kept in object streams is read in seconds

**Authority:** `R-159x` (the versions of 214 the ingest refuses are read first), `R-159y` (this plan), `R-159z` (`13АВ-РД-НВ` `v002` stays out; its decisions load without a document). Owner's poll answers of 2026-12-03, `docs/program/OWNER_RULINGS_2026-09-17.md` section 3.77.

## Outcome
The nine versions of object 214 that the upload refused with `pdf_reader_limits` are accepted by the same envelope with the same limits (2 GiB, 120 s a read), and a run reads them in seconds a page instead of minutes. The reading limit is not raised.

## What was measured (2026-12-03, read-only, a one-off container of the stand image, no network)
The two programs the envelope starts, run as it starts them over each refused PDF, with ceilings far above the product's (12 GiB, 1,800 s):

| Version | PDF | Pages | PDFium read | Stage read before | Stage read's pdfplumber part after |
| --- | --- | --- | --- | --- | --- |
| `13АВ-РД-АР4.1-К5` `v004` | 8.5 MB | 68 | 2.2 s | 182.6 s | 1.8 s |
| `13АВ-РД-ОСПД-К3-К6.ПА` `v001` | 10.1 MB | 75 | 2.4 s | 206.9 s | 1.3 s |
| `13АВ-РД-АК1-ПА_(Книга_1)` `v001` | 9.4 MB | 82 | 2.4 s | 147.0 s | 1.4 s |
| `13АВ-РД-АК1-ПА_(Книга_1)` `v002` | 15.2 MB | 81 | 4.2 s | 137.1 s | 1.4 s |
| `13АВ-РД-АК2-ПА` `v001` | 10.2 MB | 105 | 2.8 s | 358.8 s | 2.1 s |
| `13АВ-РД-АПЗ.АПС-К2` `v001` | 20.3 MB | 133 | 4.6 s | 171.8 s | 1.3 s |
| `13АВ-РД-АСКУВТ_(Книга_3)` `v002` | 21.0 MB | 83 | 6.4 s | 141.1 s | 1.7 s |
| `13АВ-РД-АСКУЭ` `v001` | 32.5 MB | 109 | 9.8 s | 288.9 s | 2.6 s |
| `13АВ-РД-АСКУЭ` `v002` | 26.8 MB | 150 | 8.2 s | 708.0 s | 4.7 s |

- Memory was never the limit: the largest address space was 513 MiB (PDFium, `АК1-ПА` `v002`) and 329 MiB for the stage read.
- Every one of the nine was readable; each was stopped by the stage reader's 120 s.
- The cause, from a profile of the first: `pdfplumber` building its page list took 93 s (1.6 s with pdfminer's cache on), all of it in `PDFDocument._get_objects`, called 91 times. With `caching = False` (`W55B-FIX` X-2) pdfminer forgets a parsed object stream as well as the objects it resolved, and parses the whole stream again for every object it looks up in it. These documents keep their dictionaries in two to four object streams.
- The run reads the same way: `extract_document` gave 34 of 68 pages of the first document in 392 s, and all 68 in 38 s (peak resident 257 MiB) once each object stream is parsed once.
- Raising the limit instead would have needed more than 708 s a read, over nginx's 300 s for the API's answer, and would have left a run of such a document at tens of minutes.
- `13АВ-РД-НВ` `v002` is another matter: 87 of its 156 pages have no text layer (pages 5, 15–26, 28–30, 35–98, 111–114, 149, 152, 153), and the envelope requires text on every page (`every_page_has_extractable_text`). `R-159z`: it stays out, and its 76 decisions load without a document. The poll put the count at 91; 87 is the count of the list.

## What was built
- `analysis.stages.extraction.keep_object_streams(document)`: the parser's result for each object stream is kept for the life of the document; `caching` stays off. An object stream holds no stream object (ISO 32000-1, 7.5.7), so no page's content is among what is kept. Called by `extract_document` and by the run's precheck child (`pdf_precheck_child.py`).
- `ingest.stage_reader._keep_object_streams`: the same function, copied, because that program imports nothing of the product; a test holds the two bodies equal. The program checks that pdfminer still has `_get_objects` before it says `ready`, so a library without it is the server's fault and not every document's `text_unreadable`.
- No limit, contract, migration, dependency or screen changes. `PDFDocument._get_objects` is private to pdfminer.six, which `pyproject.toml` pins.
- Release note: `release-notes/0.34.0.json` revision 2, one `fixed` item on the object screen's upload.

## Paths
`src/auditmanager/analysis/stages/{extraction,pdf_precheck_child}.py`, `src/auditmanager/ingest/stage_reader.py`, `tests/support/object_stream_pdf.py`, `tests/unit/analysis/test_object_streams.py`, `tests/integration/ingest/test_object_streams_within_limits.py`, `release-notes/0.34.0.json`, `tests/contract/release_notes/test_release_notes_form.py` (the revision map), this file, `docs/program/FORK_ROADMAP.md`, `docs/program/OWNER_RULINGS_2026-09-17.md`.

## Checks run (2026-12-03)
- **The count of parses** (`tests/unit/analysis/test_object_streams.py`, 8 pass): the fixture is shown by pypdf, PDFium and pdfminer to keep its dictionaries in two object streams; with the cache off the library alone parses more often than there are pages; `extract_document` and the upload reader's `_pdfplumber_pages` parse each stream once; nothing kept is a stream; the extracted document is equal with and without the function; the two copies of the function are word for word the same; a document without `_get_objects` raises `AttributeError`, which the stage does not turn into `source_unreadable`.
- **The two programs under a CPU ceiling** (`tests/integration/ingest/test_object_streams_within_limits.py`, 2 pass in 3.5 s): 40 pages sharing an object stream with 200,000 unread numbers, a ceiling of 10 s; `inspect_pdf` accepts it and the run's precheck returns its 40 pages. **Shown able to fail:** with the call taken out of `stage_reader.py` and of `pdf_precheck_child.py` both fail on the ceiling (20.6 s for the pair); the calls were put back.
- **The nine real PDFs through `inspect_pdf` with the product's own limits** (the stand image, the tree's `src` mounted over it): all nine accepted, 6.4 to 22.4 s each for both reads; `13АВ-РД-НВ` `v002` refused `every_page_has_extractable_text`, as before.
- **The same result on a real document:** `extract_document` over `13АВ-РД-АР4.1-К5` `v004` with the function and with it turned off gives equal documents (68 pages, 287,663 characters, the same SHA-256 of the whole result) in 38.6 s and 555.6 s.
- **Around the change**, the tree and the commit before it side by side (`tests/unit/analysis`, `tests/unit/ingest`, the reader-bound, readers-agree, envelope-differential, page-release and collection-scope suites): 76 failed and 1,441 passed before, 76 failed and 1,451 passed after; the two failure lists are equal (the prompt-token guard and the finding-block scenarios, older than this work), and the ten more passes are the new tests. The page-release suite (`test_extraction_releases_each_page.py`), which holds what `W55B-FIX` X-2 bounded, passes on both.
- **The release note:** `tests/contract/release_notes` (30 pass) with the revision map at `"0.34.0": 2`.
- Not run: `make gate` (the owner's direct order is needed), the web suites (no web file changed), a browser journey (no screen changed). The project has no Python linter or type checker configured.

## Rehearsal of 214 (2026-12-03, throwaway PostgreSQL 17.11 and MinIO, the loader on the host with `--rehearsal`, commit `02c79b0c3`)
- One pass, exit 0, **624 s** (the pass of 2026-11-30 took about 41 minutes: the documents it accepted were read slowly too).
- Versions: 275 loaded, **1 refused** (`13АВ-РД-НВ` `v002`, the page without a text layer), 104 old format, 193 without a PDF; 235 documents.
- Decisions: 22,257 imported, 9,106 with a document and 13,151 without, 69 separate findings, 529 skipped for no text; 22,257 keys.
- The plan is larger than on 2026-11-30 (261 versions, 225 documents, 2.82 GB, 22,131 decisions; now 276, 236, 3.04 GB, 22,257) because PDF-proverka is in use: 15 versions with a PDF appeared in those three days (`13АВ-РД-АР2-К3` `v001`, `13АВ-РД-АР2-К4-К5` `v002`, `13АВ-РД-АР2-К6` `v001`, `СТ26_01-14_АР6-РД` `v001`, `СТ26_01-14-СОФ1-РД` … `СОФ7-РД` `v001`, `13АВ-РД-ЭМ-К4` `v003`, `13АВ-РД-КК-К3-6` `v003`, `13АВ-РД-КК-К4-5` `v004`, `13АВ-РД-АПН-НС` `v002`). The loader's code is the same as then; the two plans were compared.
- The two containers were removed by their ids afterwards.

## Dress rehearsal on the stand (2026-12-03, instance `l9rel`, the real `deploy.sh`, the owner's command under a pty of 9 rows)
1. **The release, commit `043cf9076`:** `deploy.sh` then `verify-deployed.sh`: «the deployed stack IS this tree (043cf9076)»; no migration, so no copy was asked for; `api`, `worker` and `web` healthy; the note loader's one-off run wrote `appended=1 unchanged=89` (revision 2 of `0.34.0`), the service's own run after it `unchanged=90`. A first try was refused `[stand_dir_unsearchable]` before any build: the call had not named the stand's own copy directory. Nothing was started by it.
2. **The owner's load of 214** (`l9-copy.sh run 214_Alia_ASTERUS`, the login, «да» typed as `lf`), the loader in the stack's one-off `api` container as the application role: exit 0, the stand stopped for **14 min 6 s**, of which the load 13 min 50 s. 275 versions loaded, 1 refused (`13АВ-РД-НВ` `v002`), 235 documents, 22,257 decisions (9,106 with a document, 13,151 without), 69 separate findings: every count equal to the host rehearsal's.
- So the reader's limits hold in the stack's container as on the host, which the note of 2026-11-30 left unmeasured.
- The real server's window is longer by its copy: its dump and restore test took about 2 minutes on 2026-12-03 against seconds here. Expected: 16 to 18 minutes with the site stopped, not the 45 named before.

## Published and deployed (2026-12-04)
- The owner's answer to the poll «Отправлять 2d7b4328a в main?»: «Да, отправляй (Рекомендую)» (`R-159t`). Before the push: the tree clean at `2d7b4328a`, the remote `main` at `a4b360795`, an ancestor. Pushed `a4b360795..2d7b4328a` at 01:31 MSK, a fast-forward.
- The timer deployed it: `api` and `worker` created at 01:35:18 MSK from an image built that minute, both healthy; `migrate` and `release-notes` exited 0. Read from the image: `keep_object_streams` in the three files, `release-notes/0.34.0.json` at revision 2, the head still `0074`. The site answers.
- Not read from here: the timer's log and `verify-deployed.sh` (root only). The note service's own run logs `unchanged=90`, as on the stand after its one-off run had appended.
- Next: the owner's `l9-copy.sh run 214_Alia_ASTERUS`.

## Rehearsal of the other six objects (2026-12-04, throwaway PostgreSQL and MinIO, the loader on the host with `--rehearsal`, commit `f4cc9a007`)
One database for the six, 59 minutes in all, every pass exit 0. No version was refused `pdf_reader_limits`.

| Object | Loaded | Refused | Other | Decisions | Time |
| --- | --- | --- | --- | --- | --- |
| `297_Sobytie_6_2_Donstroy` | 141 | 3 | 42 without a PDF | 7,318 (4,963 with a document) | 690 s |
| `313_LOT_31_LSR` | 103 | 3 | 6 duplicate PDFs | none (comparison sources) | 311 s |
| `272_Sadovnicheskaya_76_Balchug_Esteyt` | 50 | 2 | 46 duplicate PDFs | none | 100 s |
| `256_Primavera_K14_Spartak` | 450 | 14 | 36 duplicate PDFs, 31 without a PDF | 12,865 (8,616 with a document), 36 separate findings | 1,941 s |
| `314_Sobytie_6_1_Donstroy` | 117 | 3 | 17 without a PDF | 5,403 (4,363 with a document) | 364 s |
| `Stories` | 108 | 2 | 16 duplicate PDFs | none | 163 s |

The 27 refusals are of two rules, neither of them the reader's limits:
- **A page without a text layer** (`every_page_has_extractable_text`), 22 versions, 824 decisions by the inventory of 2026-11-30: 14 of 256 (`77_2025-Р-ЛГ2.1_Часть_1_V1` … `Часть_7_V1`, `СТ2601-14-ИТП.АТМ-РД_V1`, `СТ26_01-14-НСС-РД_V1`, `СТ26_01-14-ТМ-РД_V1` `v002`, `СТ26_01-14-УУТЭ1-РД_V1` `v002` and `v003`, `СТ26_01-14-УУТЭ2-РД_V1` `v002`, `СТ26_01-14-ЭОМ.ИТП-РД_V1`; 777 decisions), 2 of 297 (`ПД-ОО542664-ВК0-1`, 47 decisions; `СТУ_ПБ_Изм.№2`), 1 of 314 (the `СТУ_Изм.№2…` text), 3 of 313 and 2 of 272 (comparison sources, no decisions).
- **More than 500 pages** (`MAX_PAGES`, a quota the relaxed intake mode lifts), 5 versions, 205 decisions: `ПД-00542664-АОВ` of 297 (770 pages, 98 decisions), `ПД-00580716-СР0` (719 pages, 18) and `ПД-00580716-ЭОМ_0-3` (865 pages, 89) of 314, `005-01._МР-1586-00-П-ПЗ4` (545 pages) and `035._MP-1586-00-П-ООС1` (776 pages) of Stories.

`R-160a` and `R-160b` (owner's poll answers, 2026-12-04): all 27 stay out, and their decisions load without a document, as `R-159z` ruled for the one version of 214. So the six objects can be loaded with the loader as it is. The two containers were removed by their ids.

## Known limits
- What is kept grows with the number of object streams a document has. A document built to hold many large ones is stopped by the readers' address space, as before; with the library's cache on it would hold the same and more.
- `13АВ-РД-НВ` `v002` and any other version with a page without a text layer stay refused.
- The other six objects were rehearsed on the host only (see above), not in the stack's container.

## Integration and rollback
- No migration and no contract change: the release is deployed by the host timer after the push to `main`, which needs the owner's «да» for the SHA (`R-159t`). The site is not stopped for a copy.
- Rollback is the revert of the commit: nothing is stored differently.
- After the release: the rehearsal of 214 recorded below is the expectation for its real load (`l9-copy.sh run 214_Alia_ASTERUS`).
