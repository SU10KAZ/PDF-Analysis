"""`FORK-L9B`: ``0072_decision_memory_imported`` and ``import_legacy_case`` against real PostgreSQL.

Each rule is shown by a row that obeys next to a row that does not, with every trigger on:

* **the step changes no stored row.** A product case written at ``0071`` reads the same at ``0072``, as ``product``, and the provenance table is
  created empty with its two guards;
* **the case's kind decides its origins.** ``product`` has all six. ``legacy_import`` has no observation, finding or run, has project,
  document and version together or none, and has ``crop_state`` ``none_available``;
* **a decision without a ledger event** is only an ``imported`` one;
* **legacy content** has ``stage_id`` ``legacy`` and may lack the profile, the bundle and the recommendation; no other mode may;
* **the provenance** is content: ``UPDATE`` refused; ``DELETE`` only beside a forget of its case; nothing inserted for a forgotten case; one
  row per legacy key, a missing version counting as one value;
* **``import_legacy_case``** is idempotent on the key, refuses another finding under the same key, writes the case, content,
  provenance, decision and text, and its case is queued by the precedents backfill like any case (a later decision of the same finding is
  `FORK-L9D`'s: `test_legacy_redecisions_migration.py`);
* **the downgrade is refused while imported data exists**, and only then.

Not run on the host that wrote it (no Docker on 2026-11-27): see the task's report.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timezone
from typing import Any

import pytest
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from auditmanager.decision_memory.public import ImportedDocument, LegacyDecisionFact, LegacyKey, import_legacy_case
from auditmanager.precedents.vectors.repository import add_intents_for_new_cases
from auditmanager.shared.db.engine import create_database_engine
from auditmanager.shared.errors import DomainError, ErrorCode
from auditmanager.shared.identity import DecisionMemoryCaseId, DecisionMemoryDecisionId, DecisionMemoryStatusEventId
from tests.support.memory_seed import seed_case

THIS = "0072_decision_memory_imported"
PREVIOUS = "0071_run_restart"
REF = "owner message 2026-11-27, forget test"
SHA = "b" * 64
WHEN = datetime(2026, 9, 2, 12, 23, 7, tzinfo=timezone.utc)


def _alembic(action: str, target: str) -> list[str]:
    return [".venv/bin/python", "-m", "alembic", "--config", "db/migrations/alembic.ini", action, target]


def _sqlstate(error: DBAPIError) -> str:
    return str(getattr(error.orig, "sqlstate", "") or "")


def _refused(engine: Engine, write: Any, sqlstate: str) -> None:
    with pytest.raises(DBAPIError) as caught:
        with engine.begin() as connection:
            write(connection)
    assert _sqlstate(caught.value) == sqlstate, caught.value


def _accepted(engine: Engine, write: Any) -> None:
    with engine.connect() as connection, connection.begin() as transaction:
        try:
            write(connection)
        finally:
            transaction.rollback()


def _admin(engine: Engine) -> str:
    with engine.connect() as connection:
        return str(connection.execute(text("SELECT user_uid FROM app_user WHERE login = 'admin'")).scalar_one())


def _forget(connection: Connection, case_id: str, actor: str) -> None:
    connection.execute(text(
        "INSERT INTO decision_memory_status_event (status_event_id, case_id, kind, reason_code, actor_user_uid, owner_permission_ref, "
        "forgotten_content_sha256) VALUES (:id, :c, 'forget', 'other', :a, :ref, :digest)"),
        {"id": DecisionMemoryStatusEventId.new().value, "c": case_id, "a": actor, "ref": REF, "digest": SHA})


def _legacy_case(connection: Connection, **over: Any) -> str:
    values = {"c": DecisionMemoryCaseId.new().value, "src": "legacy_import", "o": None, "f": None, "p": None, "d": None, "v": None, "r": None,
              "crop": "none_available"}
    values.update(over)
    connection.execute(text(
        "INSERT INTO decision_memory_case (case_id, origin_source, origin_observation_id, origin_finding_uid, origin_project_uid, "
        "origin_document_uid, origin_version_uid, origin_run_id, category, section_code, data_class, crop_state, capture_version, "
        "content_sha256) VALUES (:c, :src, :o, :f, :p, :d, :v, :r, 'documentation', 'AR', 'real', :crop, 'dm-legacy/1', :sha)"),
        {**values, "sha": SHA})
    return str(values["c"])


def _legacy_content(connection: Connection, case_id: str, **over: Any) -> None:
    values = {"stage": "legacy", "profile": None, "bundle": None, "rec": None, "mode": "legacy"}
    values.update(over)
    connection.execute(text(
        "INSERT INTO decision_memory_content (case_id, revision, finding_text, recommendation_text, stage_id, analysis_profile_id, "
        "prompt_bundle_id, provider_mode) VALUES (:c, 1, 'finding', :rec, :stage, :profile, :bundle, :mode)"), {"c": case_id, **values})


def _origin(connection: Connection, case_id: str, *, version: str | None = "v001", item: str = "F-001") -> None:
    connection.execute(text(
        "INSERT INTO decision_memory_legacy_origin (case_id, source_system, legacy_object_id, legacy_document_code, legacy_version_id, "
        "legacy_item_id, import_batch_id, text_source) VALUES (:c, 'pdf-proverka', '73a0e59a', 'MZ', :v, :i, 'batch-1', 'log')"),
        {"c": case_id, "v": version, "i": item})


def _decision(connection: Connection, case_id: str, *, source: str | None, origin: str) -> None:
    connection.execute(text(
        "INSERT INTO decision_memory_decision (memory_decision_id, case_id, source_decision_id, event_type, verdict, origin_kind, decided_at) "
        "VALUES (:m, :c, :s, 'reject', 'rejected', :o, clock_timestamp())"),
        {"m": DecisionMemoryDecisionId.new().value, "c": case_id, "s": source, "o": origin})


def _fact(admin: str, **over: Any) -> LegacyDecisionFact:
    values: dict[str, Any] = {
        "key": LegacyKey(object_id="73a0e59a", document_code="13АВ-РД-МЗ", version_id="v001", item_id="F-001"),
        "import_batch_id": "batch-1", "category": "normative_refs", "section_code": "EOM",
        "finding_text": "Ссылка на несуществующий ГОСТ", "recommendation_text": None, "legacy_severity": "КРИТИЧЕСКОЕ",
        "verdict": "rejected", "reason": "ГОСТ существует.", "reviewer": "Кулик А.С.", "decided_at": WHEN, "text_source": "log",
        "author_user_uid": admin, "norm_refs": ("ПУЭ-7 п.1.7.101",), "page": "8",
    }
    values.update(over)
    return LegacyDecisionFact(**values)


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


def test_the_step_keeps_every_existing_case_as_a_product_case(at_previous: tuple[Engine, str], foundation_command: Any) -> None:
    engine, url = at_previous
    with engine.begin() as connection:
        case = seed_case(connection)["case_id"]
        before = connection.execute(text("SELECT * FROM decision_memory_case WHERE case_id = :c"), {"c": case}).mappings().one()
        content_before = connection.execute(text("SELECT * FROM decision_memory_content WHERE case_id = :c"), {"c": case}).mappings().one()
    done = foundation_command(_alembic("upgrade", THIS), url)
    assert done.returncode == 0, done.describe()
    with engine.connect() as connection:
        after = connection.execute(text("SELECT * FROM decision_memory_case WHERE case_id = :c"), {"c": case}).mappings().one()
        content_after = connection.execute(text("SELECT * FROM decision_memory_content WHERE case_id = :c"), {"c": case}).mappings().one()
        assert connection.execute(text("SELECT count(*) FROM decision_memory_legacy_origin")).scalar_one() == 0
        triggers = {row[0] for row in connection.execute(text(
            "SELECT t.tgname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid WHERE NOT t.tgisinternal "
            "AND c.relname = 'decision_memory_legacy_origin'"))}
    assert {key: after[key] for key in before} == dict(before) and after["origin_source"] == "product"
    assert dict(content_after) == dict(content_before)
    assert triggers == {"trg_decision_memory_legacy_origin_forget_guard", "trg_decision_memory_legacy_origin_forgotten_insert"}


def test_the_kind_of_a_case_decides_its_origins(at_head: Engine) -> None:
    obs, fnd, run = "fobs_01ARZ3NDEKTSV4RRFFQ69G5FAV", "fnd_01ARZ3NDEKTSV4RRFFQ69G5FAV", "run_01ARZ3NDEKTSV4RRFFQ69G5FAV"
    prj, doc, ver = "prj_01ARZ3NDEKTSV4RRFFQ69G5FAV", "doc_01ARZ3NDEKTSV4RRFFQ69G5FAV", "ver_01ARZ3NDEKTSV4RRFFQ69G5FAV"
    _accepted(at_head, lambda c: _legacy_case(c))
    _accepted(at_head, lambda c: _legacy_case(c, p=prj, d=doc, v=ver))
    for over in ({"o": obs}, {"f": fnd}, {"r": run}, {"p": prj}, {"p": prj, "d": doc}, {"crop": "referenced"}, {"src": "other"},
                 {"src": "product"}):
        _refused(at_head, lambda c, over=over: _legacy_case(c, **over), "23514")


def test_a_decision_without_a_ledger_event_is_only_an_imported_one(at_head: Engine) -> None:
    with at_head.begin() as connection:
        case = _legacy_case(connection)
    _accepted(at_head, lambda c: _decision(c, case, source=None, origin="imported"))
    for origin in ("direct", "carried"):
        _refused(at_head, lambda c, origin=origin: _decision(c, case, source=None, origin=origin), "23514")


def test_legacy_content_and_only_legacy_content_may_lack_the_profile_the_bundle_and_the_recommendation(at_head: Engine) -> None:
    with at_head.begin() as connection:
        case = _legacy_case(connection)
    _accepted(at_head, lambda c: _legacy_content(c, case))
    _refused(at_head, lambda c: _legacy_content(c, case, stage="text_analysis"), "23514")
    _refused(at_head, lambda c: _legacy_content(c, case, mode="recorded"), "23514")
    _refused(at_head, lambda c: _legacy_content(c, case, mode="imagined"), "23514")


def test_the_provenance_is_content_of_its_case(at_head: Engine) -> None:
    admin = _admin(at_head)
    with at_head.begin() as connection:
        case = _legacy_case(connection)
        _legacy_content(connection, case)
        _origin(connection, case, version=None)
        other = _legacy_case(connection)
    # one row per key, NULLs not distinct
    _refused(at_head, lambda c: _origin(c, other, version=None), "23505")
    _accepted(at_head, lambda c: _origin(c, other, version=None, item="F-002"))
    # never updated, deleted only beside a forget
    _refused(at_head, lambda c: c.execute(text("UPDATE decision_memory_legacy_origin SET legacy_reviewer = 'x' WHERE case_id = :c"), {"c": case}),
             "AM003")
    _refused(at_head, lambda c: c.execute(text("DELETE FROM decision_memory_legacy_origin WHERE case_id = :c"), {"c": case}), "AM003")

    def forget(connection: Connection) -> None:
        _forget(connection, case, admin)
        connection.execute(text("DELETE FROM decision_memory_legacy_origin WHERE case_id = :c"), {"c": case})

    with at_head.begin() as connection:
        forget(connection)
    # nothing is added to a forgotten case
    _refused(at_head, lambda c: _origin(c, case, item="F-003"), "AM003")


def test_import_legacy_case_is_idempotent_refuses_a_conflict_and_is_queued_by_the_backfill(at_head: Engine) -> None:
    admin = _admin(at_head)
    with Session(at_head) as session, session.begin():
        first = import_legacy_case(session, _fact(admin))
    assert first.created
    with Session(at_head) as session, session.begin():
        again = import_legacy_case(session, _fact(admin, import_batch_id="batch-2"))
    assert not again.created and again.case_id == first.case_id
    # another finding under the key is a conflict, never an overwrite (a later decision of the same finding is `FORK-L9D`'s, and its own test's)
    with Session(at_head) as session, session.begin():
        with pytest.raises(DomainError) as caught:
            import_legacy_case(session, _fact(admin, finding_text="Совсем другое замечание"))
    assert caught.value.code == ErrorCode.CONFLICT and caught.value.detail_fields["conflict_reason"] == "legacy_finding_differs"
    with at_head.connect() as connection:
        row = connection.execute(text(
            "SELECT k.origin_source, k.origin_run_id, k.origin_project_uid, k.data_class, k.crop_state, c.provider_mode, c.stage_id, "
            "c.recommendation_text, c.proposed_severity, o.legacy_reviewer, o.legacy_norm_refs, d.origin_kind, d.source_decision_id, "
            "d.author_user_uid, d.severity, t.comment FROM decision_memory_case k "
            "JOIN decision_memory_content c ON c.case_id = k.case_id JOIN decision_memory_legacy_origin o ON o.case_id = k.case_id "
            "JOIN decision_memory_decision d ON d.case_id = k.case_id JOIN decision_memory_decision_text t ON t.memory_decision_id = d.memory_decision_id "
            "WHERE k.case_id = :c"), {"c": first.case_id}).mappings().one()
    assert dict(row) == {
        "origin_source": "legacy_import", "origin_run_id": None, "origin_project_uid": None, "data_class": "real",
        "crop_state": "none_available", "provider_mode": "legacy", "stage_id": "legacy", "recommendation_text": None,
        "proposed_severity": "critical", "legacy_reviewer": "Кулик А.С.", "legacy_norm_refs": ["ПУЭ-7 п.1.7.101"], "origin_kind": "imported",
        "source_decision_id": None, "author_user_uid": admin, "severity": None, "comment": "ГОСТ существует.",
    }
    # the precedents backfill queues an imported case like any other: its view is built from an empty recommendation
    with Session(at_head) as session, session.begin():
        assert add_intents_for_new_cases(session) >= 1
        queued = session.execute(text("SELECT count(*) FROM decision_memory_embedding_intent WHERE case_id = :c"),
                                 {"c": first.case_id}).scalar_one()
    assert queued == 1


def test_an_imported_case_may_name_its_imported_document(at_head: Engine) -> None:
    admin = _admin(at_head)
    document = ImportedDocument(project_uid="prj_01ARZ3NDEKTSV4RRFFQ69G5FAV", document_uid="doc_01ARZ3NDEKTSV4RRFFQ69G5FAV",
                                version_uid="ver_01ARZ3NDEKTSV4RRFFQ69G5FAV")
    with Session(at_head) as session, session.begin():
        result = import_legacy_case(session, _fact(admin, document=document, verdict="accepted"))
        row = session.execute(text(
            "SELECT k.origin_project_uid, k.origin_document_uid, k.origin_version_uid, d.severity FROM decision_memory_case k "
            "JOIN decision_memory_decision d ON d.case_id = k.case_id WHERE k.case_id = :c"), {"c": result.case_id}).one()
    assert tuple(row) == (document.project_uid, document.document_uid, document.version_uid, "critical")


def test_the_downgrade_is_refused_while_imported_data_exists(at_head: Engine, migrated_database: Any, foundation_command: Any) -> None:
    url = migrated_database.url.render_as_string(hide_password=False)
    admin = _admin(at_head)
    with Session(at_head) as session, session.begin():
        case_id = import_legacy_case(session, _fact(admin)).case_id
    answer = foundation_command(_alembic("downgrade", PREVIOUS), url)
    output = answer.stdout + answer.stderr
    assert answer.returncode != 0 and "refusing to downgrade 0072_decision_memory_imported" in output, answer.describe()
    with at_head.begin() as connection:
        connection.execute(text("SET LOCAL session_replication_role = replica"))
        # `0074_legacy_redecisions` keeps the key's digest beside the case; the way down to `0071` passes it
        for table in ("decision_memory_decision_text", "decision_memory_decision", "decision_memory_legacy_origin", "decision_memory_legacy_key",
                      "decision_memory_content", "decision_memory_case"):
            column = "memory_decision_id IN (SELECT memory_decision_id FROM decision_memory_decision WHERE case_id = :c)" \
                if table == "decision_memory_decision_text" else "case_id = :c"
            connection.execute(text(f"DELETE FROM {table} WHERE {column}"), {"c": case_id})
    done = foundation_command(_alembic("downgrade", PREVIOUS), url)
    assert done.returncode == 0, done.describe()
    with at_head.connect() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == PREVIOUS
        assert connection.execute(text("SELECT count(*) FROM pg_class WHERE relname = 'decision_memory_legacy_origin'")).scalar_one() == 0
    again = foundation_command(_alembic("upgrade", THIS), url)
    assert again.returncode == 0, again.describe()
