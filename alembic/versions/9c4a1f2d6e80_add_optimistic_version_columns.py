"""Add optimistic concurrency version columns

Revision ID: 9c4a1f2d6e80
Revises: 7b2d4f6a9c1e
Create Date: 2026-12-06

"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "9c4a1f2d6e80"
down_revision: Union[str, Sequence[str], None] = "7b2d4f6a9c1e"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    for table in ("organizations", "projects", "organization_members"):
        op.add_column(
            table,
            sa.Column(
                "version",
                sa.Integer(),
                server_default="1",
                nullable=False,
            ),
        )


def downgrade() -> None:
    for table in ("organization_members", "projects", "organizations"):
        op.drop_column(table, "version")
