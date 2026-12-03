"""A document kept in object streams is read inside the readers' limits (`FORK-L9E`).

Nine ordinary drawing sets of the legacy object 214 were refused ``pdf_reader_limits``: the
upload's second reader (``ingest.stage_reader``) needed 137 to 708 s of its 120, parsing an object
stream again for every object it looked up in it. The run's own readers
(``analysis.stages.pdf_precheck`` and ``extraction``) read the same way.
``tests/unit/analysis/test_object_streams.py`` counts the parses in this process; here the two
programs the product starts are run as it starts them, under a CPU ceiling the kernel enforces.

The document is 40 pages whose dictionaries share an object stream with 200 000 numbers nobody
reads (``tests.support.object_stream_pdf``). Measured on the development host: parsing that
stream for every page costs pdfminer 34 s of CPU for the page list alone; parsing it once, 0.4 s
for the pages and their text. The ceiling below is 10 s -- CPU time, which a loaded host does
not stretch -- so the readers pass only if they parse it once. Shown able to fail: with either
call of ``keep_object_streams`` taken out, its test here fails on the ceiling
(``docs/program/tasks/FORK-L9E-PDF-OBJECT-STREAMS.md``).

The module needs no database and no container.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from auditmanager.analysis.stages import pdf_precheck
from auditmanager.analysis.stages.pdf_precheck import PdfPrecheckLimits
from auditmanager.ingest import envelope
from auditmanager.ingest.envelope import inspect_pdf
from tests.support.object_stream_pdf import object_stream_pdf, page_text

PAGES = 40
PADDING = 200_000
#: CPU seconds each reader may use. Far under what a parse for every page costs, far over one parse.
CEILING = 10


@pytest.fixture(scope="session", autouse=True)
def lane_environment() -> None:  # type: ignore[override]
    """Overrides ``conftest.lane_environment``: this module reaches no service."""


@pytest.fixture(autouse=True)
def clean_tables() -> None:  # type: ignore[override]
    """Overrides ``conftest.clean_tables``: there is no database to empty."""


@pytest.fixture(scope="module")
def drawing_set() -> bytes:
    return object_stream_pdf(PAGES, padding=PADDING)


def test_the_upload_accepts_it_inside_the_readers_time(
    drawing_set: bytes, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(envelope, "READER_SECONDS", CEILING)
    facts = inspect_pdf(drawing_set, require_text=True)
    assert facts.page_count == PAGES
    assert facts.page_has_layer == (True,) * PAGES


def test_the_runs_precheck_reads_it_inside_its_time(drawing_set: bytes, tmp_path: Path) -> None:
    path = tmp_path / "set.pdf"
    path.write_bytes(drawing_set)
    limits = replace(PdfPrecheckLimits(), cpu_seconds=CEILING)
    document = pdf_precheck.extract_document(path, expected_page_count=PAGES, limits=limits)
    assert [page.text for page in document.pages] == [page_text(n) for n in range(1, PAGES + 1)]
