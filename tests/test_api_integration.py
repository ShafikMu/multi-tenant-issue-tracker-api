import json
import os
import subprocess
import sys
import uuid
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio

pytestmark = pytest.mark.skipif(
    os.environ.get("ISSUE_TRACKER_RUN_INTEGRATION") != "1",
    reason="Set ISSUE_TRACKER_RUN_INTEGRATION=1 to run PostgreSQL/Redis integration tests",
)


@dataclass
class TrackedResources:
    emails: set[str] = field(default_factory=set)
    organization_ids: set[uuid.UUID] = field(default_factory=set)
    session_ids: set[uuid.UUID] = field(default_factory=set)
    refresh_tokens: dict[uuid.UUID, str] = field(default_factory=dict)
    access_tokens: dict[uuid.UUID, str] = field(default_factory=dict)
    redis_client: Any | None = field(default=None, repr=False)


@dataclass
class IntegrationDatabase:
    sessions: Any
    worker_sessions: Any
    admin_engine: Any


@pytest.fixture(scope="session")
def migrated_test_database() -> str:
    from sqlalchemy.engine import make_url

    from app.core.config import settings

    test_url = make_url(settings.test_database_url)
    application_url = make_url(settings.database_url)
    if not test_url.database or not test_url.database.lower().endswith("_test"):
        pytest.fail("Integration tests require a database whose name ends with _test")
    if (
        test_url.host,
        test_url.port,
        test_url.database,
    ) == (
        application_url.host,
        application_url.port,
        application_url.database,
    ):
        pytest.fail("The test database must differ from the application database")

    environment = os.environ.copy()
    environment["DATABASE_URL"] = test_url.render_as_string(hide_password=False)
    environment["MIGRATION_DATABASE_URL"] = test_url.render_as_string(
        hide_password=False
    )
    repository_root = Path(__file__).resolve().parents[1]
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=repository_root,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
    )
    return settings.test_database_url


@pytest_asyncio.fixture
async def test_database(
    migrated_test_database: str,
) -> AsyncGenerator[IntegrationDatabase, None]:
    from sqlalchemy import event, text
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import NullPool
    from sqlmodel.ext.asyncio.session import AsyncSession

    admin_engine = create_async_engine(
        migrated_test_database,
        poolclass=NullPool,
    )
    async with admin_engine.begin() as connection:
        role_result = await connection.execute(
            text(
                """
                SELECT rolsuper, rolbypassrls
                FROM pg_roles
                WHERE rolname = 'pulseboard_app'
                """
            )
        )
        role = role_result.one_or_none()
        assert role is not None, (
            "Create the pulseboard_app role before integration tests"
        )
        assert not role.rolsuper and not role.rolbypassrls, (
            "pulseboard_app must be a non-superuser without BYPASSRLS"
        )
        worker_role_result = await connection.execute(
            text(
                """
                SELECT rolsuper, rolbypassrls
                FROM pg_roles
                WHERE rolname = 'pulseboard_worker'
                """
            )
        )
        worker_role = worker_role_result.one_or_none()
        assert worker_role is not None, (
            "Create the restricted pulseboard_worker role before integration tests"
        )
        assert not worker_role.rolsuper and not worker_role.rolbypassrls, (
            "pulseboard_worker must be a non-superuser without BYPASSRLS"
        )
        await connection.execute(text("GRANT USAGE ON SCHEMA public TO pulseboard_app"))
        await connection.execute(
            text(
                "GRANT SELECT, INSERT, UPDATE, DELETE "
                "ON ALL TABLES IN SCHEMA public TO pulseboard_app"
            )
        )
        await connection.execute(
            text("REVOKE UPDATE, DELETE ON audit_event_outbox FROM pulseboard_app")
        )
        await connection.execute(
            text("REVOKE INSERT, UPDATE, DELETE ON audit_logs FROM pulseboard_app")
        )
        await connection.execute(
            text(
                "GRANT USAGE, SELECT "
                "ON ALL SEQUENCES IN SCHEMA public TO pulseboard_app"
            )
        )
        await connection.execute(
            text(
                "GRANT SELECT, UPDATE, DELETE "
                "ON audit_event_outbox TO pulseboard_worker"
            )
        )
        await connection.execute(
            text("GRANT INSERT ON audit_logs TO pulseboard_worker")
        )

    app_engine = create_async_engine(
        migrated_test_database,
        poolclass=NullPool,
    )
    worker_engine = create_async_engine(
        migrated_test_database,
        poolclass=NullPool,
    )

    @event.listens_for(app_engine.sync_engine, "begin")
    def set_restricted_role(connection: Any) -> None:
        connection.exec_driver_sql("SET LOCAL ROLE pulseboard_app")

    @event.listens_for(worker_engine.sync_engine, "begin")
    def set_worker_role(connection: Any) -> None:
        connection.exec_driver_sql("SET LOCAL ROLE pulseboard_worker")

    sessions = async_sessionmaker(
        app_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )
    worker_sessions = async_sessionmaker(
        worker_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )
    try:
        yield IntegrationDatabase(
            sessions=sessions,
            worker_sessions=worker_sessions,
            admin_engine=admin_engine,
        )
    finally:
        await app_engine.dispose()
        await worker_engine.dispose()
        await admin_engine.dispose()


@pytest.fixture
def tracked_resources() -> TrackedResources:
    return TrackedResources()


