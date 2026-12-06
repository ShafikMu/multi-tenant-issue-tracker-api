from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..db.models.enums import OrgRole


class OrganizationCreate(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    slug: str = Field(
        min_length=2, max_length=60, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$"
    )


class OrganizationUpdate(BaseModel):
    expected_version: int = Field(ge=1, description="Version returned by the last read")
    name: str | None = Field(default=None, min_length=2, max_length=100)
    slug: str | None = Field(
        default=None, min_length=2, max_length=60, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$"
    )

    @model_validator(mode="after")
    def validate_patch(self) -> "OrganizationUpdate":
        changed_fields = self.model_fields_set - {"expected_version"}
        if not changed_fields:
            raise ValueError("At least one organization field must be provided")

        for field in ("name", "slug"):
            if field in changed_fields and getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        return self


class OrganizationPublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    name: str
    slug: str
    version: int
    created_at: datetime


class OrganizationMemberAdd(BaseModel):
    user_id: UUID
    role: OrgRole = OrgRole.MEMBER


class OrganizationMemberRoleUpdate(BaseModel):
    expected_version: int = Field(ge=1, description="Version returned by the last read")
    role: OrgRole


class OrganizationMemberPublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    user_id: UUID
    organization_id: UUID
    role: OrgRole
    version: int
    joined_at: datetime
