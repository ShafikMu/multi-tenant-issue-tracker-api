from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import func, update
from sqlalchemy.exc import IntegrityError
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.responses import STALE_UPDATE_DETAIL
from app.db.models.enums import OrgRole
from app.db.models.organization import Organization, OrganizationMember
from app.db.models.user import User
from app.db.session import set_rls_context
from app.schemas.organization import (
    OrganizationCreate,
    OrganizationMemberAdd,
    OrganizationMemberRoleUpdate,
    OrganizationUpdate,
)
from app.services.audit_log_service import enqueue_audit_event
from app.services.organization_access import (
    assert_org_role,
    get_member,
    get_org,
    lock_organization,
)

SLUG_CONFLICT_DETAIL = "An organization with this slug already exists"


def normalize_slug(slug: str) -> str:
    return slug.strip().lower()


async def org_owner_count(session: AsyncSession, org_id: UUID) -> int:
    result = await session.exec(
        select(func.count())
        .select_from(OrganizationMember)
        .where(
            OrganizationMember.organization_id == org_id,
            OrganizationMember.role == OrgRole.OWNER,
        )
    )
    return int(result.one())


async def assert_owner_will_remain(
    session: AsyncSession,
    org_id: UUID,
    member: OrganizationMember,
    new_role: OrgRole | None = None,
) -> None:
    if member.role != OrgRole.OWNER:
        return
    if new_role == OrgRole.OWNER:
        return

    owner_count = await org_owner_count(session, org_id)
    if owner_count <= 1:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot remove or demote the last owner of the organization",
        )


async def commit_with_slug_conflict(session: AsyncSession) -> None:
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=SLUG_CONFLICT_DETAIL,
        ) from exc


async def create_organization(
    session: AsyncSession,
    owner_user: User,
    payload: OrganizationCreate,
) -> Organization:
    slug = normalize_slug(payload.slug)

    existing = await session.exec(
        select(Organization.id).where(Organization.slug == slug)
    )
    if existing.one_or_none() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=SLUG_CONFLICT_DETAIL,
        )

    org = Organization(
        name=payload.name.strip(),
        slug=slug,
    )
    membership = OrganizationMember(
        organization_id=org.id,
        user_id=owner_user.id,
        role=OrgRole.OWNER,
    )

    session.add(org)
    await set_rls_context(
        session,
        user_id=owner_user.id,
        organization_id=org.id,
    )
    session.add(membership)
    enqueue_audit_event(
        session,
        organization_id=org.id,
        actor_id=owner_user.id,
        action="organization.created",
        resource_type="organization",
        resource_id=org.id,
        details={"fields": ["name", "slug"]},
    )
    await commit_with_slug_conflict(session)
    await set_rls_context(
        session,
        user_id=owner_user.id,
        organization_id=org.id,
    )
    await session.refresh(org)
    return org


async def list_user_organizations(
    session: AsyncSession,
    user_id: UUID,
    *,
    limit: int,
    offset: int,
) -> tuple[list[Organization], int]:
    await set_rls_context(session, user_id=user_id)
    count_result = await session.exec(
        select(func.count())
        .select_from(Organization)
        .join(
            OrganizationMember,
            col(OrganizationMember.organization_id) == col(Organization.id),
        )
        .where(OrganizationMember.user_id == user_id)
    )
    result = await session.exec(
        select(Organization)
        .join(
            OrganizationMember,
            col(OrganizationMember.organization_id) == col(Organization.id),
        )
        .where(OrganizationMember.user_id == user_id)
        .order_by(
            col(Organization.created_at).desc(),
            col(Organization.id).desc(),
        )
        .limit(limit)
        .offset(offset)
    )
    return list(result.all()), int(count_result.one())


async def get_organization(
    session: AsyncSession,
    org_id: UUID,
) -> Organization:
    return await get_org(session, org_id)


async def update_organization(
    session: AsyncSession,
    org_id: UUID,
    payload: OrganizationUpdate,
    acting_user_id: UUID,
) -> Organization:
    org = await lock_organization(session, org_id, acting_user_id)
    await assert_org_role(
        session,
        org_id,
        acting_user_id,
        OrgRole.OWNER,
    )

    if org.version != payload.expected_version:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=STALE_UPDATE_DETAIL,
        )

    changes: dict[str, object] = {}
    if payload.name is not None:
        changes["name"] = payload.name.strip()

    if payload.slug is not None:
        slug = normalize_slug(payload.slug)
        if slug != org.slug:
            existing = await session.exec(
                select(Organization.id).where(
                    Organization.slug == slug,
                    Organization.id != org_id,
                )
            )
            if existing.one_or_none() is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=SLUG_CONFLICT_DETAIL,
                )
            changes["slug"] = slug

    changes["version"] = Organization.version + 1
    try:
        result = await session.exec(
            update(Organization)
            .where(
                col(Organization.id) == org_id,
                col(Organization.version) == payload.expected_version,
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
            action="organization.updated",
            resource_type="organization",
            resource_id=org_id,
            details={
                "fields": sorted(
                    field_name for field_name in changes if field_name != "version"
                )
            },
        )
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=SLUG_CONFLICT_DETAIL,
        ) from exc
    await set_rls_context(
        session,
        user_id=acting_user_id,
        organization_id=org_id,
    )
    await session.refresh(org)
    return org


