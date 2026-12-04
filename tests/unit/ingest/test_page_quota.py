"""The page quota is 1 000 for an upload and its analysis, and 500 for comparison (`FORK-L9F`, `R-160d`).

The owner's ruling after the measurement of three documents of 719 to 865 pages
(``docs/program/tasks/FORK-L9F-PAGE-QUOTA-1000.md``): the upload envelope, the run's precheck, the
analysis bounds and the export admit 1 000 pages; comparison keeps the 500 its timings were taken at
and says so in its own refusal. The number is written in several modules that may not import one
another, so this module holds them to each other.

A text request allows for the framing of 500 pages. A longer document gives up the framing of the
pages past the 500th where its windows are planned, and every document of at most 500 pages keeps
the figures it had.

Container-free.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

import pytest

from auditmanager.analysis.extended import core, estimate
from auditmanager.analysis.stages.pdf_precheck import PdfPrecheckLimits
from auditmanager.analysis.text.budget import (
    FRAMED_PAGES,
    PAGE_FRAME_CHARACTERS,
    PAGE_FRAMING_ALLOWANCE_CHARACTERS,
    input_budget_characters,
    page_framing_reserve,
)
from auditmanager.analysis.text.prompt import render_document
from auditmanager.analysis.text.textlayer import load_text_layer
from auditmanager.analysis.text.windows import text_window_policy
from auditmanager.comparison import version_reader
from auditmanager.exports.xlsx import source_labels
from auditmanager.ingest import envelope
from auditmanager.ingest.comparison_pdf import envelope as comparison

MODEL = "claude-opus-5"
QUOTA = 1_000
COMPARISON_QUOTA = 500


def test_an_upload_its_precheck_its_analysis_and_its_export_admit_the_same_1000_pages() -> None:
    assert (envelope.MIN_PAGES, envelope.MAX_PAGES) == (1, QUOTA)
    assert PdfPrecheckLimits().max_pages == QUOTA
    assert core.SECTION_MAX_TEXT_PAGES == estimate.MAX_TEXT_PAGES == QUOTA
    assert source_labels._MAX_PAGES == QUOTA  # noqa: SLF001


def test_the_section_bounds_still_agree_at_1000_pages() -> None:
    """1 000 pages are 63 windows of 16, and a PDF without portal blocks is one source a page."""
    assert (QUOTA + 15) // 16 == core.SECTION_MAX_WINDOWS
    assert QUOTA <= core.SECTION_MAX_SOURCES


def test_comparison_keeps_500_pages_of_its_own() -> None:
    assert comparison.MAX_COMPARISON_PAGES == COMPARISON_QUOTA
    assert comparison.COMPARISON_POLICY.max_pages == COMPARISON_QUOTA
    assert version_reader.MAX_VERSION_PAGES == COMPARISON_QUOTA


def test_each_refusal_states_the_bound_of_the_path_that_refused() -> None:
    """Mutation: hand the comparison refusal back to the portal's wording -- it then states 1 000 pages."""
    portal = envelope._refusal_for("page_count", None)  # noqa: SLF001
    assert portal.detail_fields == {"field": "page_count", "constraint": "1 <= page_count <= 1000"}
    refused = comparison._refusal("page_count", None, comparison.COMPARISON_POLICY)  # noqa: SLF001
    assert refused.detail_fields == {"field": "page_count", "constraint": "1 <= page_count <= 500"}
    assert (refused.code, str(refused)) == (portal.code, str(portal))


def test_every_other_comparison_refusal_is_still_the_portals_own() -> None:
    for rule in ("encrypted", "unparseable"):
        ours = comparison._refusal(rule, None, comparison.COMPARISON_POLICY)  # noqa: SLF001
        theirs = envelope._refusal_for(rule, None)  # noqa: SLF001
        assert (ours.code, ours.detail_fields, str(ours)) == (theirs.code, theirs.detail_fields, str(theirs))


