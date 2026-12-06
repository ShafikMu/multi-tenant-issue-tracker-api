import logging
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import select

from app.db.models.audit_event_outbox import AuditEventOutbox
from app.db.models.audit_log import AuditLog

logger = logging.getLogger(__name__)

_BATCH_SIZE = 100
_MAX_RETRY_DELAY_SECONDS = 900


async def _record_failed_attempt(
    sessionmaker: Any,
    event_id: UUID,
    error: Exception,
) -> int | None:
    async with sessionmaker() as session:
        async with session.begin():
            result = await session.exec(
                select(AuditEventOutbox)
                .where(AuditEventOutbox.id == event_id)
                .with_for_update()
            )
            event = result.scalar_one_or_none()
            if event is None:
                return None

            event.attempts += 1
            delay_seconds = min(
                2 ** min(event.attempts, 10),
                _MAX_RETRY_DELAY_SECONDS,
            )
            event.available_at = datetime.now(timezone.utc) + timedelta(
                seconds=delay_seconds
            )
            event.last_error_type = type(error).__name__[:200]
            return event.attempts


async def process_audit_outbox(ctx: dict[str, Any]) -> dict[str, int]:
    sessionmaker = ctx["audit_sessionmaker"]
    processed = 0
    failed = 0

    for _ in range(_BATCH_SIZE):
        event_id: UUID | None = None
        try:
            async with sessionmaker() as session:
                async with session.begin():
                    result = await session.exec(
                        select(AuditEventOutbox)
                        .where(
                            AuditEventOutbox.available_at <= datetime.now(timezone.utc)
                        )
                        .order_by(
                            AuditEventOutbox.created_at,
                            AuditEventOutbox.id,
                        )
                        .limit(1)
                        .with_for_update(skip_locked=True)
                    )
                    event = result.scalar_one_or_none()
                    if event is None:
                        break

                    event_id = event.id
                    session.add(
                        AuditLog(
                            id=event.id,
                            organization_id=event.organization_id,
                            actor_id=event.actor_id,
                            action=event.action,
                            resource_type=event.resource_type,
                            resource_id=event.resource_id,
                            details=event.details,
                            created_at=event.created_at,
                        )
                    )
                    await session.delete(event)
            processed += 1
        except Exception as exc:
            if event_id is None:
                raise
            attempts = await _record_failed_attempt(
                sessionmaker,
                event_id,
                exc,
            )
            failed += 1
            logger.exception(
                "Audit outbox event processing failed",
                extra={
                    "audit_outbox_event_id": str(event_id),
                    "attempt": attempts,
                },
            )

    return {"processed": processed, "failed": failed}
