import uuid
from datetime import datetime, timezone
from typing import TYPE_CHECKING

from sqlmodel import DateTime, Field, Relationship, SQLModel, func

if TYPE_CHECKING:
    from ..models.organization import OrganizationMember
    from .comment import Comment
    from .issue import Issue


class User(SQLModel, table=True):
    __tablename__ = "users"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    email: str = Field(unique=True, index=True, max_length=255)
    full_name: str = Field(max_length=120)
    hashed_password: str = Field(max_length=255)
    is_active: bool = Field(default=True)
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        sa_type=DateTime(timezone=True),
        sa_column_kwargs={"server_default": func.now()},
    )
    memberships: list["OrganizationMember"] = Relationship(back_populates="user")
    reported_issues: list["Issue"] = Relationship(
        back_populates="reporter",
        sa_relationship_kwargs={"foreign_keys": "[Issue.reporter_id]"},
    )
    assigned_issues: list["Issue"] = Relationship(
        back_populates="assignee",
        sa_relationship_kwargs={"foreign_keys": "[Issue.assignee_id]"},
    )
    comments: list["Comment"] = Relationship(back_populates="author")
