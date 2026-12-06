from collections.abc import Callable, Coroutine
from typing import Annotated, Any
from uuid import UUID

import redis.asyncio as redis
from fastapi import Depends, HTTPException, Path, status
from fastapi.security import OAuth2PasswordBearer
from jwt.exceptions import InvalidTokenError

from app.core.config import settings
from app.core.responses import err_response
from app.core.security import decode_access_token
from app.db.models.enums import ORG_ROLE_RANK, OrgRole
from app.db.models.organization import OrganizationMember
from app.db.models.user import User
from app.db.session import SessionDependency, set_rls_context
from app.services.organization_access import find_org_member

redis_client: redis.Redis = redis.from_url(settings.redis_url, decode_responses=True)


async def get_redis() -> redis.Redis:
    return redis_client


RedisDependency = Annotated[redis.Redis, Depends(get_redis)]

oauth2_schema = OAuth2PasswordBearer(tokenUrl="/auth/token")
ORG_403 = err_response(status.HTTP_403_FORBIDDEN, "Not Permitted for this organization")


async def get_current_user(
    token: Annotated[str, Depends(oauth2_schema)], session: SessionDependency
) -> User:
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "bearer"},
    )
    try:
        payload = decode_access_token(token)
        subject = payload.get("sub")
        if subject is None:
            raise credentials_exception
        user_id = UUID(subject)
    except (InvalidTokenError, ValueError) as exc:
        raise credentials_exception from exc
    user = await session.get(User, user_id)
    if user is None or not user.is_active:
        raise credentials_exception
    await set_rls_context(session, user_id=user.id)
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_org_role(
    min_role: OrgRole,
) -> Callable[..., Coroutine[Any, Any, OrganizationMember]]:
    async def _dependency(
        org_id: Annotated[UUID, Path()],
        current_user: CurrentUser,
        session: SessionDependency,
    ) -> OrganizationMember:
        await set_rls_context(
            session,
            user_id=current_user.id,
            organization_id=org_id,
        )
        member = await find_org_member(session, org_id, current_user.id)
        if member is None or ORG_ROLE_RANK[member.role] < ORG_ROLE_RANK[min_role]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Not Permitted for this organization",
            )
        return member

    return _dependency
