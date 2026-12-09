"""`FORK-L3`: the worker's pass that encodes the queue of vectors as it fills, through the resident ``bge-embed`` (:mod:`.embedder`).

It replaces the night window (`ADR-0029` decision 8): the window stopped the stand's runs once a night so that a container could take the cores;
the resident service has its own cores, so nothing waits for a night and no run is held. What a round does:

1. queue the cases that have no intent yet (the backfill), paused or not -- an intent is a row;
2. unless «Векторы» is paused: take the pending probes of findings first (what an expert waits for), then the oldest pending intents of cases,
   up to ``texts_per_round`` texts; a text whose content changed since it was queued is set aside (``digest_mismatch``), as the night did;
3. encode them, **in no transaction** (the service may take seconds);
4. store them with :func:`repository.import_vectors` -- the same import the night used: every pending intent and probe of a digest gets its
   vector, a text past 512 tokens is poisoned (``token_limit_exceeded``), a text the service failed alone counts an attempt (the fifth poisons it).

**A round runs in a thread of its own**, so the worker's housekeeping loop (connection probes, the memory capture, the «Прецеденты» pass) never
waits for the encoder. The hooks that follow an import -- the «Прецеденты» pass over the runs whose findings waited for their vectors, and the
refresh of fresh runs once new cases have vectors -- run in the loop's thread, at its next call, so that pass is never run by two threads at once.

**Pacing**: the next round starts no sooner than ``interval_seconds`` after the last one ended, and no sooner than the last round took, so while a
backlog is encoded the service is busy at most about half the time and a run's norm lookup waits behind at most one batch. The refresh of fresh
runs follows new case vectors at most once per ``refresh_seconds``.

**A fault is loud** (AGENTS section 4): a service that cannot be used (no answer, the int8 ``norm-embed`` in its place, an answer that is not one) is
logged at ERROR with its reason, nothing is counted against a text, and the pass tries again after ``failure_backoff_seconds``.
"""

from __future__ import annotations

import logging
import threading
import time as _time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

from sqlalchemy.orm import Session, sessionmaker

from auditmanager.precedents.vectors import repository as store
from auditmanager.precedents.vectors.embedder import EmbedderUnavailable, TextEmbedder
from auditmanager.precedents.vectors.intents import POISON_DIGEST_MISMATCH, input_sha256
from auditmanager.precedents.vectors.window import STATE_CLOSED, STATE_DRAINING, STATE_ENCODING

__all__ = [
    "BACKFILL_ROUNDS", "FAILURE_BACKOFF_SECONDS", "REFRESH_SECONDS", "TEXTS_PER_ROUND", "RoundReport", "VectorEncodePass",
]

_log = logging.getLogger(__name__)

#: At most this many batches of the backfill in one round: a large memory is queued over a few rounds, never in one long transaction.
BACKFILL_ROUNDS: Final[int] = 4
#: Texts encoded in one round (four requests of :data:`embedder.BATCH_TEXTS`).
TEXTS_PER_ROUND: Final[int] = 32
#: After a round the service could not serve, the pass waits this long before it asks again.
FAILURE_BACKOFF_SECONDS: Final[float] = 300.0
#: New case vectors make the fresh runs computed again at most this often (a run computed before a case was decided may now have it as a neighbour).
REFRESH_SECONDS: Final[float] = 3600.0


@dataclass(frozen=True, slots=True)
class RoundReport:
    """What one round did: a word for the log and the tests, and what it moved."""

    what: str
    cases_stored: int = 0
    probes_stored: int = 0
    poisoned: int = 0
    retried: int = 0
    reason: str | None = None


