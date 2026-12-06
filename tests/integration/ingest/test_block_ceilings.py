"""The block list is bounded: per page, per bundle and in IMAGE blocks (`W55B-FIX`, X-4 and X-6).

`W55B-JUDGE-X` X-4: nothing bounded the number of portal blocks but the 16 MiB member, which
held about 120 000 IMAGE blocks, and every IMAGE block on a page that passes the box check is
cut, encoded and published as a crop of up to 4 000 000 pixels. X-6: ``_blocks.json`` cost
about 25 times its size in memory before a single block was judged.

* **The ceilings** (``blocks_count``): at most 100 blocks on a page, 6 000 in a bundle
  (`R-160h`; 3 000 before) and 1 000 IMAGE blocks in a bundle. Real maxima, measured on the
  674 corpus bundles and the owner's export (counts only): 9 blocks on a page, 500 in a
  bundle, 47 IMAGE blocks in a bundle; on the old system's 1 587 lists (`FORK-L9G`): 1 838
  in a bundle, and 5.40 a page in the densest of a hundred pages or more. Each ceiling is
  shown at its value (accepted) and one over it (refused), by the product and by the
  fixtures' reference checker, and the end-to-end page case through the archive reader and
  the whole envelope.
* **The member bound** of ``_blocks.json``: 8 MiB (`R-160h`; 4 MiB before), which holds
  6 000 blocks at the largest real size of a block; declared or counted, it answers
  ``bundle_member_size``, and the markdown, which is not parsed as JSON, keeps its own
  16 MiB bound.

Every expected figure is a literal. The module needs no database.
"""

from __future__ import annotations

import io
import json
import zipfile
from typing import Any

import pytest

from auditmanager.ingest import bundle_archive as ba
from auditmanager.ingest import bundle_envelope as be
from auditmanager.ingest.bundle_archive import BundleLimits
from portal_bundle import archive_negatives as an  # tools/fixtures, on the path via conftest
from portal_bundle import generated, validate, zipwrite
from portal_bundle import portal_format as fmt
from portal_bundle.blocklist import Block
from portal_bundle.bundle import build_bundle, make_files
from tests.integration.ingest.bundle_support import committed, judge

MiB = 1024 * 1024


@pytest.fixture(autouse=True)
def clean_tables() -> None:  # type: ignore[override]
    """Overrides ``conftest.clean_tables``: there is no database to empty."""


def _block(number: int, page: int, kind: str = "stamp") -> dict[str, Any]:
    return {
        "block_id": f"blk_{number:032x}", "page_index": page, "page_label": page + 1,
        "ordinal": None if kind == "stamp" else number, "block_type": kind,
        "status": "recognized", "coords_norm": [0.1, 0.1, 0.2, 0.2],
    }


