"""`FORK-L9B`: the values of an imported case, checked without a database.

What is pinned here:
- a legacy decision is validated before anything is written: its verdict, severity, text source, author and limits;
- the severity words of the old system map to this product's five codes, the two misspellings included;
- the digest is stable for a repeat and moves for any change of what the case holds;
- a reason over 4,000 characters is cut with a mark in the decision text and kept whole for the provenance;
- an empty category is `uncategorised`, and a long one is cut to the 64 characters of `decision_memory_case.category`;
- the public surface exports the write path, and the context still imports nothing of the precedents core.

The SQL is checked against real PostgreSQL in `tests/integration/decisions/test_decision_memory_legacy_import.py`.
"""

from __future__ import annotations

import ast
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import pytest

from auditmanager.decision_memory import public
from auditmanager.decision_memory.legacy_import import (
    CATEGORY_UNCATEGORISED,
    SEVERITY_BY_LEGACY,
    ImportedDocument,
    LegacyDecisionFact,
    LegacyKey,
    legacy_digest,
)
from auditmanager.shared.errors import DomainError

AUTHOR = "usr_01JC0000000000000000000000"
WHEN = datetime(2026, 9, 2, 12, 23, 7, tzinfo=timezone.utc)


def fact(**overrides: object) -> LegacyDecisionFact:
    values: dict[str, object] = {
        "key": LegacyKey(object_id="73a0e59a", document_code="13АВ-РД-МЗ", version_id="v001", item_id="F-001"),
        "import_batch_id": "pdf-proverka-2026-11-27-213",
        "category": "normative_refs",
        "section_code": "EOM",
        "finding_text": "Ссылка на несуществующий ГОСТ 58882-2020 как основание для R≤0,25 Ом",
        "recommendation_text": "Заменить ссылку действующим нормативным основанием.",
        "legacy_severity": "КРИТИЧЕСКОЕ",
        "verdict": "rejected",
        "reason": "ГОСТ Р 58882-2020 существует.",
        "reviewer": "Кулик А.С.",
        "decided_at": WHEN,
        "text_source": "log",
        "author_user_uid": AUTHOR,
        "norm_refs": ("ПУЭ-7 п.1.7.101",),
        "page": "8",
    }
    values.update(overrides)
    return LegacyDecisionFact(**values)  # type: ignore[arg-type]


def test_a_valid_fact_maps_its_severity_and_keeps_its_words():
    item = fact()
    assert item.severity == "critical"
    assert item.comment == "ГОСТ Р 58882-2020 существует." and item.full_reason is None
    assert item.category_code == "normative_refs"


@pytest.mark.parametrize("word, code", sorted(SEVERITY_BY_LEGACY.items()))
def test_every_legacy_severity_word_maps_to_one_of_the_five_codes(word, code):
    assert code in {"critical", "economic", "operational", "recommendation", "check_adjacent"}
    assert fact(legacy_severity=word).severity == code


def test_an_empty_severity_is_none_and_an_unknown_word_is_refused():
    assert fact(legacy_severity="").severity is None
    with pytest.raises(DomainError):
        fact(legacy_severity="ОЧЕНЬ ВАЖНОЕ")


@pytest.mark.parametrize("overrides", [
    {"verdict": "postponed"},
    {"text_source": "guess"},
    {"finding_text": ""},
    {"finding_text": "x" * 4001},
    {"recommendation_text": "   "},
    {"author_user_uid": "Кулик А.С."},
    {"decided_at": datetime(2026, 9, 2, 12, 0)},
    {"import_batch_id": ""},
    {"section_code": "S" * 65},
])
def test_an_invalid_fact_is_refused_before_anything_is_written(overrides):
    with pytest.raises(DomainError):
        fact(**overrides)


