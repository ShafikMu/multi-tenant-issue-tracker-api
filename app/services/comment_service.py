from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.responses import STALE_UPDATE_DETAIL
from app.db.models.comment import Comment
from app.db.models.enums import ORG_ROLE_RANK, OrgRole
from app.db.models.organization import OrganizationMember
from app.db.session import set_rls_context
from app.schemas.comment import CommentCreate, CommentUpdate
from app.services.audit_log_service import enqueue_audit_event
from app.services.issue_service import get_issue
from app.services.organization_access import (
    assert_org_role,
    lock_organization,
)


async def get_comment(
    session: AsyncSession,
    org_id: UUID,
    issue_id: UUID,
    comment_id: UUID,
) -> Comment:
    result = await session.exec(
        select(Comment).where(
            Comment.id == comment_id,
            Comment.organization_id == org_id,
            Comment.issue_id == issue_id,
        )
    )
    comment = result.scalar_one_or_none()
    if comment is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Comment not found",
        )
    return comment


def assert_can_moderate_comment(
    member: OrganizationMember,
    comment: Comment,
    acting_user_id: UUID,
) -> None:
    if (
        comment.author_id != acting_user_id
        and ORG_ROLE_RANK[member.role] < ORG_ROLE_RANK[OrgRole.ADMIN]
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the comment author or an organization admin can modify this comment",
        )


async def create_comment(
    session: AsyncSession,
    org_id: UUID,
    project_id: UUID,
    issue_id: UUID,
    payload: CommentCreate,
    acting_user_id: UUID,
) -> Comment:
    await lock_organization(session, org_id, acting_user_id)
    await assert_org_role(
        session,
        org_id,
        acting_user_id,
        OrgRole.MEMBER,
    )
    await get_issue(
        session,
        org_id,
        project_id,
        issue_id,
    )
    comment = Comment(
        issue_id=issue_id,
        organization_id=org_id,
        author_id=acting_user_id,
        body=payload.body.strip(),
    )
    session.add(comment)
    enqueue_audit_event(
        session,
        organization_id=org_id,
        actor_id=acting_user_id,
        action="comment.created",
        resource_type="comment",
        resource_id=comment.id,
        details={"fields": ["body"]},
    )
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Could not create comment due to a conflict",
        ) from exc

    await set_rls_context(
        session,
        user_id=acting_user_id,
        organization_id=org_id,
    )
    await session.refresh(comment)
    return comment


async def list_comments(
    session: AsyncSession,
    org_id: UUID,
    project_id: UUID,
    issue_id: UUID,
    *,
    limit: int,
    offset: int,
) -> tuple[list[Comment], int]:
    await get_issue(
        session,
        org_id,
        project_id,
        issue_id,
    )
    count_result = await session.exec(
        select(func.count())
        .select_from(Comment)
        .where(
            Comment.organization_id == org_id,
            Comment.issue_id == issue_id,
        )
    )
    result = await session.exec(
        select(Comment)
        .where(
            Comment.organization_id == org_id,
            Comment.issue_id == issue_id,
        )
        .order_by(Comment.created_at.asc(), Comment.id.asc())
        .limit(limit)
        .offset(offset)
    )
    return list(result.scalars().all()), int(count_result.scalar_one())


async def get_comment_in_issue(
    session: AsyncSession,
    org_id: UUID,
    project_id: UUID,
    issue_id: UUID,
    comment_id: UUID,
) -> Comment:
    await get_issue(
        session,
        org_id,
        project_id,
        issue_id,
    )
    return await get_comment(session, org_id, issue_id, comment_id)


async def update_comment(
    session: AsyncSession,
    org_id: UUID,
    project_id: UUID,
    issue_id: UUID,
    comment_id: UUID,
    payload: CommentUpdate,
    acting_user_id: UUID,
) -> Comment:
    await lock_organization(session, org_id, acting_user_id)
    member = await assert_org_role(
        session,
        org_id,
        acting_user_id,
        OrgRole.MEMBER,
    )
    await get_issue(
        session,
        org_id,
        project_id,
        issue_id,
    )
    comment = await get_comment(session, org_id, issue_id, comment_id)
    assert_can_moderate_comment(member, comment, acting_user_id)

    if comment.version != payload.expected_version:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=STALE_UPDATE_DETAIL,
        )

    result = await session.exec(
        update(Comment)
        .where(
            Comment.id == comment_id,
            Comment.organization_id == org_id,
            Comment.issue_id == issue_id,
            Comment.version == payload.expected_version,
        )
        .values(
            body=payload.body.strip(),
            version=Comment.version + 1,
            updated_at=func.now(),
        )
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
        action="comment.updated",
        resource_type="comment",
        resource_id=comment_id,
        details={"fields": ["body"]},
    )
    await session.commit()
    await set_rls_context(
        session,
        user_id=acting_user_id,
        organization_id=org_id,
    )
    await session.refresh(comment)
    return comment


async def delete_comment(
    session: AsyncSession,
    org_id: UUID,
    project_id: UUID,
    issue_id: UUID,
    comment_id: UUID,
    acting_user_id: UUID,
) -> None:
    await lock_organization(session, org_id, acting_user_id)
    member = await assert_org_role(
        session,
        org_id,
        acting_user_id,
        OrgRole.MEMBER,
    )
    await get_issue(
        session,
        org_id,
        project_id,
        issue_id,
    )
    comment = await get_comment(session, org_id, issue_id, comment_id)
    assert_can_moderate_comment(member, comment, acting_user_id)

    result = await session.exec(
        delete(Comment).where(
            Comment.id == comment_id,
            Comment.organization_id == org_id,
            Comment.issue_id == issue_id,
        )
    )
    if result.rowcount != 1:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Comment not found",
        )
    enqueue_audit_event(
        session,
        organization_id=org_id,
        actor_id=acting_user_id,
        action="comment.deleted",
        resource_type="comment",
        resource_id=comment_id,
    )
    await session.commit()
