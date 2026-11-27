"""`FORK-L9A-IRD-SECTION` (owner ruling `R-159e`): ИРД is a document section that is never analysed.

* The catalogue files sixteen sections, and exactly ``IRD`` is storage-only.
* ``SECTION_CODES`` (every analysis seam's) stays the fifteen. ``DOCUMENT_SECTION_CODES`` is the sixteen.
* A run on a version classified ``IRD`` is refused before any profile is looked up, even when a profile
  table names ``IRD``. The refusal is the typed ``section_profile_unavailable`` with a message that names
  the storage-only section. Nothing is silently skipped.
"""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from auditmanager.sections.public import (
    DOCUMENT_SECTION_CODES,
    SECTION_CODES,
    STORAGE_ONLY_SECTION_CODES,
    route_classified_version,
)
from auditmanager.sections.routing import ConfirmedSection, SectionRouteUnavailable, route_confirmed_section
from auditmanager.shared.errors import DomainError, ErrorCode

VERSION = "ver_01ARZ3NDEKTSV4RRFFQ69G5FAV"
PROFILE = ("ap_01ARZ3NDEKTSV4RRFFQ69G5FAV", "pb_01ARZ3NDEKTSV4RRFFQ69G5FAV")


def _version(section: str) -> SimpleNamespace:
    classification = SimpleNamespace(
        version_uid=VERSION, project_stage="R", section_code=section,
        confirmed_by_user_uid="usr_01ARZ3NDEKTSV4RRFFQ69G5FAV", confirmed_at=datetime(2026, 11, 27, tzinfo=timezone.utc), revision=1,
    )
    return SimpleNamespace(version_uid=VERSION, classification=classification)


def test_the_code_sets() -> None:
    assert STORAGE_ONLY_SECTION_CODES == frozenset({"IRD"})
    assert DOCUMENT_SECTION_CODES == SECTION_CODES | {"IRD"}
    assert len(SECTION_CODES) == 15 and "IRD" not in SECTION_CODES


def test_the_pure_route_refuses_ird_before_any_profile() -> None:
    with pytest.raises(SectionRouteUnavailable) as refused:
        route_confirmed_section(VERSION, ConfirmedSection(VERSION, "IRD"), {"IRD": PROFILE[0]})
    assert str(refused.value) == "section_storage_only"


def test_a_run_on_an_ird_version_is_the_typed_profile_refusal_with_its_own_message() -> None:
    with pytest.raises(DomainError) as refused:
        route_classified_version(_version("IRD"), {"IRD": PROFILE, "AR": PROFILE})  # type: ignore[arg-type]
    assert refused.value.code is ErrorCode.SECTION_PROFILE_UNAVAILABLE
    assert "ИРД" in str(refused.value) and "storage-only" in str(refused.value)


def test_an_analysed_section_still_routes() -> None:
    route = route_classified_version(_version("AR"), {"AR": PROFILE})  # type: ignore[arg-type]
    assert (route.analysis_profile_id, route.prompt_bundle_id) == PROFILE
