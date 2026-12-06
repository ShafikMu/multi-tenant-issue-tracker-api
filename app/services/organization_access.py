from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.db.models.enums import ORG_ROLE_RANK, OrgRole
from app.db.models.organization import Organization, OrganizationMember
from app.db.session import set_rls_context


async def get_org(session: AsyncSession, org_id: UUID) -> Organization:
    org = await session.get(Organization, org_id)
    if org is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Organization not found",
        )
    return org


async def find_org_member(
    session: AsyncSession,
    org_id: UUID,
    user_id: UUID,
) -> OrganizationMember | None:
    result = await session.exec(
        select(OrganizationMember).where(
            OrganizationMember.organization_id == org_id,
            OrganizationMember.user_id == user_id,
        )
    )
    return result.scalar_one_or_none()


async def get_member(
    session: AsyncSession,
    org_id: UUID,
    user_id: UUID,
) -> OrganizationMember:
    member = await find_org_member(session, org_id, user_id)
    if member is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Organization member not found",
        )
    return member


async def lock_organization(
    session: AsyncSession,
    org_id: UUID,
    acting_user_id: UUID | None = None,
) -> Organization:
    if acting_user_id is not None:
        await set_rls_context(
            session,
            user_id=acting_user_id,
            organization_id=org_id,
        )
    org = await get_org(session, org_id)
    await session.exec(
        select(Organization.id).where(Organization.id == org_id).with_for_update()
    )
    return org


async def assert_org_role(
    session: AsyncSession,
    org_id: UUID,
    acting_user_id: UUID,
    minimum_role: OrgRole,
) -> OrganizationMember:
    member = await get_member(session, org_id, acting_user_id)
    if ORG_ROLE_RANK[member.role] < ORG_ROLE_RANK[minimum_role]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not permitted for this organization",
        )
    return member
