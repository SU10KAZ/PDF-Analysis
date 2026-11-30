"""0074 -- an imported case takes a later decision, and its legacy key outlives a forget (`FORK-L9D-LEGACY-REDECISIONS`, `ADR-0027` addendum
2026-11-30, owner rulings `R-159v`, `R-159w`).

Revision ID: 0074_legacy_redecisions
Revises: 0073_ird_section

PDF-proverka is still in use while its objects are loaded, so a repeat pass of the loader meets decisions the old system changed after their
load. Revision ``0072`` let an imported case hold exactly what its first import wrote. This revision adds what the repeat pass needs, and
changes no existing row.

What this revision adds
-----------------------
``decision_memory_legacy_key``
    The legacy key of an imported case as a SHA-256, one row per case, **append-only** (``am_immutable_row``). ``0072`` kept the key only in
    ``decision_memory_legacy_origin``, which is case content and is removed by a forget; the next pass then found no key and loaded the forgotten
    decision again as a new case. The digest names no document and no person, so it stays with the tombstone, and a forgotten decision is not
    loaded again. The digest is over ``source|<len>:<object>|<len>:<document code>|<len>:<version> or -|<len>:<item>``, lengths in characters;
    ``decision_memory.legacy_import.legacy_key_digest`` computes the same value and a test holds the two together.
    Every existing provenance row is given its key here. A case forgotten before this revision has no provenance row and so gets no key.
``decision_memory_legacy_decision``
    The provenance of a decision **appended** to an imported case: the import batch, the expert's name as the old system wrote it (`R-159d`)
    and the whole reason when it exceeds the 4,000 characters of ``decision_memory_decision_text``. The first decision of a case keeps its
    provenance in ``decision_memory_legacy_origin``, as before. It is case content (KEEP): it takes the forget guard of ``0061`` and the guard
    on ``INSERT`` of ``0064``, so a forget of the case removes it and nothing is added to a forgotten case.

Nothing is rewritten: a later decision is a new row of ``decision_memory_decision`` (``origin_kind = 'imported'``), which the read model of
``0061`` already shows as the current one. Grants follow ``R-156n`` (``apply-grants.sh`` and the default privileges).

Downgrade
---------
Refused while an appended decision's provenance exists, or while a key names a case that has no provenance row (the tombstone of a forgotten
case): neither can be rebuilt. Otherwise both tables are dropped; the keys of the remaining cases are derivable from their provenance.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

revision: str = "0074_legacy_redecisions"
down_revision: str | None = "0073_ird_section"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ULID = "[0-9A-HJKMNP-TV-Z]{26}"

#: The canonical form of a legacy key, hashed. ``decision_memory.legacy_import.legacy_key_digest`` is its Python twin.
KEY_DIGEST_SQL = (
    "encode(sha256(convert_to("
    "source_system || '|' || char_length(legacy_object_id) || ':' || legacy_object_id"
    " || '|' || char_length(legacy_document_code) || ':' || legacy_document_code"
    " || '|' || CASE WHEN legacy_version_id IS NULL THEN '-' ELSE char_length(legacy_version_id) || ':' || legacy_version_id END"
    " || '|' || char_length(legacy_item_id) || ':' || legacy_item_id, 'UTF8')), 'hex')"
)


def _id(column: str, prefix: str, table: str) -> str:
    """A column with its identity-format CHECK, named ``ck_<table>_<column>_format``."""
    return f"{column} text NOT NULL CONSTRAINT ck_{table}_{column}_format CHECK ({column} ~ '^{prefix}_{ULID}$')"


def upgrade() -> None:
    # --- the legacy key, kept beside the tombstone ---------------------------------------------------
    op.execute(f"""
        CREATE TABLE decision_memory_legacy_key (
            key_sha256 text PRIMARY KEY
                CONSTRAINT ck_decision_memory_legacy_key_key_sha256_format CHECK (key_sha256 ~ '^[0-9a-f]{{64}}$'),
            {_id("case_id", "dmc", "decision_memory_legacy_key")}
                CONSTRAINT uq_decision_memory_legacy_key_case UNIQUE
                CONSTRAINT fk_decision_memory_legacy_key_case
                    REFERENCES decision_memory_case (case_id) ON DELETE RESTRICT,
            created_at timestamptz NOT NULL DEFAULT clock_timestamp()
        )
    """)
    op.execute(f"""
        INSERT INTO decision_memory_legacy_key (key_sha256, case_id)
        SELECT {KEY_DIGEST_SQL}, case_id FROM decision_memory_legacy_origin
    """)
    op.execute(
        "CREATE TRIGGER trg_decision_memory_legacy_key_immutable BEFORE UPDATE OR DELETE ON decision_memory_legacy_key "
        "FOR EACH ROW EXECUTE FUNCTION am_immutable_row()"
    )
    op.execute(
        "COMMENT ON TABLE decision_memory_legacy_key IS "
        "'ADR-0027 addendum 2026-11-30 (FORK-L9D): the SHA-256 of the legacy key of an imported case, the importer''s idempotency key. "
        "Append-only and not case content: it names no document and no person, so it outlives a forget of its case and a forgotten "
        "decision is not loaded again.';"
    )

    # --- the provenance of a decision appended to an imported case ------------------------------------
    op.execute(f"""
        CREATE TABLE decision_memory_legacy_decision (
            memory_decision_id text PRIMARY KEY
                CONSTRAINT ck_decision_memory_legacy_decision_memory_decision_id_format CHECK (memory_decision_id ~ '^dmd_{ULID}$')
                CONSTRAINT fk_decision_memory_legacy_decision_decision
                    REFERENCES decision_memory_decision (memory_decision_id) ON DELETE RESTRICT,
            {_id("case_id", "dmc", "decision_memory_legacy_decision")}
                CONSTRAINT fk_decision_memory_legacy_decision_case
                    REFERENCES decision_memory_case (case_id) ON DELETE RESTRICT,
            import_batch_id text NOT NULL
                CONSTRAINT ck_decision_memory_legacy_decision_import_batch_id CHECK (char_length(import_batch_id) BETWEEN 1 AND 64),
            legacy_reviewer text NULL
                CONSTRAINT ck_decision_memory_legacy_decision_legacy_reviewer
                    CHECK (legacy_reviewer IS NULL OR char_length(legacy_reviewer) BETWEEN 1 AND 256),
            full_reason text NULL
                CONSTRAINT ck_decision_memory_legacy_decision_full_reason CHECK (full_reason IS NULL OR char_length(full_reason) > 4000),
            imported_at timestamptz NOT NULL DEFAULT clock_timestamp()
        )
    """)
    op.execute("CREATE INDEX ix_decision_memory_legacy_decision_case ON decision_memory_legacy_decision (case_id)")
    op.execute("CREATE INDEX ix_decision_memory_legacy_decision_batch ON decision_memory_legacy_decision (import_batch_id)")
    op.execute(
        "CREATE TRIGGER trg_decision_memory_legacy_decision_forget_guard BEFORE UPDATE OR DELETE ON decision_memory_legacy_decision "
        "FOR EACH ROW EXECUTE FUNCTION am_guard_decision_memory_forget()"
    )
    op.execute(
        "CREATE TRIGGER trg_decision_memory_legacy_decision_forgotten_insert BEFORE INSERT ON decision_memory_legacy_decision "
        "FOR EACH ROW EXECUTE FUNCTION am_guard_decision_memory_forgotten_insert()"
    )
    op.execute(
        "COMMENT ON TABLE decision_memory_legacy_decision IS "
        "'ADR-0027 addendum 2026-11-30 (FORK-L9D): the provenance of a decision appended to an imported case when PDF-proverka changed its "
        "decision after the load (R-159v). Case content (KEEP): removed only by a forget of its case. The first decision of a case keeps "
        "its provenance in decision_memory_legacy_origin.';"
    )


def downgrade() -> None:
    bind = op.get_bind()
    retained: list[str] = []
    checks = {
        "an appended decision's provenance": "SELECT EXISTS (SELECT 1 FROM decision_memory_legacy_decision)",
        "the key of a forgotten case": (
            "SELECT EXISTS (SELECT 1 FROM decision_memory_legacy_key y WHERE NOT EXISTS "
            "(SELECT 1 FROM decision_memory_legacy_origin o WHERE o.case_id = y.case_id))"
        ),
    }
    for name, query in checks.items():
        if bind.execute(text(query)).scalar_one():
            retained.append(name)
    if retained:
        raise RuntimeError(
            "refusing to downgrade 0074_legacy_redecisions while the memory holds what it cannot rebuild "
            f"({', '.join(retained)}); restore a database backup instead (ADR-0027)"
        )
    op.execute("DROP TABLE decision_memory_legacy_decision")
    op.execute("DROP TABLE decision_memory_legacy_key")
