"""Rows and a pretend encoder for the vector suites (`EMBED-01`, `FORK-L3`): a case with its text, the control row put back, and the resident encoder.

Database only. What is written here is what the world gives the shipped passes: cases of the decision memory and the encoder's vectors -- the vectors the
norms package's encoder protocol gives over a fake model (``FakeEncoder``), held to the stand's bytes by the shipped ``vector_from_values``, so what a pass
stores is what the service would have answered and not a fixture the test wrote to agree with it.
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Sequence
from typing import Any

from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from auditmanager.norms.embedding import vectors as norms_vectors
from auditmanager.shared.identity import DecisionMemoryCaseId, FindingObservationId

def reset_control(sessions: sessionmaker[Session]) -> None:
    """The control row as the migration seeds it: nothing paused, the window closed and not used by any night."""
    with sessions() as session:
        session.execute(text(
            "UPDATE vector_control SET paused = false, paused_since = NULL, window_state = 'closed', window_reason = NULL, "
            "window_changed_at = timestamptz '2000-01-01' WHERE control_key = 'default'"))
        session.commit()


def control(sessions: sessionmaker[Session]) -> dict[str, Any]:
    with sessions() as session:
        row = session.execute(text(
            "SELECT paused, window_state, window_reason FROM vector_control WHERE control_key = 'default'")).one()
        return {"paused": row[0], "state": row[1], "reason": row[2]}


def journal(sessions: sessionmaker[Session], *, since: int = 0) -> list[tuple[str, str | None]]:
    """``(kind, reason)`` of the control journal after event number ``since``, in order."""
    with sessions() as session:
        return [(str(kind), None if reason is None else str(reason)) for kind, reason in session.execute(text(
            "SELECT kind, reason FROM vector_control_event WHERE control_key = 'default' AND event_no > :since ORDER BY event_no"),
            {"since": since}).all()]


def last_event_no(sessions: sessionmaker[Session]) -> int:
    with sessions() as session:
        return int(session.execute(text("SELECT COALESCE(MAX(event_no), 0) FROM vector_control_event")).scalar_one())


def add_case(engine: Engine, *, finding: str, recommendation: str = "Привести в соответствие.", category: str = "dimensions") -> str:
    """One committed case with one revision of content and the text given. Every trigger is on."""
    case_id = DecisionMemoryCaseId.new().value
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO decision_memory_case (case_id, origin_observation_id, origin_finding_uid, origin_project_uid, origin_document_uid, "
            "origin_version_uid, origin_run_id, category, section_code, data_class, crop_state, capture_version, content_sha256) "
            "VALUES (:c, :o, 'fnd_01ARZ3NDEKTSV4RRFFQ69G5FAV', 'prj_01ARZ3NDEKTSV4RRFFQ69G5FAV', 'doc_01ARZ3NDEKTSV4RRFFQ69G5FAV', "
            "'ver_01ARZ3NDEKTSV4RRFFQ69G5FAV', 'run_01ARZ3NDEKTSV4RRFFQ69G5FAV', :cat, 'AR', 'test', 'none_available', 'dm-capture/1', :sha)"),
            {"c": case_id, "o": FindingObservationId.new().value, "cat": category, "sha": "a" * 64})
        connection.execute(text(
            "INSERT INTO decision_memory_content (case_id, revision, finding_text, recommendation_text, stage_id, analysis_profile_id, "
            "prompt_bundle_id, provider_mode) VALUES (:c, 1, :f, :r, 'text_analysis', 'ap_01ARZ3NDEKTSV4RRFFQ69G5FAV', "
            "'pb_01ARZ3NDEKTSV4RRFFQ69G5FAV', 'recorded')"), {"c": case_id, "f": finding, "r": recommendation})
    return case_id


def forget(engine: Engine, case_id: str) -> None:
    """What the operator's forget does to this case, in one transaction: the event, then the deletes it permits."""
    from auditmanager.shared.identity import DecisionMemoryStatusEventId

    with engine.begin() as connection:
        actor = connection.execute(text("SELECT user_uid FROM app_user WHERE login = 'admin'")).scalar_one()
        connection.execute(text(
            "INSERT INTO decision_memory_status_event (status_event_id, case_id, kind, reason_code, actor_user_uid, owner_permission_ref, "
            "forgotten_content_sha256) VALUES (:id, :c, 'forget', 'other', :a, 'embed-01 test', :d)"),
            {"id": DecisionMemoryStatusEventId.new().value, "c": case_id, "a": actor, "d": "b" * 64})
        for table in ("decision_memory_embedding", "decision_memory_embedding_intent"):
            connection.execute(text(f"DELETE FROM {table} WHERE case_id = :c"), {"c": case_id})


