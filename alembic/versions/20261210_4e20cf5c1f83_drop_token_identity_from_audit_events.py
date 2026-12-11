"""Drop token identity from audit events.

Audit events no longer record which bearer token made a request. The `token_id`
and `token_name` columns of `audit_event` are dropped, and their stored values are
discarded. The previous release writes both columns on every annotation, comment,
and change-set write. As a result, this release cannot run beside it, and the pull
request needs the `deploy: stop-first` label. Downgrading re-adds both columns as
nullable text. It does not restore the values.

Revision ID: 4e20cf5c1f83
Revises: 5dddfbcb40aa
Create Date: 2026-12-10 09:43:37.956338
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "4e20cf5c1f83"
down_revision: str | None = "5dddfbcb40aa"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Drop the token columns from `audit_event`, discarding their values."""
    op.drop_column("audit_event", "token_id")
    op.drop_column("audit_event", "token_name")


def downgrade() -> None:
    """Re-add the token columns as nullable text, without restoring their values."""
    op.add_column("audit_event", sa.Column("token_id", sa.Text(), nullable=True))
    op.add_column("audit_event", sa.Column("token_name", sa.Text(), nullable=True))
