"""Index active annotations in list order.

Replaces the single-column filter indexes on `annotation` with partial indexes
that cover only active annotations and end in `created_at, annotation_id`, the
order of `GET /annotations`. PostgreSQL can then read a page of results, in
order, straight from one index.

Two index sets exist because PostgreSQL 17 cannot skip a leading column of a
B-tree index. Readers who are scoped to a group use the `owning_group_id`
indexes. Unscoped readers use the indexes that do not start with it.

The old indexes are dropped because only the annotation list filters on those
columns, and it always filters on `status = 'active'`. `ix_annotation_owning_group_id`
stays because the annotation import queries it without a status condition.

The indexes are built with plain `CREATE INDEX`, which blocks writes to the
table while it runs. That is acceptable because the pull request that adds this
revision carries the `deploy: stop-first` label.

Revision ID: e1dfe0000c03
Revises: d46e777b35a8
Create Date: 2026-12-03 11:28:38.411264
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e1dfe0000c03"
down_revision: str | None = "d46e777b35a8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_FILTER_COLUMNS = (
    "db_object_id",
    "negation",
    "relation",
    "ontology_class_id",
    "evidence_type",
    "annotation_date",
    "assigned_by",
)
_ACTIVE = sa.text("status = 'active'")


def upgrade() -> None:
    """Replace the single-column filter indexes with partial list-order indexes."""
    for column in _FILTER_COLUMNS:
        op.drop_index(f"ix_annotation_{column}", table_name="annotation")
    op.create_index(
        "ix_annotation_active_order",
        "annotation",
        ["created_at", "annotation_id"],
        postgresql_where=_ACTIVE,
    )
    op.create_index(
        "ix_annotation_active_group",
        "annotation",
        ["owning_group_id", "created_at", "annotation_id"],
        postgresql_where=_ACTIVE,
    )
    for column in _FILTER_COLUMNS:
        op.create_index(
            f"ix_annotation_active_{column}",
            "annotation",
            [column, "created_at", "annotation_id"],
            postgresql_where=_ACTIVE,
        )
        op.create_index(
            f"ix_annotation_active_group_{column}",
            "annotation",
            ["owning_group_id", column, "created_at", "annotation_id"],
            postgresql_where=_ACTIVE,
        )


def downgrade() -> None:
    """Drop the partial indexes and recreate the single-column filter indexes."""
    for column in _FILTER_COLUMNS:
        op.drop_index(f"ix_annotation_active_group_{column}", table_name="annotation")
        op.drop_index(f"ix_annotation_active_{column}", table_name="annotation")
    op.drop_index("ix_annotation_active_group", table_name="annotation")
    op.drop_index("ix_annotation_active_order", table_name="annotation")
    for column in _FILTER_COLUMNS:
        op.create_index(f"ix_annotation_{column}", "annotation", [column])
