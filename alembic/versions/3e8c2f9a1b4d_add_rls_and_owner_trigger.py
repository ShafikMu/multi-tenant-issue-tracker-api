"""Add organization RLS policies and last-owner trigger

Revision ID: 3e8c2f9a1b4d
Revises: d13a57e6b2e6
Create Date: 2026-12-05 22:31:00

"""

from typing import Sequence, Union

from alembic import op

revision: str = "3e8c2f9a1b4d"
down_revision: Union[str, Sequence[str], None] = "d13a57e6b2e6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    for table in (
        "organizations",
        "organization_members",
        "projects",
        "issues",
        "comments",
        "audit_logs",
    ):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")

    op.execute(
        """
        CREATE POLICY organization_select ON organizations
        FOR SELECT
        USING (
            EXISTS (
                SELECT 1
                FROM organization_members
                WHERE organization_members.organization_id = organizations.id
                  AND organization_members.user_id =
                      NULLIF(current_setting('app.user_id', true), '')::uuid
            )
        )
        """
    )
    op.execute(
        """
        CREATE POLICY organization_insert ON organizations
        FOR INSERT
        WITH CHECK (true)
        """
    )
    op.execute(
        """
        CREATE POLICY organization_update ON organizations
        FOR UPDATE
        USING (
            EXISTS (
                SELECT 1
                FROM organization_members
                WHERE organization_members.organization_id = organizations.id
                  AND organization_members.user_id =
                      NULLIF(current_setting('app.user_id', true), '')::uuid
                  AND organization_members.role::text = 'owner'
            )
        )
        WITH CHECK (
            EXISTS (
                SELECT 1
                FROM organization_members
                WHERE organization_members.organization_id = organizations.id
                  AND organization_members.user_id =
                      NULLIF(current_setting('app.user_id', true), '')::uuid
                  AND organization_members.role::text = 'owner'
            )
        )
        """
    )
    op.execute(
        """
        CREATE POLICY organization_delete ON organizations
        FOR DELETE
        USING (
            EXISTS (
                SELECT 1
                FROM organization_members
                WHERE organization_members.organization_id = organizations.id
                  AND organization_members.user_id =
                      NULLIF(current_setting('app.user_id', true), '')::uuid
                  AND organization_members.role::text = 'owner'
            )
        )
        """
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

    for table in ("projects", "issues", "comments", "audit_logs"):
        op.execute(
            f"""
            CREATE POLICY {table}_organization_access ON {table}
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
    )
    op.execute(
        """
        CREATE TRIGGER protect_last_owner_before_delete
        BEFORE DELETE ON organization_members
        FOR EACH ROW
        EXECUTE FUNCTION protect_last_organization_owner();
        """
    )
    op.execute(
        """
        CREATE TRIGGER serialize_owner_insert_before_insert
        BEFORE INSERT ON organization_members
        FOR EACH ROW
        WHEN (NEW.role::text = 'owner')
        EXECUTE FUNCTION protect_last_organization_owner();
        """
    )
    op.execute(
        """
        CREATE TRIGGER protect_last_owner_before_update
        BEFORE UPDATE OF role ON organization_members
        FOR EACH ROW
        EXECUTE FUNCTION protect_last_organization_owner();
        """
    )


def downgrade() -> None:
    op.execute(
        "DROP TRIGGER IF EXISTS serialize_owner_insert_before_insert "
        "ON organization_members"
    )
    op.execute(
        "DROP TRIGGER IF EXISTS protect_last_owner_before_update "
        "ON organization_members"
    )
    op.execute(
        "DROP TRIGGER IF EXISTS protect_last_owner_before_delete "
        "ON organization_members"
    )
    op.execute("DROP FUNCTION IF EXISTS protect_last_organization_owner()")

    for table in ("projects", "issues", "comments", "audit_logs"):
        op.execute(f"DROP POLICY IF EXISTS {table}_organization_access ON {table}")

    op.execute(
        "DROP POLICY IF EXISTS organization_member_access ON organization_members"
    )
    op.execute("DROP POLICY IF EXISTS organization_delete ON organizations")
    op.execute("DROP POLICY IF EXISTS organization_update ON organizations")
    op.execute("DROP POLICY IF EXISTS organization_insert ON organizations")
    op.execute("DROP POLICY IF EXISTS organization_select ON organizations")

    for table in (
        "organizations",
        "organization_members",
        "projects",
        "issues",
        "comments",
        "audit_logs",
    ):
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
