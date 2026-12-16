# fastapi-starter

[![CI](https://github.com/lunacymoon/fastapi-starter/actions/workflows/ci.yml/badge.svg)](https://github.com/lunacymoon/fastapi-starter/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.9%2B-blue)
![License](https://img.shields.io/badge/license-MIT-green)

A **small but complete** FastAPI backend template. It uses a simple "bookmarks + tags" domain to show the layering, error handling, logging, testing, and CI/CD tooling a production-ready backend service should have.

The goal isn't a do-everything framework. It's a project you can **read end to end in 15 minutes**, with the reasoning behind every design decision visible.

## Features

- **FastAPI + Pydantic v2 + pydantic-settings**: type-safe request validation and environment-based configuration
- **SQLAlchemy 2.0 async + Alembic**: async ORM, with the schema managed through migrations
- **Layered architecture**: `api` → `services` → `repositories` → `models`, with a Unit of Work managing transactions
- **Consistent error format**: every error (including 422 / 404 / 500) returns the same shape with a machine-readable error code
- **Request IDs**: every request gets an `X-Request-ID`, which appears in the response headers, error bodies, and every log line
- **Structured JSON logs**: ready to ship to Loki / Elasticsearch / CloudWatch or similar
- **`/health` endpoint**: also checks the database connection and returns 503 on failure, so it works as a readiness probe
- **Tests**: pytest + httpx `AsyncClient`, a fresh in-memory SQLite database per test, ~96% coverage
- **Tooling**: ruff (lint + format), mypy (strict), pre-commit, GitHub Actions, multi-stage Docker build (non-root)

## API overview

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/health` | Health check (including the database) |
| `POST` | `/api/v1/bookmarks` | Create a bookmark |
| `GET` | `/api/v1/bookmarks?page=1&size=20&tag=python&q=fastapi` | Paginated list, filterable by tag and searchable by keyword |
| `GET` | `/api/v1/bookmarks/{id}` | Get a single bookmark |
| `PATCH` | `/api/v1/bookmarks/{id}` | Partial update (only the fields you send are changed) |
| `DELETE` | `/api/v1/bookmarks/{id}` | Delete a bookmark |
| `GET` | `/api/v1/tags` | List tags in use with their bookmark counts |

Once running, Swagger UI is available at <http://localhost:8000/docs>.

### Error response format

Every error looks like this, so frontends and other services only have one format to handle:

```json
{
  "error": {
    "code": "BOOKMARK_ALREADY_EXISTS",
    "message": "A bookmark with this URL already exists",
    "details": { "url": "https://example.org/" },
    "request_id": "6f1c2b0e9a8d4c1f8e7a6b5c4d3e2f10"
  }
}
```

| HTTP | `code` | When |
| --- | --- | --- |
| 404 | `BOOKMARK_NOT_FOUND` / `NOT_FOUND` | Bookmark doesn't exist / route doesn't exist |
| 405 | `METHOD_NOT_ALLOWED` | HTTP method not supported |
| 409 | `BOOKMARK_ALREADY_EXISTS` | Duplicate URL |
| 422 | `VALIDATION_ERROR` | Request validation failed; `details` lists the error for each field |
| 500 | `INTERNAL_ERROR` | Unexpected error (internal details are never leaked; they go to the logs only) |

## Architecture

```mermaid
flowchart LR
    client([Client]) -->|HTTP| mw

    subgraph app[FastAPI app]
        mw[RequestContextMiddleware<br/>request id + access log]
        mw --> router[api/routes<br/>HTTP ↔ schemas]
        router -->|Depends| svc[services<br/>business logic]
        svc --> uow[UnitOfWork<br/>transaction boundary]
        uow --> repo[repositories<br/>data access]
        repo --> models[models<br/>SQLAlchemy ORM]
        router -.->|AppError| handlers[core/errors<br/>unified error format]
    end

    models --> db[(PostgreSQL<br/>tests: SQLite)]
```

Requests flow in one direction. The **route layer** deals only with HTTP (parsing parameters, setting status codes). The **service layer** owns business rules and raises domain errors (e.g. `BookmarkNotFoundError`). **Repositories** only query and write, and never commit. The **Unit of Work** decides when a transaction commits or rolls back.

## Project structure

```text
fastapi-starter/
├── app/
│   ├── main.py                # create_app() application factory
│   ├── api/
│   │   ├── deps.py            # dependency injection: session factory → UoW → service
│   │   ├── router.py          # aggregates the /api/v1 routes
│   │   └── routes/
│   │       ├── bookmarks.py   # bookmark and tag endpoints
│   │       └── health.py      # /health
│   ├── core/
│   │   ├── config.py          # Settings (pydantic-settings)
│   │   ├── errors.py          # error codes, exception classes, exception handlers
│   │   ├── logging.py         # JSON formatter + request id contextvar
│   │   └── middleware.py      # pure ASGI middleware (request id, access log)
│   ├── db/
│   │   ├── base.py            # DeclarativeBase, naming conventions, UTCDateTime
│   │   ├── session.py         # async engine / sessionmaker
│   │   └── uow.py             # Unit of Work
│   ├── models/                # SQLAlchemy ORM models
│   ├── repositories/          # data access layer
│   ├── schemas/               # Pydantic request / response models
│   └── services/              # business logic
├── alembic/                   # database migrations (async env)
├── tests/                     # pytest
├── Dockerfile                 # multi-stage build, non-root
├── docker-compose.yml         # api + migrate + postgres
├── Makefile
└── pyproject.toml
```

## Quick start

### Option 1: Docker Compose (PostgreSQL)

```bash
docker compose up --build
```

Compose starts PostgreSQL, runs `alembic upgrade head`, then starts the API. Once it's up:

```bash
curl http://localhost:8000/health

curl -X POST http://localhost:8000/api/v1/bookmarks \
  -H 'Content-Type: application/json' \
  -d '{"url": "https://docs.python.org/3/", "title": "Python 官方文件", "tags": ["python", "docs"]}'

curl 'http://localhost:8000/api/v1/bookmarks?tag=python'
```

### Option 2: Local development (SQLite, no Docker)

Requires Python 3.9+.

```bash
make install          # create .venv, install the package and dev tools, install the pre-commit hook
cp .env.example .env  # optional; the defaults work out of the box
make run              # run migrations and start with --reload
```

Without Make:

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e '.[dev]'
alembic upgrade head
uvicorn app.main:create_app --factory --reload
```

> For local development, set `LOG_JSON=false` to get human-readable logs.

### Configuration

All settings come from environment variables (or `.env`). See [`.env.example`](.env.example) and [`app/core/config.py`](app/core/config.py) for the full list.

| Variable | Default | Description |
| --- | --- | --- |
| `DATABASE_URL` | `sqlite+aiosqlite:///./dev.db` | For PostgreSQL use `postgresql+asyncpg://...` |
| `ENVIRONMENT` | `local` | `local` / `test` / `staging` / `production` |
| `LOG_LEVEL` | `INFO` | Log level |
| `LOG_JSON` | `true` | Whether to emit JSON logs |

## Testing and code quality

```bash
make test       # pytest + coverage report
make lint       # ruff check + ruff format --check
make typecheck  # mypy --strict
make check      # all of the above (same as CI)
```

How the tests are designed:

- Every test builds a **brand-new app and in-memory SQLite database**, so tests are fully isolated and need no cleanup logic.
- httpx `AsyncClient` + `ASGITransport` call the ASGI app directly; no server needs to be running.
- Both happy paths and error paths are covered: validation failures, 404, 409, 405, 500, `/health` with the database down, and the race where two requests create the same URL at the same time.

CI (`.github/workflows/ci.yml`) runs:

1. **lint**: ruff + mypy
2. **test**: pytest on Python 3.9 and 3.12
3. **migrations**: `upgrade → downgrade → upgrade` against a real PostgreSQL, plus `alembic check` to confirm models and migrations are in sync

## Adding a new resource

Using "notes" as an example:

1. **Model**: define `Note(TimestampMixin, Base)` in `app/models/note.py` and export it from `app/models/__init__.py` (so Alembic can see it).
2. **Migration**:
   ```bash
   make revision m="create notes"
   ```
   Review the generated file, then run `make migrate`.
3. **Schemas**: define `NoteCreate`, `NoteUpdate`, and `NoteRead` (`from_attributes=True`) in `app/schemas/note.py`.
4. **Repository**: implement queries in `app/repositories/note.py`; do **not** commit here.
5. **Unit of Work**: add `self.notes = NoteRepository(self.session)` to `__aenter__` in `app/db/uow.py`.
6. **Error codes**: add `NOTE_NOT_FOUND` to `ErrorCode` in `app/core/errors.py` and create `NoteNotFoundError(NotFoundError)`.
7. **Service**: write the business logic in `app/services/note.py`, calling `await self.uow.commit()`.
8. **Routes**: create a router in `app/api/routes/notes.py`, add `get_note_service` to `app/api/deps.py`, and finally `include_router` it in `app/api/router.py`.
9. **Tests**: add happy-path and error-path tests in `tests/test_notes.py`.

## Design decisions

**Why split into routes / services / repositories?**
Routes know only HTTP, services know only business rules, and repositories know only SQL. Business logic can be tested without spinning up HTTP, and swapping the database or API style (say, adding gRPC or background jobs) touches a single layer. At this project's size, three layers are enough, so further abstractions (generic repositories, a DI container) are deliberately left out.

**Why a Unit of Work instead of auto-committing in a dependency?**
Auto-commit blurs where a transaction ends, and makes it easy to discover a failed commit only after the response has already gone out. With a UoW, the service layer calls `commit()` **explicitly**, and anything left uncommitted is always rolled back on exit. The behavior is predictable.

**Why check uniqueness twice?**
The service layer first checks whether the URL exists so it can return a friendly error, but that check isn't reliable under concurrency; the database's unique constraint is the real guarantee. An `IntegrityError` on commit is also mapped to `BOOKMARK_ALREADY_EXISTS` (a test simulates this race).

**Why pure ASGI middleware?**
Starlette's `BaseHTTPMiddleware` wraps the entire response stream and has known edge-case problems with streaming responses, background tasks, and contextvars. Pure ASGI middleware takes a few more lines but avoids those side effects and has lower overhead.

**Why a custom `UTCDateTime` type for timestamps?**
SQLite doesn't store time zone information; PostgreSQL does. The custom type always converts to UTC before writing, always returns UTC-aware values on read, and rejects naive datetimes outright, so API output is identical across databases.

**Why `lazy="selectin"` for tags?**
Under asyncio, lazy loading raises an exception. `selectin` loads the tags for all bookmarks with one extra `IN` query, avoiding N+1 queries without adding `options(...)` to every query by hand.

**Why a `create_app()` factory instead of a module-level `app`?**
Importing the module has no side effects (reading settings, opening connections), and tests can pass in their own `Settings` to build an isolated app. Start it with `uvicorn app.main:create_app --factory`.

**Why support Python 3.9?**
Plenty of existing environments are still on 3.9, so the code deliberately uses `Optional[...]` / `Union[...]` rather than `X | Y` (Pydantic and FastAPI evaluate type annotations at runtime). CI tests on both 3.9 and 3.12; the Docker image uses 3.12.

## License

[MIT](LICENSE) © 2026 lunacymoon
