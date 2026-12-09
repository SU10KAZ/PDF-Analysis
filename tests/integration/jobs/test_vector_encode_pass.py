"""`FORK-L3`: the worker's pass that encodes the precedents' queue through the resident encoder, against real PostgreSQL.

The pass is the shipped ``VectorEncodePass``; the service is ``FakeEmbedder`` (``vector_window_support``), whose vectors are the ones the night's container made
for the same texts and are held to the same bytes by the shipped ``vector_from_values``. A round is run in place (``spawn`` calls it). What is shown:

* a case decided now is queued and has its vector in the same round: digest, model revision, dimensions and unit norm, the intent done; no window, no night;
* a pause keeps the encoder off and the queue fills regardless;
* a text past 512 tokens is poisoned with its reason; a text the service fails alone counts an attempt; a service that cannot be used counts nothing;
* a night window the retired machine left open is closed, so the claim gate it fed holds no run;
* the round runs in a thread of its own and the hooks that follow it run at the loop's next call; the next round waits for the interval.
"""

from __future__ import annotations

import importlib.util
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from auditmanager.precedents.public import VectorEncodePass
from auditmanager.precedents.vectors import repository as store
from auditmanager.precedents.vectors.intents import build_finding_view, input_sha256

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


w = _load("embed01_vector_window_support", "vector_window_support.py")


@pytest.fixture(autouse=True)
def _control_back(sessions: sessionmaker[Session]) -> object:
    w.reset_control(sessions)
    yield
    w.reset_control(sessions)


def finding(tag: str) -> str:
    return f"Находка {tag}: высота помещения менее нормы"


def view(finding_text: str) -> str:
    return build_finding_view(category="dimensions", finding_text=finding_text, recommendation_text="Привести в соответствие.")


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def made(sessions: sessionmaker[Session], embedder: Any, **kwargs: Any) -> VectorEncodePass:
    """A pass whose round runs in place, with a big enough round that the other suites' queued cases do not crowd these out."""
    spawn: Callable[[Callable[[], None]], None] = lambda round_: round_()  # noqa: E731
    return VectorEncodePass(sessions, embedder, spawn=spawn, texts_per_round=kwargs.pop("texts_per_round", 500), **kwargs)


def _drain(sessions: sessionmaker[Session], embedder: Any) -> None:
    """Encode whatever earlier suites left queued, so a round below holds this test's texts."""
    pass_ = made(sessions, embedder)
    for _ in range(20):
        if pass_.run_round().what == "nothing queued":
            return
    raise AssertionError("the queue did not empty")


def test_a_case_decided_now_has_its_vector_in_the_next_round(engine: Engine, sessions: sessionmaker[Session]) -> None:
    embedder = w.FakeEmbedder()
    _drain(sessions, embedder)
    first, same, other = (w.add_case(engine, finding=finding("now-1")), w.add_case(engine, finding=finding("now-1")),
                          w.add_case(engine, finding=finding("now-2")))
    report = made(sessions, embedder).run_round()
    assert report.what == "encoded" and report.cases_stored == 3
    assert {input_sha256(view(finding("now-1"))), input_sha256(view(finding("now-2")))} <= {input_sha256(t) for t in embedder.asked[-1]}
    assert len(embedder.asked[-1]) == len(set(embedder.asked[-1])), "a text is asked once"
    found = w.embeddings_of(sessions, [first, same, other])
    assert set(found) == {first, same, other}
    assert found[first]["digest"] == input_sha256(view(finding("now-1"))) and found[first]["vector_digest"] == found[same]["vector_digest"]
    assert all(row["dims"] == 1024 and abs(row["norm"] - 1.0) <= 0.001 and row["model"] == "5617a9f61b028005a4858fdac845db406aefb181" for row in found.values())
    assert {row["state"] for row in w.intents_of(sessions, [first, same, other]).values()} == {"done"}
    assert w.control(sessions)["state"] == "closed", "no window opens"


def test_a_pause_keeps_the_encoder_off_and_the_queue_fills(engine: Engine, sessions: sessionmaker[Session]) -> None:
    embedder = w.FakeEmbedder()
    _drain(sessions, embedder)
    with sessions() as session:
        store.lock_control(session)
        store.set_paused(session, paused=True, actor=str(session.execute(text("SELECT user_uid FROM app_user WHERE login = 'admin'")).scalar_one()))
        session.commit()
    case = w.add_case(engine, finding=finding("paused"))
    asked = len(embedder.asked)
    assert made(sessions, embedder).run_round().what == "paused"
    assert len(embedder.asked) == asked, "the service is not asked"
    assert w.intents_of(sessions, [case])[case]["state"] == "pending"


