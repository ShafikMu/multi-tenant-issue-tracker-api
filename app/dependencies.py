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
from app.services.auth_service import is_auth_session_active
from app.services.organization_access import find_org_member

redis_client: redis.Redis = redis.from_url(settings.redis_url, decode_responses=True)


async def get_redis() -> redis.Redis:
    return redis_client


RedisDependency = Annotated[redis.Redis, Depends(get_redis)]

oauth2_schema = OAuth2PasswordBearer(tokenUrl="/auth/token")
ORG_403 = err_response(status.HTTP_403_FORBIDDEN, "Not Permitted for this organization")


def _credentials_exception() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "bearer"},
    )


async def _get_current_user(
    token: str,
    session: SessionDependency,
    redis_client: RedisDependency,
    *,
    force_database_check: bool,
) -> User:
    try:
        payload = decode_access_token(token)
        subject = payload.get("sub")
        session_subject = payload.get("sid")
        if not isinstance(subject, str) or not isinstance(session_subject, str):
            raise _credentials_exception()
        user_id = UUID(subject)
        auth_session_id = UUID(session_subject)
    except (InvalidTokenError, ValueError) as exc:
        raise _credentials_exception() from exc
    user = await session.get(User, user_id)
    if user is None or not user.is_active:
        raise _credentials_exception()
    if not await is_auth_session_active(
        session,
        redis_client,
        auth_session_id,
        user_id,
        force_database_check=force_database_check,
    ):
        raise _credentials_exception()
    await set_rls_context(session, user_id=user.id)
    return user


async def get_current_user(
    token: Annotated[str, Depends(oauth2_schema)],
    session: SessionDependency,
    redis_client: RedisDependency,
) -> User:
    return await _get_current_user(
        token,
        session,
        redis_client,
        force_database_check=False,
    )


async def get_current_user_fresh(
    token: Annotated[str, Depends(oauth2_schema)],
    session: SessionDependency,
    redis_client: RedisDependency,
) -> User:
    return await _get_current_user(
        token,
        session,
        redis_client,
        force_database_check=True,
    )


CurrentUser = Annotated[User, Depends(get_current_user)]
FreshCurrentUser = Annotated[User, Depends(get_current_user_fresh)]


def require_org_role(
    min_role: OrgRole,
) -> Callable[..., Coroutine[Any, Any, OrganizationMember]]:
    async def _dependency(
        org_id: Annotated[UUID, Path()],
        current_user: CurrentUser,
        session: SessionDependency,
        redis_client: RedisDependency,
        token: Annotated[str, Depends(oauth2_schema)],
    ) -> OrganizationMember:
        if ORG_ROLE_RANK[min_role] >= ORG_ROLE_RANK[OrgRole.ADMIN]:
            try:
                session_subject = decode_access_token(token).get("sid")
                if not isinstance(session_subject, str):
                    raise ValueError("Access token has no session identifier")
                session_id = UUID(session_subject)
            except (InvalidTokenError, ValueError) as exc:
                raise _credentials_exception() from exc
            if not await is_auth_session_active(
                session,
                redis_client,
                session_id,
                current_user.id,
                force_database_check=True,
            ):
                raise _credentials_exception()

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
