from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.responses import STALE_UPDATE_DETAIL
from app.db.models.enums import OrgRole
from app.db.models.issue import Issue
from app.db.models.organization import OrganizationMember
from app.db.models.user import User
from app.db.session import set_rls_context
from app.schemas.issue import IssueCreate, IssueUpdate
from app.services.audit_log_service import enqueue_audit_event
from app.services.organization_access import (
    assert_org_role,
    lock_organization,
)
from app.services.project_service import get_project


async def get_issue(
    session: AsyncSession,
    org_id: UUID,
    project_id: UUID,
    issue_id: UUID,
) -> Issue:
    result = await session.exec(
        select(Issue).where(
            Issue.id == issue_id,
            Issue.organization_id == org_id,
            Issue.project_id == project_id,
        )
    )
    issue = result.scalar_one_or_none()
    if issue is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Issue not found",
        )
    return issue


async def assert_assignee_is_org_member(
    session: AsyncSession,
    org_id: UUID,
    assignee_id: UUID | None,
) -> None:
    if assignee_id is None:
        return

    user = await session.get(User, assignee_id)
    membership = await session.exec(
        select(OrganizationMember.user_id).where(
            OrganizationMember.organization_id == org_id,
            OrganizationMember.user_id == assignee_id,
        )
    )
    if user is None or not user.is_active or membership.scalar_one_or_none() is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Assignee must be an active member of this organization",
        )


async def create_issue(
    session: AsyncSession,
    org_id: UUID,
    project_id: UUID,
    payload: IssueCreate,
    acting_user_id: UUID,
) -> Issue:
    await lock_organization(session, org_id, acting_user_id)
    await assert_org_role(
        session,
        org_id,
        acting_user_id,
        OrgRole.MEMBER,
    )
    await get_project(session, org_id, project_id)
    await assert_assignee_is_org_member(
        session,
        org_id,
        payload.assignee_id,
    )

    issue = Issue(
        organization_id=org_id,
        project_id=project_id,
        reporter_id=acting_user_id,
        title=payload.title.strip(),
        description=(
            payload.description.strip() if payload.description is not None else None
        ),
        status=payload.status,
        priority=payload.priority,
        assignee_id=payload.assignee_id,
    )
    session.add(issue)
    enqueue_audit_event(
        session,
        organization_id=org_id,
        actor_id=acting_user_id,
        action="issue.created",
        resource_type="issue",
        resource_id=issue.id,
        details={
            "fields": [
                "title",
                "description",
                "status",
                "priority",
                "assignee_id",
            ]
        },
    )
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Could not create issue due to a conflict",
        ) from exc

    await set_rls_context(
        session,
        user_id=acting_user_id,
        organization_id=org_id,
    )
    await session.refresh(issue)
    return issue


async def list_issues(
    session: AsyncSession,
    org_id: UUID,
    project_id: UUID,
    *,
    limit: int,
    offset: int,
) -> tuple[list[Issue], int]:
    await get_project(session, org_id, project_id)
    count_result = await session.exec(
        select(func.count())
        .select_from(Issue)
        .where(
            Issue.organization_id == org_id,
            Issue.project_id == project_id,
        )
    )
    result = await session.exec(
        select(Issue)
        .where(
            Issue.organization_id == org_id,
            Issue.project_id == project_id,
        )
        .order_by(Issue.updated_at.desc(), Issue.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return list(result.scalars().all()), int(count_result.scalar_one())


async def get_issue_in_project(
    session: AsyncSession,
    org_id: UUID,
    project_id: UUID,
    issue_id: UUID,
) -> Issue:
    await get_project(session, org_id, project_id)
    return await get_issue(session, org_id, project_id, issue_id)


async def update_issue(
    session: AsyncSession,
    org_id: UUID,
    project_id: UUID,
    issue_id: UUID,
    payload: IssueUpdate,
    acting_user_id: UUID,
) -> Issue:
    await lock_organization(session, org_id, acting_user_id)
    await assert_org_role(
        session,
        org_id,
        acting_user_id,
        OrgRole.MEMBER,
    )
    await get_project(session, org_id, project_id)
    issue = await get_issue(session, org_id, project_id, issue_id)

    if issue.version != payload.expected_version:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=STALE_UPDATE_DETAIL,
        )

    changes = payload.model_dump(
        exclude={"expected_version"},
        exclude_unset=True,
    )
    if "title" in changes:
        changes["title"] = changes["title"].strip()
    if "description" in changes and changes["description"] is not None:
        changes["description"] = changes["description"].strip()
    if "assignee_id" in changes:
        await assert_assignee_is_org_member(
            session,
            org_id,
            changes["assignee_id"],
        )

    changed_fields = sorted(changes)
    changes["version"] = Issue.version + 1
    changes["updated_at"] = func.now()
    try:
        result = await session.exec(
            update(Issue)
            .where(
                Issue.id == issue_id,
                Issue.organization_id == org_id,
                Issue.project_id == project_id,
                Issue.version == payload.expected_version,
            )
            .values(**changes)
            .execution_options(synchronize_session=False)
        )
        if result.rowcount != 1:
            await session.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=STALE_UPDATE_DETAIL,
            )
        enqueue_audit_event(
            session,
            organization_id=org_id,
            actor_id=acting_user_id,
            action="issue.updated",
            resource_type="issue",
            resource_id=issue_id,
            details={"fields": changed_fields},
        )
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Could not update issue due to a conflict",
        ) from exc

    await set_rls_context(
        session,
        user_id=acting_user_id,
        organization_id=org_id,
    )
    await session.refresh(issue)
    return issue


async def delete_issue(
    session: AsyncSession,
    org_id: UUID,
    project_id: UUID,
    issue_id: UUID,
    acting_user_id: UUID,
) -> None:
    await lock_organization(session, org_id, acting_user_id)
    await assert_org_role(
        session,
        org_id,
        acting_user_id,
        OrgRole.ADMIN,
    )
    await get_project(session, org_id, project_id)

    result = await session.exec(
        delete(Issue).where(
            Issue.id == issue_id,
            Issue.organization_id == org_id,
            Issue.project_id == project_id,
        )
    )
    if result.rowcount != 1:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Issue not found",
        )
    enqueue_audit_event(
        session,
        organization_id=org_id,
        actor_id=acting_user_id,
        action="issue.deleted",
        resource_type="issue",
        resource_id=issue_id,
    )
    await session.commit()
