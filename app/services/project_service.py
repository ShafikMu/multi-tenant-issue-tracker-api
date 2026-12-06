from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.responses import STALE_UPDATE_DETAIL
from app.db.models.enums import OrgRole
from app.db.models.project import Project
from app.db.session import set_rls_context
from app.schemas.project import ProjectCreate, ProjectUpdate
from app.services.audit_log_service import enqueue_audit_event
from app.services.organization_access import (
    assert_org_role,
    lock_organization,
)


async def get_project(
    session: AsyncSession,
    org_id: UUID,
    project_id: UUID,
) -> Project:
    result = await session.exec(
        select(Project).where(
            Project.id == project_id,
            Project.organization_id == org_id,
        )
    )
    project = result.scalar_one_or_none()
    if project is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found",
        )
    return project


async def create_project(
    session: AsyncSession,
    org_id: UUID,
    payload: ProjectCreate,
    acting_user_id: UUID,
) -> Project:
    await lock_organization(session, org_id, acting_user_id)
    await assert_org_role(session, org_id, acting_user_id, OrgRole.ADMIN)

    existing = await session.exec(
        select(Project.id).where(
            Project.organization_id == org_id,
            Project.key == payload.key,
        )
    )
    if existing.scalar_one_or_none() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A project with this key already exists in the organization",
        )

    project = Project(
        organization_id=org_id,
        name=payload.name.strip(),
        key=payload.key.strip(),
        description=(
            payload.description.strip() if payload.description is not None else None
        ),
    )
    session.add(project)
    enqueue_audit_event(
        session,
        organization_id=org_id,
        actor_id=acting_user_id,
        action="project.created",
        resource_type="project",
        resource_id=project.id,
        details={"fields": ["name", "key", "description"]},
    )
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Could not create project due to a conflict",
        ) from exc

    await set_rls_context(
        session,
        user_id=acting_user_id,
        organization_id=org_id,
    )
    await session.refresh(project)
    return project


async def list_projects(
    session: AsyncSession,
    org_id: UUID,
    *,
    limit: int,
    offset: int,
) -> tuple[list[Project], int]:
    count_result = await session.exec(
        select(func.count())
        .select_from(Project)
        .where(Project.organization_id == org_id)
    )
    result = await session.exec(
        select(Project)
        .where(Project.organization_id == org_id)
        .order_by(Project.created_at.desc(), Project.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return list(result.scalars().all()), int(count_result.scalar_one())


async def get_project_in_organization(
    session: AsyncSession,
    org_id: UUID,
    project_id: UUID,
) -> Project:
    return await get_project(session, org_id, project_id)


async def update_project(
    session: AsyncSession,
    org_id: UUID,
    project_id: UUID,
    payload: ProjectUpdate,
    acting_user_id: UUID,
) -> Project:
    await lock_organization(session, org_id, acting_user_id)
    await assert_org_role(session, org_id, acting_user_id, OrgRole.ADMIN)
    project = await get_project(session, org_id, project_id)

    if project.version != payload.expected_version:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=STALE_UPDATE_DETAIL,
        )

    changes: dict[str, object] = {}
    if payload.name is not None:
        changes["name"] = payload.name.strip()

    if "description" in payload.model_fields_set:
        changes["description"] = (
            payload.description.strip() if payload.description is not None else None
        )

    if payload.key is not None:
        key = payload.key.strip()
        if key != project.key:
            existing = await session.exec(
                select(Project.id).where(
                    Project.organization_id == org_id,
                    Project.key == key,
                    Project.id != project_id,
                )
            )
            if existing.scalar_one_or_none() is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="A project with this key already exists in the organization",
                )
            changes["key"] = key

    changes["version"] = Project.version + 1
    try:
        result = await session.exec(
            update(Project)
            .where(
                Project.id == project_id,
                Project.organization_id == org_id,
                Project.version == payload.expected_version,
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
            action="project.updated",
            resource_type="project",
            resource_id=project_id,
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
            detail="Could not update project due to a conflict",
        ) from exc

    await set_rls_context(
        session,
        user_id=acting_user_id,
        organization_id=org_id,
    )
    await session.refresh(project)
    return project


async def delete_project(
    session: AsyncSession,
    org_id: UUID,
    project_id: UUID,
    acting_user_id: UUID,
) -> None:
    await lock_organization(session, org_id, acting_user_id)
    await assert_org_role(session, org_id, acting_user_id, OrgRole.ADMIN)
    project = await get_project(session, org_id, project_id)

    enqueue_audit_event(
        session,
        organization_id=org_id,
        actor_id=acting_user_id,
        action="project.deleted",
        resource_type="project",
        resource_id=project_id,
    )
    await session.delete(project)
    await session.commit()
