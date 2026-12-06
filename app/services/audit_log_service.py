from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.db.models.audit_event_outbox import AuditEventOutbox
from app.db.models.audit_log import AuditLog


def enqueue_audit_event(
    session: AsyncSession,
    *,
    organization_id: UUID,
    actor_id: UUID,
    action: str,
    resource_type: str,
    resource_id: UUID,
    details: dict[str, Any] | None = None,
) -> None:
    session.add(
        AuditEventOutbox(
            organization_id=organization_id,
            actor_id=actor_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            details=details or {},
        )
    )


async def list_audit_logs(
    session: AsyncSession,
    organization_id: UUID,
    *,
    limit: int,
    offset: int,
) -> list[AuditLog]:
    result = await session.exec(
        select(AuditLog)
        .where(AuditLog.organization_id == organization_id)
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return list(result.scalars().all())
