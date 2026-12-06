from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ProjectCreate(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    key: str = Field(min_length=2, max_length=10, pattern=r"^[A-Z][A-Z0-9]*$")
    description: str | None = Field(default=None, max_length=1000)


class ProjectUpdate(BaseModel):
    expected_version: int = Field(ge=1, description="Version returned by the last read")
    name: str | None = Field(default=None, min_length=2, max_length=100)
    key: str | None = Field(
        default=None, min_length=2, max_length=10, pattern=r"^[A-Z][A-Z0-9]*$"
    )
    description: str | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def validate_patch(self) -> "ProjectUpdate":
        changed_fields = self.model_fields_set - {"expected_version"}
        if not changed_fields:
            raise ValueError("At least one project field must be provided")

        for field in ("name", "key"):
            if field in changed_fields and getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        return self


class ProjectPublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    organization_id: UUID
    created_at: datetime
    version: int
    name: str
    key: str
    description: str | None