def test_the_journey_input_builder_sits_one_page_past_the_products_quota() -> None:
    """The tool is standard library only and restates the quota; its 1 001-page bundle is the browser journey's refusal."""
    tool = Path(__file__).resolve().parents[3] / "tools" / "fixtures" / "build_journey_inputs.py"
    restated = [
        node.value.value for node in ast.parse(tool.read_text(encoding="utf-8")).body
        if isinstance(node, ast.Assign) and [getattr(target, "id", None) for target in node.targets] == ["PRODUCT_MAX_PAGES"]
    ]
    assert restated == [envelope.MAX_PAGES]


# -- the framing of a document longer than 500 pages --------------------------------------


def framing(pages: int) -> int:
    layer = load_text_layer({
        "artifact_role": "prepared.text_layer", "artifact_version": "1.0.0",
        "normalization": {"id": "framing-probe"}, "version_uid": "ver_01M2FRWKW5Z4JK0M0K6PXGHDBT",
        "pages": [{"page_number": number, "char_start": 0, "char_end": 0, "text": ""}
                  for number in range(1, pages + 1)],
    })
    return len(render_document(layer))


def test_no_reserve_up_to_500_pages_and_one_frame_for_each_page_after() -> None:
    assert FRAMED_PAGES == 500
    assert [page_framing_reserve(pages) for pages in (None, 0, 1, 500)] == [0, 0, 0, 0]
    assert page_framing_reserve(501) == PAGE_FRAME_CHARACTERS
    assert page_framing_reserve(QUOTA) == 500 * PAGE_FRAME_CHARACTERS == 12_000


@pytest.mark.parametrize("bad", [-1, 1.5, True, "7"])
def test_the_reserve_refuses_what_cannot_be_a_page_count(bad: Any) -> None:
    with pytest.raises(ValueError):
        page_framing_reserve(bad)


@pytest.mark.parametrize("pages", [500, 501, 865, 999, QUOTA])
def test_the_allowance_and_the_reserve_cover_the_framing_of_every_admitted_document(pages: int) -> None:
    """Empty pages: the document that is all framing, and so the largest framing a request can carry."""
    assert framing(pages) <= PAGE_FRAMING_ALLOWANCE_CHARACTERS + page_framing_reserve(pages)


def test_the_cover_holds_at_every_page_count_from_500_to_the_quota() -> None:
    """Every count, not a sample: the banner grows by a character at 1 000, and so does the preamble's count."""
    short = [pages for pages in range(FRAMED_PAGES, QUOTA + 1)
             if framing(pages) > PAGE_FRAMING_ALLOWANCE_CHARACTERS + page_framing_reserve(pages)]
    assert short == []


def test_a_document_of_at_most_500_pages_is_windowed_exactly_as_before() -> None:
    budget = input_budget_characters(MODEL, 1.0)
    for pages in (None, 1, 500):
        assert text_window_policy(
            text_character_count=budget, model_id=MODEL, ceiling_usd=1.0, page_count=pages) is None
        policy = text_window_policy(
            text_character_count=budget + 1, model_id=MODEL, ceiling_usd=1.0, page_count=pages)
        assert policy is not None and policy.window_characters == budget


def test_a_longer_document_gives_up_the_framing_of_its_pages_past_the_500th() -> None:
    """Mutation: drop the reserve in ``text_window_policy`` -- the 1 000-page volume is sent whole again."""
    budget = input_budget_characters(MODEL, 1.0)
    reserve = page_framing_reserve(QUOTA)
    assert text_window_policy(
        text_character_count=budget - reserve, model_id=MODEL, ceiling_usd=1.0, page_count=QUOTA) is None
    policy = text_window_policy(
        text_character_count=budget - reserve + 1, model_id=MODEL, ceiling_usd=1.0, page_count=QUOTA)
    assert policy is not None and policy.window_characters == budget - reserve


def test_the_reserve_comes_off_an_approved_window_too() -> None:
    """A run with a cost consent is sized by the consent's figure; a long document still gives up its framing."""
    approved = 100_000
    policy = text_window_policy(
        text_character_count=approved, model_id=MODEL, ceiling_usd=1.0,
        approved_window_characters=approved, page_count=865)
    assert policy is not None and policy.window_characters == approved - 365 * PAGE_FRAME_CHARACTERS
    assert text_window_policy(
        text_character_count=approved, model_id=MODEL, ceiling_usd=1.0,
        approved_window_characters=approved, page_count=500) is None
