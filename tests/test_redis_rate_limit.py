import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException, Request, status
from fastapi.security import OAuth2PasswordRequestForm
from redis.exceptions import ConnectionError as RedisConnectionError

from app.core.redis import READ_RATE_LIMIT
from app.routers.auth import LOGIN_RATE_LIMIT, REGISTER_RATE_LIMIT, login


class UnavailableRedis:
    async def eval(self, *_args: object, **_kwargs: object) -> int:
        raise RedisConnectionError("Redis unavailable")

    async def pttl(self, _key: str) -> int:
        raise RedisConnectionError("Redis unavailable")


class UnavailableRedisAfterBackoffCheck:
    async def eval(self, *_args: object, **_kwargs: object) -> int:
        raise RedisConnectionError("Redis unavailable")

    async def pttl(self, _key: str) -> int:
        return -2


class RateLimitedRedis:
    async def eval(self, *_args: object, **_kwargs: object) -> int:
        return 0


def request_for(path: str) -> Request:
    return Request(
        {
            "type": "http",
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": path,
            "raw_path": path.encode(),
            "query_string": b"",
            "headers": [],
            "client": ("127.0.0.1", 43127),
            "server": ("testserver", 80),
            "root_path": "",
            "route": SimpleNamespace(path=path),
        }
    )


@pytest.mark.asyncio
async def test_auth_rate_limits_fail_closed() -> None:
    for dependency in (LOGIN_RATE_LIMIT, REGISTER_RATE_LIMIT):
        assert dependency.dependency is not None
        with pytest.raises(HTTPException) as exc_info:
            await dependency.dependency(
                request_for("/auth/token"),
                UnavailableRedis(),
            )

        assert exc_info.value.status_code == status.HTTP_503_SERVICE_UNAVAILABLE


@pytest.mark.asyncio
async def test_exceeded_rate_limit_returns_retry_after() -> None:
    with pytest.raises(HTTPException) as exc_info:
        await READ_RATE_LIMIT.dependency(
            request_for("/organizations"),
            RateLimitedRedis(),
        )

    assert exc_info.value.status_code == status.HTTP_429_TOO_MANY_REQUESTS
    assert exc_info.value.headers == {"Retry-After": "60"}


@pytest.mark.asyncio
async def test_regular_rate_limit_fails_open_with_warning(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING):
        await READ_RATE_LIMIT.dependency(
            request_for("/organizations"),
            UnavailableRedis(),
        )

    assert "bypassing API rate limit" in caplog.text


@pytest.mark.asyncio
async def test_login_backoff_fails_closed_when_redis_is_unavailable() -> None:
    with pytest.raises(HTTPException) as exc_info:
        await login(
            session=AsyncMock(),
            redis_client=UnavailableRedis(),
            form_data=OAuth2PasswordRequestForm(
                username="user@example.com",
                password="password",
            ),
        )

    assert exc_info.value.status_code == status.HTTP_503_SERVICE_UNAVAILABLE


@pytest.mark.asyncio
async def test_login_failure_counter_fails_closed_when_redis_is_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.routers.auth.issue_token",
        AsyncMock(
            side_effect=HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid credentials",
            )
        ),
    )
    with pytest.raises(HTTPException) as exc_info:
        await login(
            session=AsyncMock(),
            redis_client=UnavailableRedisAfterBackoffCheck(),
            form_data=OAuth2PasswordRequestForm(
                username="user@example.com",
                password="wrong-password",
            ),
        )

    assert exc_info.value.status_code == status.HTTP_503_SERVICE_UNAVAILABLE


@pytest.mark.asyncio
async def test_login_counter_clear_fails_closed_when_redis_is_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.schemas.user import Token

    monkeypatch.setattr(
        "app.routers.auth.issue_token",
        AsyncMock(
            return_value=Token(
                access_token="test-token",
                refresh_token="test-refresh-token",
                token_type="bearer",
            )
        ),
    )
    revoke_session = AsyncMock()
    monkeypatch.setattr("app.routers.auth.revoke_refresh_session", revoke_session)
    with pytest.raises(HTTPException) as exc_info:
        await login(
            session=AsyncMock(),
            redis_client=UnavailableRedisAfterBackoffCheck(),
            form_data=OAuth2PasswordRequestForm(
                username="user@example.com",
                password="correct-password",
            ),
        )

    assert exc_info.value.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
    revoke_session.assert_awaited_once()
