"""Allow organization cascade deletion with the owner invariant trigger.

Revision ID: d0a6b1c8e3f2
Revises: c0d8e2a4f6b1
Create Date: 2026-12-07
"""

from typing import Sequence, Union

from alembic import op

revision: str = "d0a6b1c8e3f2"
down_revision: Union[str, Sequence[str], None] = "c0d8e2a4f6b1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_FUNCTION_WITH_ORGANIZATION_DELETE_GUARD = """
CREATE OR REPLACE FUNCTION protect_last_organization_owner()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    IF TG_OP = 'INSERT' AND NEW.role::text = 'owner' THEN
        PERFORM pg_advisory_xact_lock(
            hashtextextended(NEW.organization_id::text, 0)
        );
    END IF;

    IF TG_OP IN ('UPDATE', 'DELETE')
       AND OLD.role::text = 'owner'
       AND (
           TG_OP = 'DELETE'
           OR NEW.role::text <> 'owner'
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
              AND role::text = 'owner'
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

_ORIGINAL_FUNCTION = """
CREATE OR REPLACE FUNCTION protect_last_organization_owner()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    IF TG_OP = 'INSERT' AND NEW.role::text = 'owner' THEN
        PERFORM pg_advisory_xact_lock(
            hashtextextended(NEW.organization_id::text, 0)
        );
    END IF;

    IF TG_OP IN ('UPDATE', 'DELETE')
       AND OLD.role::text = 'owner'
       AND (
           TG_OP = 'DELETE'
           OR NEW.role::text <> 'owner'
       ) THEN
        PERFORM pg_advisory_xact_lock(
            hashtextextended(OLD.organization_id::text, 0)
        );

        IF (
            SELECT count(*)
            FROM organization_members
            WHERE organization_id = OLD.organization_id
              AND role::text = 'owner'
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


def upgrade() -> None:
    op.execute(_FUNCTION_WITH_ORGANIZATION_DELETE_GUARD)


def downgrade() -> None:
    op.execute(_ORIGINAL_FUNCTION)