def _blocks(count: int, *, per_page: int, kind: str = "stamp") -> list[dict[str, Any]]:
    return [_block(number, number // per_page, kind) for number in range(count)]


def _reference_says(blocks: list[dict[str, Any]]) -> list[str]:
    return [v.constraint for v in validate._check_block_ceilings({"blocks": blocks})]


CASES = [
    ("the page ceiling", _blocks(100, per_page=100), _blocks(101, per_page=101)),
    ("the bundle ceiling", _blocks(6_000, per_page=100), _blocks(6_001, per_page=100)),
    (
        "the IMAGE ceiling",
        _blocks(1_000, per_page=100, kind="image"),
        _blocks(1_001, per_page=100, kind="image"),
    ),
]


@pytest.mark.parametrize(("label", "at", "over"), CASES, ids=[c[0] for c in CASES])
def test_each_ceiling_admits_its_value_and_refuses_one_more(label: str, at: list, over: list) -> None:
    assert not be._over_a_ceiling(at), label
    assert _reference_says(at) == [], label
    assert be._over_a_ceiling(over), label
    assert _reference_says(over) == ["blocks_count"], label


def test_the_ceilings_are_the_measured_figures_and_the_fixtures_restate_them() -> None:
    assert (be.MAX_BLOCKS_PER_PAGE, be.MAX_BLOCKS, be.MAX_IMAGE_BLOCKS) == (100, 6_000, 1_000)
    assert (fmt.MAX_BLOCKS_PER_PAGE, fmt.MAX_BLOCKS, fmt.MAX_IMAGE_BLOCKS) == (100, 6_000, 1_000)
    # The real maxima (W55B-FIX §4) sit under each ceiling with the recorded margin.
    assert 9 * 11 <= be.MAX_BLOCKS_PER_PAGE
    assert 47 * 21 <= be.MAX_IMAGE_BLOCKS
    # `FORK-L9G`: the largest real list (1 838) three times over, and the densest real list
    # (5.40 blocks a page) carried to the page quota of 1 000.
    assert 1_838 * 3 <= be.MAX_BLOCKS
    assert 5_400 <= be.MAX_BLOCKS


def test_a_page_over_its_ceiling_is_refused_through_the_whole_envelope_by_both() -> None:
    data = an.blocks_over_the_page_ceiling()
    assert judge(data)[:2] == ("file", "blocks_count")
    limits = validate.Limits(member_bytes=ba.MEMBER_BYTES, stamp_audit_bytes=ba.STAMP_AUDIT_BYTES)
    assert validate.validate(data, limits).constraints == ("blocks_count",)


def _bundle_of(blocks: int) -> tuple[bytes, int]:
    """A 61-page bundle of ``blocks`` blocks: a TEXT block on every page and STAMP blocks, at most
    99 to a page, so no page passes its own ceiling. Returns the archive and the size of its
    ``_blocks.json``."""
    pdf = generated.pdf_with_n_pages(61)
    stamps = [Block(fmt.KIND_STAMP, n // 99, (0.5, 0.86, 0.9, 0.95)) for n in range(blocks - 61)]
    files = make_files(pdf, "pages_61", extra_blocks=stamps)
    expect = None if blocks <= fmt.MAX_BLOCKS else "blocks_count"
    return build_bundle(files, expect=expect).data, len(files.blocks_json)


def test_a_bundle_at_the_block_ceiling_is_admitted_whole_and_one_block_more_is_refused() -> None:
    """`FORK-L9G`, `R-160h`: 6 000 blocks pass the archive reader and the whole envelope."""
    at, size = _bundle_of(6_000)
    field, constraint, admission = judge(at)
    assert (field, constraint) == (None, None) and admission is not None
    assert size < ba.BLOCKS_MEMBER_BYTES
    over, _ = _bundle_of(6_001)
    assert judge(over)[:2] == ("file", "blocks_count")


def test_a_list_of_six_thousand_real_sized_blocks_needs_the_new_member_bound() -> None:
    """The list of 6 000 blocks, padded to the bytes real blocks take at their largest (815 a block,
    `FORK-L9G`), is over the earlier 4 MiB and inside 8 MiB: admitted now, a member over its size
    under the earlier bound."""
    items = an.members()
    target = next(i for i in items if i.name.endswith(b"_blocks.json"))
    size = 6_000 * 815
    assert 4 * MiB < size < ba.BLOCKS_MEMBER_BYTES
    target.payload = bytes(target.payload) + b" " * (size - len(target.payload))
    data = zipwrite.build_zip(items)
    assert judge(data)[:2] == (None, None)
    earlier = BundleLimits(blocks_member_bytes=4 * MiB)
    assert judge(data, earlier)[:2] == ("file", "bundle_member_size")


def test_every_committed_bundle_is_inside_the_ceilings() -> None:
    for name in ("ar_baseline", "ar_baseline_minimal", "ar_baseline_ocr_defects",
                 "image_only_with_block", "pages_31"):
        assert judge(committed(f"{name}.zip"))[:2] == (None, None), name


# -- the member bound of _blocks.json (X-6) -------------------------------------------------


def test_the_block_list_bound_is_eight_mebibytes_and_the_markdown_keeps_sixteen() -> None:
    assert ba.BLOCKS_MEMBER_BYTES == 8 * MiB
    assert ba.TEXT_MEMBER_BYTES == 16 * MiB
    assert ba.DEFAULT_LIMITS.blocks_member_bytes == 8 * MiB
    assert ba.BLOCKS_MEMBER_BYTES >= 14 * 283_408
    # `FORK-L9G`: the ceiling's worth of blocks at the largest real block (869 bytes) and at the
    # corpus' pretty-printed density (1.1 KB) fits; at 4 MiB the first did not.
    assert be.MAX_BLOCKS * 869 > 4 * MiB
    assert be.MAX_BLOCKS * 1_100 <= ba.BLOCKS_MEMBER_BYTES


LOW = BundleLimits(blocks_member_bytes=64 * 1024)


def _with_padded(suffix: bytes, size: int, *, declared: int | None) -> bytes:
    """The base bundle with one member grown to ``size`` bytes (trailing whitespace, so the JSON
    or markdown is still what it was), its header telling the truth or ``declared``."""
    items = an.members()
    target = next(i for i in items if i.name.endswith(suffix))
    target.payload = bytes(target.payload) + b" " * (size - len(target.payload))
    target.declared_size = declared
    return zipwrite.build_zip(items)


@pytest.mark.parametrize("declared", [None, 10], ids=["honest header", "header lies small"])
def test_a_block_list_over_its_own_bound_is_a_member_over_its_size(declared: int | None) -> None:
    data = _with_padded(b"_blocks.json", LOW.blocks_member_bytes + 1, declared=declared)
    assert judge(data, LOW)[:2] == ("file", "bundle_member_size")


def test_a_block_list_at_its_bound_and_a_markdown_over_it_are_not_refused_for_size() -> None:
    at = _with_padded(b"_blocks.json", LOW.blocks_member_bytes, declared=None)
    assert judge(at, LOW)[:2] == (None, None)
    markdown = _with_padded(b"_results.md", LOW.blocks_member_bytes + 1, declared=None)
    assert judge(markdown, LOW)[:2] == (None, None)


def test_the_real_block_lists_fit_the_bound_by_their_own_bytes() -> None:
    """The committed block lists, read out of their archives, against the production bound."""
    for name in ("ar_baseline", "pages_31"):
        with zipfile.ZipFile(io.BytesIO(committed(f"{name}.zip"))) as archive:
            raw = archive.read(next(n for n in archive.namelist() if n.endswith("_blocks.json")))
        assert len(raw) < ba.BLOCKS_MEMBER_BYTES and json.loads(raw)["blocks"], name
