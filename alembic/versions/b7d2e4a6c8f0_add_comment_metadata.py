"""Add comment update timestamp and version

Revision ID: b7d2e4a6c8f0
Revises: a61c3d9e8f20
Create Date: 2026-12-06

"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "b7d2e4a6c8f0"
down_revision: Union[str, Sequence[str], None] = "a61c3d9e8f20"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "comments",
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.add_column(
        "comments",
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("comments", "version")
    op.drop_column("comments", "updated_at")
