"""Rename token management sessions to browser sessions.

Browser sessions now serve more than token management, so the
`token_management_session` table, its constraints, and its indexes are renamed to
match. The previous release reads `token_management_session`, so the pull request
needs the `deploy: stop-first` label. Existing session rows are kept and expire as
usual. The session cookie has a new name, though, so browsers no longer send those
sessions. As a result, users sign in again. The migration does no data work.
Downgrading restores the previous names.

Revision ID: 5dddfbcb40aa
Revises: ed2d21c5ed77
Create Date: 2026-12-09 17:19:47.775505
"""

from collections.abc import Sequence

from alembic import op

revision: str = "5dddfbcb40aa"
down_revision: str | None = "ed2d21c5ed77"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_TABLE = "token_management_session"
_NEW_TABLE = "browser_session"

# Each entry is (old constraint name, new constraint name).
_CONSTRAINT_RENAMES = (
    ("pk_token_management_session", "pk_browser_session"),
    (
        "fk_token_management_session_user_id_sabe_user",
        "fk_browser_session_user_id_sabe_user",
    ),
    (
        "ck_token_management_session_digest_format",
        "ck_browser_session_digest_format",
    ),
    (
        "ck_token_management_session_expiration_after_creation",
        "ck_browser_session_expiration_after_creation",
    ),
)

_INDEX_RENAMES = (
    ("ix_token_management_session_digest", "ix_browser_session_digest"),
    ("ix_token_management_session_user_id", "ix_browser_session_user_id"),
)


def upgrade() -> None:
    """Apply this revision."""
    op.rename_table(_OLD_TABLE, _NEW_TABLE)
    for old, new in _CONSTRAINT_RENAMES:
        op.execute(f"ALTER TABLE {_NEW_TABLE} RENAME CONSTRAINT {old} TO {new}")
    for old, new in _INDEX_RENAMES:
        op.execute(f"ALTER INDEX {old} RENAME TO {new}")


def downgrade() -> None:
    """Revert this revision."""
    for old, new in _INDEX_RENAMES:
        op.execute(f"ALTER INDEX {new} RENAME TO {old}")
    for old, new in _CONSTRAINT_RENAMES:
        op.execute(f"ALTER TABLE {_NEW_TABLE} RENAME CONSTRAINT {new} TO {old}")
    op.rename_table(_NEW_TABLE, _OLD_TABLE)