async def delete_organization(
    session: AsyncSession,
    org_id: UUID,
    acting_user_id: UUID,
) -> None:
    org = await lock_organization(session, org_id, acting_user_id)
    await assert_org_role(
        session,
        org_id,
        acting_user_id,
        OrgRole.OWNER,
    )
    enqueue_audit_event(
        session,
        organization_id=org_id,
        actor_id=acting_user_id,
        action="organization.deleted",
        resource_type="organization",
        resource_id=org_id,
    )
    await session.delete(org)
    await session.commit()


async def list_members(
    session: AsyncSession,
    org_id: UUID,
    *,
    limit: int,
    offset: int,
) -> tuple[list[OrganizationMember], int]:
    await get_org(session, org_id)
    count_result = await session.exec(
        select(func.count())
        .select_from(OrganizationMember)
        .where(OrganizationMember.organization_id == org_id)
    )
    result = await session.exec(
        select(OrganizationMember)
        .where(OrganizationMember.organization_id == org_id)
        .order_by(
            col(OrganizationMember.joined_at).asc(),
            col(OrganizationMember.user_id).asc(),
        )
        .limit(limit)
        .offset(offset)
    )
    return list(result.all()), int(count_result.one())


async def add_member(
    session: AsyncSession,
    org_id: UUID,
    payload: OrganizationMemberAdd,
    acting_user_id: UUID,
) -> OrganizationMember:
    await lock_organization(session, org_id, acting_user_id)
    acting_member = await assert_org_role(
        session,
        org_id,
        acting_user_id,
        OrgRole.ADMIN,
    )
    if payload.role == OrgRole.OWNER and acting_member.role != OrgRole.OWNER:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only organization owners can assign the owner role",
        )

    target_user = await session.get(User, payload.user_id)
    if target_user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Target user not found",
        )

    existing = await session.exec(
        select(OrganizationMember).where(
            OrganizationMember.organization_id == org_id,
            OrganizationMember.user_id == payload.user_id,
        )
    )
    if existing.one_or_none() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="User is already a member of this organization",
        )

    member = OrganizationMember(
        organization_id=org_id,
        user_id=payload.user_id,
        role=payload.role,
    )
    session.add(member)
    enqueue_audit_event(
        session,
        organization_id=org_id,
        actor_id=acting_user_id,
        action="organization.member_added",
        resource_type="organization_member",
        resource_id=payload.user_id,
        details={"role": payload.role.value},
    )

    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Could not add member due to a conflict",
        ) from exc

    await set_rls_context(
        session,
        user_id=acting_user_id,
        organization_id=org_id,
    )
    await session.refresh(member)
    return member


async def update_member_role(
    session: AsyncSession,
    org_id: UUID,
    target_user_id: UUID,
    payload: OrganizationMemberRoleUpdate,
    acting_user_id: UUID,
) -> OrganizationMember:
    await lock_organization(session, org_id, acting_user_id)
    acting_member = await assert_org_role(
        session,
        org_id,
        acting_user_id,
        OrgRole.ADMIN,
    )
    member = await get_member(session, org_id, target_user_id)

    if member.version != payload.expected_version:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=STALE_UPDATE_DETAIL,
        )

    if member.role == OrgRole.OWNER and acting_member.role != OrgRole.OWNER:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only organization owners can change owner roles",
        )
    if payload.role == OrgRole.OWNER and acting_member.role != OrgRole.OWNER:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only organization owners can assign the owner role",
        )

    await assert_owner_will_remain(
        session,
        org_id,
        member,
        new_role=payload.role,
    )

    result = await session.exec(
        update(OrganizationMember)
        .where(
            col(OrganizationMember.organization_id) == org_id,
            col(OrganizationMember.user_id) == target_user_id,
            col(OrganizationMember.version) == payload.expected_version,
        )
        .values(
            role=payload.role,
            version=OrganizationMember.version + 1,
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
        action="organization.member_role_updated",
        resource_type="organization_member",
        resource_id=target_user_id,
        details={
            "old_role": member.role.value,
            "new_role": payload.role.value,
        },
    )
    await session.commit()
    await set_rls_context(
        session,
        user_id=acting_user_id,
        organization_id=org_id,
    )
    await session.refresh(member)
    return member


async def remove_member(
    session: AsyncSession,
    org_id: UUID,
    target_user_id: UUID,
    acting_user_id: UUID,
) -> None:
    await lock_organization(session, org_id, acting_user_id)
    acting_member = await assert_org_role(
        session,
        org_id,
        acting_user_id,
        OrgRole.ADMIN,
    )
    member = await get_member(session, org_id, target_user_id)

    if member.role == OrgRole.OWNER and acting_member.role != OrgRole.OWNER:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only organization owners can remove other owners",
        )

    await assert_owner_will_remain(session, org_id, member)

    enqueue_audit_event(
        session,
        organization_id=org_id,
        actor_id=acting_user_id,
        action="organization.member_removed",
        resource_type="organization_member",
        resource_id=target_user_id,
        details={"role": member.role.value},
    )
    await session.delete(member)
    await session.commit()
