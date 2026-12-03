"""An object stream is parsed once for a document, not once for every lookup (`FORK-L9E`).

With pdfminer's cache off -- the stage's choice, so that a page's decoded content does not outlive
the page (`W55B-FIX`, X-2) -- pdfminer also forgets each *parsed object stream*, and parses the
whole stream again for every object it looks up in it. Nine ordinary drawing sets of the legacy
object 214 took the upload's stage reader 137 to 708 s that way, against the envelope's 120 s
(``docs/program/tasks/FORK-L9E-PDF-OBJECT-STREAMS.md``). ``extraction.keep_object_streams`` and
its twin in ``ingest.stage_reader`` keep the parser's result.

The fixture is a PDF written here byte by byte (``tests.support.object_stream_pdf``) and shown,
by the libraries themselves, to be the shape in question before anything is asserted of the
product. The count of parses is the library's own method, counted where it is defined.
"""

from __future__ import annotations

import inspect
import io
import textwrap
from pathlib import Path

import pdfplumber
import pypdf
import pypdfium2
import pytest
from pdfminer.pdfdocument import PDFDocument, PDFXRefStream
from pdfminer.pdftypes import PDFStream

from auditmanager.analysis.stages import extraction
from auditmanager.ingest import stage_reader
from tests.support.object_stream_pdf import OBJECT_STREAMS, object_stream_pdf, page_text

PAGES = 12


@pytest.fixture
def parses(monkeypatch: pytest.MonkeyPatch) -> list[tuple[int, list[object]]]:
    """Every parse of an object stream pdfminer makes: the stream's number and what it gave."""
    seen: list[tuple[int, list[object]]] = []
    library_parse = PDFDocument._get_objects

    def counted(self: PDFDocument, stream: PDFStream) -> tuple[list[object], int]:
        found = library_parse(self, stream)
        seen.append((stream.objid, found[0]))
        return found

    monkeypatch.setattr(PDFDocument, "_get_objects", counted)
    return seen


def test_premise_the_fixture_keeps_its_dictionaries_in_object_streams() -> None:
    data = object_stream_pdf(PAGES)
    assert len(pypdf.PdfReader(io.BytesIO(data)).pages) == PAGES
    document = pypdfium2.PdfDocument(data)
    try:
        assert len(document) == PAGES
    finally:
        document.close()
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        assert [type(xref) for xref in pdf.doc.xrefs] == [PDFXRefStream]
        compressed = [number for number in pdf.doc.xrefs[0].get_objids()
                      if pdf.doc.xrefs[0].get_pos(number)[0] is not None]
        assert len({pdf.doc.xrefs[0].get_pos(number)[0] for number in compressed}) == OBJECT_STREAMS
        assert len(compressed) >= PAGES + 4          # the catalog, the tree, the font, the resources, the pages


def test_premise_with_the_cache_off_the_library_parses_a_stream_for_every_lookup(
    parses: list[tuple[int, list[object]]],
) -> None:
    """The defect, in the library alone: more parses than there are pages, for two streams."""
    with pdfplumber.open(io.BytesIO(object_stream_pdf(PAGES))) as pdf:
        pdf.doc.caching = False
        assert len(pdf.pages) == PAGES
    assert len(parses) > PAGES


def test_the_stage_parses_each_object_stream_once(
    parses: list[tuple[int, list[object]]], tmp_path: Path,
) -> None:
    path = tmp_path / "set.pdf"
    path.write_bytes(object_stream_pdf(PAGES))
    document = extraction.extract_document(path)
    assert [page.text for page in document.pages] == [page_text(n) for n in range(1, PAGES + 1)]
    assert len(parses) == OBJECT_STREAMS
    assert len({number for number, _ in parses}) == OBJECT_STREAMS


def test_what_is_kept_holds_no_stream(parses: list[tuple[int, list[object]]], tmp_path: Path) -> None:
    """An object stream holds no stream object, so no page's content is among what is kept."""
    path = tmp_path / "set.pdf"
    path.write_bytes(object_stream_pdf(PAGES))
    extraction.extract_document(path)
    assert parses and not [item for _, kept in parses for item in kept if isinstance(item, PDFStream)]


def test_the_text_is_the_same_with_and_without_it(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    path = tmp_path / "set.pdf"
    path.write_bytes(object_stream_pdf(PAGES))
    kept = extraction.extract_document(path)
    monkeypatch.setattr(extraction, "keep_object_streams", lambda document: None)
    assert extraction.extract_document(path) == kept


def test_the_upload_reader_parses_each_object_stream_once(
    parses: list[tuple[int, list[object]]], tmp_path: Path,
) -> None:
    path = tmp_path / "set.pdf"
    path.write_bytes(object_stream_pdf(PAGES))
    with path.open("rb") as handle:
        assert stage_reader._pdfplumber_pages(handle.fileno()) == PAGES
    assert len(parses) == OBJECT_STREAMS


def _body(function: object) -> str:
    """A function's statements, without its name and its docstring."""
    source = textwrap.dedent(inspect.getsource(function))  # type: ignore[arg-type]
    return source.split('"""', 2)[2].strip()


def test_the_upload_reader_has_the_stages_function_word_for_word() -> None:
    """``stage_reader`` imports nothing of the product, so it carries a copy; the copy is the same."""
    assert _body(stage_reader._keep_object_streams) == _body(extraction.keep_object_streams)


def test_a_library_without_the_parse_is_the_servers_fault(tmp_path: Path) -> None:
    """Not a slow read, and not the document's ``source_unreadable``: the stage does not catch it."""

    class WithoutTheParse:
        """What a pdfminer that renamed ``_get_objects`` would hand over."""

    for keep in (extraction.keep_object_streams, stage_reader._keep_object_streams):
        with pytest.raises(AttributeError):
            keep(WithoutTheParse())

    path = tmp_path / "set.pdf"
    path.write_bytes(object_stream_pdf(PAGES))
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(extraction, "keep_object_streams", lambda document: document._renamed_away)
        with pytest.raises(AttributeError):
            extraction.extract_document(path)