@pytest_asyncio.fixture
async def api_client(
    test_database: IntegrationDatabase,
    tracked_resources: TrackedResources,
) -> AsyncGenerator[Any, None]:
    import redis.asyncio as redis
    from httpx import ASGITransport, AsyncClient

    from app.core.config import settings
    from app.core.login_throttle import clear_login_failures
    from app.db.session import get_session
    from app.dependencies import get_redis
    from app.main import app
    from app.services.auth_service import (
        auth_session_cache_key,
        auth_session_revocation_key,
    )

    redis_client = redis.from_url(settings.redis_url, decode_responses=True)
    tracked_resources.redis_client = redis_client
    client_host = f"test-{uuid.uuid4().hex}"

    async def get_test_session():
        async with test_database.sessions() as session:
            yield session

    async def get_test_redis():
        return redis_client

    previous_session_override = app.dependency_overrides.get(get_session)
    previous_redis_override = app.dependency_overrides.get(get_redis)
    app.dependency_overrides[get_session] = get_test_session
    app.dependency_overrides[get_redis] = get_test_redis

    try:
        async with AsyncClient(
            transport=ASGITransport(
                app=app,
                client=(client_host, 43127),
            ),
            base_url="http://testserver",
        ) as client:
            yield client
    finally:
        if previous_session_override is None:
            app.dependency_overrides.pop(get_session, None)
        else:
            app.dependency_overrides[get_session] = previous_session_override
        if previous_redis_override is None:
            app.dependency_overrides.pop(get_redis, None)
        else:
            app.dependency_overrides[get_redis] = previous_redis_override

        try:
            for email in tracked_resources.emails:
                await clear_login_failures(redis_client, email)
            rate_limit_keys = [
                key
                async for key in redis_client.scan_iter(
                    match=f"ratelimit:*:{client_host}"
                )
            ]
            if rate_limit_keys:
                await redis_client.delete(*rate_limit_keys)
            for session_id in tracked_resources.session_ids:
                await redis_client.delete(
                    auth_session_cache_key(session_id),
                    auth_session_revocation_key(session_id),
                )
        finally:
            try:
                await redis_client.aclose()
            finally:
                await cleanup_database(test_database, tracked_resources)


async def cleanup_database(
    test_database: IntegrationDatabase,
    tracked_resources: TrackedResources,
) -> None:
    from sqlalchemy import delete, select

    from app.db.models.audit_event_outbox import AuditEventOutbox
    from app.db.models.audit_log import AuditLog
    from app.db.models.organization import Organization, OrganizationMember
    from app.db.models.user import User

    async with test_database.admin_engine.begin() as connection:
        organization_result = await connection.execute(
            select(OrganizationMember.organization_id)
            .join(User, User.id == OrganizationMember.user_id)
            .where(User.email.in_(tracked_resources.emails))
        )
        organization_ids = tracked_resources.organization_ids | set(
            organization_result.scalars().all()
        )
        for organization_id in organization_ids:
            await connection.execute(
                delete(AuditEventOutbox).where(
                    AuditEventOutbox.organization_id == organization_id
                )
            )
            await connection.execute(
                delete(Organization).where(Organization.id == organization_id)
            )
            await connection.execute(
                delete(AuditLog).where(AuditLog.organization_id == organization_id)
            )
        if tracked_resources.emails:
            await connection.execute(
                delete(User).where(User.email.in_(tracked_resources.emails))
            )


async def drain_audit_outbox(test_database: IntegrationDatabase) -> dict[str, int]:
    from app.workers.audit_ingestion import process_audit_outbox

    return await process_audit_outbox(
        {"audit_sessionmaker": test_database.worker_sessions}
    )


async def register_and_login(
    client: Any,
    tracked_resources: TrackedResources,
    *,
    full_name: str,
) -> tuple[uuid.UUID, str, dict[str, str]]:
    from app.core.security import decode_access_token

    email = f"api-test-{uuid.uuid4().hex}@example.com"
    password = "Integration-Test-Password-123!"
    tracked_resources.emails.add(email)

    registration = await client.post(
        "/auth/register",
        json={
            "email": email,
            "full_name": full_name,
            "password": password,
        },
    )
    assert registration.status_code == 201, registration.text

    login = await client.post(
        "/auth/token",
        data={"username": email, "password": password},
    )
    assert login.status_code == 200, login.text
    access_token = login.json()["access_token"]
    session_id = uuid.UUID(decode_access_token(access_token)["sid"])
    tracked_resources.session_ids.add(session_id)
    tracked_resources.refresh_tokens[session_id] = login.json()["refresh_token"]
    tracked_resources.access_tokens[session_id] = access_token
    return (
        uuid.UUID(registration.json()["id"]),
        email,
        {"Authorization": f"Bearer {login.json()['access_token']}"},
    )


@pytest.mark.asyncio
async def test_refresh_rotation_reuse_revokes_the_session(
    api_client: Any,
    tracked_resources: TrackedResources,
) -> None:
    from app.services.auth_service import auth_session_revocation_key

    await register_and_login(
        api_client,
        tracked_resources,
        full_name="Refresh Token User",
    )
    session_id, original_refresh_token = next(
        iter(tracked_resources.refresh_tokens.items())
    )

    refreshed = await api_client.post(
        "/auth/refresh",
        json={"refresh_token": original_refresh_token},
    )
    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.json()["refresh_token"] != original_refresh_token
    refreshed_headers = {"Authorization": f"Bearer {refreshed.json()['access_token']}"}
    valid_access = await api_client.get("/organizations", headers=refreshed_headers)
    assert valid_access.status_code == 200, valid_access.text

    replayed = await api_client.post(
        "/auth/refresh",
        json={"refresh_token": original_refresh_token},
    )
    assert replayed.status_code == 401

    new_headers = {"Authorization": f"Bearer {refreshed.json()['access_token']}"}
    protected = await api_client.get("/organizations", headers=new_headers)
    assert protected.status_code == 401

    redis_client = tracked_resources.redis_client
    assert redis_client is not None
    assert await redis_client.get(auth_session_revocation_key(session_id)) == "1"


@pytest.mark.asyncio
async def test_concurrent_refresh_requests_revoke_on_token_reuse(
    api_client: Any,
    tracked_resources: TrackedResources,
) -> None:
    import asyncio

    await register_and_login(
        api_client,
        tracked_resources,
        full_name="Concurrent Refresh User",
    )
    _, refresh_token = next(iter(tracked_resources.refresh_tokens.items()))

    responses = await asyncio.gather(
        api_client.post("/auth/refresh", json={"refresh_token": refresh_token}),
        api_client.post("/auth/refresh", json={"refresh_token": refresh_token}),
    )

    assert sorted(response.status_code for response in responses) == [200, 401]
    successful = next(response for response in responses if response.status_code == 200)
    protected = await api_client.get(
        "/organizations",
        headers={"Authorization": f"Bearer {successful.json()['access_token']}"},
    )
    assert protected.status_code == 401


