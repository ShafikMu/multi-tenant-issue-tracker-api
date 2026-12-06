from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class CommentCreate(BaseModel):
    body: str = Field(min_length=1, max_length=3000)

    @field_validator("body")
    @classmethod
    def body_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Comment body cannot be blank")
        return value


class CommentUpdate(BaseModel):
    expected_version: int = Field(ge=1, description="Version returned by the last read")
    body: str = Field(min_length=1, max_length=3000)

    @field_validator("body")
    @classmethod
    def body_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Comment body cannot be blank")
        return value


class CommentPublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    issue_id: UUID
    organization_id: UUID
    author_id: UUID
    body: str
    version: int
    created_at: datetime
    updated_at: datetime
