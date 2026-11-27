"""`FORK-L9A-IRD-SECTION`: ``0073_ird_section`` against real PostgreSQL (owner ruling `R-159e`).

* At head a document, a version classification and a classification correction may name ``IRD``. Anything
  outside the sixteen is still refused by the same CHECKs.
* The step changes nothing that already exists: a fifteen-section classification written before it
  reads back unchanged.
* The downgrade is refused while anything names ``IRD``. Without such a row it restores the fifteen-code
  CHECKs, and ``IRD`` is refused again.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import DBAPIError

from auditmanager.shared.db.engine import create_database_engine
from auditmanager.access.public import UserUid
from auditmanager.shared.identity import DocumentUid, ProjectUid, VersionUid

THIS = "0073_ird_section"
PREVIOUS = "0072_decision_memory_imported"
CHECK_VIOLATION = "23514"


def _alembic(action: str, target: str) -> list[str]:
    return [".venv/bin/python", "-m", "alembic", "--config", "db/migrations/alembic.ini", action, target]


def _user(connection: Connection) -> str:
    user = str(UserUid.new())
    connection.execute(text(
        "INSERT INTO app_user (user_uid, login, password_algorithm, password_iterations, password_salt, password_hash) "
        "VALUES (:u, :login, 'pbkdf2_sha256', 100000, :salt, :hash)"),
        {"u": user, "login": user.lower(), "salt": "0" * 32, "hash": "0" * 64})
    return user


def _seed(connection: Connection, *, document_section: str | None, classified: str | None) -> dict[str, str]:
    """One project, one document (with ``section``) and one version (classified, when asked)."""
    ids = {"project": str(ProjectUid.new()), "document": str(DocumentUid.new()), "version": str(VersionUid.new())}
    ids["user"] = _user(connection)
    connection.execute(text("INSERT INTO project (project_uid, name) VALUES (:p, 'ИРД')"), {"p": ids["project"]})
    connection.execute(text(
        "INSERT INTO document (document_uid, project_uid, display_title, section) VALUES (:d, :p, 'ГПЗУ', :s)"),
        {"d": ids["document"], "p": ids["project"], "s": document_section})
    connection.execute(text(
        "INSERT INTO document_version (version_uid, document_uid, version_ordinal, media_type, byte_size, sha256, page_count) "
        "VALUES (:v, :d, 1, 'application/pdf', 1024, :sha, 1)"),
        {"v": ids["version"], "d": ids["document"], "sha": "c" * 64})
    if classified is not None:
        connection.execute(text(
            "INSERT INTO document_version_classification (version_uid, project_stage, section_code, confirmed_by_user_uid) "
            "VALUES (:v, 'R', :s, :u)"),
            {"v": ids["version"], "s": classified, "u": ids["user"]})
    return ids


def _refused(engine: Engine, **seed: Any) -> None:
    with pytest.raises(DBAPIError) as caught:
        with engine.begin() as connection:
            _seed(connection, **seed)
    assert str(getattr(caught.value.orig, "sqlstate", "")) == CHECK_VIOLATION, caught.value


@pytest.fixture
def at_head(migrated_database: Any) -> Iterator[tuple[Engine, str]]:
    engine = create_database_engine(migrated_database)
    try:
        yield engine, migrated_database.url.render_as_string(hide_password=False)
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


def test_at_head_a_document_a_classification_and_a_correction_may_name_ird(at_head: tuple[Engine, str]) -> None:
    engine, _ = at_head
    with engine.connect() as connection, connection.begin() as transaction:
        ids = _seed(connection, document_section="IRD", classified="IRD")
        connection.execute(text(
            "INSERT INTO document_version_classification_correction (version_uid, revision, project_stage, section_code, "
            "corrected_by_user_uid, reason) VALUES (:v, 2, 'P', 'IRD', :u, 'исходно-разрешительная документация')"),
            {"v": ids["version"], "u": ids["user"]})
        transaction.rollback()
    _refused(engine, document_section="XX", classified=None)
    _refused(engine, document_section=None, classified="XX")


def test_the_step_keeps_an_existing_classification(at_previous: tuple[Engine, str], foundation_command: Any) -> None:
    engine, url = at_previous
    with engine.begin() as connection:
        ids = _seed(connection, document_section="AR", classified="KJ")
    _refused(engine, document_section="IRD", classified=None)
    done = foundation_command(_alembic("upgrade", THIS), url)
    assert done.returncode == 0, done.describe()
    with engine.connect() as connection:
        row = connection.execute(text(
            "SELECT d.section, c.section_code FROM document d JOIN document_version v ON v.document_uid = d.document_uid "
            "JOIN document_version_classification c ON c.version_uid = v.version_uid WHERE d.document_uid = :d"),
            {"d": ids["document"]}).one()
    assert tuple(row) == ("AR", "KJ")


def test_the_downgrade_is_refused_while_ird_is_in_use_and_restores_the_fifteen_without(
    at_head: tuple[Engine, str], foundation_command: Any,
) -> None:
    engine, url = at_head
    with engine.begin() as connection:
        ids = _seed(connection, document_section=None, classified="IRD")
    answer = foundation_command(_alembic("downgrade", PREVIOUS), url)
    output = answer.stdout + answer.stderr
    assert answer.returncode != 0 and "refusing to downgrade 0073_ird_section" in output, answer.describe()
    assert "a version classification" in output
    with engine.begin() as connection:
        # The classification is immutable by design; the test removes its own row with the triggers held off.
        connection.execute(text("SET LOCAL session_replication_role = replica"))
        connection.execute(text("DELETE FROM document_version_classification WHERE version_uid = :v"), {"v": ids["version"]})
    done = foundation_command(_alembic("downgrade", PREVIOUS), url)
    assert done.returncode == 0, done.describe()
    _refused(engine, document_section="IRD", classified=None)
    _refused(engine, document_section=None, classified="IRD")
    again = foundation_command(_alembic("upgrade", THIS), url)
    assert again.returncode == 0, again.describe()
