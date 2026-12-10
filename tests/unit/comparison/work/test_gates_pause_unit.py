"""`FORK-L3` (contract 1.63.0): the comparison loop's pause read is the analysis pause alone; the retired night window is not read.

``default_gates().paused`` is what ``ComparisonWorkRunner.claim`` asks first. The analysis pause is replaced by a recorded answer, so each value is
shown on its own and the check can fail: a gate that ignored the pause fails the first row, one that held regardless fails the second. The same,
against PostgreSQL through the runner and with the window's columns at every stored state, is in
``tests/integration/comparison/work/test_claim_gates.py``.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from auditmanager.comparison.work.gates import default_gates


@pytest.mark.parametrize("analysis_paused", [True, False])
def test_the_pause_read_is_the_analysis_pause_and_nothing_else(monkeypatch: pytest.MonkeyPatch, analysis_paused: bool) -> None:
    log: list[str] = []

    class FakeExecution:
        def dispatch_status(self, session: object) -> SimpleNamespace:
            log.append("analysis pause")
            return SimpleNamespace(paused=analysis_paused)

    monkeypatch.setattr("auditmanager.execution.public.ExecutionRepository", FakeExecution)
    assert default_gates().paused(object()) is analysis_paused  # type: ignore[attr-defined]
    assert log == ["analysis pause"], "one read, and no other hold behind it"


def test_the_precedents_context_offers_no_window_read_any_more() -> None:
    from auditmanager.precedents import public

    assert not hasattr(public, "window_open") and not hasattr(public, "window_wait")