class VectorEncodePass:
    """``pass_() -> int`` as the worker's housekeeping loop calls its passes: the vectors stored since the last call (0 when idle).

    ``after_probes`` runs (in the caller's thread) after a round stored or poisoned probes of findings: the «Прецеденты» pass computes the runs
    that waited for them. ``refresh`` runs after a round stored case vectors, at most once per ``refresh_seconds``: it computes those runs and
    the fresh ones again. ``spawn`` starts a round (a daemon thread by default; a test runs it in place)."""

    def __init__(
        self, session_factory: sessionmaker[Session], embedder: TextEmbedder, *,
        after_probes: Callable[[], object] | None = None, refresh: Callable[[], object] | None = None,
        interval_seconds: float = 15.0, texts_per_round: int = TEXTS_PER_ROUND,
        failure_backoff_seconds: float = FAILURE_BACKOFF_SECONDS, refresh_seconds: float = REFRESH_SECONDS,
        monotonic: Callable[[], float] | None = None, spawn: Callable[[Callable[[], None]], None] | None = None,
    ) -> None:
        if interval_seconds < 0 or failure_backoff_seconds < 0 or refresh_seconds < 0:
            raise ValueError("a pass needs non-negative intervals")
        if texts_per_round < 1:
            raise ValueError("a round encodes at least one text")
        self._sessions = session_factory
        self._embedder = embedder
        self._after_probes = after_probes
        self._refresh = refresh
        self._interval = interval_seconds
        self._texts = texts_per_round
        self._backoff = failure_backoff_seconds
        self._refresh_every = refresh_seconds
        self._monotonic = monotonic or _time.monotonic
        self._spawn = spawn or _daemon
        self._lock = threading.Lock()
        self._busy = False
        self._next_at: float | None = None
        self._stored = 0
        self._probes_moved = False
        self._cases_pending_refresh = False
        self._refreshed_at: float | None = None
        self._last_state: str | None = None

    # -- the loop's call --------------------------------------------------------------------------------------------------

    def __call__(self) -> int:
        stored = self._follow_up()
        now = self._monotonic()
        with self._lock:
            if self._busy or (self._next_at is not None and now < self._next_at):
                return stored
            self._busy = True
        try:
            self._spawn(self._round_and_pace)
        except Exception:  # noqa: BLE001 - a thread that cannot start is a fault of this call; the next call tries again
            with self._lock:
                self._busy = False
                self._next_at = now + self._interval
            _log.exception("a round of the precedents' vectors could not be started")
        return stored

    def _follow_up(self) -> int:
        """Run the hooks for what the last rounds stored, in this (the loop's) thread."""
        now = self._monotonic()
        with self._lock:
            stored, self._stored = self._stored, 0
            probes, self._probes_moved = self._probes_moved, False
            refresh_due = self._cases_pending_refresh and (
                self._refreshed_at is None or now - self._refreshed_at >= self._refresh_every)
            if refresh_due:
                self._cases_pending_refresh = False
                self._refreshed_at = now
        hook = self._refresh if refresh_due and self._refresh is not None else self._after_probes if probes else None
        if hook is not None:
            try:
                hook()
            except Exception:  # noqa: BLE001 - the vectors are stored; the «Прецеденты» pass repeats on its own interval
                _log.exception("the «Прецеденты» pass that follows new vectors failed")
        return stored

    def _round_and_pace(self) -> None:
        started = self._monotonic()
        wait = self._interval
        try:
            report = self.run_round()
            self._log_state(report.what)
            if report.what == "unavailable":
                wait = self._backoff
            elif report.what == "encoded":
                wait = max(self._interval, self._monotonic() - started)
        except Exception:  # noqa: BLE001 - logged; the queue is in the database and the next round takes it up
            _log.exception("a round of the precedents' vectors failed")
            wait = self._backoff
        finally:
            with self._lock:
                self._next_at = self._monotonic() + wait
                self._busy = False

    def _log_state(self, what: str) -> None:
        """One INFO line when the pass's state changes, so the log tells a paused or an idle pass from one that is not running; a round that
        encoded logs its own line, and a service that cannot be used logs an ERROR each time."""
        if what == self._last_state:
            return
        self._last_state = what
        if what == "paused":
            _log.info("precedents' vectors: paused («Векторы»); the queue still fills and nothing is encoded until they are resumed")
        elif what == "nothing queued":
            _log.info("precedents' vectors: the queue is empty; every case and probe has its vector or is set aside")

    # -- one round --------------------------------------------------------------------------------------------------------

    def run_round(self) -> RoundReport:
        """Fill the queue, take a round of texts, encode and store them. Synchronous: the loop's call runs it in a thread of its own."""
        self._fill_queue()
        with self._sessions() as session:
            if not self._ready(session):
                session.commit()
                return RoundReport("paused")
            texts = self._take(session)
            session.commit()
        if not texts:
            return RoundReport("nothing queued")
        try:
            self._embedder.check_identity()
            encoded = self._embedder.encode(texts)
        except EmbedderUnavailable as exc:
            _log.error("the precedents' vectors wait: the embedder cannot be used (%s); %d texts stay queued", exc, len(texts))
            return RoundReport("unavailable", reason=exc.reason)
        asked = {input_sha256(value) for value in texts}
        missing = asked - set(encoded.vectors) - set(encoded.over_limit) - set(encoded.failed)
        with self._sessions() as session:
            outcome = store.import_vectors(
                session, vectors=list(encoded.vectors.values()), over_limit=encoded.over_limit, rejected=encoded.failed, missing=missing)
            session.commit()
        if encoded.failed:
            sample = "; ".join(f"{digest[:12]}: {why}" for digest, why in list(encoded.failed.items())[:3])
            _log.warning("the embedder failed %d texts, each counted as an attempt (%s)", len(encoded.failed), sample)
        _log.info(
            "precedents' vectors: %d cases stored, %d over the token limit (poisoned), %d retried, %d unanswered, %d for forgotten cases; "
            "probes of findings: %d stored, %d poisoned",
            outcome.done, outcome.poisoned, outcome.retried, outcome.missing, outcome.skipped_forgotten, outcome.probes_done, outcome.probes_poisoned)
        with self._lock:
            self._stored += outcome.done + outcome.probes_done
            if outcome.probes_done + outcome.probes_poisoned:
                self._probes_moved = True
            if outcome.done:
                self._cases_pending_refresh = True
        return RoundReport(
            "encoded", cases_stored=outcome.done, probes_stored=outcome.probes_done,
            poisoned=outcome.poisoned + outcome.probes_poisoned, retried=outcome.retried + outcome.missing)

    def _fill_queue(self) -> None:
        """Queue the cases that have no intent, in transactions of their own; a failure is logged and the queued work goes on."""
        try:
            for _ in range(BACKFILL_ROUNDS):
                with self._sessions() as session:
                    added = store.add_intents_for_new_cases(session)
                    session.commit()
                if added < store.BACKFILL_BATCH:
                    return
        except Exception:  # noqa: BLE001 - the queue is filled again next round; what is queued already is encoded meanwhile
            _log.exception("the queue of vector intents could not be filled; the queued work goes on")

    def _ready(self, session: Session) -> bool:
        """``False`` while «Векторы» is paused. A night window left open by the retired machine is closed first, so no run waits for it."""
        control = store.read_control(session)
        if control.window_state in (STATE_DRAINING, STATE_ENCODING):
            control = store.lock_control(session)
            if control.window_state in (STATE_DRAINING, STATE_ENCODING):
                store.set_window_state(session, state=STATE_CLOSED)
                _log.warning("the night window was left %s; it is retired (FORK-L3) and is closed, so no run waits for it", control.window_state)
        return not control.paused

    def _take(self, session: Session) -> list[str]:
        """The texts of a round: the pending probes of findings first, then the oldest pending intents. A probe whose finding is gone, or a text
        that changed since it was queued, is set aside with its reason."""
        probes = store.pending_probe_texts(session, limit=self._texts)
        lost = [item for item in probes if item.text is None]
        if lost:
            store.mark_probes_poisoned(session, probes=lost, reason=store.POISON_FINDING_MISSING)
        changed_probes = [item for item in probes if item.text is not None and not item.matches]
        if changed_probes:
            store.mark_probes_poisoned(session, probes=changed_probes, reason=POISON_DIGEST_MISMATCH)
        texts = [item.text for item in probes if item.matches and item.text is not None]
        room = self._texts - len(probes)
        if room > 0:
            pending = store.pending_intent_texts(session, limit=room)
            changed = [item for item in pending if not item.matches]
            if changed:
                store.mark_poisoned(session, intent_ids=[item.intent_id for item in changed], reason=POISON_DIGEST_MISMATCH)
            texts.extend(item.text for item in pending if item.matches)
        return list(dict.fromkeys(texts))   # one text, one request: every pending intent and probe of its digest takes the vector


def _daemon(target: Callable[[], None]) -> None:
    threading.Thread(target=target, name="auditmanager-precedent-vectors", daemon=True).start()
