"""Add a transactional audit-event outbox.

Revision ID: f2a7c9d1e4b6
Revises: e5c7a2d9f1b3
Create Date: 2026-12-06
"""

from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "f2a7c9d1e4b6"
down_revision: Union[str, Sequence[str], None] = "e5c7a2d9f1b3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "audit_event_outbox",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("actor_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("action", sa.String(length=100), nullable=False),
        sa.Column("resource_type", sa.String(length=50), nullable=False),
        sa.Column("resource_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "details",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "attempts",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "available_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("last_error_type", sa.String(length=200), nullable=True),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["users.id"],
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_audit_event_outbox_organization_id",
        "audit_event_outbox",
        ["organization_id"],
    )
    op.create_index(
        "ix_audit_event_outbox_available_created",
        "audit_event_outbox",
        ["available_at", "created_at"],
    )
    op.execute("ALTER TABLE audit_event_outbox ENABLE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY audit_event_outbox_application_insert
        ON audit_event_outbox
        FOR INSERT
        WITH CHECK (
            current_user = 'pulseboard_app'
            AND organization_id =
                NULLIF(current_setting('app.organization_id', true), '')::uuid
            AND actor_id =
                NULLIF(current_setting('app.user_id', true), '')::uuid
        )
        """
    )
    op.execute(
        """
        CREATE POLICY audit_event_outbox_application_select
        ON audit_event_outbox
        FOR SELECT
        USING (
            current_user = 'pulseboard_app'
            AND organization_id =
                NULLIF(current_setting('app.organization_id', true), '')::uuid
            AND actor_id =
                NULLIF(current_setting('app.user_id', true), '')::uuid
        )
        """
    )
    op.execute(
        """
        CREATE POLICY audit_event_outbox_worker_select
        ON audit_event_outbox
        FOR SELECT
        USING (current_user = 'pulseboard_worker')
        """
    )
    op.execute(
        """
        CREATE POLICY audit_event_outbox_worker_update
        ON audit_event_outbox
        FOR UPDATE
        USING (current_user = 'pulseboard_worker')
        WITH CHECK (current_user = 'pulseboard_worker')
        """
    )
    op.execute(
        """
        CREATE POLICY audit_event_outbox_worker_delete
        ON audit_event_outbox
        FOR DELETE
        USING (current_user = 'pulseboard_worker')
        """
    )
    op.execute(
        """
        CREATE POLICY audit_logs_worker_insert
        ON audit_logs
        FOR INSERT
        WITH CHECK (current_user = 'pulseboard_worker')
        """
    )
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pulseboard_app') THEN
                EXECUTE 'GRANT USAGE ON SCHEMA public TO pulseboard_app';
                EXECUTE 'GRANT SELECT, INSERT '
                    'ON audit_event_outbox TO pulseboard_app';
                EXECUTE 'REVOKE INSERT, UPDATE, DELETE '
                    'ON audit_logs FROM pulseboard_app';
                EXECUTE 'GRANT SELECT ON audit_logs TO pulseboard_app';
            END IF;
            IF EXISTS (
                SELECT 1 FROM pg_roles WHERE rolname = 'pulseboard_worker'
            ) THEN
                EXECUTE 'GRANT USAGE ON SCHEMA public TO pulseboard_worker';
                EXECUTE 'GRANT SELECT, UPDATE, DELETE '
                    'ON audit_event_outbox TO pulseboard_worker';
                EXECUTE 'GRANT INSERT ON audit_logs TO pulseboard_worker';
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS audit_logs_worker_insert ON audit_logs")
    op.execute(
        "DROP POLICY IF EXISTS audit_event_outbox_worker_delete ON audit_event_outbox"
    )
    op.execute(
        "DROP POLICY IF EXISTS audit_event_outbox_worker_update ON audit_event_outbox"
    )
    op.execute(
        "DROP POLICY IF EXISTS audit_event_outbox_worker_select ON audit_event_outbox"
    )
    op.execute(
        "DROP POLICY IF EXISTS audit_event_outbox_application_select "
        "ON audit_event_outbox"
    )
    op.execute(
        "DROP POLICY IF EXISTS audit_event_outbox_application_insert "
        "ON audit_event_outbox"
    )
    op.drop_index(
        "ix_audit_event_outbox_available_created",
        table_name="audit_event_outbox",
    )
    op.drop_index(
        "ix_audit_event_outbox_organization_id",
        table_name="audit_event_outbox",
    )
    op.drop_table("audit_event_outbox")