@pytest.mark.asyncio
async def test_logout_revokes_the_refresh_session(
    api_client: Any,
    tracked_resources: TrackedResources,
) -> None:
    from app.services.auth_service import auth_session_revocation_key

    _, _, headers = await register_and_login(
        api_client,
        tracked_resources,
        full_name="Logout User",
    )
    session_id, refresh_token = next(iter(tracked_resources.refresh_tokens.items()))

    logged_out = await api_client.post(
        "/auth/logout",
        json={"refresh_token": refresh_token},
    )
    assert logged_out.status_code == 204

    protected = await api_client.get("/organizations", headers=headers)
    assert protected.status_code == 401
    redis_client = tracked_resources.redis_client
    assert redis_client is not None
    assert await redis_client.get(auth_session_revocation_key(session_id)) == "1"


@pytest.mark.asyncio
async def test_logout_all_revokes_every_user_session(
    api_client: Any,
    tracked_resources: TrackedResources,
) -> None:
    from app.core.security import decode_access_token

    _, email, first_headers = await register_and_login(
        api_client,
        tracked_resources,
        full_name="Logout All User",
    )
    second_login = await api_client.post(
        "/auth/token",
        data={
            "username": email,
            "password": "Integration-Test-Password-123!",
        },
    )
    assert second_login.status_code == 200, second_login.text
    second_access_token = second_login.json()["access_token"]
    second_session_id = uuid.UUID(decode_access_token(second_access_token)["sid"])
    tracked_resources.session_ids.add(second_session_id)
    tracked_resources.refresh_tokens[second_session_id] = second_login.json()[
        "refresh_token"
    ]
    tracked_resources.access_tokens[second_session_id] = second_access_token

    logged_out = await api_client.post("/auth/logout-all", headers=first_headers)
    assert logged_out.status_code == 204

    first_session_id = next(
        session_id
        for session_id in tracked_resources.session_ids
        if session_id != second_session_id
    )
    for session_id in (first_session_id, second_session_id):
        response = await api_client.get(
            "/organizations",
            headers={
                "Authorization": (
                    f"Bearer {tracked_resources.access_tokens[session_id]}"
                )
            },
        )
        assert response.status_code == 401


