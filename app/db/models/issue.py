import uuid
from datetime import datetime, timezone
from typing import TYPE_CHECKING

from sqlmodel import (
    Column,
    DateTime,
    Field,
    ForeignKey,
    Integer,
    Relationship,
    SQLModel,
    func,
)

from .enums import IssuePriority, IssueStatus

if TYPE_CHECKING:
    from .comment import Comment
    from .project import Project
    from .user import User


class Issue(SQLModel, table=True):
    __tablename__ = "issues"
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    title: str = Field(max_length=100)
    description: str | None = Field(default=None, max_length=1000)
    status: IssueStatus = Field(default=IssueStatus.TODO)
    priority: IssuePriority = Field(default=IssuePriority.LOW)
    version: int = Field(
        default=1, sa_column=Column(Integer, nullable=False, server_default="1")
    )
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        sa_type=DateTime(timezone=True),
        sa_column_kwargs={"server_default": func.now()},
    )
    updated_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        sa_type=DateTime(timezone=True),
        sa_column_kwargs={"server_default": func.now(), "onupdate": func.now()},
    )
    organization_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
        )
    )
    reporter_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    )
    assignee_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
        )
    )

    project: "Project" = Relationship(back_populates="issues")
    reporter: "User" = Relationship(
        back_populates="reported_issues",
        sa_relationship_kwargs={"foreign_keys": "[Issue.reporter_id]"},
    )
    assignee: "User" = Relationship(
        back_populates="assigned_issues",
        sa_relationship_kwargs={"foreign_keys": "[Issue.assignee_id]"},
    )
    comments: list["Comment"] = Relationship(
        back_populates="issue",
        sa_relationship_kwargs={"cascade": "all, delete-orphan"},
    )
