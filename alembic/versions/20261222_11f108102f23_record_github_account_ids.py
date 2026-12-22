"""Record GitHub account IDs.

Adds a nullable `github_user_id` column to `sabe_user`. It holds the numeric ID of
the GitHub account that first signed in with the user's login. Sign-in then refuses
any other account for that login. Existing users have no recorded ID until their
next sign-in. The previous release ignores the column, so the two releases can run
side by side. Downgrading drops the column and discards the recorded IDs.

Revision ID: 11f108102f23
Revises: 4e20cf5c1f83
Create Date: 2026-12-22 15:17:53.254881
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "11f108102f23"
down_revision: str | None = "4e20cf5c1f83"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the nullable `github_user_id` column with a positive-value check."""
    op.add_column(
        "sabe_user", sa.Column("github_user_id", sa.BigInteger(), nullable=True)
    )
    op.create_check_constraint(
        op.f("ck_sabe_user_github_user_id_positive"),
        "sabe_user",
        "github_user_id > 0",
    )


def downgrade() -> None:
    """Drop the `github_user_id` column and its check, discarding recorded IDs."""
    op.drop_constraint(
        op.f("ck_sabe_user_github_user_id_positive"), "sabe_user", type_="check"
    )
    op.drop_column("sabe_user", "github_user_id")
