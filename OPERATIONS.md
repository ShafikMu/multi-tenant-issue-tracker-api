# Operations and Recovery Runbook

## Scope and status

This is a portfolio runbook, not evidence that the Multi-Tenant Issue Tracker API is deployed or production-ready. No hosting provider, production database, object store, secret manager, on-call contact, or deployment pipeline has been configured. Provider-specific setup is intentionally deferred.

Initial recovery objectives for planning are **RPO: 24 hours** and **RTO: 4 hours**. These are provisional targets and must be reviewed before any real deployment. Backup retention, backup region, and incident contacts also need explicit approval.

## Release and migration procedure

Before a release:

1. Require [CI](./.github/workflows/tests.yml), including the PostgreSQL/Redis integration suite, to pass for the exact commit.
2. Review the release diff and every pending Alembic revision. Check locking, data volume, compatibility with the current API and worker, and the migration's `downgrade()` behavior.
3. Confirm a recent backup is available and that its restore procedure has been exercised.
4. Build and retain immutable, commit-tagged application and worker images. The repository currently has a local worker image in [Dockerfile.worker](./Dockerfile.worker) only; it has no production API image or deployment workflow.

For a future deployment:

1. Supply `MIGRATION_DATABASE_URL` from the deployment secret manager using a dedicated migration principal. Do not run migrations as the API or worker role. [alembic/env.py](./alembic/env.py) falls back to `DATABASE_URL` if the migration URL is absent; production releases should set the dedicated URL explicitly.
2. Check the target with `uv run --locked alembic current` and inspect pending revisions with `uv run --locked alembic heads`.
3. Apply reviewed migrations once, as a controlled release step: `uv run --locked alembic upgrade head`.
4. Deploy the API and worker versions compatible with that schema. For incompatible changes, use an expand/contract sequence across releases: add compatible schema, deploy code, backfill and verify, then remove obsolete schema in a later release.
5. Verify API readiness, worker health, database connectivity, and audit-outbox backlog/retries. Keep the prior application image available until the new release passes smoke checks.

### Rollback policy

- Rolling back application code is acceptable only when that version remains compatible with the current database schema.
- Do not automatically run `alembic downgrade` as an application rollback. Prefer a forward fix for schema or data problems.
- A downgrade requires review of its code, a verified backup, an isolated rehearsal, and explicit approval. Some changes are lossy: for example, downgrade of [c0d8e2a4f6b1](./alembic/versions/c0d8e2a4f6b1_preserve_audit_logs_on_org_delete.py) deletes audit logs whose organizations were deleted before recreating the organization foreign key.
- If data must be recovered, restore to an isolated database or instance first. Validate it and plan the cutover; do not overwrite the live database as the initial recovery action.

## Database backup options

Both approaches below are documented for evaluation. Neither is configured for a production provider.

### Option A: managed backups and point-in-time recovery

- Enable the database provider's automated backups and point-in-time recovery (PITR), with encryption and access limited to recovery operators.
- Alert on failed or stale backups and on gaps in the available recovery window. Confirm the configured schedule and WAL/log retention can meet the provisional 24-hour RPO.
- Keep recovery copies isolated from routine application credentials. Choose retention and cross-region/account copying based on the product's data and compliance requirements.
- Restore to a new instance during drills; verify schema, data, connectivity, and application smoke checks before any cutover.

### Option B: scheduled `pg_dump` to object storage

- Use a dedicated backup principal with the minimum read privileges required. Produce a PostgreSQL custom-format archive (`pg_dump --format=custom`) at least frequently enough to meet the approved RPO.
- Deliver archives to encrypted object storage using a separate backup identity. Apply least-privilege access, an approved retention policy, integrity checks, and monitoring for missed uploads.
- Do not put database passwords in command arguments, source control, or the archive. Provision roles and grants separately through controlled infrastructure/configuration; a database dump does not contain cluster roles.
- Validate each archive with `pg_restore --list` and routinely restore it into an isolated database. A daily dump alone does not provide PITR and cannot meet the RPO if a scheduled backup is missed.

## Local restore drill

The following PowerShell drill uses the local Compose database, makes a custom-format dump, restores it into a uniquely named temporary database, compares the Alembic revision and audit table counts, then removes only that temporary database and archive. It does not configure or test a production backup provider.

