"""`FORK-L3` stage B: the flow encodes its critic observations, so a new wording gets the experts' examples too.

PostgreSQL only; the encoder is a double that puts every text on the imported case's own vector (as a paraphrase lands near it). The shared
fixture rolls back every row.
"""
from __future__ import annotations

from collections.abc import Sequence
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from auditmanager.analysis.extended.flow_repair import build_flow_review_request
from auditmanager.precedents.public import candidate_context_request, encode_critic_queries
from auditmanager.precedents.run_pass import reads, store
from auditmanager.precedents.vectors import query_vectors
from auditmanager.precedents.vectors import repository as vectors
from auditmanager.precedents.vectors.embedder import EMBED_URL_ENV, EmbedderUnavailable, Encoded
from auditmanager.precedents.vectors.intents import input_sha256, vector_from_values
from tests.integration.precedents.test_candidate_context import (  # noqa: F401 - fixtures
    HUMAN_REASON,
    WORDS,
    _data,
    _Dispatch,
    _import,
    _request,
    _setting,
    history,
)
from tests.integration.precedents.test_decision_records_the_mark import capture  # noqa: F401 - fixture
from tests.integration.precedents.test_precedent_pass import CATEGORY, axis, seed_run, session  # noqa: F401 - fixture

NEW_WORDING = WORDS + " Требуется сверка с расчётом нагрузок."


class _Axis:
    """``TextEmbedder``: every text on ``axis(0)``, the vector ``_import`` gives the human case."""

    def __init__(self, *, unavailable: str | None = None, over_limit: bool = False, failing: bool = False) -> None:
        self.unavailable, self.over_limit, self.failing = unavailable, over_limit, failing
        self.asked: list[list[str]] = []

    def check_identity(self) -> None:
        if self.unavailable is not None:
            raise EmbedderUnavailable(self.unavailable, "the test's service is down")

    def encode(self, texts: Sequence[str]) -> Encoded:
        self.asked.append(list(texts))
        vectors, over, failed = {}, {}, {}
        for value in texts:
            digest = input_sha256(value)
            if self.over_limit:
                over[digest] = 700
            elif self.failing:
                failed[digest] = "HTTP 500: embed_failed"
            else:
                vectors[digest] = vector_from_values(digest, axis(0))
        return Encoded(vectors, over, failed)


def _probes(session: Session, run_id: str) -> list[Any]:
    return list(session.execute(text(
        "SELECT input_id, state, finding_observation_id, embedding_sha256 FROM decision_memory_probe WHERE run_id = :r ORDER BY input_id"),
        {"r": run_id}))


def test_a_new_wording_gets_the_human_examples_through_the_vector_the_flow_encoded(session: Session, history: SimpleNamespace) -> None:
    _import(session)
    request = _request(history, finding_text=NEW_WORDING)
    cold = _data(candidate_context_request(session, run_id=history.current, request=request))
    assert cold["cases"] == [] and cold["inputs"][0]["reason"] == "query_vector_unavailable"

    embedder = _Axis()
    failures = encode_critic_queries(session, run_id=history.current, request=request, embedder=embedder)
    assert failures == {} and len(embedder.asked) == 1 and len(embedder.asked[0]) == 1
    [probe] = _probes(session, history.current)
    assert probe.input_id == "xobs_current" and probe.state == "done" and probe.finding_observation_id is None

    data = _data(candidate_context_request(session, run_id=history.current, request=request, query_failures=failures))
    assert data["status"] == "provided" and data["inputs"][0]["reason"] == "provided"
    assert data["cases"][0]["reason"] == HUMAN_REASON
    assert "query_vector_reason" not in data["inputs"][0]

    # A repair or a retry of the same request finds the vector stored: nothing is encoded twice.
    assert encode_critic_queries(session, run_id=history.current, request=request, embedder=embedder) == {}
    assert len(embedder.asked) == 1


