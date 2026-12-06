import logging
import time
import uuid

import redis.asyncio as redis
from fastapi import Depends, HTTPException, Request, status
from redis.exceptions import RedisError

from app.dependencies import RedisDependency

logger = logging.getLogger(__name__)

_SLIDING_WINDOW_SCRIPT = """
local key = KEYS[1]
local now = tonumber(ARGV[1])
local window_ms = tonumber(ARGV[2])
local max_requests = tonumber(ARGV[3])
local member = ARGV[4]

redis.call('ZREMRANGEBYSCORE', key, '-inf', now - window_ms)
local request_count = redis.call('ZCARD', key)

if request_count >= max_requests then
    redis.call('PEXPIRE', key, window_ms)
    return 0
end

redis.call('ZADD', key, now, member)
redis.call('PEXPIRE', key, window_ms)
return 1
"""


async def is_allowed(
    r: redis.Redis,
    key: str,
    max_requests: int,
    window_seconds: int,
) -> bool:
    now_ms = int(time.time() * 1000)
    allowed = await r.eval(
        _SLIDING_WINDOW_SCRIPT,
        1,
        key,
        now_ms,
        window_seconds * 1000,
        max_requests,
        str(uuid.uuid4()),
    )
    return bool(allowed)


def rate_limit(
    max_requests: int,
    window_seconds: int,
    *,
    fail_closed: bool = False,
):
    async def dependency(request: Request, r: RedisDependency) -> None:
        client_ip = request.client.host if request.client else "unknown"
        route = request.scope.get("route")
        route_path = getattr(route, "path", request.url.path)
        key = f"ratelimit:{route_path}:{request.method}:{client_ip}"

        try:
            allowed = await is_allowed(r, key, max_requests, window_seconds)
        except RedisError as exc:
            if fail_closed:
                logger.error("Redis unavailable for required rate limiting")
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Authentication temporarily unavailable",
                ) from exc
            logger.warning("Redis unavailable; bypassing API rate limit")
            return

        if not allowed:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Rate limit exceeded. Try again later.",
                headers={"Retry-After": str(window_seconds)},
            )

    return Depends(dependency)


READ_RATE_LIMIT = rate_limit(max_requests=60, window_seconds=60)
WRITE_RATE_LIMIT = rate_limit(max_requests=20, window_seconds=60)
