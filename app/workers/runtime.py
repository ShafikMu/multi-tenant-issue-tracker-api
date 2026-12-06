from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings


async def startup(ctx: dict[str, Any]) -> None:
    if not settings.worker_database_url:
        raise RuntimeError(
            "WORKER_DATABASE_URL must point to the restricted pulseboard_worker role"
        )

    engine = create_async_engine(
        settings.worker_database_url,
        pool_pre_ping=True,
    )
    try:
        async with engine.connect() as connection:
            result = await connection.execute(
                text(
                    """
                    SELECT current_user,
                           role.rolsuper,
                           role.rolbypassrls,
                           EXISTS (
                               SELECT 1
                               FROM pg_class AS relation
                               JOIN pg_namespace AS namespace
                                 ON namespace.oid = relation.relnamespace
                               WHERE namespace.nspname = 'public'
                                 AND relation.relname IN (
                                     'audit_logs',
                                     'audit_event_outbox'
                                 )
                                 AND pg_has_role(
                                     current_user,
                                     relation.relowner,
                                     'MEMBER'
                                 )
                           ) AS owns_worker_tables,
                           (
                               to_regclass('public.audit_logs') IS NOT NULL
                               AND to_regclass(
                                   'public.audit_event_outbox'
                               ) IS NOT NULL
                           ) AS worker_tables_exist,
                           CASE
                               WHEN to_regclass('public.audit_logs') IS NOT NULL
                                AND to_regclass(
                                    'public.audit_event_outbox'
                                ) IS NOT NULL
                               THEN (
                                   has_table_privilege(
                                       current_user,
                                       'public.audit_event_outbox',
                                       'SELECT'
                                   )
                                   AND has_table_privilege(
                                       current_user,
                                       'public.audit_event_outbox',
                                       'UPDATE'
                                   )
                                   AND has_table_privilege(
                                       current_user,
                                       'public.audit_event_outbox',
                                       'DELETE'
                                   )
                                   AND has_table_privilege(
                                       current_user,
                                       'public.audit_logs',
                                       'INSERT'
                                   )
                               )
                               ELSE false
                           END AS has_worker_privileges
                    FROM pg_roles AS role
                    WHERE role.rolname = current_user
                    """
                )
            )
            role = result.one_or_none()
            if (
                role is None
                or role[0] != "pulseboard_worker"
                or role[1]
                or role[2]
                or role[3]
                or not role[4]
                or not role[5]
            ):
                raise RuntimeError(
                    "Worker DB role must be pulseboard_worker, non-superuser, "
                    "non-BYPASSRLS, must not own worker tables, and must have "
                    "the expected schema and table privileges"
                )
    except Exception:
        await engine.dispose()
        raise

    ctx["audit_engine"] = engine
    ctx["audit_sessionmaker"] = async_sessionmaker(
        engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )


async def shutdown(ctx: dict[str, Any]) -> None:
    engine = ctx.pop("audit_engine", None)
    if engine is not None:
        await engine.dispose()
