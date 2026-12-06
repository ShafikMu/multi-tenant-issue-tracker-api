import logging
import math
from datetime import UTC, datetime, timedelta
from uuid import UUID

import redis.asyncio as redis
from fastapi import HTTPException, status
from redis.exceptions import RedisError
from sqlalchemy import delete
from sqlalchemy.exc import IntegrityError
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.core.security import (
    create_access_token,
    create_refresh_token,
    dummy_hash,
    hash_password,
    hash_refresh_token,
    verify_password,
)
from app.db.models.auth_session import AuthSession, RefreshToken
from app.db.models.user import User
from app.schemas.user import Token, UserCreate

logger = logging.getLogger(__name__)


def auth_session_cache_key(session_id: UUID) -> str:
    return f"auth:session:{session_id}:active"


def auth_session_revocation_key(session_id: UUID) -> str:
    return f"auth:session:{session_id}:revoked"


def _invalid_refresh_token() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired refresh token",
        headers={"WWW-Authenticate": "Bearer"},
    )


async def _cache_session_revocation(
    redis_client: redis.Redis,
    auth_session: AuthSession,
) -> None:
    ttl = max(
        1, math.ceil((auth_session.expires_at - datetime.now(UTC)).total_seconds())
    )
    try:
        await redis_client.delete(auth_session_cache_key(auth_session.id))
    except RedisError:
        logger.warning("Could not clear the auth-session cache", exc_info=True)
    try:
        await redis_client.set(
            auth_session_revocation_key(auth_session.id),
            "1",
            ex=ttl,
        )
    except RedisError:
        logger.warning(
            "Could not cache auth-session revocation; PostgreSQL remains authoritative",
            exc_info=True,
        )


async def _purge_expired_auth_sessions(
    session: AsyncSession,
    now: datetime,
) -> None:
    await session.exec(
        delete(AuthSession).where(AuthSession.expires_at <= now)  # type: ignore[reportArgumentType]
    )


async def is_auth_session_active(
    session: AsyncSession,
    redis_client: redis.Redis,
    session_id: UUID,
    user_id: UUID,
    *,
    force_database_check: bool = False,
) -> bool:
    if not force_database_check:
        try:
            if await redis_client.get(auth_session_revocation_key(session_id)):
                return False
            if await redis_client.get(auth_session_cache_key(session_id)):
                return True
        except RedisError:
            logger.warning(
                "Redis unavailable during auth-session lookup; checking PostgreSQL",
                exc_info=True,
            )

    result = await session.exec(
        select(AuthSession).where(
            AuthSession.id == session_id,
            AuthSession.user_id == user_id,
        )
    )
    auth_session = result.one_or_none()
    now = datetime.now(UTC)
    if auth_session is None:
        return False
    if auth_session.revoked_at is not None or auth_session.expires_at <= now:
        if auth_session.revoked_at is not None and auth_session.expires_at > now:
            # Release the read transaction before updating Redis.
            await session.commit()
            await _cache_session_revocation(redis_client, auth_session)
        return False

    if not force_database_check:
        ttl = max(
            1,
            min(
                settings.auth_session_cache_ttl_seconds,
                math.ceil((auth_session.expires_at - now).total_seconds()),
            ),
        )
        # Release the read transaction before populating the Redis cache.
        await session.commit()
        try:
            await redis_client.set(auth_session_cache_key(session_id), "1", ex=ttl)
        except RedisError:
            logger.warning("Could not cache active auth session", exc_info=True)
    return True


def _is_email_unique_violation(exc: IntegrityError) -> bool:
    pending: list[BaseException] = [exc]
    if isinstance(exc.orig, BaseException):
        pending.append(exc.orig)
    visited: set[int] = set()
    while pending:
        error = pending.pop()
        if id(error) in visited:
            continue
        visited.add(id(error))

        diagnostic = getattr(error, "diag", None)
        if (
            getattr(error, "constraint_name", None) == "ix_users_email"
            or getattr(diagnostic, "constraint_name", None) == "ix_users_email"
        ):
            return True

        for related_error in (
            getattr(error, "__cause__", None),
            getattr(error, "__context__", None),
        ):
            if isinstance(related_error, BaseException):
                pending.append(related_error)
    return False


async def register_user(session: AsyncSession, payload: UserCreate) -> User:
    normalized_email = str(payload.email).strip().lower()
    result = await session.exec(select(User).where(User.email == normalized_email))
    if result.one_or_none() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email already registered",
        )

    user = User(
        email=normalized_email,
        full_name=payload.full_name,
        hashed_password=hash_password(payload.password),
    )
    session.add(user)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        if not _is_email_unique_violation(exc):
            raise
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email already registered",
        ) from exc
    await session.refresh(user)
    return user


