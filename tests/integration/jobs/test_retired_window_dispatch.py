"""`FORK-L3` (contract 1.63.0): the retired night window takes no run from the stand; the analysis pause still holds on its own.

Real PostgreSQL. The dispatcher's hint (``JobRepository.next_queued_run``, the one statement that holds the analysis pause) is asked with a run that
is queued and runnable, with ``vector_control`` left in each state a night before `FORK-L3` could leave it: every one offers the run. The check is
shown able to fail by the analysis pause, which offers nothing: a hint that offered the run whatever held it would fail that row.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from auditmanager.jobs.public import JobRepository

pytestmark = pytest.mark.usefixtures("quiet_queue")


def _load(name: str, filename: str) -> ModuleType:
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parent / filename)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


support = _load("embed01_connection_limit_support", "connection_limit_support.py")
window = _load("embed01_vector_window_support", "vector_window_support.py")


@pytest.fixture(autouse=True)
def _control_back(sessions: sessionmaker[Session]) -> object:
    window.reset_control(sessions)
    yield
    window.reset_control(sessions)


def _hint(sessions: sessionmaker[Session]) -> str | None:
    with sessions() as session:
        return JobRepository().next_queued_run(session)


def _state(sessions: sessionmaker[Session], state: str, reason: str | None = None) -> None:
    with sessions() as session:
        session.execute(text("UPDATE vector_control SET window_state = :s, window_reason = :r WHERE control_key = 'default'"), {"s": state, "r": reason})
        session.commit()


@pytest.fixture
def queued_run(sessions: sessionmaker[Session]) -> object:
    run_id = support.queue_run(sessions, None)
    yield run_id
    support.cancel(sessions, run_id)


@pytest.mark.parametrize(("state", "reason"), [("closed", None), ("draining", None), ("encoding", None), ("skipped", "encoder_failed")])
def test_a_queued_run_is_offered_in_every_state_the_retired_window_left(
    sessions: sessionmaker[Session], queued_run: str, state: str, reason: str | None,
) -> None:
    _state(sessions, state, reason)
    assert _hint(sessions) == queued_run, f"a row left at {state} holds nothing back"


def test_the_analysis_pause_still_holds_on_its_own_and_the_statement_reads_no_window(sessions: sessionmaker[Session], queued_run: str) -> None:
    with sessions() as session:
        JobRepository().set_paused(session, paused=True)
        session.commit()
    try:
        assert _hint(sessions) is None
    finally:
        with sessions() as session:
            JobRepository().set_paused(session, paused=False)
            session.commit()
    assert _hint(sessions) == queued_run
    from auditmanager.jobs import repository

    statement = str(repository._NEXT_JOB)
    assert "FROM execution_control WHERE singleton AND paused" in statement and "vector_control" not in statement
