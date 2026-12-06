"""Fix organization member RLS listing

Revision ID: 7b2d4f6a9c1e
Revises: 3e8c2f9a1b4d
Create Date: 2026-12-06

"""

from typing import Sequence, Union

from alembic import op

revision: str = "7b2d4f6a9c1e"
down_revision: Union[str, Sequence[str], None] = "3e8c2f9a1b4d"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        "DROP POLICY IF EXISTS organization_member_access ON organization_members"
    )
    op.execute(
        """
        CREATE POLICY organization_member_select ON organization_members
        FOR SELECT
        USING (
            organization_id =
            NULLIF(current_setting('app.organization_id', true), '')::uuid
            OR user_id =
            NULLIF(current_setting('app.user_id', true), '')::uuid
        )
        """
    )
    op.execute(
        """
        CREATE POLICY organization_member_insert ON organization_members
        FOR INSERT
        WITH CHECK (
            organization_id =
            NULLIF(current_setting('app.organization_id', true), '')::uuid
        )
        """
    )
    op.execute(
        """
        CREATE POLICY organization_member_update ON organization_members
        FOR UPDATE
        USING (
            organization_id =
            NULLIF(current_setting('app.organization_id', true), '')::uuid
        )
        WITH CHECK (
            organization_id =
            NULLIF(current_setting('app.organization_id', true), '')::uuid
        )
        """
    )
    op.execute(
        """
        CREATE POLICY organization_member_delete ON organization_members
        FOR DELETE
        USING (
            organization_id =
            NULLIF(current_setting('app.organization_id', true), '')::uuid
        )
        """
    )


def downgrade() -> None:
    op.execute(
        "DROP POLICY IF EXISTS organization_member_delete ON organization_members"
    )
    op.execute(
        "DROP POLICY IF EXISTS organization_member_update ON organization_members"
    )
    op.execute(
        "DROP POLICY IF EXISTS organization_member_insert ON organization_members"
    )
    op.execute(
        "DROP POLICY IF EXISTS organization_member_select ON organization_members"
    )
    op.execute(
        """
        CREATE POLICY organization_member_access ON organization_members
        USING (
            organization_id =
            NULLIF(current_setting('app.organization_id', true), '')::uuid
        )
        WITH CHECK (
            organization_id =
            NULLIF(current_setting('app.organization_id', true), '')::uuid
        )
        """
    )
