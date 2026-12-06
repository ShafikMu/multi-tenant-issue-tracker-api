from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from redis.exceptions import RedisError

from app.core.login_throttle import (
    account_backoff_seconds,
    clear_login_failures,
    record_failed_login,
)
from app.core.redis import WRITE_RATE_LIMIT, rate_limit
from app.db.session import SessionDependency
from app.dependencies import FreshCurrentUser, RedisDependency
from app.schemas.user import RefreshTokenRequest, Token, UserCreate, UserPublic
from app.services.auth_service import (
    issue_token,
    refresh_access_token,
    register_user,
    revoke_refresh_session,
    revoke_user_sessions,
)

router = APIRouter(prefix="/auth", tags=["auth"])

REGISTER_RATE_LIMIT = rate_limit(
    max_requests=5,
    window_seconds=60,
    fail_closed=True,
)
LOGIN_RATE_LIMIT = rate_limit(
    max_requests=10,
    window_seconds=60,
    fail_closed=True,
)

LOGIN_BACKOFF_DETAIL = "Unable to sign in right now. Try again later."
AUTH_UNAVAILABLE_DETAIL = "Authentication temporarily unavailable"


@router.post(
    "/register",
    response_model=UserPublic,
    status_code=status.HTTP_201_CREATED,
    dependencies=[REGISTER_RATE_LIMIT],
    responses={
        409: {"description": "Email already registered"},
        429: {"description": "Rate limit exceeded"},
        503: {"description": "Authentication rate limiting is unavailable"},
    },
)
async def register(
    payload: UserCreate,
    session: SessionDependency,
) -> UserPublic:
    return await register_user(session, payload)


@router.post(
    "/token",
    response_model=Token,
    dependencies=[LOGIN_RATE_LIMIT],
    responses={
        401: {"description": "Invalid email or password"},
        403: {"description": "User account is inactive"},
        429: {"description": "Rate limit or temporary account backoff"},
        503: {"description": "Authentication rate limiting is unavailable"},
    },
)
async def login(
    session: SessionDependency,
    redis_client: RedisDependency,
    form_data: OAuth2PasswordRequestForm = Depends(),
) -> Token:
    try:
        wait_seconds = await account_backoff_seconds(
            redis_client,
            form_data.username,
        )
    except RedisError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=AUTH_UNAVAILABLE_DETAIL,
        ) from exc

    if wait_seconds > 0:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=LOGIN_BACKOFF_DETAIL,
            headers={"Retry-After": str(wait_seconds)},
        )

    try:
        token = await issue_token(
            session,
            email=form_data.username,
            password=form_data.password,
        )
    except HTTPException as exc:
        if exc.status_code != status.HTTP_401_UNAUTHORIZED:
            raise
        try:
            wait_seconds = await record_failed_login(
                redis_client,
                form_data.username,
            )
        except RedisError as redis_exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=AUTH_UNAVAILABLE_DETAIL,
            ) from redis_exc

        if wait_seconds > 0:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=LOGIN_BACKOFF_DETAIL,
                headers={"Retry-After": str(wait_seconds)},
            ) from exc
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    try:
        await clear_login_failures(redis_client, form_data.username)
    except RedisError as exc:
        await revoke_refresh_session(
            session,
            redis_client,
            token.refresh_token,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=AUTH_UNAVAILABLE_DETAIL,
        ) from exc
    return token


@router.post(
    "/refresh",
    response_model=Token,
    dependencies=[LOGIN_RATE_LIMIT],
    responses={
        401: {"description": "Refresh token is invalid or expired"},
        429: {"description": "Rate limit exceeded"},
        503: {"description": "Authentication rate limiting is unavailable"},
    },
)
async def refresh(
    payload: RefreshTokenRequest,
    session: SessionDependency,
    redis_client: RedisDependency,
) -> Token:
    return await refresh_access_token(
        session,
        redis_client,
        payload.refresh_token,
    )


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[WRITE_RATE_LIMIT],
)
async def logout(
    payload: RefreshTokenRequest,
    session: SessionDependency,
    redis_client: RedisDependency,
) -> None:
    await revoke_refresh_session(
        session,
        redis_client,
        payload.refresh_token,
    )


@router.post(
    "/logout-all",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[WRITE_RATE_LIMIT],
)
async def logout_all(
    current_user: FreshCurrentUser,
    session: SessionDependency,
    redis_client: RedisDependency,
) -> None:
    await revoke_user_sessions(session, redis_client, current_user.id)
