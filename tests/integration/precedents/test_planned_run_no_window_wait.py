"""`FORK-L3` (contract 1.63.0): a queued planned run is never told it waits for the retired night window.

Real PostgreSQL and the shipped status adapter (``_planned_run_status_fields``). The control row is left in each state a night before `FORK-L3` could
leave it, and a queued run with no stored reason reports nothing in any of them; a run with a stored reason keeps the executors' reading. The check is
shown able to fail by that second run: an adapter that reported nothing at all would fail it.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from auditmanager.api.schemas import models
from auditmanager.bootstrap.adapters import _planned_run_status_fields

PLAN = {
    "format": "stage-plan/1", "layout_revision_id": "slr_01M2545JSD15ETSNNV904X991A", "kit": "codex_only",
    "cells": [
        {"cell_key": "text:main", "model_id": "gpt-6-sol", "effort": "medium", "access": "subscription"},
        {"cell_key": "blocks:leg1", "model_id": "gpt-6-astra", "effort": "medium", "access": "subscription"},
        {"cell_key": "review:main", "model_id": "gpt-6-sol", "effort": "medium", "access": "api"},
    ],
}


def _run(**over: Any) -> Any:
    fields: dict[str, Any] = dict(run_id="run_01M2545JSD15ETSNNV904X993K", state="queued", wait_reason=None, waiting_since=None)
    fields.update(over)
    return SimpleNamespace(**fields)


def _state(sessions: sessionmaker[Session], state: str, reason: str | None = None) -> Any:
    with sessions() as session:
        before = session.execute(text("SELECT window_state, window_reason FROM vector_control WHERE control_key = 'default'")).one()
        session.execute(text("UPDATE vector_control SET window_state = :s, window_reason = :r WHERE control_key = 'default'"), {"s": state, "r": reason})
        session.commit()
    return before


def _fields(sessions: sessionmaker[Session], run: Any, state: str = "pending") -> dict[str, Any]:
    with sessions() as session:
        return _planned_run_status_fields(session, run, state, PLAN)


@pytest.mark.parametrize(("state", "reason"), [("closed", None), ("draining", None), ("encoding", None), ("skipped", "encoder_failed")])
def test_a_queued_run_waits_for_nothing_in_any_state_the_retired_window_left(
    journalled_sessions: sessionmaker[Session], state: str, reason: str | None,
) -> None:
    before = _state(journalled_sessions, state, reason)
    try:
        assert _fields(journalled_sessions, _run()) == {"binding_state": "pending"}, state
        assert _fields(journalled_sessions, _run(state="running")) == {"binding_state": "pending"}
    finally:
        _state(journalled_sessions, str(before[0]), None if before[1] is None else str(before[1]))


def test_a_run_with_a_stored_reason_keeps_the_executors_reading(journalled_sessions: sessionmaker[Session]) -> None:
    since = datetime(2026, 11, 10, 9, 30, tzinfo=UTC)
    fields = _fields(journalled_sessions, _run(wait_reason="model_unavailable", waiting_since=since))
    assert fields["wait_reason"] == "model_unavailable" and fields["waiting_since"] == since, "the stored reason and its clock are the sweep's, untouched"
    assert "vector_window" not in {item.value for item in models.RunWaitCause}
