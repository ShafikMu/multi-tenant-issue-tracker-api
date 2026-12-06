from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from redis.exceptions import RedisError

from app.core.login_throttle import (
    account_backoff_seconds,
    clear_login_failures,
    record_failed_login,
)
from app.core.redis import rate_limit
from app.db.session import SessionDependency
from app.dependencies import RedisDependency
from app.schemas.user import Token, UserCreate, UserPublic
from app.services.auth_service import issue_token, register_user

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
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=AUTH_UNAVAILABLE_DETAIL,
        ) from exc
    return token