def intents_of(sessions: sessionmaker[Session], case_ids: Sequence[str]) -> dict[str, dict[str, Any]]:
    with sessions() as session:
        rows = session.execute(text(
            "SELECT case_id, state, attempts, poison_reason, input_sha256 FROM decision_memory_embedding_intent WHERE case_id = ANY(:ids)"),
            {"ids": list(case_ids)}).all()
    return {str(r[0]): {"state": r[1], "attempts": r[2], "reason": r[3], "digest": r[4]} for r in rows}


def embeddings_of(sessions: sessionmaker[Session], case_ids: Sequence[str]) -> dict[str, dict[str, Any]]:
    with sessions() as session:
        rows = session.execute(text(
            "SELECT case_id, input_sha256, embedding_sha256, model_revision, vector_dims(embedding), l2_norm(embedding) "
            "FROM decision_memory_embedding WHERE case_id = ANY(:ids)"), {"ids": list(case_ids)}).all()
    return {str(r[0]): {"digest": r[1], "vector_digest": r[2], "model": r[3], "dims": r[4], "norm": float(r[5])} for r in rows}


# -- the encoder ---------------------------------------------------------------------------------------------------------------


class FakeEncoder:
    """The ``TextEncoder`` protocol: a token is a word, a vector is a function of the text, and every vector is a real unit vector."""

    def count_tokens(self, text_: str) -> int:
        return len(text_.split()) + 2

    def encode(self, texts: Sequence[str]) -> list[bytes]:
        out = []
        for value in texts:
            seed = int(hashlib.sha256(value.encode()).hexdigest()[:6], 16)
            raw = [math.sin(seed * 3.0 + index * 0.017) for index in range(1024)]
            norm = math.sqrt(sum(item * item for item in raw))
            out.append(norms_vectors.pack([item / norm for item in raw]))
        return out


# -- the resident encoder (`FORK-L3`) -------------------------------------------------------------------------------------------


class FakeEmbedder:
    """The ``TextEmbedder`` protocol of ``precedents.vectors.embedder``, over :class:`FakeEncoder`: the vectors are the ones the night's
    container would have made for the same texts, held to the same bytes by the shipped ``vector_from_values``.

    ``over_limit`` are texts it counts past 512 tokens; ``failing`` texts it fails alone; ``unavailable`` (a reason) makes the service unusable."""

    def __init__(self, *, over_limit: Sequence[str] = (), failing: Sequence[str] = (), unavailable: str | None = None) -> None:
        self.over_limit = set(over_limit)
        self.failing = set(failing)
        self.unavailable = unavailable
        self.asked: list[list[str]] = []

    def check_identity(self) -> None:
        from auditmanager.precedents.vectors.embedder import EmbedderUnavailable

        if self.unavailable is not None:
            raise EmbedderUnavailable(self.unavailable, "the test's service is down")

    def encode(self, texts: Sequence[str]) -> Any:
        from auditmanager.precedents.vectors.embedder import Encoded
        from auditmanager.precedents.vectors.intents import input_sha256, vector_from_values

        self.asked.append(list(texts))
        vectors, over, failed = {}, {}, {}
        for value in texts:
            digest = input_sha256(value)
            if value in self.over_limit:
                over[digest] = 700
            elif value in self.failing:
                failed[digest] = "HTTP 500: embed_failed"
            else:
                vectors[digest] = vector_from_values(digest, list(norms_vectors.unpack(FakeEncoder().encode([value])[0])))
        return Encoded(vectors, over, failed)
