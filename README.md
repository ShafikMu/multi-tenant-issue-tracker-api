# Pulseboard API

Pulseboard is a Python API backend for a multi-tenant issue-tracking service. It
demonstrates organization-scoped access control, optimistic concurrency, audit
events, and a separately run background worker. It is a portfolio project, not a
deployed or production-certified service.

## What it includes

- FastAPI endpoints for registration, bearer-token authentication,
  organizations and memberships, projects, issues, comments, and audit history.
- PostgreSQL row-level security (RLS) and organization-role authorization.
- Versioned updates: clients send `expected_version`; stale writes receive
  `409 Conflict`.
- Bounded offset pagination for organization, member, project, issue, and
  comment lists. These endpoints return `{items, total, limit, offset}`; `limit`
  defaults to 50 and is capped at 100.
- Transactional audit-event outbox with an ARQ worker that retries ingestion.
- Redis-backed API rate limits and failed-login throttling.
- Alembic migrations, Docker Compose services for local PostgreSQL/Redis, and a
  restricted worker profile.

## Stack

Python 3.13+, FastAPI, SQLModel/SQLAlchemy, PostgreSQL, Redis, ARQ, Alembic, and
`uv`.

## Local development

Prerequisites: Python 3.13 or later, `uv`, and Docker Compose.

1. Copy the example environment file and replace its development placeholders:

   ```powershell
   Copy-Item .env.example .env
   ```

2. Install the locked runtime and development dependencies:

   ```powershell
   uv sync --locked --group dev
   ```

3. Start local PostgreSQL and Redis, then apply migrations:

   ```powershell
   docker compose up -d db redis
   uv run alembic upgrade head
   ```

4. Start the API:

   ```powershell
   uv run uvicorn app.main:app --reload
   ```

Interactive API documentation is available at `http://127.0.0.1:8000/docs`.

The example `.env` uses the local Compose database's development `postgres`
account for convenience. Do not use a superuser, table owner, or `BYPASSRLS`
role as the application role in a real deployment; PostgreSQL RLS does not
isolate those principals. Production should use separate restricted runtime,
migration, and worker credentials. See [OPERATIONS.md](./OPERATIONS.md) for the
release, migration, recovery, and deployment cautions.

## Worker

The audit worker is configured in `app/workers/settings.py` and polls on a
five-second schedule. Its database startup check requires the restricted
`pulseboard_worker` role. Provision that role and apply migrations before
starting the optional Compose profile:

```powershell
docker compose --profile worker up -d --build
```

The worker profile uses `WORKER_DB_PASSWORD` from the local `.env` file. Keep
real credentials out of source control.

## Tests and quality checks

Run the unit suite:

```powershell
uv run python -m pytest -q
```

The PostgreSQL/Redis integration tests require a separate database whose name
ends in `_test`, plus the restricted `pulseboard_app` and `pulseboard_worker`
roles. Set `TEST_DATABASE_URL` to that database, then enable the tests:

```powershell
$env:PULSEBOARD_RUN_INTEGRATION = "1"
uv run python -m pytest -q --cov=app --cov-report=term
Remove-Item Env:PULSEBOARD_RUN_INTEGRATION
```

CI runs the integration suite with a 70% application coverage floor, Ruff lint
and formatting checks, Pyright checks for the API schemas and security helpers,
and a `pip-audit` dependency scan.

## Pagination example

```http
GET /organizations/{org_id}/projects?limit=20&offset=0
```

```json
{
  "items": [],
  "total": 0,
  "limit": 20,
  "offset": 0
}
```

## Scope and deployment status

This repository contains an API and background worker, not a frontend. It does
not currently implement password recovery, email verification, or token
refresh/revocation. It has no production hosting provider, production
credentials, deployment pipeline, or provider-level backup/restore drills.
`OPERATIONS.md` describes provisional recovery objectives and procedures for
future evaluation; they are not evidence of a deployed recovery setup.

## License

This project is distributed under the MIT License. See [LICENSE](./LICENSE).
