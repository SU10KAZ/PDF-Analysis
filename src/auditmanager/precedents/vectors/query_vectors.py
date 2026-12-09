"""The vectors of a critic request's observations, encoded before its human context is prepared (`FORK-L3` stage B).

:func:`~auditmanager.precedents.candidate_context.candidate_context_request` reads, under its locks, the vector of each observation's
``finding_v1`` view and scans the section's cases with it. Before this stage only a case with the very same view had one ("warm"), so a new
wording got no examples. Now the flow calls :func:`encode_critic_queries` first: the views of the request's observations that have no vector in
the run yet go to ``bge-embed`` in one call, **outside any transaction**, and land as the run's probes keyed by the observation
(``decision_memory_probe``, ``input_id`` = the observation's ``xobs_…``, no ``finding_observation_id``: it is not published yet).

* The critic context takes such a probe as the query vector (by ``input_sha256``), so a repair or a retry of the same request finds it stored and
  nothing is encoded twice.
* The precedent pass copies it into the probe of a published finding with the same view (:func:`~auditmanager.precedents.run_pass.store.ensure_probes`) instead of
  queueing that text again; the pass reads only the probes of findings.

Nothing here stops the critic. The switch «контекст критику» off: nothing is encoded (the context says why). «Векторы» paused, no encoder
configured, the encoder down or refusing, a text past 512 tokens: the reason is returned per input, the context says
``query_vector_unavailable`` with it, and the critic runs without examples for that text.

No transaction is opened when there is nothing to encode, so the caller's ordering (read, commit, prepare the context, register the intent) is
unchanged; when there is, the reads are committed before the network call and the probes after it.
"""

from __future__ import annotations

import json
import logging
import os
import time
from collections.abc import Mapping
from typing import TYPE_CHECKING, Final

from sqlalchemy import text
from sqlalchemy.orm import Session

from auditmanager.precedents.candidate_context import FLOW_VERSION
from auditmanager.precedents.run_pass.store import text_sha256
from auditmanager.precedents.settings import SETTING_CRITIC_CONTEXT, latest_setting_value
from auditmanager.precedents.vectors.embedder import EmbedderUnavailable, HttpEmbedder, TextEmbedder
from auditmanager.precedents.vectors.intents import (
    EMBEDDING_PROFILE,
    MODEL_REVISION,
    POISON_TOKEN_LIMIT,
    VIEW_FINDING,
    build_finding_view,
    input_sha256,
    pgvector_literal,
)
from auditmanager.precedents.vectors.repository import read_control

if TYPE_CHECKING:
    from auditmanager.analysis.public import ModelRequest

__all__ = ["REASON_ENCODER_UNSET", "REASON_PAUSED", "REASON_TEXT_REFUSED", "encode_critic_queries"]

_log = logging.getLogger(__name__)

#: Why an observation has no query vector, as ``query_vector_reason`` of its input in ``human_reference_data``. An unavailable encoder adds its own
#: reason after ``encoder_`` (``encoder_no_answer``, ``encoder_identity_refused``, ...); a text past the limit is ``token_limit_exceeded``.
REASON_PAUSED: Final[str] = "vectors_paused"
REASON_ENCODER_UNSET: Final[str] = "encoder_unset"
REASON_TEXT_REFUSED: Final[str] = "text_refused"

_STORED = text(
    "SELECT DISTINCT input_sha256 FROM decision_memory_probe "
    "WHERE run_id = :run_id AND state = 'done' AND view_kind = :view AND embedding_profile = :profile AND model_revision = :model "
    "AND input_sha256 = ANY(CAST(:digests AS text[]))"
)
_INSERT = text(
    "INSERT INTO decision_memory_probe (run_id, input_id, text_sha256, view_kind, embedding_profile, input_sha256, "
    "state, model_revision, embedding_sha256, embedding) "
    "VALUES (:run_id, :input_id, :text_sha, :view, :profile, :input_sha, 'done', :model, :vector_digest, CAST(:vector AS halfvec(1024))) "
    "ON CONFLICT ON CONSTRAINT pk_decision_memory_probe DO NOTHING"
)


