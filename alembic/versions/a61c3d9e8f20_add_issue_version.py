"""Add issue version for optimistic concurrency

Revision ID: a61c3d9e8f20
Revises: 9c4a1f2d6e80
Create Date: 2026-12-06

"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "a61c3d9e8f20"
down_revision: Union[str, Sequence[str], None] = "9c4a1f2d6e80"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "issues",
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("issues", "version")