async def authenticate_user(
    session: AsyncSession,
    email: str,
    password: str,
) -> User:
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Incorrect email or password",
        headers={"WWW-Authenticate": "Bearer"},
    )

    normalized_email = email.strip().lower()
    result = await session.exec(select(User).where(User.email == normalized_email))
    user = result.one_or_none()
    if user is None:
        verify_password(password, dummy_hash)
        raise credentials_exception
    if not verify_password(password, user.hashed_password):
        raise credentials_exception

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account is inactive",
        )

    return user


async def issue_token(
    session: AsyncSession,
    email: str,
    password: str,
) -> Token:
    user = await authenticate_user(session, email=email, password=password)
    now = datetime.now(UTC)
    await _purge_expired_auth_sessions(session, now)
    auth_session = AuthSession(
        user_id=user.id,
        expires_at=now + timedelta(days=settings.refresh_token_expire_days),
    )
    refresh_token = create_refresh_token()
    session.add(auth_session)
    session.add(
        RefreshToken(
            session_id=auth_session.id,
            token_hash=hash_refresh_token(refresh_token),
            expires_at=auth_session.expires_at,
        )
    )
    await session.commit()
    return Token(
        access_token=create_access_token(
            subject=user.id,
            session_id=auth_session.id,
        ),
        refresh_token=refresh_token,
    )


async def refresh_access_token(
    session: AsyncSession,
    redis_client: redis.Redis,
    raw_refresh_token: str,
) -> Token:
    now = datetime.now(UTC)
    await _purge_expired_auth_sessions(session, now)
    token_hash = hash_refresh_token(raw_refresh_token)
    token_result = await session.exec(
        select(RefreshToken).where(RefreshToken.token_hash == token_hash)
    )
    token_record = token_result.one_or_none()
    if token_record is None:
        raise _invalid_refresh_token()

    auth_session_result = await session.exec(
        select(AuthSession)
        .where(AuthSession.id == token_record.session_id)
        .with_for_update()
    )
    auth_session = auth_session_result.one_or_none()
    if auth_session is None:
        raise _invalid_refresh_token()

    locked_token_result = await session.exec(
        select(RefreshToken)
        .where(RefreshToken.id == token_record.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    token_record = locked_token_result.one_or_none()
    if (
        token_record is None
        or auth_session.revoked_at is not None
        or auth_session.expires_at <= now
        or token_record.expires_at <= now
    ):
        raise _invalid_refresh_token()

    if token_record.used_at is not None:
        auth_session.revoked_at = now
        await session.commit()
        await _cache_session_revocation(redis_client, auth_session)
        raise _invalid_refresh_token()

    user = await session.get(User, auth_session.user_id)
    if user is None or not user.is_active:
        auth_session.revoked_at = now
        await session.commit()
        await _cache_session_revocation(redis_client, auth_session)
        raise _invalid_refresh_token()

    rotated_token = create_refresh_token()
    token_record.used_at = now
    session.add(
        RefreshToken(
            session_id=auth_session.id,
            token_hash=hash_refresh_token(rotated_token),
            expires_at=auth_session.expires_at,
        )
    )
    await session.commit()
    return Token(
        access_token=create_access_token(
            subject=user.id,
            session_id=auth_session.id,
        ),
        refresh_token=rotated_token,
    )


async def revoke_refresh_session(
    session: AsyncSession,
    redis_client: redis.Redis,
    raw_refresh_token: str,
) -> None:
    token_result = await session.exec(
        select(RefreshToken).where(
            RefreshToken.token_hash == hash_refresh_token(raw_refresh_token)
        )
    )
    token_record = token_result.one_or_none()
    if token_record is None:
        return

    auth_session_result = await session.exec(
        select(AuthSession)
        .where(AuthSession.id == token_record.session_id)
        .with_for_update()
    )
    auth_session = auth_session_result.one_or_none()
    if auth_session is None or auth_session.revoked_at is not None:
        return

    auth_session.revoked_at = datetime.now(UTC)
    await session.commit()
    await _cache_session_revocation(redis_client, auth_session)


async def revoke_user_sessions(
    session: AsyncSession,
    redis_client: redis.Redis,
    user_id: UUID,
) -> None:
    now = datetime.now(UTC)
    result = await session.exec(
        select(AuthSession)
        .where(
            AuthSession.user_id == user_id,
            AuthSession.expires_at > now,
        )
        .with_for_update()
    )
    auth_sessions = [
        auth_session for auth_session in result.all() if auth_session.revoked_at is None
    ]
    if not auth_sessions:
        return

    for auth_session in auth_sessions:
        auth_session.revoked_at = now
    await session.commit()
    for auth_session in auth_sessions:
        await _cache_session_revocation(redis_client, auth_session)
