from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.security import (
    create_access_token,
    dummy_hash,
    hash_password,
    verify_password,
)
from app.db.models.user import User
from app.schemas.user import Token, UserCreate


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
    token = create_access_token(subject=user.id)
    return Token(access_token=token, token_type="bearer")
