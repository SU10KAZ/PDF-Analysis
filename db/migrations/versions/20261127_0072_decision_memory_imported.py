"""0072 -- imported cases in the decision memory: PDF-proverka's expert decisions (`FORK-L9B-MEMORY-IMPORTED-CASES`, `ADR-0027` addendum
2026-11-27, owner rulings `R-159a`..`R-159l`; contract 1.61.0).

Revision ID: 0072_decision_memory_imported
Revises: 0071_run_restart

A case of ``0059`` is the copy of a product decision: it names the reviewed observation, its finding, project, document, version and run,
and its decision names the ledger event it copies. An expert decision of the old system has none of these -- no run or finding of this
product ever existed for it, and about 15,400 of them have no document either -- and fabricating them is forbidden (`AGENTS.md` section 4).
This revision lets such a decision in as a case of its own kind, and changes no existing row.

What this revision adds
-----------------------
``decision_memory_case.origin_source``
    ``product`` (every existing row, the default) or ``legacy_import``. The six origins become NULL-able, and
    ``ck_decision_memory_case_origin_for_source`` holds what each kind has. A ``product`` case has all six, as before. A ``legacy_import``
    case has no observation, finding or run, has a project, document and version together or none of them, and has ``crop_state``
    ``none_available``.
``decision_memory_legacy_origin``
    The provenance of an imported case, one row per case:
    - the source system (``pdf-proverka``) and the legacy key (object id, document code, version id, item id), unique together with NULLs
      not distinct; it is the importer's idempotency key;
    - the import batch;
    - the expert's name as the old system wrote it (`R-159d`: the decision is authored by the service account, the name is kept here);
    - the norm references as bare strings and the page as written;
    - where the finding text came from (``log``/``latest``, `R-159i`);
    - the whole reason when it exceeds the 4,000 characters of ``decision_memory_decision_text``.
    It is case content (KEEP), so it takes the forget guard of ``0061`` and the guard on ``INSERT`` of ``0064``: a forget of the case
    removes it, and nothing is added to a forgotten case.
``decision_memory_decision.source_decision_id``
    NULL-able, and only for ``origin_kind = 'imported'`` (``ck_decision_memory_decision_source_for_origin``): an imported legacy decision
    copies no ledger event. Its ``UNIQUE`` still holds for every non-NULL value.
``decision_memory_content.provider_mode``
    ``+= 'legacy'``. ``analysis_profile_id``, ``prompt_bundle_id`` and ``recommendation_text`` become NULL-able, and
    ``ck_decision_memory_content_legacy`` holds them NOT NULL for every other mode and ``stage_id = 'legacy'`` for the legacy mode.

Existing rows: the new column takes its constant default without a rewrite and without firing a row trigger, and every relaxed column
keeps its format and length check (a check passes a NULL). Grants follow ``R-156n`` (``apply-grants.sh`` and the default privileges).

Downgrade
---------
Refused while any imported case, provenance row, legacy content or decision without a ledger event exists: a populated memory is restored
from a backup, never narrowed silently (`ADR-0027`).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

revision: str = "0072_decision_memory_imported"
down_revision: str | None = "0071_run_restart"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ULID = "[0-9A-HJKMNP-TV-Z]{26}"

_ORIGINS = (
    "origin_observation_id", "origin_finding_uid", "origin_project_uid", "origin_document_uid", "origin_version_uid", "origin_run_id",
)
_CONTENT_RELAXED = ("analysis_profile_id", "prompt_bundle_id", "recommendation_text")


def _id(column: str, prefix: str, table: str, *, nullable: bool = False) -> str:
    """A column with its identity-format CHECK, named ``ck_<table>_<column>_format``."""
    check = f"{column} IS NULL OR {column} ~ '^{prefix}_{ULID}$'" if nullable else f"{column} ~ '^{prefix}_{ULID}$'"
    return (
        f"{column} text {'NULL' if nullable else 'NOT NULL'} "
        f"CONSTRAINT ck_{table}_{column}_format CHECK ({check})"
    )


def upgrade() -> None:
    # --- the case: where it came from -----------------------------------------------------------------
    op.execute("""
        ALTER TABLE decision_memory_case
            ADD COLUMN origin_source text NOT NULL DEFAULT 'product'
                CONSTRAINT ck_decision_memory_case_origin_source CHECK (origin_source IN ('product', 'legacy_import'))
    """)
    for column in _ORIGINS:
        op.execute(f"ALTER TABLE decision_memory_case ALTER COLUMN {column} DROP NOT NULL")
    op.execute("""
        ALTER TABLE decision_memory_case ADD CONSTRAINT ck_decision_memory_case_origin_for_source CHECK (
            (origin_source = 'product'
                AND origin_observation_id IS NOT NULL AND origin_finding_uid IS NOT NULL AND origin_project_uid IS NOT NULL
                AND origin_document_uid IS NOT NULL AND origin_version_uid IS NOT NULL AND origin_run_id IS NOT NULL)
            OR (origin_source = 'legacy_import'
                AND origin_observation_id IS NULL AND origin_finding_uid IS NULL AND origin_run_id IS NULL
                AND (origin_project_uid IS NULL) = (origin_document_uid IS NULL)
                AND (origin_document_uid IS NULL) = (origin_version_uid IS NULL)
                AND crop_state = 'none_available')
        )
    """)

    # --- the decision: a legacy decision copies no ledger event -----------------------------------------
    op.execute("ALTER TABLE decision_memory_decision ALTER COLUMN source_decision_id DROP NOT NULL")
    op.execute("""
        ALTER TABLE decision_memory_decision ADD CONSTRAINT ck_decision_memory_decision_source_for_origin
            CHECK (source_decision_id IS NOT NULL OR origin_kind = 'imported')
    """)

    # --- the content: the legacy provider mode ----------------------------------------------------------
    op.execute("ALTER TABLE decision_memory_content DROP CONSTRAINT ck_decision_memory_content_provider_mode")
    op.execute("""
        ALTER TABLE decision_memory_content ADD CONSTRAINT ck_decision_memory_content_provider_mode
            CHECK (provider_mode IN ('live', 'recorded', 'legacy'))
    """)
    for column in _CONTENT_RELAXED:
        op.execute(f"ALTER TABLE decision_memory_content ALTER COLUMN {column} DROP NOT NULL")
    op.execute("""
        ALTER TABLE decision_memory_content ADD CONSTRAINT ck_decision_memory_content_legacy CHECK (
            (provider_mode = 'legacy' AND stage_id = 'legacy')
            OR (provider_mode <> 'legacy'
                AND analysis_profile_id IS NOT NULL AND prompt_bundle_id IS NOT NULL AND recommendation_text IS NOT NULL)
        )
    """)

    # --- the provenance of an imported case ------------------------------------------------------------
    op.execute(f"""
        CREATE TABLE decision_memory_legacy_origin (
            {_id("case_id", "dmc", "decision_memory_legacy_origin")} PRIMARY KEY
                CONSTRAINT fk_decision_memory_legacy_origin_case
                    REFERENCES decision_memory_case (case_id) ON DELETE RESTRICT,
            source_system text NOT NULL
                CONSTRAINT ck_decision_memory_legacy_origin_source_system CHECK (source_system = 'pdf-proverka'),
            legacy_object_id text NOT NULL
                CONSTRAINT ck_decision_memory_legacy_origin_legacy_object_id CHECK (char_length(legacy_object_id) BETWEEN 1 AND 128),
            legacy_document_code text NOT NULL
                CONSTRAINT ck_decision_memory_legacy_origin_legacy_document_code
                    CHECK (char_length(legacy_document_code) BETWEEN 1 AND 256),
            legacy_version_id text NULL
                CONSTRAINT ck_decision_memory_legacy_origin_legacy_version_id
                    CHECK (legacy_version_id IS NULL OR char_length(legacy_version_id) BETWEEN 1 AND 32),
            legacy_item_id text NOT NULL
                CONSTRAINT ck_decision_memory_legacy_origin_legacy_item_id CHECK (char_length(legacy_item_id) BETWEEN 1 AND 64),
            import_batch_id text NOT NULL
                CONSTRAINT ck_decision_memory_legacy_origin_import_batch_id CHECK (char_length(import_batch_id) BETWEEN 1 AND 64),
            legacy_reviewer text NULL
                CONSTRAINT ck_decision_memory_legacy_origin_legacy_reviewer
                    CHECK (legacy_reviewer IS NULL OR char_length(legacy_reviewer) BETWEEN 1 AND 256),
            legacy_norm_refs text[] NOT NULL DEFAULT '{{}}',
            legacy_page text NULL
                CONSTRAINT ck_decision_memory_legacy_origin_legacy_page
                    CHECK (legacy_page IS NULL OR char_length(legacy_page) BETWEEN 1 AND 256),
            text_source text NOT NULL
                CONSTRAINT ck_decision_memory_legacy_origin_text_source CHECK (text_source IN ('log', 'latest')),
            full_reason text NULL
                CONSTRAINT ck_decision_memory_legacy_origin_full_reason CHECK (full_reason IS NULL OR char_length(full_reason) > 4000),
            imported_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            CONSTRAINT uq_decision_memory_legacy_origin_key UNIQUE NULLS NOT DISTINCT
                (source_system, legacy_object_id, legacy_document_code, legacy_version_id, legacy_item_id)
        )
    """)
    op.execute("CREATE INDEX ix_decision_memory_legacy_origin_batch ON decision_memory_legacy_origin (import_batch_id)")
    op.execute(
        "CREATE TRIGGER trg_decision_memory_legacy_origin_forget_guard BEFORE UPDATE OR DELETE ON decision_memory_legacy_origin "
        "FOR EACH ROW EXECUTE FUNCTION am_guard_decision_memory_forget()"
    )
    op.execute(
        "CREATE TRIGGER trg_decision_memory_legacy_origin_forgotten_insert BEFORE INSERT ON decision_memory_legacy_origin "
        "FOR EACH ROW EXECUTE FUNCTION am_guard_decision_memory_forgotten_insert()"
    )
    op.execute(
        "COMMENT ON TABLE decision_memory_legacy_origin IS "
        "'ADR-0027 addendum 2026-11-27: the provenance of a case imported from PDF-proverka (R-159a..l). Case content (KEEP): removed only "
        "by a forget of its case. The legacy key is the importer''s idempotency key; legacy_reviewer is the expert''s name as the old "
        "system wrote it (R-159d).';"
    )
    op.execute(
        "COMMENT ON COLUMN decision_memory_case.origin_source IS "
        "'product: the copy of a product decision, with all six origins. legacy_import: a decision of PDF-proverka (ADR-0027 addendum "
        "2026-11-27), with no observation, finding or run; its provenance is decision_memory_legacy_origin.';"
    )


def downgrade() -> None:
    bind = op.get_bind()
    retained: list[str] = []
    checks = {
        "an imported case": "SELECT EXISTS (SELECT 1 FROM decision_memory_case WHERE origin_source <> 'product')",
        "a provenance row": "SELECT EXISTS (SELECT 1 FROM decision_memory_legacy_origin)",
        "legacy content": "SELECT EXISTS (SELECT 1 FROM decision_memory_content WHERE provider_mode = 'legacy')",
        "a decision without a ledger event": "SELECT EXISTS (SELECT 1 FROM decision_memory_decision WHERE source_decision_id IS NULL)",
    }
    for name, query in checks.items():
        if bind.execute(text(query)).scalar_one():
            retained.append(name)
    if retained:
        raise RuntimeError(
            "refusing to downgrade 0072_decision_memory_imported while the memory holds imported data "
            f"({', '.join(retained)}); restore a database backup instead (ADR-0027)"
        )

    op.execute("DROP TABLE decision_memory_legacy_origin")
    op.execute("ALTER TABLE decision_memory_content DROP CONSTRAINT ck_decision_memory_content_legacy")
    for column in _CONTENT_RELAXED:
        op.execute(f"ALTER TABLE decision_memory_content ALTER COLUMN {column} SET NOT NULL")
    op.execute("ALTER TABLE decision_memory_content DROP CONSTRAINT ck_decision_memory_content_provider_mode")
    op.execute("""
        ALTER TABLE decision_memory_content ADD CONSTRAINT ck_decision_memory_content_provider_mode
            CHECK (provider_mode IN ('live', 'recorded'))
    """)
    op.execute("ALTER TABLE decision_memory_decision DROP CONSTRAINT ck_decision_memory_decision_source_for_origin")
    op.execute("ALTER TABLE decision_memory_decision ALTER COLUMN source_decision_id SET NOT NULL")
    op.execute("ALTER TABLE decision_memory_case DROP CONSTRAINT ck_decision_memory_case_origin_for_source")
    for column in _ORIGINS:
        op.execute(f"ALTER TABLE decision_memory_case ALTER COLUMN {column} SET NOT NULL")
    op.execute("ALTER TABLE decision_memory_case DROP COLUMN origin_source")
