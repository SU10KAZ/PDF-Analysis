"""0075 -- precedent vectors stored as half precision, read in place, and a section's cases found by index (`FORK-L8-PRECEDENT-SEARCH`,
`ADR-0029` decision 8 as amended for the fork on 2026-11-19, owner rulings `R-157i`, `R-157j`).

Revision ID: 0075_precedent_halfvec
Revises: 0074_legacy_redecisions

What this revision changes
--------------------------
``decision_memory_embedding.embedding`` and ``decision_memory_probe.embedding``
    ``vector(1024)`` becomes ``halfvec(1024)``: 2 KiB a vector instead of 4 KiB, about 0.5 GB at the 240 000 cases of the window
    (`R-157j`). The encoder still runs fp32 and the worker still sends fp32 text; the database rounds when it stores. Measured on the
    61 573 vectors of the norms bundle: the cosine moves by at most 6.3e-5 and no pair near the thresholds (0.85 / 0.75 / 0.92) crosses
    one. The distance stays the cosine ``<=>``; the inner product on half vectors erred up to 1.16e-4 and is not used (`R-157i`).
    The unit-norm CHECK becomes ``abs(l2_norm(embedding) - 1) <= 5e-4``: rounding to half precision moves a unit vector's norm by up to
    a few 1e-4, which the old 1e-4 bound of a full-precision vector would refuse.
    **Stored in the row** (``SET STORAGE PLAIN``): a half vector of 1024 dimensions is 2 056 bytes, over the 2 KB at which PostgreSQL
    moves a value out of line; a scan would then read each vector from the TOAST table. Plain keeps it in the heap page.
    **The whole row stays in the page** (``toast_tuple_target = 8160``): a row with a plain 2 KB vector is still over the 2 KB threshold,
    and PostgreSQL then moves the row's other long-enough values out of line instead -- on the synthetic 240 000 cases every row had its
    ``case_id``, both digests and ``model_revision`` in the TOAST table (90 MB), so the scan's join on ``case_id`` read the TOAST table for
    each case. With the target at the page's maximum a row of about 2.2 KB is stored whole. The option is set before the type change, so
    the rewrite of the existing rows already follows it.
Indexes for a section's cases
    The pass reads the active cases of one section and data class and the latest decision of each (``precedents/run_pass/reads.py``):
    ``decision_memory_case (section_code, data_class)``, and the latest status event and decision of a case in the order the read model
    of ``0061`` takes them (``created_at DESC, status_event_id DESC``; ``decided_at DESC, memory_decision_id DESC``).

The rows' values are converted in place (``USING embedding::halfvec(1024)``); a forget or a write guard is not fired by a type change.

Downgrade
---------
Back to ``vector(1024)`` with the 1e-4 CHECK. The values are the rounded ones, and a rounded unit vector may be outside 1e-4: the
downgrade **renormalises** every vector to unit length on the way back (``v / norm(v)``, the direction is kept), so the old CHECK holds.
The three indexes are dropped, the storage goes back to the type's default and the TOAST target to PostgreSQL's.
"""

from __future__ import annotations

from alembic import op

revision: str = "0075_precedent_halfvec"
down_revision: str | None = "0074_legacy_redecisions"
branch_labels = None
depends_on = None

_TABLES = ("decision_memory_embedding", "decision_memory_probe")
_HALF_NORM = "abs(l2_norm(embedding) - 1.0) <= 0.0005"
_FULL_NORM = "abs(vector_norm(embedding) - 1.0) <= 0.0001"
_INDEXES = (
    ("ix_decision_memory_case_section_class", "decision_memory_case (section_code, data_class)"),
    ("ix_decision_memory_status_event_latest", "decision_memory_status_event (case_id, created_at DESC, status_event_id DESC)"),
    ("ix_decision_memory_decision_latest", "decision_memory_decision (case_id, decided_at DESC, memory_decision_id DESC)"),
)


def _check(table: str, expression: str) -> str:
    return f"embedding IS NULL OR {expression}" if table == "decision_memory_probe" else expression


def upgrade() -> None:
    for table in _TABLES:
        op.execute(f"ALTER TABLE {table} SET (toast_tuple_target = 8160)")
        op.execute(f"ALTER TABLE {table} DROP CONSTRAINT ck_{table}_unit_norm")
        op.execute(
            f"ALTER TABLE {table} ALTER COLUMN embedding TYPE halfvec(1024) USING embedding::halfvec(1024), "
            "ALTER COLUMN embedding SET STORAGE PLAIN"
        )
        op.execute(f"ALTER TABLE {table} ADD CONSTRAINT ck_{table}_unit_norm CHECK ({_check(table, _HALF_NORM)})")
    for name, target in _INDEXES:
        op.execute(f"CREATE INDEX {name} ON {target}")


def downgrade() -> None:
    for name, _ in _INDEXES:
        op.execute(f"DROP INDEX {name}")
    for table in _TABLES:
        op.execute(f"ALTER TABLE {table} DROP CONSTRAINT ck_{table}_unit_norm")
        op.execute(
            f"ALTER TABLE {table} ALTER COLUMN embedding TYPE vector(1024) "
            "USING CASE WHEN embedding IS NULL THEN NULL "
            "ELSE l2_normalize(embedding::vector(1024)) END, "
            "ALTER COLUMN embedding SET STORAGE EXTERNAL"
        )
        op.execute(f"ALTER TABLE {table} ADD CONSTRAINT ck_{table}_unit_norm CHECK ({_check(table, _FULL_NORM)})")
        op.execute(f"ALTER TABLE {table} RESET (toast_tuple_target)")