def test_a_text_past_the_limit_is_poisoned_a_failed_one_counts_an_attempt(engine: Engine, sessions: sessionmaker[Session]) -> None:
    _drain(sessions, w.FakeEmbedder())
    long_case, failing_case, good = (w.add_case(engine, finding=finding("long")), w.add_case(engine, finding=finding("fails")),
                                     w.add_case(engine, finding=finding("good")))
    embedder = w.FakeEmbedder(over_limit=[view(finding("long"))], failing=[view(finding("fails"))])
    report = made(sessions, embedder).run_round()
    assert (report.cases_stored, report.poisoned, report.retried) == (1, 1, 1)
    found = w.intents_of(sessions, [long_case, failing_case, good])
    assert (found[long_case]["state"], found[long_case]["reason"]) == ("poisoned", "token_limit_exceeded")
    assert (found[failing_case]["state"], found[failing_case]["attempts"]) == ("pending", 1)
    assert found[good]["state"] == "done"
    for _ in range(4):
        made(sessions, embedder).run_round()
    found = w.intents_of(sessions, [failing_case])
    assert (found[failing_case]["state"], found[failing_case]["reason"]) == ("poisoned", "attempts_exhausted"), "the fifth failure poisons it"


def test_a_service_that_cannot_be_used_counts_nothing_against_a_text(engine: Engine, sessions: sessionmaker[Session], caplog: pytest.LogCaptureFixture) -> None:
    _drain(sessions, w.FakeEmbedder())
    case = w.add_case(engine, finding=finding("down"))
    report = made(sessions, w.FakeEmbedder(unavailable="identity_refused")).run_round()
    assert (report.what, report.reason) == ("unavailable", "identity_refused")
    assert w.intents_of(sessions, [case])[case] | {"digest": None} == {"state": "pending", "attempts": 0, "reason": None, "digest": None}
    assert any(record.levelname == "ERROR" and "identity_refused" in record.getMessage() for record in caplog.records), "loud, not silent"


def test_a_window_left_open_by_the_retired_machine_is_closed(engine: Engine, sessions: sessionmaker[Session]) -> None:
    with sessions() as session:
        store.lock_control(session)
        store.set_window_state(session, state="encoding")
        session.commit()
    made(sessions, w.FakeEmbedder()).run_round()
    assert w.control(sessions)["state"] == "closed"


def test_the_hooks_run_at_the_loops_next_call_and_the_next_round_waits_for_the_interval(engine: Engine, sessions: sessionmaker[Session]) -> None:
    embedder = w.FakeEmbedder()
    _drain(sessions, embedder)
    clock = Clock()
    rounds: list[Callable[[], None]] = []
    calls: list[str] = []
    pass_ = VectorEncodePass(
        sessions, embedder, spawn=rounds.append, monotonic=clock, interval_seconds=15, refresh_seconds=3600,
        after_probes=lambda: calls.append("after_probes"), refresh=lambda: calls.append("refresh"))
    w.add_case(engine, finding=finding("hooks-1"))
    assert pass_() == 0 and len(rounds) == 1, "the round is started, not run by the loop's call"
    assert pass_() == 0 and len(rounds) == 1, "a round in flight is not started twice"
    rounds.pop()()
    assert pass_() == 1 and calls == ["refresh"], "the loop's next call runs the hook and reports what was stored"
    assert rounds == [], "the next round waits for the interval"
    clock.now += 15
    w.add_case(engine, finding=finding("hooks-2"))
    pass_()
    rounds.pop()()
    clock.now += 1
    assert pass_() == 1 and calls == ["refresh"], "new case vectors refresh the fresh runs at most once an hour"
    clock.now += 3600
    pass_()
    assert calls == ["refresh", "refresh"], "the refresh that waited runs when the hour is up"


def test_the_log_tells_a_paused_and_an_idle_pass_once_each(engine: Engine, sessions: sessionmaker[Session], caplog: pytest.LogCaptureFixture) -> None:
    import logging

    embedder = w.FakeEmbedder()
    _drain(sessions, embedder)
    clock = Clock()
    rounds: list[Callable[[], None]] = []
    pass_ = VectorEncodePass(sessions, embedder, spawn=rounds.append, monotonic=clock, interval_seconds=15)
    caplog.set_level(logging.INFO, logger="auditmanager.precedents.vectors.encode_pass")
    for _ in range(2):
        pass_()
        rounds.pop()()
        clock.now += 15
    with sessions() as session:
        store.lock_control(session)
        store.set_paused(session, paused=True, actor=str(session.execute(text("SELECT user_uid FROM app_user WHERE login = 'admin'")).scalar_one()))
        session.commit()
    for _ in range(2):
        pass_()
        rounds.pop()()
        clock.now += 15
    lines = [record.getMessage() for record in caplog.records if record.name.endswith("encode_pass")]
    assert [line.split(":")[1].strip().split(";")[0] for line in lines] == ["the queue is empty", "paused («Векторы»)"], lines
