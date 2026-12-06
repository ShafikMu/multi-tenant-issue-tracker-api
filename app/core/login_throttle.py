import hashlib
import hmac
import math

import redis.asyncio as redis

from app.core.config import settings

_FAILURE_THRESHOLD = 5
_FAILURE_TTL_SECONDS = 86_400
_MAX_BACKOFF_SECONDS = 900
_MAX_BACKOFF_EXPONENT = 10

_FAILED_LOGIN_SCRIPT = """
local lock_ttl = redis.call('PTTL', KEYS[2])
if lock_ttl > 0 then
    return math.ceil(lock_ttl / 1000)
end

local failures = redis.call('INCR', KEYS[1])
if failures == 1 then
    redis.call('EXPIRE', KEYS[1], tonumber(ARGV[1]))
end

if failures < tonumber(ARGV[2]) then
    return 0
end

local exponent = math.min(failures - tonumber(ARGV[2]), tonumber(ARGV[4]))
local delay = math.min(2 ^ exponent, tonumber(ARGV[3]))
redis.call('SET', KEYS[2], '1', 'EX', delay)
return delay
"""

_CLEAR_FAILURES_SCRIPT = """
return redis.call('DEL', KEYS[1], KEYS[2])
"""


def _account_digest(email: str) -> str:
    normalized_email = email.strip().lower()
    return hmac.new(
        settings.secret_key.encode(),
        normalized_email.encode(),
        hashlib.sha256,
    ).hexdigest()


def _account_keys(email: str) -> tuple[str, str]:
    digest = _account_digest(email)
    return (
        f"auth:login:failures:{digest}",
        f"auth:login:lock:{digest}",
    )


async def account_backoff_seconds(client: redis.Redis, email: str) -> int:
    _, lock_key = _account_keys(email)
    ttl_ms = await client.pttl(lock_key)
    return max(0, math.ceil(ttl_ms / 1000)) if ttl_ms > 0 else 0


async def record_failed_login(client: redis.Redis, email: str) -> int:
    failures_key, lock_key = _account_keys(email)
    delay = await client.eval(
        _FAILED_LOGIN_SCRIPT,
        2,
        failures_key,
        lock_key,
        _FAILURE_TTL_SECONDS,
        _FAILURE_THRESHOLD,
        _MAX_BACKOFF_SECONDS,
        _MAX_BACKOFF_EXPONENT,
    )
    return int(delay)


async def clear_login_failures(client: redis.Redis, email: str) -> None:
    failures_key, lock_key = _account_keys(email)
    await client.eval(
        _CLEAR_FAILURES_SCRIPT,
        2,
        failures_key,
        lock_key,
    )
