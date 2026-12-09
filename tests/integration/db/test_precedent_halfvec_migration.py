"""`FORK-L8-PRECEDENT-SEARCH`: ``0075_precedent_halfvec`` against real PostgreSQL, with a stored vector.

* **the step converts a stored vector in place**: a full-precision unit vector written at ``0074`` is a ``halfvec(1024)`` at ``0075`` whose
  direction is the same (cosine to the original at or above 1 - 1e-4) and whose norm is inside the new 5e-4 bound;
* **the row is read in place**: both vector columns are ``PLAIN`` and both tables carry ``toast_tuple_target = 8160``, so the case's
  ``case_id`` and digests are not moved to the TOAST table either;
* **the new bound is a bound**: a vector off unit length by 1e-3 is refused at ``0075``;
* **the downgrade** brings back ``vector(1024)``, the type's default storage, the default TOAST target and the 1e-4 bound, with the rounded
  vector renormalised so that bound holds; the upgrade after it converts the same row again.
"""

from __future__ import annotations

import math
from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import DBAPIError

from auditmanager.shared.db.engine import create_database_engine
from auditmanager.shared.identity import (
    AnalysisProfileId,
    DecisionMemoryCaseId,
    DocumentUid,
    FindingObservationId,
    FindingUid,
    ProjectUid,
    PromptBundleId,
    RunId,
    VersionUid,
)

THIS = "0075_precedent_halfvec"
PREVIOUS = "0074_legacy_redecisions"
TABLES = ("decision_memory_embedding", "decision_memory_probe")
SHA = "c" * 64
MODEL = "5617a9f61b028005a4858fdac845db406aefb181"


def _alembic(action: str, target: str) -> list[str]:
    return [".venv/bin/python", "-m", "alembic", "--config", "db/migrations/alembic.ini", action, target]


def _unit(seed: int, *, scale: float = 1.0) -> list[float]:
    """A fixed 1024-dimensional vector of length ``scale``, spread over every dimension (none of them zero)."""
    raw = [math.sin(seed * 7.13 + index * 0.731) + 0.01 for index in range(1024)]
    length = math.sqrt(sum(value * value for value in raw))
    return [scale * value / length for value in raw]


def _literal(values: list[float]) -> str:
    return "[" + ",".join(repr(value) for value in values) + "]"


def _shape(connection: Connection) -> dict[str, tuple[str, str, Any]]:
    rows = connection.execute(text(
        "SELECT c.relname, format_type(a.atttypid, a.atttypmod), a.attstorage, c.reloptions FROM pg_attribute a "
        "JOIN pg_class c ON c.oid = a.attrelid WHERE c.relname = ANY(:tables) AND a.attname = 'embedding'"), {"tables": list(TABLES)}).all()
    return {str(name): (str(kind), str(storage), options) for name, kind, storage, options in rows}


def _case(connection: Connection, vector: list[float], cast: str) -> str:
    case_id = DecisionMemoryCaseId.new().value
    connection.execute(text(
        "INSERT INTO decision_memory_case (case_id, origin_observation_id, origin_finding_uid, origin_project_uid, origin_document_uid, "
        "origin_version_uid, origin_run_id, category, section_code, data_class, crop_state, capture_version, content_sha256) "
        "VALUES (:c, :o, :f, :p, :d, :v, :r, 'height', 'AR', 'test', 'none_available', 'dm-capture/1', :sha)"),
        {"c": case_id, "o": FindingObservationId.new().value, "f": FindingUid.new().value, "p": ProjectUid.new().value,
         "d": DocumentUid.new().value, "v": VersionUid.new().value, "r": RunId.new().value, "sha": SHA})
    connection.execute(text(
        "INSERT INTO decision_memory_content (case_id, revision, finding_text, recommendation_text, stage_id, analysis_profile_id, "
        "prompt_bundle_id, provider_mode) VALUES (:c, 1, 'Высота помещения', 'Привести в соответствие.', 'text_analysis', :ap, :pb, 'recorded')"),
        {"c": case_id, "ap": AnalysisProfileId.new().value, "pb": PromptBundleId.new().value})
    connection.execute(text(
        "INSERT INTO decision_memory_embedding (case_id, revision, view_kind, embedding_profile, model_revision, input_sha256, "
        f"embedding_sha256, embedding) VALUES (:c, 1, 'finding_v1', 'bge-m3-dense-v1', :m, :sha, :sha, CAST(:v AS {cast}))"),
        {"c": case_id, "m": MODEL, "sha": SHA, "v": _literal(vector)})
    return case_id


@pytest.fixture
def at_previous(empty_database: Any, foundation_command: Any) -> Iterator[tuple[Engine, str]]:
    url = empty_database.url.render_as_string(hide_password=False)
    done = foundation_command(_alembic("upgrade", PREVIOUS), url)
    assert done.returncode == 0, done.describe()
    engine = create_database_engine(empty_database)
    try:
        yield engine, url
    finally:
        engine.dispose()


def test_a_stored_vector_goes_to_half_precision_in_place_and_back(at_previous: tuple[Engine, str], foundation_command: Any) -> None:
    engine, url = at_previous
    original = _unit(1)
    with engine.begin() as connection:
        assert _shape(connection) == {table: ("vector(1024)", "e", None) for table in TABLES}
        case_id = _case(connection, original, "vector")

    assert foundation_command(_alembic("upgrade", THIS), url).returncode == 0
    with engine.begin() as connection:
        assert _shape(connection) == {table: ("halfvec(1024)", "p", ["toast_tuple_target=8160"]) for table in TABLES}
        norm, cosine, toasted = connection.execute(text(
            "SELECT l2_norm(embedding), 1 - (embedding <=> CAST(:v AS halfvec(1024))), pg_column_toast_chunk_id(case_id) IS NOT NULL "
            "FROM decision_memory_embedding WHERE case_id = :c"), {"c": case_id, "v": _literal(original)}).one()
        assert abs(norm - 1.0) <= 5e-4 and cosine >= 1 - 1e-4, (norm, cosine)
        assert toasted is False, "the row is stored whole: its case_id is not in the TOAST table"
    with pytest.raises(DBAPIError) as caught, engine.begin() as connection:
        _case(connection, _unit(2, scale=1.001), "halfvec(1024)")
    assert str(getattr(caught.value.orig, "sqlstate", "")) == "23514", "a vector off unit length by 1e-3 is refused"

    assert foundation_command(_alembic("downgrade", PREVIOUS), url).returncode == 0
    with engine.begin() as connection:
        assert _shape(connection) == {table: ("vector(1024)", "e", None) for table in TABLES}
        norm, cosine = connection.execute(text(
            "SELECT vector_norm(embedding), 1 - (embedding <=> CAST(:v AS vector)) FROM decision_memory_embedding WHERE case_id = :c"),
            {"c": case_id, "v": _literal(original)}).one()
        assert abs(norm - 1.0) <= 1e-4 and cosine >= 1 - 1e-4, (norm, cosine)

    assert foundation_command(_alembic("upgrade", THIS), url).returncode == 0
    with engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM decision_memory_embedding WHERE case_id = :c"), {"c": case_id}).scalar_one() == 1