```powershell
$ErrorActionPreference = "Stop"
$restoreDb = "pulseboard_restore_$([guid]::NewGuid().ToString('N').Substring(0, 8))"
$dumpFile = "/tmp/$restoreDb.dump"
$created = $false

try {
    docker compose exec -T db pg_dump -U postgres -d pulseboard -Fc -f $dumpFile
    if ($LASTEXITCODE -ne 0) { throw "pg_dump failed" }

    docker compose exec -T db createdb -U postgres $restoreDb
    if ($LASTEXITCODE -ne 0) { throw "Could not create temporary restore database" }
    $created = $true

    docker compose exec -T db pg_restore -U postgres -d $restoreDb `
        --no-owner --no-acl --exit-on-error $dumpFile
    if ($LASTEXITCODE -ne 0) { throw "pg_restore failed" }

    $query = "SELECT (SELECT version_num FROM alembic_version LIMIT 1) || '|' || " +
        "(SELECT COUNT(*)::text FROM audit_logs) || '|' || " +
        "(SELECT COUNT(*)::text FROM audit_event_outbox)"
    $sourceState = (docker compose exec -T db psql -U postgres -d pulseboard `
        -At -c $query | Out-String).Trim()
    if ($LASTEXITCODE -ne 0) { throw "Could not inspect source database" }

    $restoredState = (docker compose exec -T db psql -U postgres -d $restoreDb `
        -At -c $query | Out-String).Trim()
    if ($LASTEXITCODE -ne 0) { throw "Could not inspect restored database" }
    if ($sourceState -ne $restoredState) {
        throw "Restored migration revision or audit table counts do not match"
    }

    Write-Output "Restore drill passed: $restoredState"
}
finally {
    docker compose exec -T db dropdb --if-exists -U postgres $restoreDb
    docker compose exec -T db rm -f -- $dumpFile
}
```

For a real recovery, also validate application-critical records and relationships, compare expected migration state, run application and worker smoke checks, and record the recovery point and elapsed time. The local drill is not a substitute for provider-level PITR testing.

## Incident response

Before deployment, assign an incident lead and backup, define escalation and customer-notification channels, and ensure the responders can reach logs, the secret manager, and backup controls without using application credentials.

For an incident:

1. Record the start time, symptoms, affected services/data, and a single incident owner. Preserve relevant logs and current database/backup metadata.
2. Contain the cause without destroying evidence. Pause risky releases and writes if required; do not manually delete audit-outbox rows to reduce a backlog.
3. For suspected credential exposure, revoke the affected database credentials and rotate secrets through the secret manager. Rotate the JWT signing key when token compromise requires invalidating outstanding tokens. Do not paste credentials or customer data into tickets or chat.
4. For data loss or database corruption, preserve the current state, choose a recovery point with the data owner, restore to an isolated target, validate it, and obtain approval before cutover.
5. Verify API and worker health, database access, audit processing, and customer-visible behavior. Communicate status through the approved channel.
6. After recovery, record the timeline, impact, recovery point, data-loss estimate, actions, and follow-up controls.

Redis rate-limit and failed-login counters are ephemeral and are not part of PostgreSQL backups. A Redis loss can reset these counters; authentication rate limiting fails closed during Redis errors, while ordinary API rate limiting intentionally fails open and logs a warning.

PostgreSQL is authoritative for authentication sessions and refresh-token state.
Redis caches active-session checks for 10 seconds and stores revocation markers
to make logout immediate. If Redis is unavailable or its cache is lost, session
checks fall back to PostgreSQL; a lost cache cannot restore a revoked database
session. Organization admin/owner actions check session and membership state
directly in PostgreSQL. Keep Redis private to the application network and
monitor it: stale active-session cache entries can be honored for at most 10
seconds when a revocation marker cannot be written.

Refresh tokens are high-entropy values stored as SHA-256 hashes and rotated
after each successful refresh. Reuse of a previously rotated token revokes the
entire session. Clients must serialize refresh requests to avoid treating
simultaneous refresh attempts as token reuse.

## Open decisions before deployment

- Select a hosting platform and production database provider.
- Approve or revise the provisional RPO (24 hours) and RTO (4 hours).
- Select backup schedule, retention, encryption/key ownership, and recovery region.
- Assign incident responders and notification/escalation channels.
- Configure and exercise backups, restore, release, migration, and rollback procedures in that environment.
