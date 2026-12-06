from arq import cron
from arq.connections import RedisSettings

from app.core.config import settings
from app.workers.audit_ingestion import process_audit_outbox
from app.workers.runtime import shutdown, startup


class WorkerSettings:
    functions = [process_audit_outbox]
    cron_jobs = [
        cron(
            process_audit_outbox,
            second={0, 5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55},
            run_at_startup=True,
            max_tries=3,
            keep_result=0,
        )
    ]
    on_startup = startup
    on_shutdown = shutdown
    redis_settings = RedisSettings.from_dsn(settings.redis_url)
    max_jobs = 1
    health_check_interval = 15
    health_check_key = "multi-tenant-issue-tracker-api:arq:audit:health"
