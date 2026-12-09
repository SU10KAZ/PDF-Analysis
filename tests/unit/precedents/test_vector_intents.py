"""`EMBED-01`, `FORK-L3`: what the encoder is given for a case and the check of what it returns (`ADR-0029` decision 8).

A vector is checked against the real producer: the bytes the norms package's encoder packs for a unit vector are the bytes ``vector_from_values``
holds the resident encoder's numbers to, so a vector made now has the digest the night encoder gave the same vector -- and a vector one fact off
is refused. A consumer tested only against fixtures it wrote itself would agree with itself.
"""

from __future__ import annotations

import hashlib
import json
import math
import struct
from typing import Any

import pytest

from auditmanager.norms.embedding import profile as norms_profile
from auditmanager.norms.embedding import vectors as norms_vectors
from auditmanager.norms.embedding.windowing import input_digest as norms_input_digest
from auditmanager.precedents.vectors import intents
from auditmanager.precedents.vectors.intents import (
    CUT_MARK,
    INPUT_BUDGET_CHARS,
    build_finding_view,
    input_sha256,
    vector_from_values,
)


def unit_vector(seed: int) -> bytes:
    values = [math.sin(seed * 7.0 + index * 0.013) for index in range(intents.DIMENSIONS)]
    norm = math.sqrt(sum(value * value for value in values))
    return norms_vectors.pack([value / norm for value in values])


# -- the profile is the one the image runs -------------------------------------------------------------------------------


def test_the_constants_are_the_norms_packages_own() -> None:
    assert (intents.EMBEDDING_PROFILE, intents.MODEL_REVISION, intents.DIMENSIONS, intents.MAX_TOKENS) == (
        norms_profile.EMBEDDING_PROFILE, norms_profile.MODEL_REVISION, norms_profile.DIMENSIONS, norms_profile.MAX_TOKENS)
    assert intents.UNIT_NORM_TOLERANCE == norms_profile.UNIT_NORM_TOLERANCE


def test_the_digest_of_an_input_is_the_norms_packages_own() -> None:
    assert input_sha256("Категория: dimensions") == norms_input_digest("Категория: dimensions")


# -- the view -------------------------------------------------------------------------------------------------------------


def test_a_short_case_is_the_category_the_finding_and_the_recommendation() -> None:
    text = build_finding_view(category="dimensions", finding_text="Высота помещения менее 2,5 м.", recommendation_text="Увеличить высоту до 2,7 м по СП 54.")
    assert text == "Категория: dimensions\nНаходка: Высота помещения менее 2,5 м.\nРекомендация: Увеличить высоту до 2,7 м по СП 54."


def test_the_budget_is_the_plans_thousand_characters() -> None:
    assert INPUT_BUDGET_CHARS == 1000   # plan-v5 section 2.2: about 400 tokens, below the 512 at which the encoder refuses


def test_the_view_never_exceeds_the_budget_and_marks_every_cut() -> None:
    long = ("слово " * 400).strip()
    for finding, recommendation in ((long, "коротко"), ("коротко", long), (long, long)):
        text = build_finding_view(category="layout", finding_text=finding, recommendation_text=recommendation)
        assert len(text) <= INPUT_BUDGET_CHARS
        assert CUT_MARK in text, "a cut is marked, never silent"
    fits = build_finding_view(category="layout", finding_text="короткая находка", recommendation_text="короткий совет, который помещается целиком")
    assert CUT_MARK not in fits


def test_the_finding_comes_before_the_recommendation_when_there_is_room_for_one_only() -> None:
    text = build_finding_view(category="layout", finding_text="н" * 960, recommendation_text="р" * 500)
    assert "Находка: " in text and "Рекомендация: " not in text and len(text) <= INPUT_BUDGET_CHARS


def test_two_spellings_of_one_sentence_are_one_input() -> None:
    one = build_finding_view(category="layout", finding_text="Высота   помещения\n менее нормы", recommendation_text="Увеличить")
    two = build_finding_view(category="layout", finding_text="Высота помещения менее нормы", recommendation_text="Увеличить")
    assert one == two and input_sha256(one) == input_sha256(two)


def test_a_view_needs_a_finding() -> None:
    with pytest.raises(ValueError):
        build_finding_view(category="layout", finding_text="   ", recommendation_text="x")


# -- a vector of the resident encoder, held to the night encoder's bytes (`FORK-L3`) ------------------------------------------------------


DIGEST = input_sha256("Категория: dimensions")


def test_a_vector_has_the_bytes_and_the_digest_the_night_encoder_gave_it() -> None:
    packed = unit_vector(5)
    vector = vector_from_values(DIGEST, list(norms_vectors.unpack(packed)))
    assert vector.embedding_sha256 == hashlib.sha256(packed).hexdigest(), "the norms package's packing: 1024 float32, big-endian"
    assert vector.input_sha256 == DIGEST and vector.values == struct.unpack("!1024f", packed)


def test_the_norm_is_held_at_the_databases_own_bound() -> None:
    """Just inside the CHECK of ``decision_memory_embedding`` (0.0001) is taken, just outside is refused."""
    base = norms_vectors.unpack(unit_vector(6))
    vector_from_values(DIGEST, [value * 1.00009 for value in base])
    with pytest.raises(ValueError, match="norm"):
        vector_from_values(DIGEST, [value * 1.00020 for value in base])


@pytest.mark.parametrize(("values", "why"), [
    ([float("nan")] * 1024, "NaN"),
    ([1.0] * 1023, "1024 numbers"),
    (["0.5"] * 1024, "1024 numbers"),
    ([True] + [0.0] * 1023, "1024 numbers"),
    ([1e39] + [0.0] * 1023, "float32"),
])
def test_a_vector_that_is_not_one_is_refused_with_its_reason(values: list[Any], why: str) -> None:
    with pytest.raises(ValueError, match=why):
        vector_from_values(DIGEST, values)


def test_a_digest_that_is_not_one_is_refused() -> None:
    with pytest.raises(ValueError, match="digest"):
        vector_from_values("ABC", list(norms_vectors.unpack(unit_vector(7))))


def test_the_literal_the_database_reads_is_the_floats_nine_digits() -> None:
    packed = unit_vector(3)
    literal = intents.pgvector_literal(struct.unpack("!1024f", packed))
    assert literal == norms_vectors.pgvector_literal(packed)
    assert json.loads(literal) and len(json.loads(literal)) == 1024
