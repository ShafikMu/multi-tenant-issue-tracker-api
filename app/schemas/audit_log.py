from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class AuditLogPublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    organization_id: UUID
    actor_id: UUID | None
    action: str
    resource_type: str
    resource_id: UUID
    details: dict[str, Any]
    created_at: datetime
