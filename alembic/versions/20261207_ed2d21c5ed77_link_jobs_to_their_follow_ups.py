"""Link jobs to the follow-up jobs they queue or join.

Creates `job_follow_up`, which holds one row for each pair of a job and a
follow-up job that it queued or joined. Deleting either job deletes the row.
Also adds an index on `job (created_at, job_id)`, which matches the order of the
job list.

The migration only adds objects that the previous release never uses, so the
previous release keeps working while it runs. The pull request that adds this
revision needs no `deploy: stop-first` label. The index on `job` is built with
plain `CREATE INDEX`, which blocks writes to `job` while it runs. That is brief
because the table is small.

Revision ID: ed2d21c5ed77
Revises: e1dfe0000c03
Create Date: 2026-12-07 11:33:26.588374
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "ed2d21c5ed77"
down_revision: str | None = "e1dfe0000c03"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the follow-up link table and the job list index."""
    op.create_table(
        "job_follow_up",
        sa.Column("job_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("follow_up_job_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.CheckConstraint(
            "job_id <> follow_up_job_id", name=op.f("ck_job_follow_up_not_self")
        ),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["job.job_id"],
            name=op.f("fk_job_follow_up_job_id_job"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["follow_up_job_id"],
            ["job.job_id"],
            name=op.f("fk_job_follow_up_follow_up_job_id_job"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "job_id", "follow_up_job_id", name=op.f("pk_job_follow_up")
        ),
    )
    op.create_index(
        "ix_job_follow_up_follow_up_job_id", "job_follow_up", ["follow_up_job_id"]
    )
    op.create_index("ix_job_created_at_job_id", "job", ["created_at", "job_id"])


def downgrade() -> None:
    """Drop the job list index and the follow-up link table."""
    op.drop_index("ix_job_created_at_job_id", table_name="job")
    op.drop_index("ix_job_follow_up_follow_up_job_id", table_name="job_follow_up")
    op.drop_table("job_follow_up")