@pytest.mark.parametrize(("case", "reason"), [
    ("paused", "vectors_paused"),
    ("unset", "encoder_unset"),
    ("down", "encoder_no_answer"),
    ("refused", "encoder_identity_refused"),
    ("too_long", "token_limit_exceeded"),
    ("failing", "text_refused"),
])
def test_a_text_left_without_a_vector_is_unavailable_with_its_reason(
        session: Session, history: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, case: str, reason: str) -> None:
    _import(session)
    request = _request(history, finding_text=NEW_WORDING)
    embedder: _Axis | None = {"paused": _Axis(), "unset": None, "down": _Axis(unavailable="no_answer"),
        "refused": _Axis(unavailable="identity_refused"), "too_long": _Axis(over_limit=True), "failing": _Axis(failing=True)}[case]
    if case == "paused":
        vectors.lock_control(session)
        vectors.set_paused(session, paused=True, actor=history.actor)
    monkeypatch.delenv(EMBED_URL_ENV, raising=False)
    failures = encode_critic_queries(session, run_id=history.current, request=request, embedder=embedder)
    assert failures == {"xobs_current": reason}
    if case == "paused":
        assert embedder is not None and embedder.asked == []
    assert _probes(session, history.current) == []
    data = _data(candidate_context_request(session, run_id=history.current, request=request, query_failures=failures))
    assert data["cases"] == []
    assert data["inputs"][0]["reason"] == "query_vector_unavailable" and data["inputs"][0]["query_vector_reason"] == reason


def test_with_the_switch_off_nothing_is_encoded(session: Session, history: SimpleNamespace, journalled_sessions: sessionmaker[Session]) -> None:
    _setting(journalled_sessions, history.actor, False)
    embedder = _Axis()
    request = _request(history, finding_text=NEW_WORDING)
    assert encode_critic_queries(session, run_id=history.current, request=request, embedder=embedder) == {}
    assert embedder.asked == [] and _probes(session, history.current) == []
    assert _data(candidate_context_request(session, run_id=history.current, request=request))["reason"] == "critic_context_disabled"


def test_the_precedent_pass_takes_the_flow_vector_and_reads_only_the_probes_of_findings(
        session: Session, journalled_sessions: sessionmaker[Session], admin_uid: str) -> None:
    _setting(journalled_sessions, admin_uid, True)
    run = seed_run(session, [NEW_WORDING])
    request = build_flow_review_request(model_id="claude-opus-5", run_id=run.run_id, section="AR",
        items=[{"input_id": "xobs_flow", "title": "Мощность ВРУ-2", "description": NEW_WORDING, "source_ids": ["text-1"],
            "norm_assessment": None, "structural_checks": {}, "category": CATEGORY, "finding_text": NEW_WORDING,
            "recommendation_text": "Привести в соответствие."}],
        sources=[{"source_id": "text-1", "kind": "text", "quote": NEW_WORDING, "page_number": 1}],
        context={"complete": True, "sources": []}, image_ids=[])
    assert encode_critic_queries(session, run_id=run.run_id, request=request, embedder=_Axis()) == {}
    [flow] = _probes(session, run.run_id)
    assert reads.probe_rows(session, run.run_id) == {}   # the flow's probe is not a finding's

    assert store.ensure_probes(session, run.run_id, list(reads.findings_of_run(session, run.run_id))) == 1
    rows = reads.probe_rows(session, run.run_id)
    assert list(rows) == run.findings and rows[run.findings[0]].state == "done"   # taken at once, not queued
    finding = next(row for row in _probes(session, run.run_id) if row.input_id == run.findings[0])
    assert finding.embedding_sha256 == flow.embedding_sha256
    assert all(item.run_id != run.run_id for item in vectors.pending_probe_texts(session, limit=100))


def test_the_actual_call_encodes_before_it_reads_the_memory(session: Session, history: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    _import(session)
    embedder = _Axis()
    monkeypatch.setattr(query_vectors.HttpEmbedder, "from_environment", classmethod(lambda _cls, _env: embedder))
    dispatch = _Dispatch(session, history.current)
    dispatch.encode_commits = 2   # the reads end before the encoder is asked; the probes are committed after it
    receipt: dict[str, Any] = {}
    _response, replayed = dispatch.call(_request(history, finding_text=NEW_WORDING), receipt)
    assert not replayed and len(dispatch.requests) == 1 and len(embedder.asked) == 1
    assert _data(dispatch.requests[0])["cases"][0]["reason"] == HUMAN_REASON
    assert dispatch.prepared[0]["parameters"]["human_reference_receipt"]["case_bindings"][0]["case_id"] == history.case_id
