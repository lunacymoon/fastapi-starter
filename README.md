# fastapi-starter

[![CI](https://github.com/lunacymoon/fastapi-starter/actions/workflows/ci.yml/badge.svg)](https://github.com/lunacymoon/fastapi-starter/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.9%2B-blue)
![License](https://img.shields.io/badge/license-MIT-green)

A **small but complete** FastAPI backend template. It uses a simple multi-user "bookmarks + tags" domain to show the layering, authentication, error handling, logging, testing, and CI/CD tooling a production-ready backend service should have.

The goal isn't a do-everything framework. It's a project you can **read end to end in 15 minutes**, with the reasoning behind every design decision visible.

## Features

- **FastAPI + Pydantic v2 + pydantic-settings**: type-safe request validation and environment-based configuration
- **SQLAlchemy 2.0 async + Alembic**: async ORM, with the schema managed through migrations
- **Authentication**: register / login / refresh / logout, Argon2id password hashing, short-lived JWT access tokens, rotating refresh tokens (stored hashed) with reuse detection, login brute-force protection; every bookmark/tag endpoint is per-user
- **Layered architecture**: `api` → `services` → `repositories` → `models`, with a Unit of Work managing transactions
- **Consistent error format**: every error (including 422 / 404 / 500) returns the same shape with a machine-readable error code
- **Request IDs**: every request gets an `X-Request-ID`, which appears in the response headers, error bodies, and every log line
- **Structured JSON logs**: ready to ship to Loki / Elasticsearch / CloudWatch or similar
- **`/health` endpoint**: also checks the database connection and returns 503 on failure, so it works as a readiness probe
- **Tests**: pytest + httpx `AsyncClient`, a fresh in-memory SQLite database per test, ~98% coverage
- **Tooling**: ruff (lint + format), mypy (strict), pre-commit, GitHub Actions, multi-stage Docker build (non-root)

## API overview

| Method | Path | Auth | Description |
| --- | --- | --- | --- |
| `GET` | `/health` | | Health check (including the database) |
| `POST` | `/api/v1/auth/register` | | Create an account |
| `POST` | `/api/v1/auth/login` | | Email + password → access + refresh token |
| `POST` | `/api/v1/auth/refresh` | | Rotate the refresh token, get a new pair |
| `POST` | `/api/v1/auth/logout` | | Revoke the session the refresh token belongs to |
| `POST` | `/api/v1/auth/logout-all` | Bearer | Revoke all of the current user's sessions |
| `GET` | `/api/v1/auth/me` | Bearer | The current user |
| `POST` | `/api/v1/bookmarks` | Bearer | Create a bookmark |
| `GET` | `/api/v1/bookmarks?page=1&size=20&tag=python&q=fastapi` | Bearer | Paginated list, filterable by tag and searchable by keyword |
| `GET` | `/api/v1/bookmarks/{id}` | Bearer | Get a single bookmark |
| `PATCH` | `/api/v1/bookmarks/{id}` | Bearer | Partial update (only the fields you send are changed) |
| `DELETE` | `/api/v1/bookmarks/{id}` | Bearer | Delete a bookmark |
| `GET` | `/api/v1/tags` | Bearer | List your tags in use with their bookmark counts |

Bookmarks and tags belong to the user who created them. Each user sees only their own; another user's bookmark id returns **404, not 403**, so ids of other users' data cannot be probed. URLs and tag names are unique per user, not globally.

Once running, Swagger UI is available at <http://localhost:8000/docs>. Click **Authorize** and paste an access token from `/auth/login` to call the protected endpoints.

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
| 401 | `NOT_AUTHENTICATED` | Missing, invalid, or expired access token (with `WWW-Authenticate: Bearer`) |
| 401 | `INVALID_CREDENTIALS` | Wrong email or password (same message for both) |
| 401 | `INVALID_REFRESH_TOKEN` | Unknown, expired, or revoked refresh token |
| 401 | `REFRESH_TOKEN_REUSED` | An already-rotated refresh token was presented; that login's whole token family is now revoked |
| 404 | `BOOKMARK_NOT_FOUND` / `NOT_FOUND` | Bookmark doesn't exist (or belongs to another user) / route doesn't exist |
| 405 | `METHOD_NOT_ALLOWED` | HTTP method not supported |
| 409 | `BOOKMARK_ALREADY_EXISTS` | You already have a bookmark with this URL |
| 409 | `EMAIL_ALREADY_REGISTERED` | Registration with an email that already has an account |
| 429 | `TOO_MANY_LOGIN_ATTEMPTS` | Too many failed logins for this account or IP (with `Retry-After`) |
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
│   │       ├── auth.py        # register / login / refresh / logout / me
│   │       ├── bookmarks.py   # bookmark and tag endpoints
│   │       └── health.py      # /health
│   ├── core/
│   │   ├── config.py          # Settings (pydantic-settings)
│   │   ├── errors.py          # error codes, exception classes, exception handlers
│   │   ├── logging.py         # JSON formatter + request id contextvar
│   │   ├── middleware.py      # pure ASGI middleware (request id, access log)
│   │   ├── rate_limit.py      # in-process login brute-force protection
│   │   └── security.py        # Argon2id hashing, JWTs, refresh-token helpers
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
```

Then follow the [authentication walkthrough](#authentication) below.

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
| `SECRET_KEY` | dev-only value | Key that signs JWTs. **Required in `staging`/`production`** (startup fails if it is unset, the dev default, or shorter than 32 chars). Generate one with `python -c "import secrets; print(secrets.token_urlsafe(48))"` |
| `ACCESS_TOKEN_TTL_SECONDS` | `900` | Access token lifetime (15 min) |
| `REFRESH_TOKEN_TTL_SECONDS` | `1209600` | Refresh token lifetime (14 days, sliding on each refresh) |
| `JWT_ISSUER` / `JWT_AUDIENCE` | `fastapi-starter` / `fastapi-starter-api` | `iss` / `aud` claims, checked on every request |
| `ARGON2_TIME_COST` / `ARGON2_MEMORY_COST_KIB` / `ARGON2_PARALLELISM` | `3` / `65536` / `4` | Argon2id cost (RFC 9106 low-memory profile). Raising them re-hashes passwords at next login |
| `LOGIN_MAX_FAILURES_PER_ACCOUNT` | `5` | Failed logins per email within the window before it is locked |
| `LOGIN_MAX_FAILURES_PER_IP` | `20` | Failed logins per client IP within the window |
| `LOGIN_FAILURE_WINDOW_SECONDS` | `900` | Sliding window for the two limits above |

## Authentication

### Walkthrough with curl

```bash
API=http://localhost:8000/api/v1

# 1. Register (passwords: 8-128 characters)
curl -X POST $API/auth/register -H 'Content-Type: application/json' \
  -d '{"email": "alice@example.com", "password": "correct horse battery staple"}'
# {"id":1,"email":"alice@example.com","is_active":true,"created_at":"..."}

# 2. Log in: an access token (15 min) + a refresh token (14 days)
curl -X POST $API/auth/login -H 'Content-Type: application/json' \
  -d '{"email": "alice@example.com", "password": "correct horse battery staple"}'
# {"access_token":"eyJ...","refresh_token":"Qm9...","token_type":"bearer",
#  "expires_in":900,"refresh_expires_in":1209600}
ACCESS=...   # paste access_token
REFRESH=...  # paste refresh_token

# 3. Call protected endpoints with the access token
curl -X POST $API/bookmarks -H "Authorization: Bearer $ACCESS" \
  -H 'Content-Type: application/json' \
  -d '{"url": "https://docs.python.org/3/", "title": "Python docs", "tags": ["python", "docs"]}'
curl "$API/bookmarks?tag=python" -H "Authorization: Bearer $ACCESS"
curl $API/auth/me -H "Authorization: Bearer $ACCESS"

# 4. When the access token expires, rotate the refresh token.
#    The response contains a NEW refresh token; the old one is now spent.
curl -X POST $API/auth/refresh -H 'Content-Type: application/json' \
  -d "{\"refresh_token\": \"$REFRESH\"}"

# 5. Presenting the spent token again is treated as theft:
#    401 REFRESH_TOKEN_REUSED, and every token from that login is revoked.
curl -X POST $API/auth/refresh -H 'Content-Type: application/json' \
  -d "{\"refresh_token\": \"$REFRESH\"}"

# 6. (After logging in again) log out this session / log out everywhere
curl -X POST $API/auth/logout -H 'Content-Type: application/json' \
  -d "{\"refresh_token\": \"$REFRESH\"}"
curl -X POST $API/auth/logout-all -H "Authorization: Bearer $ACCESS"
```

### Token design

- **Access token**: a JWT (HS256, signed with `SECRET_KEY`) with `sub`, `exp`, `iat`, `iss`, `aud`, `jti` and `type=access`. Verification pins the algorithm (so `alg=none` and algorithm-confusion tricks fail) and requires every claim. It lives 15 minutes and is never stored server-side.
- **Refresh token**: 256 random bits (`secrets.token_urlsafe(32)`), opaque, not a JWT. The database stores only its SHA-256 hash, so a database leak does not leak usable tokens. A fast hash is fine here (unlike for passwords) because the input has full entropy and can't be brute-forced.
- **Rotation**: each `/auth/refresh` atomically marks the presented token as used (a conditional `UPDATE ... WHERE used_at IS NULL AND revoked_at IS NULL`, so two concurrent refreshes cannot both win) and issues a successor. Expiry is sliding: each new refresh token gets a fresh 14-day lifetime.
- **Token families and reuse detection**: all refresh tokens descending from one login share a `family_id`. If a token that was already rotated shows up again, someone has a copy: either an attacker who stole it, or the real client after the attacker refreshed first. The server can't tell which, so it revokes the **whole family**: both parties are logged out and the real user has to log in again, which cuts the attacker off. Other logins (other devices) are unaffected.
- **Logout** revokes the token's family (that device). **Logout-all** revokes every family of the user. Both are idempotent; `/auth/logout` returns 204 even for unknown tokens so it can't be used to test whether a token is valid.
- **Passwords**: Argon2id via `argon2-cffi`, with the RFC 9106 low-memory parameters (64 MiB, t=3, p=4) by default. Hashing runs in a worker thread so it doesn't block the event loop. If you raise the parameters, each user's hash is upgraded transparently at their next login. Unknown emails are still verified against a dummy hash, so response time doesn't reveal whether an account exists, and the error message is the same for "no such user" and "wrong password".
- **Current user**: each request decodes the access token and loads the user row, so deactivating a user (`is_active = false`) blocks them immediately, at the cost of one primary-key lookup per request.

### Brute-force protection

Failed logins are counted in a sliding window (15 min by default), **per account** (5 failures) and **per client IP** (20 failures). After that, `/auth/login` returns `429 TOO_MANY_LOGIN_ATTEMPTS` with `Retry-After`, without even checking the password, so a locked account can't be guessed. A successful login clears that account's counter (not the IP's). The per-IP limit stops one client from spraying a common password across many accounts. The per-account limit means an attacker can lock out a victim for up to one window; that's the usual trade-off of account lockout, kept mild by the short window.

**Limitation**: the counters are kept **in process memory** (`app/core/rate_limit.py`). With several workers or replicas, each keeps its own counters (an attacker effectively gets N times the budget), and restarts reset them. That's acceptable for a single instance. For multi-instance deployments, move the counters to a shared store (Redis `INCR` + `EXPIRE`, or a DB table) behind the same `LoginRateLimiter` interface, or enforce limits at the API gateway. The client IP comes from the connection; behind a reverse proxy make sure uvicorn's `--proxy-headers` / `--forwarded-allow-ips` are set so it sees the real client address, not the proxy's.

### Trade-offs and what's deliberately left out

- **Access tokens can't be revoked before they expire.** Logout and reuse detection kill refresh tokens; an already-issued access token stays valid for up to 15 minutes (but a deactivated user is blocked immediately, see above). Keeping access tokens short is the mitigation; a denylist of `jti`s would make them stateful.
- **Concurrent refreshes from the same client** (two tabs refreshing with the same token at once) look exactly like reuse and log that session out. Clients should serialize refreshes. Some systems allow a few seconds' grace window; this template prefers the stricter behaviour.
- **HS256 (a shared secret)** is simplest when the same service issues and verifies tokens. If other services must verify tokens without being able to mint them, switch to an asymmetric algorithm (RS256/EdDSA) and publish the public key. Rotating `SECRET_KEY` invalidates all access tokens (refresh tokens are unaffected, so clients recover with one refresh).
- **Tokens in the JSON body**, not cookies: suits mobile apps, CLIs and SPAs that store tokens deliberately. For browser apps, consider putting the refresh token in an `HttpOnly; Secure; SameSite=Strict` cookie (and adding CSRF protection).
- **Registration reveals whether an email is registered** (409). Avoiding that requires an email-verification flow, which is out of scope here, as are password reset, email verification and MFA.
- **Expired refresh tokens** of a user are deleted at their next login. Rows of users who never come back remain; a periodic `DELETE FROM refresh_tokens WHERE expires_at < now()` job keeps the table small.

### Upgrading an existing database

Migration `0002` adds `users` and `refresh_tokens` and makes bookmarks/tags owned by a user. `alembic upgrade head` works both on an empty database and on one at the previous head (`0001`) that already holds data: existing bookmarks and tags are assigned to a placeholder user, `legacy-owner@example.invalid`, created **disabled** with an unusable password. Reassign them to a real account afterwards:

```sql
UPDATE bookmarks SET owner_id = <real user id> WHERE owner_id = <legacy user id>;
UPDATE tags      SET owner_id = <real user id> WHERE owner_id = <legacy user id>;
```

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
- Auth is covered end to end: token rotation, refresh-token reuse revoking the whole family, logout, forged/expired/`alg=none` tokens, login throttling per account and per IP, and cross-user isolation (another user's bookmark is a 404 for every method).
- `tests/test_migrations.py` runs the real Alembic migrations on a temporary SQLite file, including upgrading a database at the previous head that already holds data.
- Tests use the cheapest Argon2 parameters (set in the `settings` fixture), so hashing doesn't slow the suite down.

CI (`.github/workflows/ci.yml`) runs:

1. **lint**: ruff + mypy
2. **test**: pytest on Python 3.10 and 3.13
3. **migrations**: `upgrade → downgrade → upgrade` against a real PostgreSQL, plus `alembic check` to confirm models and migrations are in sync

## Adding a new resource

Using "notes" as an example:

1. **Model**: define `Note(TimestampMixin, Base)` with an `owner_id` foreign key to `users.id` in `app/models/note.py` and export it from `app/models/__init__.py` (so Alembic can see it).
2. **Migration**:
   ```bash
   make revision m="create notes"
   ```
   Review the generated file, then run `make migrate`.
3. **Schemas**: define `NoteCreate`, `NoteUpdate`, and `NoteRead` (`from_attributes=True`) in `app/schemas/note.py`.
4. **Repository**: implement queries in `app/repositories/note.py`, filtering every query by `owner_id`; do **not** commit here.
5. **Unit of Work**: add `self.notes = NoteRepository(self.session)` to `__aenter__` in `app/db/uow.py`.
6. **Error codes**: add `NOTE_NOT_FOUND` to `ErrorCode` in `app/core/errors.py` and create `NoteNotFoundError(NotFoundError)`.
7. **Service**: write the business logic in `app/services/note.py`, calling `await self.uow.commit()`.
8. **Routes**: create a router in `app/api/routes/notes.py`, add `get_note_service` to `app/api/deps.py` (depend on `get_current_user` and pass `owner_id=user.id`, like `get_bookmark_service`, so every route requires auth and is scoped to the caller), and finally `include_router` it in `app/api/router.py`.
9. **Tests**: add happy-path and error-path tests in `tests/test_notes.py`.

## Design decisions

**Why split into routes / services / repositories?**
Routes know only HTTP, services know only business rules, and repositories know only SQL. Business logic can be tested without spinning up HTTP, and swapping the database or API style (say, adding gRPC or background jobs) touches a single layer. At this project's size, three layers are enough, so further abstractions (generic repositories, a DI container) are deliberately left out.

**Why a Unit of Work instead of auto-committing in a dependency?**
Auto-commit blurs where a transaction ends, and makes it easy to discover a failed commit only after the response has already gone out. With a UoW, the service layer calls `commit()` **explicitly**, and anything left uncommitted is always rolled back on exit. The behavior is predictable.

**Why check uniqueness twice?**
The service layer first checks whether the URL exists so it can return a friendly error, but that check isn't reliable under concurrency; the database's unique constraint is the real guarantee. An `IntegrityError` on commit is also mapped to `BOOKMARK_ALREADY_EXISTS` (a test simulates this race).

**Why scope the service to the user instead of checking ownership in each route?**
`get_bookmark_service` builds `BookmarkService(uow, owner_id=user.id)`, and every repository query filters by `owner_id`. A route can't forget an ownership check because there's no unscoped query to call, and other users' rows look exactly like missing rows (hence 404, not 403).

**Why pure ASGI middleware?**
Starlette's `BaseHTTPMiddleware` wraps the entire response stream and has known edge-case problems with streaming responses, background tasks, and contextvars. Pure ASGI middleware takes a few more lines but avoids those side effects and has lower overhead.

**Why a custom `UTCDateTime` type for timestamps?**
SQLite doesn't store time zone information; PostgreSQL does. The custom type always converts to UTC before writing, always returns UTC-aware values on read, and rejects naive datetimes outright, so API output is identical across databases.

**Why `lazy="selectin"` for tags?**
Under asyncio, lazy loading raises an exception. `selectin` loads the tags for all bookmarks with one extra `IN` query, avoiding N+1 queries without adding `options(...)` to every query by hand.

**Why a `create_app()` factory instead of a module-level `app`?**
Importing the module has no side effects (reading settings, opening connections), and tests can pass in their own `Settings` to build an isolated app. Start it with `uvicorn app.main:create_app --factory`.

**Why support Python 3.9?**
Plenty of existing environments are still on 3.9, so the code deliberately uses `Optional[...]` / `Union[...]` rather than `X | Y` (Pydantic and FastAPI evaluate type annotations at runtime). Tests pass locally on 3.9; CI runs 3.10 and 3.13 because GitHub's current runners no longer ship 3.9. The Docker image uses 3.12.

## License

[MIT](LICENSE) © 2026 lunacymoon