def test_a_legacy_key_and_an_imported_document_are_validated():
    with pytest.raises(DomainError):
        LegacyKey(object_id="", document_code="X", version_id=None, item_id="F-1")
    with pytest.raises(DomainError):
        LegacyKey(object_id="o", document_code="X", version_id=None, item_id="F-1", source_system="elsewhere")
    with pytest.raises(DomainError):
        ImportedDocument(project_uid="prj_x", document_uid="doc_x", version_uid="ver_x")
    assert LegacyKey(object_id="o", document_code="X", version_id=None, item_id="F-1").version_id is None


def test_a_reason_over_the_limit_is_cut_with_a_mark_and_kept_whole():
    long_reason = "а" * 4100
    item = fact(reason=long_reason)
    assert item.comment is not None and len(item.comment) == 4000 and item.comment.endswith("справке о происхождении]")
    assert item.full_reason == long_reason
    assert fact(reason="  ").comment is None and fact(reason=None).comment is None


def test_the_category_is_cut_to_64_characters_and_an_empty_one_is_uncategorised():
    assert fact(category="").category_code == CATEGORY_UNCATEGORISED
    assert fact(category="c" * 100).category_code == "c" * 64


def test_the_digest_is_stable_for_a_repeat_and_moves_for_any_change():
    base = legacy_digest(fact())
    assert legacy_digest(fact()) == base
    changes = [
        {"verdict": "accepted"}, {"reason": "другое"}, {"finding_text": "другое замечание"}, {"recommendation_text": None},
        {"legacy_severity": ""}, {"norm_refs": ()}, {"page": None}, {"text_source": "latest"}, {"reviewer": None},
        {"decided_at": WHEN.replace(minute=24)}, {"category": "documentation"}, {"section_code": None},
    ]
    digests = {legacy_digest(fact(**change)) for change in changes}
    assert base not in digests and len(digests) == len(changes)


def test_the_import_batch_and_the_author_are_not_part_of_what_the_case_holds():
    """A second batch that reads the same decision again is a repeat, not a conflict."""
    assert legacy_digest(fact(import_batch_id="another-batch")) == legacy_digest(fact())
    assert legacy_digest(replace(fact(), author_user_uid="usr_01JC0000000000000000000001")) == legacy_digest(fact())


def test_the_key_digest_is_equal_for_equal_keys_and_moves_with_every_part():
    """`FORK-L9D`: the digest migration ``0074`` computes in SQL. The pinned value holds the two forms together."""
    from auditmanager.decision_memory.legacy_import import legacy_key_digest

    key = LegacyKey(object_id="73a0e59a", document_code="13АВ-РД-МЗ", version_id="v001", item_id="F-001")
    assert legacy_key_digest(key) == "a518f773e734b87b8833f3d0b9e800e0480c4bcdc54d5d454082354b64b6fd53"
    assert legacy_key_digest(replace(key)) == legacy_key_digest(key)
    others = (replace(key, object_id="73a0e59b"), replace(key, document_code="13АВ-РД-М3"), replace(key, version_id="v002"),
              replace(key, version_id=None), replace(key, item_id="F-002"),
              # the parts are length-prefixed, so characters cannot move between two of them
              replace(key, document_code="13АВ-РД-МЗ|4:v001", version_id=None), replace(key, object_id="73a0e59a1", document_code="3АВ-РД-МЗ"))
    digests = {legacy_key_digest(other) for other in others}
    assert len(digests) == len(others) and legacy_key_digest(key) not in digests


def test_the_public_surface_exports_the_write_path():
    for name in ("import_legacy_case", "LegacyDecisionFact", "LegacyKey", "ImportedDocument", "ORIGIN_SOURCES"):
        assert name in public.__all__ and hasattr(public, name)


def test_the_module_imports_nothing_of_the_precedents_core():
    """`ADR-0027` decision 6: the memory does not import the precedents core; the vectors come from its backfill."""
    source = Path(public.__file__).with_name("legacy_import.py").read_text(encoding="utf-8")
    imported = {node.module for node in ast.walk(ast.parse(source)) if isinstance(node, ast.ImportFrom) and node.module}
    assert not any(module.startswith("auditmanager.precedents") for module in imported)
