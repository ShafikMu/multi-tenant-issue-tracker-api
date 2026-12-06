"""Use the stored role enum labels in organization policies and triggers.

Revision ID: e5c7a2d9f1b3
Revises: d0a6b1c8e3f2
Create Date: 2026-12-07
"""

from typing import Sequence, Union

from alembic import op

revision: str = "e5c7a2d9f1b3"
down_revision: Union[str, Sequence[str], None] = "d0a6b1c8e3f2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _replace_policies(owner_label: str) -> None:
    op.execute(
        f"""
        ALTER POLICY organization_update ON organizations
        USING (
            EXISTS (
                SELECT 1
                FROM organization_members
                WHERE organization_members.organization_id = organizations.id
                  AND organization_members.user_id =
                      NULLIF(current_setting('app.user_id', true), '')::uuid
                  AND organization_members.role::text = '{owner_label}'
            )
        )
        WITH CHECK (
            EXISTS (
                SELECT 1
                FROM organization_members
                WHERE organization_members.organization_id = organizations.id
                  AND organization_members.user_id =
                      NULLIF(current_setting('app.user_id', true), '')::uuid
                  AND organization_members.role::text = '{owner_label}'
            )
        )
        """
    )
    op.execute(
        f"""
        ALTER POLICY organization_delete ON organizations
        USING (
            EXISTS (
                SELECT 1
                FROM organization_members
                WHERE organization_members.organization_id = organizations.id
                  AND organization_members.user_id =
                      NULLIF(current_setting('app.user_id', true), '')::uuid
                  AND organization_members.role::text = '{owner_label}'
            )
        )
        """
    )


def _replace_owner_trigger(owner_label: str) -> None:
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION protect_last_organization_owner()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            IF TG_OP = 'INSERT' AND NEW.role::text = '{owner_label}' THEN
                PERFORM pg_advisory_xact_lock(
                    hashtextextended(NEW.organization_id::text, 0)
                );
            END IF;

            IF TG_OP IN ('UPDATE', 'DELETE')
               AND OLD.role::text = '{owner_label}'
               AND (
                   TG_OP = 'DELETE'
                   OR NEW.role::text <> '{owner_label}'
               )
               AND EXISTS (
                   SELECT 1
                   FROM organizations
                   WHERE id = OLD.organization_id
               ) THEN
                PERFORM pg_advisory_xact_lock(
                    hashtextextended(OLD.organization_id::text, 0)
                );

                IF (
                    SELECT count(*)
                    FROM organization_members
                    WHERE organization_id = OLD.organization_id
                      AND role::text = '{owner_label}'
                ) <= 1 THEN
                    RAISE EXCEPTION
                        'cannot remove or demote the last organization owner';
                END IF;
            END IF;

            IF TG_OP = 'DELETE' THEN
                RETURN OLD;
            END IF;
            RETURN NEW;
        END;
        $$;
        """
    )
    op.execute(
        "DROP TRIGGER serialize_owner_insert_before_insert ON organization_members"
    )
    op.execute(
        f"""
        CREATE TRIGGER serialize_owner_insert_before_insert
        BEFORE INSERT ON organization_members
        FOR EACH ROW
        WHEN (NEW.role::text = '{owner_label}')
        EXECUTE FUNCTION protect_last_organization_owner()
        """
    )


def upgrade() -> None:
    _replace_policies("OWNER")
    _replace_owner_trigger("OWNER")


def downgrade() -> None:
    _replace_policies("owner")
    _replace_owner_trigger("owner")
