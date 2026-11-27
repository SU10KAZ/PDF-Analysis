"""The storage-only section ИРД: ``document.section`` and the version classification admit ``IRD``.

Revision ID: 0073_ird_section
Revises: 0072_decision_memory_imported
Create Date: 2026-11-27

`FORK-L9A-IRD-SECTION`, owner ruling `R-159e`. PDF-proverka files documents under a section ИРД
(«Исходно-разрешительная документация»). The new system keeps them in a section of their own,
which no profile analyses.

The three CHECKs that hold a document's or a version's section are widened from the fifteen
analysed sections to sixteen:
- ``ck_document_section``;
- ``ck_document_version_classification_section_code``;
- ``ck_document_version_classification_correction_section_code``.

Each is dropped and re-added under the same name. ``0011`` and ``0024`` are history and are not
edited. Every section-keyed table that is about analysis keeps the fifteen: price lists, vendor
lists, specifications, comparison upload sets and analysis profiles. A run on a version
classified ``IRD`` is refused by the sections boundary (``section_storage_only``).

The downgrade refuses while any document, classification or correction names ``IRD``. Narrowing
silently would invalidate expert classifications, so it never happens.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

revision: str = "0073_ird_section"
down_revision: str | None = "0072_decision_memory_imported"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: The fifteen analysed sections, ``0024``'s ``PROJECT_SECTIONS``, restated rather than imported.
ANALYSED_SECTIONS: tuple[str, ...] = (
    "AR", "AI", "KM", "KJ", "OV", "EOM", "VK", "PT", "PB", "SS", "ITP", "GP", "TX", "POS", "PS",
)
#: `R-159e`: the document sections are the fifteen and the storage-only ИРД.
DOCUMENT_SECTIONS: tuple[str, ...] = (*ANALYSED_SECTIONS, "IRD")

#: (table, CHECK name, the column with its NULL allowance).
_CHECKS: tuple[tuple[str, str, str], ...] = (
    ("document", "ck_document_section", "section IS NULL OR section"),
    (
        "document_version_classification",
        "ck_document_version_classification_section_code",
        "section_code",
    ),
    (
        "document_version_classification_correction",
        "ck_document_version_classification_correction_section_code",
        "section_code",
    ),
)


def _sql_list(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def _replace_checks(sections: tuple[str, ...]) -> None:
    for table, name, column in _CHECKS:
        op.execute(f"ALTER TABLE {table} DROP CONSTRAINT {name}")
        op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({column} IN ({_sql_list(sections)}))")


def upgrade() -> None:
    _replace_checks(DOCUMENT_SECTIONS)


def downgrade() -> None:
    bind = op.get_bind()
    holders = {
        "a document": "SELECT EXISTS (SELECT 1 FROM document WHERE section = 'IRD')",
        "a version classification": (
            "SELECT EXISTS (SELECT 1 FROM document_version_classification WHERE section_code = 'IRD')"
        ),
        "a classification correction": (
            "SELECT EXISTS (SELECT 1 FROM document_version_classification_correction WHERE section_code = 'IRD')"
        ),
    }
    retained = [name for name, query in holders.items() if bind.execute(text(query)).scalar_one()]
    if retained:
        raise RuntimeError(
            "refusing to downgrade 0073_ird_section while the section ИРД is in use "
            f"({', '.join(retained)}); restore a database backup instead"
        )
    _replace_checks(ANALYSED_SECTIONS)