def _queries(request: "ModelRequest") -> list[tuple[str, str, str]]:
    """``(input_id, finding_text, view)`` of every observation of a flow critic request whose view can be built; the rest are left to the context,
    which says why (``canonical_query_unavailable``) or refuses a malformed request itself."""
    try:
        payload = json.loads(request.body["messages"][0]["content"])
    except (KeyError, IndexError, TypeError, ValueError):
        return []
    items = payload.get("observations") if isinstance(payload, dict) else None
    found: list[tuple[str, str, str]] = []
    for item in items if isinstance(items, list) else ():
        if not isinstance(item, dict) or not isinstance(item.get("input_id"), str):
            continue
        if not all(isinstance(item.get(key), str) and item[key].strip() for key in ("category", "finding_text", "recommendation_text")):
            continue
        try:
            view = build_finding_view(category=item["category"], finding_text=item["finding_text"],
                recommendation_text=item["recommendation_text"])
        except ValueError:
            continue
        found.append((item["input_id"], item["finding_text"], view))
    return found


def _switch_on(session: Session) -> bool:
    value = latest_setting_value(session, SETTING_CRITIC_CONTEXT)
    return value is not None and value.get("enabled") is True


def encode_critic_queries(
    session: Session, *, run_id: str, request: "ModelRequest", embedder: TextEmbedder | None = None,
) -> Mapping[str, str]:
    """Encode and store the query vectors of a flow critic request; return ``{input_id: reason}`` for the observations left without one.

    ``embedder`` defaults to the one ``AUDITMANAGER_NORM_EMBED_URL`` names (the worker's ``bge-embed``); with that unset there is none. The
    session must hold no transaction the caller still needs: one is committed before the network call."""
    if request.idempotency_scope is None or not request.idempotency_scope.startswith(f"{run_id}:{FLOW_VERSION}:critic:"):
        return {}
    queries = _queries(request)
    if not queries or not _switch_on(session):
        return {}
    params = {"run_id": run_id, "view": VIEW_FINDING, "profile": EMBEDDING_PROFILE, "model": MODEL_REVISION}
    stored = {str(row[0]) for row in session.execute(_STORED, {**params, "digests": sorted({input_sha256(view) for _, _, view in queries})})}
    wanted = [query for query in queries if input_sha256(query[2]) not in stored]
    if not wanted:
        return {}
    if read_control(session).paused:
        return {input_id: REASON_PAUSED for input_id, _, _ in wanted}
    if embedder is None:
        embedder = HttpEmbedder.from_environment(os.environ)
    if embedder is None:
        return {input_id: REASON_ENCODER_UNSET for input_id, _, _ in wanted}
    session.commit()  # nothing is held across the network call
    started = time.monotonic()
    try:
        embedder.check_identity()
        encoded = embedder.encode([view for _, _, view in wanted])
    except EmbedderUnavailable as error:
        _log.warning("precedents' query vectors: the encoder cannot be used (%s); the critic of run %s gets no examples for %d new texts",
            error.reason, run_id, len(wanted))
        return {input_id: f"encoder_{error.reason}" for input_id, _, _ in wanted}
    failures: dict[str, str] = {}
    stored_now = 0
    for input_id, finding_text, view in wanted:
        digest = input_sha256(view)
        vector = encoded.vectors.get(digest)
        if vector is None:
            failures[input_id] = POISON_TOKEN_LIMIT if digest in encoded.over_limit else REASON_TEXT_REFUSED
            continue
        result = session.execute(_INSERT, {**params, "input_id": input_id, "text_sha": text_sha256(finding_text), "input_sha": digest,
            "vector_digest": vector.embedding_sha256, "vector": pgvector_literal(vector.values)})
        stored_now += int(result.rowcount or 0)
    session.commit()
    _log.info("precedents' query vectors: %d of %d new texts of run %s encoded in %.1f s", stored_now, len(wanted), run_id,
        time.monotonic() - started)
    return failures