@pytest.mark.asyncio
async def test_auth_session_redis_checks_do_not_hold_a_database_transaction(
    api_client: Any,
    test_database: IntegrationDatabase,
    tracked_resources: TrackedResources,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.dependencies import _get_current_user

    user_id, _, _ = await register_and_login(
        api_client,
        tracked_resources,
        full_name="Session Cache User",
    )
    session_id, access_token = next(iter(tracked_resources.access_tokens.items()))
    assert session_id in tracked_resources.session_ids
    redis_client = tracked_resources.redis_client
    assert redis_client is not None

    async with test_database.sessions() as session:
        original_get = redis_client.get
        original_set = redis_client.set

        async def checked_get(key: str) -> str | None:
            assert not session.in_transaction()
            return await original_get(key)

        async def checked_set(name: str, value: str, *, ex: int) -> Any:
            assert not session.in_transaction()
            return await original_set(name, value, ex=ex)

        monkeypatch.setattr(redis_client, "get", checked_get)
        monkeypatch.setattr(redis_client, "set", checked_set)

        user = await _get_current_user(
            access_token,
            session,
            redis_client,
            force_database_check=False,
        )

    assert user.id == user_id


@pytest.mark.asyncio
async def test_login_revokes_persisted_session_when_counter_clear_fails(
    api_client: Any,
    test_database: IntegrationDatabase,
    tracked_resources: TrackedResources,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from redis.exceptions import ConnectionError as RedisConnectionError
    from sqlalchemy import text

    from app.services.auth_service import auth_session_revocation_key

    email = f"api-test-{uuid.uuid4().hex}@example.com"
    password = "Integration-Test-Password-123!"
    tracked_resources.emails.add(email)
    registration = await api_client.post(
        "/auth/register",
        json={
            "email": email,
            "full_name": "Login Revocation User",
            "password": password,
        },
    )
    assert registration.status_code == 201, registration.text
    user_id = uuid.UUID(registration.json()["id"])

    async def fail_clear_login_failures(*_args: Any, **_kwargs: Any) -> None:
        raise RedisConnectionError("Simulated Redis failure")

    monkeypatch.setattr(
        "app.routers.auth.clear_login_failures",
        fail_clear_login_failures,
    )
    response = await api_client.post(
        "/auth/token",
        data={"username": email, "password": password},
    )
    assert response.status_code == 503

    async with test_database.admin_engine.connect() as connection:
        result = await connection.execute(
            text("SELECT id, revoked_at FROM auth_sessions WHERE user_id = :user_id"),
            {"user_id": user_id},
        )
        session_id, revoked_at = result.one()

    assert revoked_at is not None
    tracked_resources.session_ids.add(session_id)
    redis_client = tracked_resources.redis_client
    assert redis_client is not None
    assert await redis_client.get(auth_session_revocation_key(session_id)) == "1"


@pytest.mark.asyncio
async def test_admin_action_checks_session_in_postgres_even_with_cached_status(
    api_client: Any,
    test_database: IntegrationDatabase,
    tracked_resources: TrackedResources,
) -> None:
    from datetime import UTC, datetime

    from sqlalchemy import update

    from app.db.models.auth_session import AuthSession
    from app.services.auth_service import auth_session_cache_key

    _, _, headers = await register_and_login(
        api_client,
        tracked_resources,
        full_name="Cached Session Owner",
    )
    organization = await api_client.post(
        "/organizations",
        json={
            "name": "Fresh Session Check",
            "slug": f"fresh-session-{uuid.uuid4().hex[:12]}",
        },
        headers=headers,
    )
    assert organization.status_code == 201, organization.text
    organization_id = uuid.UUID(organization.json()["id"])
    tracked_resources.organization_ids.add(organization_id)
    session_id = next(iter(tracked_resources.session_ids))

    redis_client = tracked_resources.redis_client
    assert redis_client is not None
    cache_ttl = await redis_client.ttl(auth_session_cache_key(session_id))
    assert 1 <= cache_ttl <= 15
    await redis_client.set(auth_session_cache_key(session_id), "1", ex=10)

    async with test_database.admin_engine.begin() as connection:
        await connection.execute(
            update(AuthSession)
            .where(AuthSession.id == session_id)
            .values(revoked_at=datetime.now(UTC))
        )

    ordinary_read = await api_client.get(
        f"/organizations/{organization_id}",
        headers=headers,
    )
    assert ordinary_read.status_code == 200, ordinary_read.text

    sensitive_update = await api_client.patch(
        f"/organizations/{organization_id}",
        json={"name": "Should Not Apply"},
        headers=headers,
    )
    assert sensitive_update.status_code == 401


@pytest.mark.asyncio
async def test_only_owners_can_add_owner_memberships(
    api_client: Any,
    tracked_resources: TrackedResources,
) -> None:
    _, _, owner_headers = await register_and_login(
        api_client,
        tracked_resources,
        full_name="Organization Owner",
    )
    admin_id, _, admin_headers = await register_and_login(
        api_client,
        tracked_resources,
        full_name="Organization Admin",
    )
    candidate_id, _, _ = await register_and_login(
        api_client,
        tracked_resources,
        full_name="Owner Candidate",
    )

    organization_response = await api_client.post(
        "/organizations",
        json={
            "name": "Owner Authorization",
            "slug": f"owner-auth-{uuid.uuid4().hex[:12]}",
        },
        headers=owner_headers,
    )
    assert organization_response.status_code == 201, organization_response.text
    organization_id = uuid.UUID(organization_response.json()["id"])
    tracked_resources.organization_ids.add(organization_id)

    admin_membership = await api_client.post(
        f"/organizations/{organization_id}/members",
        json={"user_id": str(admin_id), "role": "admin"},
        headers=owner_headers,
    )
    assert admin_membership.status_code == 201, admin_membership.text

    denied_owner_assignment = await api_client.post(
        f"/organizations/{organization_id}/members",
        json={"user_id": str(candidate_id), "role": "owner"},
        headers=admin_headers,
    )
    assert denied_owner_assignment.status_code == 403

    owner_assignment = await api_client.post(
        f"/organizations/{organization_id}/members",
        json={"user_id": str(candidate_id), "role": "owner"},
        headers=owner_headers,
    )
    assert owner_assignment.status_code == 201, owner_assignment.text
    assert owner_assignment.json()["role"] == "owner"


@pytest.mark.asyncio
async def test_audit_outbox_is_atomic_and_retries_failed_ingestion(
    api_client: Any,
    test_database: IntegrationDatabase,
    tracked_resources: TrackedResources,
) -> None:
    from sqlalchemy import select, text

    from app.db.models.audit_event_outbox import AuditEventOutbox
    from app.db.models.audit_log import AuditLog
    from app.db.session import set_rls_context

    owner_id, _, owner_headers = await register_and_login(
        api_client,
        tracked_resources,
        full_name="Outbox Owner",
    )
    organization_response = await api_client.post(
        "/organizations",
        json={
            "name": "Outbox Organization",
            "slug": f"outbox-{uuid.uuid4().hex[:12]}",
        },
        headers=owner_headers,
    )
    assert organization_response.status_code == 201, organization_response.text
    organization_id = uuid.UUID(organization_response.json()["id"])
    tracked_resources.organization_ids.add(organization_id)

    from app.core.config import settings

    if settings.worker_database_url:
        from app.workers.runtime import shutdown, startup

        worker_context: dict[str, Any] = {}
        await startup(worker_context)
        await shutdown(worker_context)

    async with test_database.admin_engine.connect() as connection:
        outbox_result = await connection.execute(
            select(AuditEventOutbox.id).where(
                AuditEventOutbox.organization_id == organization_id
            )
        )
        event_id = outbox_result.scalar_one()
        audit_result = await connection.execute(
            select(AuditLog.id).where(AuditLog.id == event_id)
        )
        assert audit_result.scalar_one_or_none() is None

    async with test_database.sessions() as session:
        await set_rls_context(
            session,
            user_id=owner_id,
            organization_id=organization_id,
        )
        visible_outbox = await session.exec(
            select(AuditEventOutbox.id).where(AuditEventOutbox.id == event_id)
        )
        assert visible_outbox.scalar_one_or_none() == event_id

    async with test_database.admin_engine.begin() as connection:
        await connection.execute(
            text("REVOKE INSERT ON audit_logs FROM pulseboard_worker")
        )
    try:
        failed = await drain_audit_outbox(test_database)
        assert failed == {"processed": 0, "failed": 1}
    finally:
        async with test_database.admin_engine.begin() as connection:
            await connection.execute(
                text("GRANT INSERT ON audit_logs TO pulseboard_worker")
            )

    async with test_database.admin_engine.begin() as connection:
        retry_state = await connection.execute(
            select(
                AuditEventOutbox.attempts,
                AuditEventOutbox.last_error_type,
            ).where(AuditEventOutbox.id == event_id)
        )
        attempts, error_type = retry_state.one()
        assert attempts == 1
        assert error_type
        await connection.execute(
            text(
                "UPDATE audit_event_outbox "
                "SET available_at = now() WHERE id = :event_id"
            ),
            {"event_id": event_id},
        )

    processed = await drain_audit_outbox(test_database)
    assert processed == {"processed": 1, "failed": 0}
    async with test_database.admin_engine.connect() as connection:
        persisted = await connection.execute(
            select(AuditLog.organization_id, AuditLog.action).where(
                AuditLog.id == event_id
            )
        )
        audit_organization_id, audit_action = persisted.one()
        assert audit_organization_id == organization_id
        assert audit_action == "organization.created"
        remaining = await connection.execute(
            select(AuditEventOutbox.id).where(AuditEventOutbox.id == event_id)
        )
        assert remaining.scalar_one_or_none() is None


@pytest.mark.asyncio
async def test_rls_tenant_isolation_and_optimistic_versions(
    api_client: Any,
    test_database: IntegrationDatabase,
    tracked_resources: TrackedResources,
) -> None:
    from sqlalchemy import select, text
    from sqlalchemy.orm import selectinload

    from app.db.models.audit_event_outbox import AuditEventOutbox
    from app.db.models.audit_log import AuditLog
    from app.db.models.issue import Issue
    from app.db.models.organization import Organization
    from app.db.session import set_rls_context

    owner_id, _, owner_headers = await register_and_login(
        api_client,
        tracked_resources,
        full_name="Integration Owner",
    )
    member_id, _, member_headers = await register_and_login(
        api_client,
        tracked_resources,
        full_name="Integration Member",
    )

    owner_org_response = await api_client.post(
        "/organizations",
        json={"name": "Owner Org", "slug": f"owner-{uuid.uuid4().hex[:12]}"},
        headers=owner_headers,
    )
    assert owner_org_response.status_code == 201, owner_org_response.text
    owner_org_id = uuid.UUID(owner_org_response.json()["id"])
    tracked_resources.organization_ids.add(owner_org_id)

    empty_org_patch = await api_client.patch(
        f"/organizations/{owner_org_id}",
        json={"expected_version": 1},
        headers=owner_headers,
    )
    assert empty_org_patch.status_code == 422

    member_org_response = await api_client.post(
        "/organizations",
        json={"name": "Member Org", "slug": f"member-{uuid.uuid4().hex[:12]}"},
        headers=member_headers,
    )
    assert member_org_response.status_code == 201, member_org_response.text
    member_org_id = uuid.UUID(member_org_response.json()["id"])
    tracked_resources.organization_ids.add(member_org_id)

    denied = await api_client.get(
        f"/organizations/{owner_org_id}",
        headers=member_headers,
    )
    assert denied.status_code == 403

    async with test_database.sessions() as session:
        role_result = await session.exec(text("SELECT current_user"))
        assert role_result.scalar_one() == "pulseboard_app"
        await set_rls_context(
            session,
            user_id=member_id,
            organization_id=member_org_id,
        )
        own_org = await session.exec(
            select(Organization.id).where(Organization.id == member_org_id)
        )
        assert own_org.scalar_one_or_none() == member_org_id
        foreign_org = await session.exec(
            select(Organization.id).where(Organization.id == owner_org_id)
        )
        assert foreign_org.scalar_one_or_none() is None
        foreign_audit = await session.exec(
            select(AuditLog.id).where(AuditLog.organization_id == owner_org_id)
        )
        assert foreign_audit.scalar_one_or_none() is None
        foreign_outbox = await session.exec(
            select(AuditEventOutbox.id).where(
                AuditEventOutbox.organization_id == owner_org_id
            )
        )
        assert foreign_outbox.scalar_one_or_none() is None

    updated_org = await api_client.patch(
        f"/organizations/{owner_org_id}",
        json={"expected_version": 1, "name": "Owner Org Updated"},
        headers=owner_headers,
    )
    assert updated_org.status_code == 200, updated_org.text
    assert updated_org.json()["version"] == 2
    stale_org = await api_client.patch(
        f"/organizations/{owner_org_id}",
        json={"expected_version": 1, "name": "Stale Org Name"},
        headers=owner_headers,
    )
    assert stale_org.status_code == 409

    project_response = await api_client.post(
        f"/organizations/{owner_org_id}/projects",
        json={"name": "Integration Project", "key": "INT"},
        headers=owner_headers,
    )
    assert project_response.status_code == 201, project_response.text
    project_id = project_response.json()["id"]
    empty_project_patch = await api_client.patch(
        f"/organizations/{owner_org_id}/projects/{project_id}",
        json={"expected_version": 1},
        headers=owner_headers,
    )
    assert empty_project_patch.status_code == 422

    project_updated = await api_client.patch(
        f"/organizations/{owner_org_id}/projects/{project_id}",
        json={"expected_version": 1, "name": "Updated Project"},
        headers=owner_headers,
    )
    assert project_updated.status_code == 200, project_updated.text
    description_set = await api_client.patch(
        f"/organizations/{owner_org_id}/projects/{project_id}",
        json={"expected_version": 2, "description": "Project description"},
        headers=owner_headers,
    )
    assert description_set.status_code == 200, description_set.text
    description_cleared = await api_client.patch(
        f"/organizations/{owner_org_id}/projects/{project_id}",
        json={"expected_version": 3, "description": None},
        headers=owner_headers,
    )
    assert description_cleared.status_code == 200, description_cleared.text
    assert description_cleared.json()["description"] is None

    stale_project = await api_client.patch(
        f"/organizations/{owner_org_id}/projects/{project_id}",
        json={"expected_version": 1, "name": "Stale Project"},
        headers=owner_headers,
    )
    assert stale_project.status_code == 409

    member_add = await api_client.post(
        f"/organizations/{owner_org_id}/members",
        json={"user_id": str(member_id), "role": "member"},
        headers=owner_headers,
    )
    assert member_add.status_code == 201, member_add.text
    member_updated = await api_client.patch(
        f"/organizations/{owner_org_id}/members/{member_id}",
        json={"expected_version": 1, "role": "admin"},
        headers=owner_headers,
    )
    assert member_updated.status_code == 200, member_updated.text
    stale_member = await api_client.patch(
        f"/organizations/{owner_org_id}/members/{member_id}",
        json={"expected_version": 1, "role": "member"},
        headers=owner_headers,
    )
    assert stale_member.status_code == 409

    issue_response = await api_client.post(
        f"/organizations/{owner_org_id}/projects/{project_id}/issues",
        json={
            "title": "Integration Issue",
            "description": "Sensitive issue text",
            "assignee_id": str(member_id),
        },
        headers=owner_headers,
    )
    assert issue_response.status_code == 201, issue_response.text
    issue_id = issue_response.json()["id"]
    issue_updated = await api_client.patch(
        f"/organizations/{owner_org_id}/projects/{project_id}/issues/{issue_id}",
        json={"expected_version": 1, "status": "in_progress"},
        headers=owner_headers,
    )
    assert issue_updated.status_code == 200, issue_updated.text
    stale_issue = await api_client.patch(
        f"/organizations/{owner_org_id}/projects/{project_id}/issues/{issue_id}",
        json={"expected_version": 1, "title": "Stale Issue"},
        headers=owner_headers,
    )
    assert stale_issue.status_code == 409

    comment_response = await api_client.post(
        f"/organizations/{owner_org_id}/projects/{project_id}/issues/{issue_id}/comments",
        json={"body": "Sensitive comment text"},
        headers=owner_headers,
    )
    assert comment_response.status_code == 201, comment_response.text
    comment_id = comment_response.json()["id"]
    comment_updated = await api_client.patch(
        f"/organizations/{owner_org_id}/projects/{project_id}/issues/{issue_id}/comments/{comment_id}",
        json={"expected_version": 1, "body": "Updated comment"},
        headers=owner_headers,
    )
    assert comment_updated.status_code == 200, comment_updated.text
    stale_comment = await api_client.patch(
        f"/organizations/{owner_org_id}/projects/{project_id}/issues/{issue_id}/comments/{comment_id}",
        json={"expected_version": 1, "body": "Stale comment"},
        headers=owner_headers,
    )
    assert stale_comment.status_code == 409

    second_comment = await api_client.post(
        f"/organizations/{owner_org_id}/projects/{project_id}/issues/{issue_id}/comments",
        json={"body": "Second comment"},
        headers=owner_headers,
    )
    assert second_comment.status_code == 201, second_comment.text

    async with test_database.sessions() as session:
        await set_rls_context(
            session,
            user_id=owner_id,
            organization_id=owner_org_id,
        )
        result = await session.exec(
            select(Issue)
            .options(selectinload(Issue.comments))
            .where(Issue.id == uuid.UUID(issue_id))
        )
        issue = result.scalar_one()
        assert {comment.body for comment in issue.comments} == {
            "Updated comment",
            "Second comment",
        }

    organizations_page = await api_client.get(
        "/organizations?limit=1&offset=0",
        headers=owner_headers,
    )
    assert organizations_page.status_code == 200
    assert organizations_page.json()["total"] == 1
    assert len(organizations_page.json()["items"]) == 1
    assert organizations_page.json()["limit"] == 1
    assert organizations_page.json()["offset"] == 0
    invalid_page = await api_client.get(
        "/organizations?limit=101",
        headers=owner_headers,
    )
    assert invalid_page.status_code == 422

    members_page = await api_client.get(
        f"/organizations/{owner_org_id}/members?limit=1&offset=0",
        headers=owner_headers,
    )
    second_members_page = await api_client.get(
        f"/organizations/{owner_org_id}/members?limit=1&offset=1",
        headers=owner_headers,
    )
    assert members_page.status_code == second_members_page.status_code == 200
    assert members_page.json()["total"] == second_members_page.json()["total"] == 2
    assert (
        members_page.json()["items"][0]["user_id"]
        != second_members_page.json()["items"][0]["user_id"]
    )

    projects_page = await api_client.get(
        f"/organizations/{owner_org_id}/projects?limit=1",
        headers=owner_headers,
    )
    assert projects_page.status_code == 200
    assert projects_page.json()["total"] == 1
    assert len(projects_page.json()["items"]) == 1

    issues_page = await api_client.get(
        f"/organizations/{owner_org_id}/projects/{project_id}/issues?limit=1",
        headers=owner_headers,
    )
    assert issues_page.status_code == 200
    assert issues_page.json()["total"] == 1
    assert len(issues_page.json()["items"]) == 1

    comments_page = await api_client.get(
        f"/organizations/{owner_org_id}/projects/{project_id}/issues/{issue_id}/comments"
        "?limit=1&offset=0",
        headers=owner_headers,
    )
    second_comments_page = await api_client.get(
        f"/organizations/{owner_org_id}/projects/{project_id}/issues/{issue_id}/comments"
        "?limit=1&offset=1",
        headers=owner_headers,
    )
    assert comments_page.status_code == second_comments_page.status_code == 200
    assert comments_page.json()["total"] == second_comments_page.json()["total"] == 2
    assert (
        comments_page.json()["items"][0]["id"]
        != second_comments_page.json()["items"][0]["id"]
    )


@pytest.mark.asyncio
async def test_concurrent_updates_and_child_resource_tenant_isolation(
    api_client: Any,
    test_database: IntegrationDatabase,
    tracked_resources: TrackedResources,
) -> None:
    import asyncio

    from sqlalchemy import select, update

    from app.db.models.comment import Comment
    from app.db.models.issue import Issue
    from app.db.models.project import Project
    from app.db.session import set_rls_context

    _, _, owner_headers = await register_and_login(
        api_client,
        tracked_resources,
        full_name="Race Test Owner",
    )
    outsider_id, _, outsider_headers = await register_and_login(
        api_client,
        tracked_resources,
        full_name="Tenant Isolation Outsider",
    )

    owner_org_response = await api_client.post(
        "/organizations",
        json={
            "name": "Race Test Organization",
            "slug": f"race-org-{uuid.uuid4().hex[:12]}",
        },
        headers=owner_headers,
    )
    assert owner_org_response.status_code == 201, owner_org_response.text
    owner_org_id = uuid.UUID(owner_org_response.json()["id"])
    tracked_resources.organization_ids.add(owner_org_id)

    outsider_org_response = await api_client.post(
        "/organizations",
        json={
            "name": "Outsider Organization",
            "slug": f"outsider-{uuid.uuid4().hex[:12]}",
        },
        headers=outsider_headers,
    )
    assert outsider_org_response.status_code == 201, outsider_org_response.text
    outsider_org_id = uuid.UUID(outsider_org_response.json()["id"])
    tracked_resources.organization_ids.add(outsider_org_id)

    project_collection = f"/organizations/{owner_org_id}/projects"
    project_response = await api_client.post(
        project_collection,
        json={"name": "Race Project", "key": "RACE"},
        headers=owner_headers,
    )
    assert project_response.status_code == 201, project_response.text
    project_id = project_response.json()["id"]
    project_path = f"{project_collection}/{project_id}"

    issue_collection = f"{project_path}/issues"
    issue_response = await api_client.post(
        issue_collection,
        json={"title": "Race Issue"},
        headers=owner_headers,
    )
    assert issue_response.status_code == 201, issue_response.text
    issue_id = issue_response.json()["id"]
    issue_path = f"{issue_collection}/{issue_id}"

    comment_collection = f"{issue_path}/comments"
    comment_response = await api_client.post(
        comment_collection,
        json={"body": "Race Comment"},
        headers=owner_headers,
    )
    assert comment_response.status_code == 201, comment_response.text
    comment_id = comment_response.json()["id"]
    comment_path = f"{comment_collection}/{comment_id}"

    async with test_database.sessions() as session:
        await set_rls_context(
            session,
            user_id=outsider_id,
            organization_id=outsider_org_id,
        )
        for model, resource_id, value in (
            (Project, project_id, "Hidden project"),
            (Issue, issue_id, "Hidden issue"),
            (Comment, comment_id, "Hidden comment"),
        ):
            visible = await session.exec(
                select(model.id).where(model.id == resource_id)
            )
            assert visible.scalar_one_or_none() is None

            if model is Project:
                update_statement = (
                    update(Project).where(Project.id == resource_id).values(name=value)
                )
            elif model is Issue:
                update_statement = (
                    update(Issue).where(Issue.id == resource_id).values(title=value)
                )
            else:
                update_statement = (
                    update(Comment).where(Comment.id == resource_id).values(body=value)
                )
            result = await session.exec(update_statement)
            assert result.rowcount == 0

    cross_tenant_requests = (
        ("GET", project_collection, None),
        ("GET", project_path, None),
        ("POST", project_collection, {"name": "Denied", "key": "DENIED"}),
        ("PATCH", project_path, {"expected_version": 1, "name": "Denied"}),
        ("DELETE", project_path, None),
        ("GET", issue_collection, None),
        ("GET", issue_path, None),
        ("POST", issue_collection, {"title": "Denied"}),
        ("PATCH", issue_path, {"expected_version": 1, "title": "Denied"}),
        ("DELETE", issue_path, None),
        ("GET", comment_collection, None),
        ("GET", comment_path, None),
        ("POST", comment_collection, {"body": "Denied"}),
        ("PATCH", comment_path, {"expected_version": 1, "body": "Denied"}),
        ("DELETE", comment_path, None),
    )
    for method, path, payload in cross_tenant_requests:
        response = await api_client.request(
            method,
            path,
            headers=outsider_headers,
            json=payload,
        )
        assert response.status_code == 403, (
            f"{method} {path} returned {response.status_code}: {response.text}"
        )

    async def assert_update_race(
        update_path: str,
        read_path: str,
        payloads: list[dict[str, object]],
        *,
        collection_id_key: str | None = None,
        resource_id: str | None = None,
    ) -> None:
        responses = await asyncio.gather(
            *(
                api_client.patch(
                    update_path,
                    json=payload,
                    headers=owner_headers,
                )
                for payload in payloads
            )
        )
        assert sorted(response.status_code for response in responses) == [200, 409]
        winner = next(response for response in responses if response.status_code == 200)
        assert winner.json()["version"] == payloads[0]["expected_version"] + 1

        current_response = await api_client.get(read_path, headers=owner_headers)
        assert current_response.status_code == 200, current_response.text
        current_data = current_response.json()
        if collection_id_key is not None:
            assert resource_id is not None
            current_data = current_data["items"]
            current_data = next(
                item for item in current_data if item[collection_id_key] == resource_id
            )
        for field_name, value in winner.json().items():
            assert current_data[field_name] == value

    await assert_update_race(
        f"/organizations/{owner_org_id}",
        f"/organizations/{owner_org_id}",
        [
            {"expected_version": 1, "name": "Race Winner Name"},
            {
                "expected_version": 1,
                "slug": f"race-winner-{uuid.uuid4().hex[:8]}",
            },
        ],
    )
    await assert_update_race(
        project_path,
        project_path,
        [
            {"expected_version": 1, "name": "Race Winner Project"},
            {"expected_version": 1, "description": "Race winner description"},
        ],
    )
    await assert_update_race(
        issue_path,
        issue_path,
        [
            {"expected_version": 1, "title": "Race Winner Issue"},
            {"expected_version": 1, "status": "done"},
        ],
    )
    await assert_update_race(
        comment_path,
        comment_path,
        [
            {"expected_version": 1, "body": "Race winner comment A"},
            {"expected_version": 1, "body": "Race winner comment B"},
        ],
    )

    member_add = await api_client.post(
        f"/organizations/{owner_org_id}/members",
        json={"user_id": str(outsider_id), "role": "member"},
        headers=owner_headers,
    )
    assert member_add.status_code == 201, member_add.text
    members_path = f"/organizations/{owner_org_id}/members"
    await assert_update_race(
        f"{members_path}/{outsider_id}",
        members_path,
        [
            {"expected_version": 1, "role": "admin"},
            {"expected_version": 1, "role": "member"},
        ],
        collection_id_key="user_id",
        resource_id=str(outsider_id),
    )


@pytest.mark.asyncio
async def test_redis_rate_limit_is_atomic_under_concurrency() -> None:
    import asyncio

    import redis.asyncio as redis

    from app.core.config import settings
    from app.core.redis import is_allowed

    client = redis.from_url(settings.redis_url, decode_responses=True)
    key = f"test:rate-limit:{uuid.uuid4().hex}"
    try:
        allowed = await asyncio.gather(
            *(
                is_allowed(
                    client,
                    key,
                    max_requests=5,
                    window_seconds=60,
                )
                for _ in range(10)
            )
        )
        assert sum(allowed) == 5
    finally:
        await client.delete(key)
        await client.aclose()


@pytest.mark.asyncio
async def test_audit_coverage_pagination_and_retention(
    api_client: Any,
    test_database: IntegrationDatabase,
    tracked_resources: TrackedResources,
) -> None:
    from sqlalchemy import select

    from app.db.models.audit_log import AuditLog

    _, _, owner_headers = await register_and_login(
        api_client,
        tracked_resources,
        full_name="Audit Owner",
    )
    member_id, _, member_headers = await register_and_login(
        api_client,
        tracked_resources,
        full_name="Audit Member",
    )

    organization_response = await api_client.post(
        "/organizations",
        json={"name": "Audit Org", "slug": f"audit-{uuid.uuid4().hex[:12]}"},
        headers=owner_headers,
    )
    assert organization_response.status_code == 201, organization_response.text
    organization_id = uuid.UUID(organization_response.json()["id"])
    tracked_resources.organization_ids.add(organization_id)

    org_update = await api_client.patch(
        f"/organizations/{organization_id}",
        json={"expected_version": 1, "name": "Updated Audit Org"},
        headers=owner_headers,
    )
    assert org_update.status_code == 200, org_update.text
    member_add = await api_client.post(
        f"/organizations/{organization_id}/members",
        json={"user_id": str(member_id), "role": "member"},
        headers=owner_headers,
    )
    assert member_add.status_code == 201, member_add.text
    member_update = await api_client.patch(
        f"/organizations/{organization_id}/members/{member_id}",
        json={"expected_version": 1, "role": "admin"},
        headers=owner_headers,
    )
    assert member_update.status_code == 200, member_update.text
    member_remove = await api_client.delete(
        f"/organizations/{organization_id}/members/{member_id}",
        headers=owner_headers,
    )
    assert member_remove.status_code == 204
    denied_audit = await api_client.get(
        f"/organizations/{organization_id}/audit-logs",
        headers=member_headers,
    )
    assert denied_audit.status_code == 403

    project_response = await api_client.post(
        f"/organizations/{organization_id}/projects",
        json={"name": "Audit Project", "key": "AUD"},
        headers=owner_headers,
    )
    assert project_response.status_code == 201, project_response.text
    project_id = project_response.json()["id"]
    project_update = await api_client.patch(
        f"/organizations/{organization_id}/projects/{project_id}",
        json={"expected_version": 1, "name": "Updated Audit Project"},
        headers=owner_headers,
    )
    assert project_update.status_code == 200, project_update.text

    issue_response = await api_client.post(
        f"/organizations/{organization_id}/projects/{project_id}/issues",
        json={
            "title": "Audit Issue",
            "description": "Sensitive issue description",
        },
        headers=owner_headers,
    )
    assert issue_response.status_code == 201, issue_response.text
    issue_id = issue_response.json()["id"]
    issue_update = await api_client.patch(
        f"/organizations/{organization_id}/projects/{project_id}/issues/{issue_id}",
        json={"expected_version": 1, "status": "in_progress"},
        headers=owner_headers,
    )
    assert issue_update.status_code == 200, issue_update.text

    comment_response = await api_client.post(
        f"/organizations/{organization_id}/projects/{project_id}/issues/{issue_id}/comments",
        json={"body": "Sensitive comment body"},
        headers=owner_headers,
    )
    assert comment_response.status_code == 201, comment_response.text
    comment_id = comment_response.json()["id"]
    comment_update = await api_client.patch(
        f"/organizations/{organization_id}/projects/{project_id}/issues/{issue_id}/comments/{comment_id}",
        json={"expected_version": 1, "body": "Edited sensitive comment"},
        headers=owner_headers,
    )
    assert comment_update.status_code == 200, comment_update.text
    comment_delete = await api_client.delete(
        f"/organizations/{organization_id}/projects/{project_id}/issues/{issue_id}/comments/{comment_id}",
        headers=owner_headers,
    )
    assert comment_delete.status_code == 204
    issue_delete = await api_client.delete(
        f"/organizations/{organization_id}/projects/{project_id}/issues/{issue_id}",
        headers=owner_headers,
    )
    assert issue_delete.status_code == 204
    project_delete = await api_client.delete(
        f"/organizations/{organization_id}/projects/{project_id}",
        headers=owner_headers,
    )
    assert project_delete.status_code == 204

    ingested = await drain_audit_outbox(test_database)
    assert ingested == {"processed": 14, "failed": 0}

    first_page = await api_client.get(
        f"/organizations/{organization_id}/audit-logs?limit=2&offset=0",
        headers=owner_headers,
    )
    second_page = await api_client.get(
        f"/organizations/{organization_id}/audit-logs?limit=2&offset=2",
        headers=owner_headers,
    )
    invalid_page = await api_client.get(
        f"/organizations/{organization_id}/audit-logs?limit=201",
        headers=owner_headers,
    )
    complete_history = await api_client.get(
        f"/organizations/{organization_id}/audit-logs?limit=200",
        headers=owner_headers,
    )
    assert first_page.status_code == second_page.status_code == 200
    assert len(first_page.json()) == len(second_page.json()) == 2
    assert not {entry["id"] for entry in first_page.json()} & {
        entry["id"] for entry in second_page.json()
    }
    assert invalid_page.status_code == 422
    assert complete_history.status_code == 200, complete_history.text

    expected_actions = {
        "organization.created",
        "organization.updated",
        "organization.deleted",
        "organization.member_added",
        "organization.member_role_updated",
        "organization.member_removed",
        "project.created",
        "project.updated",
        "project.deleted",
        "issue.created",
        "issue.updated",
        "issue.deleted",
        "comment.created",
        "comment.updated",
        "comment.deleted",
    }
    history = complete_history.json()
    assert expected_actions - {"organization.deleted"} <= {
        entry["action"] for entry in history
    }
    serialized_history = json.dumps(history)
    assert "Sensitive issue description" not in serialized_history
    assert "Sensitive comment body" not in serialized_history
    assert "Edited sensitive comment" not in serialized_history

    deleted = await api_client.delete(
        f"/organizations/{organization_id}",
        headers=owner_headers,
    )
    assert deleted.status_code == 204, deleted.text
    deleted_event = await drain_audit_outbox(test_database)
    assert deleted_event == {"processed": 1, "failed": 0}

    async with test_database.admin_engine.connect() as connection:
        persisted = await connection.execute(
            select(AuditLog.action).where(AuditLog.organization_id == organization_id)
        )
        assert expected_actions <= set(persisted.scalars().all())


@pytest.mark.asyncio
async def test_auth_registration_race_and_login_backoff(
    api_client: Any,
    tracked_resources: TrackedResources,
) -> None:
    import asyncio

    email = f"auth-backoff-{uuid.uuid4().hex}@example.com"
    password = "Integration-Test-Password-123!"
    tracked_resources.emails.add(email)
    registration_payload = {
        "email": email,
        "full_name": "Backoff User",
        "password": password,
    }
    created = await api_client.post("/auth/register", json=registration_payload)
    assert created.status_code == 201, created.text
    duplicate = await api_client.post("/auth/register", json=registration_payload)
    assert duplicate.status_code == 409

    race_email = f"auth-race-{uuid.uuid4().hex}@example.com"
    tracked_resources.emails.add(race_email)
    race_payload = {
        "email": race_email,
        "full_name": "Race User",
        "password": password,
    }
    raced = await asyncio.gather(
        api_client.post("/auth/register", json=race_payload),
        api_client.post("/auth/register", json=race_payload),
    )
    assert sorted(response.status_code for response in raced) == [201, 409]

    for _ in range(4):
        failed = await api_client.post(
            "/auth/token",
            data={"username": email, "password": "Wrong-Password"},
        )
        assert failed.status_code == 401
        assert failed.json()["detail"] == "Invalid email or password"

    locked = await api_client.post(
        "/auth/token",
        data={"username": email, "password": "Wrong-Password"},
    )
    assert locked.status_code == 429
    retry_after = int(locked.headers["Retry-After"])
    assert retry_after > 0

    await asyncio.sleep(retry_after + 0.1)
    recovered = await api_client.post(
        "/auth/token",
        data={"username": email, "password": password},
    )
    assert recovered.status_code == 200, recovered.text

    for _ in range(4):
        failed_after_recovery = await api_client.post(
            "/auth/token",
            data={"username": email, "password": "Wrong-Password"},
        )
        assert failed_after_recovery.status_code == 401
