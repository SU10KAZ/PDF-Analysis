"""A portal bundle holds 6 000 blocks and still 1 000 IMAGE blocks (`FORK-L9G`, `R-160h`).

The owner's ruling after the measurement of the old system's 1 587 block lists
(``docs/program/tasks/FORK-L9G-BLOCK-CEILINGS.md``): with the page quota at 1 000 the densest real
list, carried to that quota, holds 5 400 blocks, so the bundle's ceiling is 6 000 and its
``_blocks.json`` may take 8 MiB. The IMAGE ceiling stays: an IMAGE block is a source of the extended
analysis, which takes 1 000 of them.

The figures are written in modules that may not import one another, and once in the sentence the
site shows; this module holds them to each other. Container-free.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from auditmanager.analysis.extended import core
from auditmanager.exports.xlsx import source_labels
from auditmanager.ingest import bundle_archive, bundle_envelope, envelope

ROOT = Path(__file__).resolve().parents[3]
MiB = 1024 * 1024
BLOCKS = 6_000
IMAGE_BLOCKS = 1_000
PER_PAGE = 100
MEMBER_BYTES = 8 * MiB

#: `FORK-L9G`, counted on the old system's block lists on 2026-12-06: the densest list of a hundred
#: pages or more (blocks a page), the largest list, and the bytes of a block in a real list.
DENSEST_BLOCKS_A_PAGE = 5.40
LARGEST_LIST = 1_838
LARGEST_BYTES_A_BLOCK = 815


def test_the_bundle_ceilings_are_the_ruled_ones() -> None:
    assert bundle_envelope.MAX_BLOCKS == BLOCKS
    assert bundle_envelope.MAX_IMAGE_BLOCKS == IMAGE_BLOCKS
    assert bundle_envelope.MAX_BLOCKS_PER_PAGE == PER_PAGE
    assert bundle_archive.BLOCKS_MEMBER_BYTES == bundle_archive.DEFAULT_LIMITS.blocks_member_bytes == MEMBER_BYTES


def test_the_block_ceiling_covers_the_densest_real_list_at_the_page_quota() -> None:
    assert DENSEST_BLOCKS_A_PAGE * envelope.MAX_PAGES <= bundle_envelope.MAX_BLOCKS
    assert LARGEST_LIST * 3 <= bundle_envelope.MAX_BLOCKS


def test_the_member_bound_holds_the_ceilings_worth_of_real_blocks_and_the_old_one_did_not() -> None:
    worst = bundle_envelope.MAX_BLOCKS * LARGEST_BYTES_A_BLOCK
    assert 4 * MiB < worst <= bundle_archive.BLOCKS_MEMBER_BYTES
    assert bundle_archive.BLOCKS_MEMBER_BYTES <= bundle_archive.TEXT_MEMBER_BYTES


def test_an_image_block_is_a_source_and_the_analysis_takes_as_many_as_the_bundle_brings() -> None:
    assert bundle_envelope.MAX_IMAGE_BLOCKS == core.SECTION_MAX_SOURCES


def test_the_export_reads_what_the_upload_admits() -> None:
    assert source_labels._MAX_BLOCKS == bundle_envelope.MAX_BLOCKS  # noqa: SLF001
    assert source_labels._MAX_BLOCKS_BYTES == bundle_archive.BLOCKS_MEMBER_BYTES  # noqa: SLF001


def test_the_fixture_generator_restates_the_ceilings() -> None:
    text = (ROOT / "tools/fixtures/portal_bundle/portal_format.py").read_text(encoding="utf-8")
    stated = {name: int(value.replace("_", "")) for name, value in
              re.findall(r"^(MAX_BLOCKS_PER_PAGE|MAX_BLOCKS|MAX_IMAGE_BLOCKS) = ([0-9_]+)$", text, flags=re.M)}
    assert stated == {"MAX_BLOCKS_PER_PAGE": PER_PAGE, "MAX_BLOCKS": BLOCKS, "MAX_IMAGE_BLOCKS": IMAGE_BLOCKS}


def test_the_sentence_the_site_shows_states_the_same_figures() -> None:
    text = (ROOT / "web/src/entities/document-version/model/upload-envelope.ts").read_text(encoding="utf-8")
    sentence = re.search(r"blocks_count:\s*'([^']+)'", text)
    assert sentence, "the blocks_count sentence moved"
    assert [int(n) for n in re.findall(r"\d+", sentence.group(1))] == [PER_PAGE, BLOCKS, IMAGE_BLOCKS]


def test_the_catalogue_note_states_the_same_figures() -> None:
    catalogue = json.loads((ROOT / "contracts/domain/v1/error-codes.json").read_text(encoding="utf-8"))
    notes = " ".join(catalogue["codes"]["validation_failed"]["notes"])
    assert "more than 100 blocks on one page, more than 6 000 in all, or more than 1 000 IMAGE blocks" in notes
    assert "_blocks.json is bound at 8 MiB" in notes
