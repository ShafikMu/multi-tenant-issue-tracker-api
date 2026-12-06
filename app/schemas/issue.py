from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..db.models.enums import IssuePriority, IssueStatus


class IssueCreate(BaseModel):
    title: str = Field(min_length=2, max_length=100)
    description: str | None = Field(default=None, max_length=1000)
    status: IssueStatus = IssueStatus.TODO
    priority: IssuePriority = IssuePriority.LOW
    assignee_id: UUID | None = None


class IssueUpdate(BaseModel):
    expected_version: int = Field(ge=1, description="Version returned by the last read")
    title: str | None = Field(default=None, min_length=2, max_length=100)
    description: str | None = Field(default=None, max_length=1000)
    status: IssueStatus | None = None
    priority: IssuePriority | None = None
    assignee_id: UUID | None = None

    @model_validator(mode="after")
    def validate_patch(self) -> "IssueUpdate":
        changed_fields = self.model_fields_set - {"expected_version"}
        if not changed_fields:
            raise ValueError("At least one issue field must be provided")

        for field in ("title", "status", "priority"):
            if field in changed_fields and getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        return self


class IssuePublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    organization_id: UUID
    title: str
    description: str | None
    status: IssueStatus
    priority: IssuePriority
    version: int
    created_at: datetime
    updated_at: datetime
    project_id: UUID
    reporter_id: UUID
    assignee_id: UUID | None
