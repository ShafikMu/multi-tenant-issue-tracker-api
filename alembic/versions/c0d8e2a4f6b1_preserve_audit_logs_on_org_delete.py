"""Preserve audit logs after organization deletion.

Revision ID: c0d8e2a4f6b1
Revises: b7d2e4a6c8f0
Create Date: 2026-12-07
"""

from typing import Sequence, Union

from alembic import op

revision: str = "c0d8e2a4f6b1"
down_revision: Union[str, Sequence[str], None] = "b7d2e4a6c8f0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_constraint(
        "audit_logs_organization_id_fkey",
        "audit_logs",
        type_="foreignkey",
    )


def downgrade() -> None:
    """Discard orphan logs before restoring the legacy organization foreign key."""
    op.execute(
        """
        DELETE FROM audit_logs AS audit
        WHERE NOT EXISTS (
            SELECT 1
            FROM organizations
            WHERE organizations.id = audit.organization_id
        )
        """
    )
    op.create_foreign_key(
        "audit_logs_organization_id_fkey",
        "audit_logs",
        "organizations",
        ["organization_id"],
        ["id"],
        ondelete="CASCADE",
    )
