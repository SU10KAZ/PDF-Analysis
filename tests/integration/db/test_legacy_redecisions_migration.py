"""`FORK-L9D`: ``0074_legacy_redecisions`` and the repeat of ``import_legacy_case`` against real PostgreSQL (`R-159v`, `R-159w`).

Each rule is shown by a row that obeys next to a row that does not, with every trigger on:

* **the step gives every imported case its key** and changes no stored row: a case written at ``0073`` is found again at ``0074`` by the
  key the write path computes, a missing version and a Cyrillic document code included;
* **the key's digest is identity**, written once: ``UPDATE`` and ``DELETE`` are refused even beside a forget; one key per case;
* **the provenance of an appended decision is content**: ``UPDATE`` refused, ``DELETE`` only beside a forget of its case, nothing inserted
  for a forgotten case;
* **a repeat of ``import_legacy_case``** writes nothing for the same decision; appends another decision of the same finding, which becomes
  the current one, and keeps the earlier one; refuses a decision that could not become current; refuses another finding; and reports
  attributes it kept;
* **a forgotten decision is not loaded again**: after a forget the key still names the case, and a repeat writes nothing. Shown able to
  fail: without the key table's row the same repeat creates a second case;
* **the downgrade** is refused while an appended decision's provenance or a forgotten case's key exists, and passes otherwise.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from auditmanager.decision_memory.public import (
    CONFLICT_DECISION_NOT_LATER,
    CONFLICT_FINDING_DIFFERS,
    LegacyDecisionFact,
    LegacyKey,
    MemoryReader,
    import_legacy_case,
    legacy_key_digest,
)
from auditmanager.shared.db.engine import create_database_engine
from auditmanager.shared.errors import DomainError, ErrorCode
from auditmanager.shared.identity import DecisionMemoryCaseId, DecisionMemoryDecisionId, DecisionMemoryStatusEventId

THIS = "0074_legacy_redecisions"
PREVIOUS = "0073_ird_section"
SHA = "b" * 64
WHEN = datetime(2026, 9, 2, 12, 23, 7, 123456, tzinfo=timezone.utc)
KEY = LegacyKey(object_id="73a0e59a", document_code="13АВ-РД-МЗ", version_id="v001", item_id="F-001")
LONG = "п" * 4001


def _alembic(action: str, target: str) -> list[str]:
    return [".venv/bin/python", "-m", "alembic", "--config", "db/migrations/alembic.ini", action, target]


def _sqlstate(error: DBAPIError) -> str:
    return str(getattr(error.orig, "sqlstate", "") or "")


def _refused(engine: Engine, write: Any, sqlstate: str) -> None:
    with pytest.raises(DBAPIError) as caught:
        with engine.begin() as connection:
            write(connection)
    assert _sqlstate(caught.value) == sqlstate, caught.value


def _admin(engine: Engine) -> str:
    with engine.connect() as connection:
        return str(connection.execute(text("SELECT user_uid FROM app_user WHERE login = 'admin'")).scalar_one())


def _fact(admin: str, **over: Any) -> LegacyDecisionFact:
    values: dict[str, Any] = {
        "key": KEY, "import_batch_id": "batch-1", "category": "normative_refs", "section_code": "EOM",
        "finding_text": "Ссылка на несуществующий ГОСТ", "recommendation_text": "Исправить ссылку", "legacy_severity": "КРИТИЧЕСКОЕ",
        "verdict": "rejected", "reason": "ГОСТ существует.", "reviewer": "Авто-перенос из V002", "decided_at": WHEN, "text_source": "log",
        "author_user_uid": admin, "norm_refs": ("ПУЭ-7 п.1.7.101",), "page": "8",
    }
    values.update(over)
    return LegacyDecisionFact(**values)


def _import(engine: Engine, fact: LegacyDecisionFact) -> Any:
    with Session(engine) as session, session.begin():
        return import_legacy_case(session, fact)


def _conflict(engine: Engine, fact: LegacyDecisionFact) -> str:
    with pytest.raises(DomainError) as caught:
        _import(engine, fact)
    assert caught.value.code == ErrorCode.CONFLICT
    return str(caught.value.detail_fields.get("conflict_reason"))


def _forget(connection: Connection, case_id: str, actor: str) -> None:
    """What ``scripts/recovery/memory_forget.py`` does to an imported case: the forget event, then the content rows."""
    connection.execute(text(
        "INSERT INTO decision_memory_status_event (status_event_id, case_id, kind, reason_code, actor_user_uid, owner_permission_ref, "
        "forgotten_content_sha256) VALUES (:id, :c, 'forget', 'client_request', :a, 'owner message, forget test', :digest)"),
        {"id": DecisionMemoryStatusEventId.new().value, "c": case_id, "a": actor, "digest": SHA})
    for table, predicate in (
        ("decision_memory_legacy_origin", "case_id = :c"), ("decision_memory_legacy_decision", "case_id = :c"),
        ("decision_memory_decision_text", "memory_decision_id IN (SELECT memory_decision_id FROM decision_memory_decision WHERE case_id = :c)"),
        ("decision_memory_content", "case_id = :c"),
    ):
        connection.execute(text(f"DELETE FROM {table} WHERE {predicate}"), {"c": case_id})


def _counts(engine: Engine) -> dict[str, int]:
    tables = ("decision_memory_case", "decision_memory_decision", "decision_memory_legacy_origin", "decision_memory_legacy_key",
              "decision_memory_legacy_decision", "decision_memory_content")
    with engine.connect() as connection:
        return {table: int(connection.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()) for table in tables}


@pytest.fixture
def at_head(migrated_database: Any) -> Iterator[Engine]:
    engine = create_database_engine(migrated_database)
    try:
        yield engine
    finally:
        engine.dispose()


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


def _case_at_0073(connection: Connection, key: LegacyKey) -> str:
    """An imported case as ``import_legacy_case`` of ``0073`` left it: the case, its content and its provenance."""
    case_id = DecisionMemoryCaseId.new().value
    connection.execute(text(
        "INSERT INTO decision_memory_case (case_id, origin_source, category, section_code, data_class, crop_state, capture_version, "
        "content_sha256) VALUES (:c, 'legacy_import', 'documentation', 'AR', 'real', 'none_available', 'dm-legacy/1', :sha)"),
        {"c": case_id, "sha": SHA})
    connection.execute(text(
        "INSERT INTO decision_memory_content (case_id, revision, finding_text, stage_id, provider_mode) "
        "VALUES (:c, 1, 'finding', 'legacy', 'legacy')"), {"c": case_id})
    connection.execute(text(
        "INSERT INTO decision_memory_legacy_origin (case_id, source_system, legacy_object_id, legacy_document_code, legacy_version_id, "
        "legacy_item_id, import_batch_id, text_source) VALUES (:c, 'pdf-proverka', :o, :d, :v, :i, 'batch-0', 'log')"),
        {"c": case_id, "o": key.object_id, "d": key.document_code, "v": key.version_id, "i": key.item_id})
    return case_id


def test_the_step_gives_every_imported_case_the_key_the_write_path_computes(at_previous: tuple[Engine, str], foundation_command: Any) -> None:
    engine, url = at_previous
    keys = (KEY, dataclasses.replace(KEY, version_id=None), LegacyKey(object_id="0b540226", document_code="133_23-ГК-ОВ1.1", version_id="v001",
                                                                      item_id="REG-133-23-ГК-ОВ1.1-4~0123456789abcdef"))
    with engine.begin() as connection:
        cases = {_case_at_0073(connection, key): key for key in keys}
        before = connection.execute(text("SELECT * FROM decision_memory_legacy_origin ORDER BY case_id")).mappings().all()
    done = foundation_command(_alembic("upgrade", THIS), url)
    assert done.returncode == 0, done.describe()
    with engine.connect() as connection:
        after = connection.execute(text("SELECT * FROM decision_memory_legacy_origin ORDER BY case_id")).mappings().all()
        stored = dict(connection.execute(text("SELECT case_id, key_sha256 FROM decision_memory_legacy_key")).all())
        triggers = {(table, name) for table, name in connection.execute(text(
            "SELECT c.relname, t.tgname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid WHERE NOT t.tgisinternal "
            "AND c.relname IN ('decision_memory_legacy_key', 'decision_memory_legacy_decision')"))}
        assert connection.execute(text("SELECT count(*) FROM decision_memory_legacy_decision")).scalar_one() == 0
    assert [dict(row) for row in after] == [dict(row) for row in before]
    assert stored == {case_id: legacy_key_digest(key) for case_id, key in cases.items()}
    assert len(set(stored.values())) == 3, "a missing version is a key of its own"
    assert triggers == {
        ("decision_memory_legacy_key", "trg_decision_memory_legacy_key_immutable"),
        ("decision_memory_legacy_decision", "trg_decision_memory_legacy_decision_forget_guard"),
        ("decision_memory_legacy_decision", "trg_decision_memory_legacy_decision_forgotten_insert"),
    }


def test_the_key_is_written_once_and_the_appended_provenance_is_content(at_head: Engine) -> None:
    admin = _admin(at_head)
    case = _import(at_head, _fact(admin)).case_id
    revised = _import(at_head, _fact(admin, reason="Причина эксперта", reviewer="Кульдяев Ф. С."))
    other = _import(at_head, _fact(admin, key=dataclasses.replace(KEY, item_id="F-002"))).case_id
    key_of = lambda c: c.execute(text("SELECT key_sha256 FROM decision_memory_legacy_key WHERE case_id = :c"), {"c": case}).scalar_one()
    with at_head.connect() as connection:
        assert key_of(connection) == legacy_key_digest(KEY)

    # the key: never updated, never deleted, one per case
    _refused(at_head, lambda c: c.execute(text("UPDATE decision_memory_legacy_key SET key_sha256 = :k WHERE case_id = :c"), {"k": SHA, "c": case}),
             "AM003")
    _refused(at_head, lambda c: c.execute(text("DELETE FROM decision_memory_legacy_key WHERE case_id = :c"), {"c": case}), "AM003")
    _refused(at_head, lambda c: c.execute(text("INSERT INTO decision_memory_legacy_key (key_sha256, case_id) VALUES (:k, :c)"),
                                          {"k": "c" * 64, "c": case}), "23505")
    _refused(at_head, lambda c: c.execute(text("INSERT INTO decision_memory_legacy_key (key_sha256, case_id) VALUES ('short', :c)"),
                                          {"c": other}), "23514")

    # the provenance of the appended decision: content of its case
    _refused(at_head, lambda c: c.execute(text("UPDATE decision_memory_legacy_decision SET legacy_reviewer = 'x' WHERE memory_decision_id = :m"),
                                          {"m": revised.memory_decision_id}), "AM003")
    _refused(at_head, lambda c: c.execute(text("DELETE FROM decision_memory_legacy_decision WHERE memory_decision_id = :m"),
                                          {"m": revised.memory_decision_id}), "AM003")
    _refused(at_head, lambda c: c.execute(text(
        "INSERT INTO decision_memory_legacy_decision (memory_decision_id, case_id, import_batch_id, full_reason) "
        "VALUES (:m, :c, 'batch-9', 'short')"), {"m": revised.memory_decision_id, "c": case}), "23514")

    with at_head.begin() as connection:
        _forget(connection, case, admin)
    with at_head.connect() as connection:
        assert key_of(connection) == legacy_key_digest(KEY), "the key outlives the forget"
        assert connection.execute(text("SELECT count(*) FROM decision_memory_legacy_decision WHERE case_id = :c"), {"c": case}).scalar_one() == 0
    # even beside a forget the key stays, and nothing is added to the forgotten case
    _refused(at_head, lambda c: c.execute(text("DELETE FROM decision_memory_legacy_key WHERE case_id = :c"), {"c": case}), "AM003")

    def add_to_forgotten(connection: Connection) -> None:
        decision = DecisionMemoryDecisionId.new().value
        connection.execute(text(
            "INSERT INTO decision_memory_decision (memory_decision_id, case_id, source_decision_id, event_type, verdict, origin_kind, decided_at) "
            "VALUES (:m, :c, NULL, 'reject', 'rejected', 'imported', clock_timestamp())"), {"m": decision, "c": case})
        connection.execute(text(
            "INSERT INTO decision_memory_legacy_decision (memory_decision_id, case_id, import_batch_id) VALUES (:m, :c, 'batch-9')"),
            {"m": decision, "c": case})

    _refused(at_head, add_to_forgotten, "AM003")


def test_a_repeat_writes_nothing_appends_a_later_decision_or_refuses(at_head: Engine) -> None:
    admin = _admin(at_head)
    first = _import(at_head, _fact(admin))
    assert (first.outcome, first.created) == ("created", True)
    rows = _counts(at_head)

    # the same decision, in another batch
    again = _import(at_head, _fact(admin, import_batch_id="batch-2"))
    assert (again.outcome, again.created, again.case_id, again.memory_decision_id) == ("unchanged", False, first.case_id, None)
    assert _counts(at_head) == rows

    # the reason and the reviewer changed, the time did not: the appended decision wins the tie
    reasoned = _import(at_head, _fact(admin, reason="Причина эксперта", reviewer="Кульдяев Ф. С.", import_batch_id="batch-2"))
    assert (reasoned.outcome, reasoned.created, reasoned.case_id) == ("revised", False, first.case_id)
    # a later verdict with a reason longer than the decision text holds
    later = WHEN + timedelta(days=60)
    flipped = _import(at_head, _fact(admin, verdict="accepted", reason=LONG, reviewer="Калинина А.", decided_at=later, import_batch_id="batch-3"))
    assert flipped.outcome == "revised"
    assert _import(at_head, _fact(admin, verdict="accepted", reason=LONG, reviewer="Калинина А.", decided_at=later)).outcome == "unchanged"
    assert _counts(at_head) == {**rows, "decision_memory_decision": rows["decision_memory_decision"] + 2, "decision_memory_legacy_decision": 2}

    with Session(at_head) as session:
        detail = MemoryReader().get_case(session, first.case_id)
        provenance = session.execute(text(
            "SELECT memory_decision_id, import_batch_id, legacy_reviewer, char_length(full_reason) FROM decision_memory_legacy_decision "
            "ORDER BY imported_at")).all()
        origin = session.execute(text(
            "SELECT legacy_reviewer, import_batch_id FROM decision_memory_legacy_origin WHERE case_id = :c"), {"c": first.case_id}).one()
    assert detail is not None
    assert [d["memory_decision_id"] for d in detail.decisions] == [first.memory_decision_id, reasoned.memory_decision_id, flipped.memory_decision_id]
    assert [(d["verdict"], d["severity"], d["origin_kind"], d["author_user_uid"]) for d in detail.decisions] == [
        ("rejected", None, "imported", admin), ("rejected", None, "imported", admin), ("accepted", "critical", "imported", admin)]
    assert detail.decisions[1]["comment"] == "Причина эксперта" and detail.decisions[2]["comment"].endswith("происхождении]")
    summary = detail.summary
    assert (summary.current_decision_id, summary.current_verdict, summary.current_severity, summary.decision_count, summary.status) == (
        flipped.memory_decision_id, "accepted", "critical", 3, "active")
    assert [tuple(row) for row in provenance] == [(reasoned.memory_decision_id, "batch-2", "Кульдяев Ф. С.", None),
                                                  (flipped.memory_decision_id, "batch-3", "Калинина А.", 4001)]
    assert tuple(origin) == ("Авто-перенос из V002", "batch-1"), "the first decision's provenance is not rewritten"

    # a decision that could not become current, and another finding, are refused and write nothing
    rows = _counts(at_head)
    assert _conflict(at_head, _fact(admin)) == CONFLICT_DECISION_NOT_LATER
    assert _conflict(at_head, _fact(admin, finding_text="Совсем другое замечание", decided_at=later)) == CONFLICT_FINDING_DIFFERS
    assert _counts(at_head) == rows

    # another attribute of the same finding is kept as first written, and said
    kept = _import(at_head, _fact(admin, verdict="accepted", reason=LONG, reviewer="Калинина А.", decided_at=later, section_code="AR",
                                  recommendation_text=None, norm_refs=()))
    assert (kept.outcome, kept.attributes_differ) == ("unchanged", True)
    assert not _import(at_head, _fact(admin, verdict="accepted", reason=LONG, reviewer="Калинина А.", decided_at=later)).attributes_differ
    assert _counts(at_head) == rows


def test_a_withdrawn_case_still_takes_the_later_decision(at_head: Engine) -> None:
    admin = _admin(at_head)
    first = _import(at_head, _fact(admin))
    with at_head.begin() as connection:
        connection.execute(text(
            "INSERT INTO decision_memory_status_event (status_event_id, case_id, kind, reason_code, actor_user_uid) "
            "VALUES (:id, :c, 'withdraw', 'other', :a)"), {"id": DecisionMemoryStatusEventId.new().value, "c": first.case_id, "a": admin})
    revised = _import(at_head, _fact(admin, verdict="accepted", reason=None, decided_at=WHEN + timedelta(days=1)))
    with Session(at_head) as session:
        summary = MemoryReader().case_summary(session, first.case_id)
    assert revised.outcome == "revised" and summary is not None
    assert (summary.status, summary.current_verdict, summary.decision_count) == ("withdrawn", "accepted", 2)


def test_a_forgotten_decision_is_not_loaded_again(at_head: Engine) -> None:
    admin = _admin(at_head)
    first = _import(at_head, _fact(admin))
    with at_head.begin() as connection:
        _forget(connection, first.case_id, admin)
    rows = _counts(at_head)
    for fact in (_fact(admin), _fact(admin, verdict="accepted", reason=None, decided_at=WHEN + timedelta(days=1)),
                 _fact(admin, finding_text="Совсем другое замечание")):
        again = _import(at_head, fact)
        assert (again.outcome, again.created, again.case_id, again.memory_decision_id) == ("forgotten", False, first.case_id, None)
    assert _counts(at_head) == rows

    # shown able to fail: the key's row is what holds it. Without it the same fact is a new case, as it was before `0074`.
    with at_head.begin() as connection:
        connection.execute(text("SET LOCAL session_replication_role = replica"))
        connection.execute(text("DELETE FROM decision_memory_legacy_key WHERE case_id = :c"), {"c": first.case_id})
    reloaded = _import(at_head, _fact(admin))
    assert reloaded.created and reloaded.case_id != first.case_id


def test_the_downgrade_is_refused_over_what_it_cannot_rebuild_and_passes_otherwise(
    at_head: Engine, migrated_database: Any, foundation_command: Any,
) -> None:
    url = migrated_database.url.render_as_string(hide_password=False)
    admin = _admin(at_head)
    kept = _import(at_head, _fact(admin))
    forgotten = _import(at_head, _fact(admin, key=dataclasses.replace(KEY, item_id="F-002")))
    _import(at_head, _fact(admin, reason="Причина эксперта"))
    with at_head.begin() as connection:
        _forget(connection, forgotten.case_id, admin)

    def down() -> Any:
        return foundation_command(_alembic("downgrade", PREVIOUS), url)

    def remove(table: str, case_id: str) -> None:
        with at_head.begin() as connection:
            connection.execute(text("SET LOCAL session_replication_role = replica"))
            connection.execute(text(f"DELETE FROM {table} WHERE case_id = :c"), {"c": case_id})

    answer = down()
    output = answer.stdout + answer.stderr
    assert answer.returncode != 0 and "refusing to downgrade 0074_legacy_redecisions" in output, answer.describe()
    assert "an appended decision's provenance" in output and "the key of a forgotten case" in output
    remove("decision_memory_legacy_decision", kept.case_id)
    answer = down()
    output = answer.stdout + answer.stderr
    assert answer.returncode != 0 and "the key of a forgotten case" in output and "an appended decision's provenance" not in output
    remove("decision_memory_legacy_key", forgotten.case_id)
    done = down()
    assert done.returncode == 0, done.describe()
    with at_head.connect() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == PREVIOUS
        assert connection.execute(text(
            "SELECT count(*) FROM pg_class WHERE relname IN ('decision_memory_legacy_key', 'decision_memory_legacy_decision')")).scalar_one() == 0
    again = foundation_command(_alembic("upgrade", THIS), url)
    assert again.returncode == 0, again.describe()
    with at_head.connect() as connection:
        assert dict(connection.execute(text("SELECT case_id, key_sha256 FROM decision_memory_legacy_key")).all()) == {
            kept.case_id: legacy_key_digest(KEY)}
