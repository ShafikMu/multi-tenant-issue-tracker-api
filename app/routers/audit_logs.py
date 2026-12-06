from uuid import UUID

from fastapi import APIRouter, Depends, Query

from app.core.redis import READ_RATE_LIMIT
from app.core.responses import AUTH_401, FORBIDDEN_403, NOT_FOUND_404, RATE_429
from app.db.models.enums import OrgRole
from app.db.session import SessionDependency
from app.dependencies import require_org_role
from app.schemas.audit_log import AuditLogPublic
from app.services.audit_log_service import list_audit_logs

router = APIRouter(prefix="/organizations/{org_id}/audit-logs", tags=["audit-logs"])


@router.get(
    "",
    response_model=list[AuditLogPublic],
    description=(
        "Audit entries are ingested asynchronously; recent mutations may take "
        "a few seconds to appear."
    ),
    dependencies=[
        READ_RATE_LIMIT,
        Depends(require_org_role(OrgRole.ADMIN)),
    ],
    responses={
        **AUTH_401,
        **FORBIDDEN_403,
        **NOT_FOUND_404,
        **RATE_429,
    },
)
async def get_audit_logs(
    org_id: UUID,
    session: SessionDependency,
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> list[AuditLogPublic]:
    return await list_audit_logs(
        session,
        org_id,
        limit=limit,
        offset=offset,
    )
