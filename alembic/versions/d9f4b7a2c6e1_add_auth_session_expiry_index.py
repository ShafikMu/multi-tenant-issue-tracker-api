"""Add an expiry index for authentication sessions.

Revision ID: d9f4b7a2c6e1
Revises: c6e8f1a2b3d4
Create Date: 2026-12-06
"""

from typing import Sequence, Union

from alembic import op

revision: str = "d9f4b7a2c6e1"
down_revision: Union[str, Sequence[str], None] = "c6e8f1a2b3d4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_index(
        "ix_auth_sessions_expires_at",
        "auth_sessions",
        ["expires_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_auth_sessions_expires_at", table_name="auth_sessions")
