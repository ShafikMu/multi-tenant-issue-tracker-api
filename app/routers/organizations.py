from uuid import UUID

from fastapi import APIRouter, Depends, status

from app.core.redis import READ_RATE_LIMIT, WRITE_RATE_LIMIT
from app.core.responses import (
    AUTH_401,
    CONFLICT_409,
    FORBIDDEN_403,
    NOT_FOUND_404,
    RATE_429,
)
from app.db.models.enums import OrgRole
from app.db.session import SessionDependency
from app.dependencies import CurrentUser, require_org_role
from app.schemas.organization import (
    OrganizationCreate,
    OrganizationMemberAdd,
    OrganizationMemberPublic,
    OrganizationMemberRoleUpdate,
    OrganizationPublic,
    OrganizationUpdate,
)
from app.schemas.pagination import Page, PaginationDependency
from app.services import org_service

router = APIRouter(prefix="/organizations", tags=["organizations"])

ORGANIZATION_READ_RESPONSES = {
    **AUTH_401,
    **FORBIDDEN_403,
    **NOT_FOUND_404,
    **RATE_429,
}

ORGANIZATION_MUTATION_RESPONSES = {
    **ORGANIZATION_READ_RESPONSES,
    **CONFLICT_409,
}


@router.post(
    "",
    response_model=OrganizationPublic,
    status_code=status.HTTP_201_CREATED,
    dependencies=[WRITE_RATE_LIMIT],
    responses={
        **AUTH_401,
        **CONFLICT_409,
        **RATE_429,
    },
)
async def create_organization(
    payload: OrganizationCreate,
    session: SessionDependency,
    current_user: CurrentUser,
) -> OrganizationPublic:
    return await org_service.create_organization(
        session,
        current_user,
        payload,
    )


@router.get(
    "",
    response_model=Page[OrganizationPublic],
    dependencies=[READ_RATE_LIMIT],
    responses={**AUTH_401, **RATE_429},
)
async def list_organizations(
    session: SessionDependency,
    current_user: CurrentUser,
    pagination: PaginationDependency,
) -> Page[OrganizationPublic]:
    items, total = await org_service.list_user_organizations(
        session,
        current_user.id,
        limit=pagination.limit,
        offset=pagination.offset,
    )
    return Page[OrganizationPublic](
        items=items,
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.get(
    "/{org_id}",
    response_model=OrganizationPublic,
    dependencies=[
        READ_RATE_LIMIT,
        Depends(require_org_role(OrgRole.MEMBER)),
    ],
    responses=ORGANIZATION_READ_RESPONSES,
)
async def get_organization(
    org_id: UUID,
    session: SessionDependency,
) -> OrganizationPublic:
    return await org_service.get_organization(session, org_id)


@router.patch(
    "/{org_id}",
    response_model=OrganizationPublic,
    dependencies=[
        WRITE_RATE_LIMIT,
        Depends(require_org_role(OrgRole.OWNER)),
    ],
    responses=ORGANIZATION_MUTATION_RESPONSES,
)
async def update_organization(
    org_id: UUID,
    payload: OrganizationUpdate,
    session: SessionDependency,
    current_user: CurrentUser,
) -> OrganizationPublic:
    return await org_service.update_organization(
        session,
        org_id,
        payload,
        current_user.id,
    )


@router.delete(
    "/{org_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[
        WRITE_RATE_LIMIT,
        Depends(require_org_role(OrgRole.OWNER)),
    ],
    responses={**ORGANIZATION_READ_RESPONSES, **RATE_429},
)
async def delete_organization(
    org_id: UUID,
    session: SessionDependency,
    current_user: CurrentUser,
) -> None:
    await org_service.delete_organization(
        session,
        org_id,
        current_user.id,
    )


@router.get(
    "/{org_id}/members",
    response_model=Page[OrganizationMemberPublic],
    dependencies=[
        READ_RATE_LIMIT,
        Depends(require_org_role(OrgRole.MEMBER)),
    ],
    responses=ORGANIZATION_READ_RESPONSES,
)
async def list_members(
    org_id: UUID,
    session: SessionDependency,
    pagination: PaginationDependency,
) -> Page[OrganizationMemberPublic]:
    items, total = await org_service.list_members(
        session,
        org_id,
        limit=pagination.limit,
        offset=pagination.offset,
    )
    return Page[OrganizationMemberPublic](
        items=items,
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.post(
    "/{org_id}/members",
    response_model=OrganizationMemberPublic,
    status_code=status.HTTP_201_CREATED,
    dependencies=[
        WRITE_RATE_LIMIT,
        Depends(require_org_role(OrgRole.ADMIN)),
    ],
    responses=ORGANIZATION_MUTATION_RESPONSES,
)
async def add_member(
    org_id: UUID,
    payload: OrganizationMemberAdd,
    session: SessionDependency,
    current_user: CurrentUser,
) -> OrganizationMemberPublic:
    return await org_service.add_member(
        session,
        org_id,
        payload,
        current_user.id,
    )


@router.patch(
    "/{org_id}/members/{user_id}",
    response_model=OrganizationMemberPublic,
    dependencies=[
        WRITE_RATE_LIMIT,
        Depends(require_org_role(OrgRole.ADMIN)),
    ],
    responses=ORGANIZATION_MUTATION_RESPONSES,
)
async def update_member_role(
    org_id: UUID,
    user_id: UUID,
    payload: OrganizationMemberRoleUpdate,
    session: SessionDependency,
    current_user: CurrentUser,
) -> OrganizationMemberPublic:
    return await org_service.update_member_role(
        session,
        org_id,
        user_id,
        payload,
        current_user.id,
    )


@router.delete(
    "/{org_id}/members/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[
        WRITE_RATE_LIMIT,
        Depends(require_org_role(OrgRole.ADMIN)),
    ],
    responses=ORGANIZATION_MUTATION_RESPONSES,
)
async def remove_member(
    org_id: UUID,
    user_id: UUID,
    session: SessionDependency,
    current_user: CurrentUser,
) -> None:
    await org_service.remove_member(
        session,
        org_id,
        user_id,
        current_user.id,
    )
