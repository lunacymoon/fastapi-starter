from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient, Response

from app.core.config import Settings
from app.main import create_app
from app.models import Base

API = "/api/v1"
PASSWORD = "correct horse battery staple"


@pytest.fixture
def settings() -> Settings:
    return Settings(
        environment="test",
        database_url="sqlite+aiosqlite:///:memory:",
        log_level="WARNING",
        # Cheapest valid Argon2 parameters: hashing cost is irrelevant to what tests check.
        argon2_time_cost=1,
        argon2_memory_cost_kib=8,
        argon2_parallelism=1,
        _env_file=None,  # type: ignore[call-arg]  # don't read a developer's .env
    )


@pytest.fixture
async def app(settings: Settings) -> AsyncIterator[FastAPI]:
    """A fresh app + in-memory database per test: full isolation, no cleanup logic."""
    application = create_app(settings)
    async with application.state.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield application
    await application.state.engine.dispose()


def make_client(app: FastAPI, *, client_ip: str = "127.0.0.1") -> AsyncClient:
    transport = ASGITransport(app=app, client=(client_ip, 50000))
    return AsyncClient(transport=transport, base_url="http://test")


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    """An anonymous client (no Authorization header)."""
    async with make_client(app) as ac:
        yield ac


# --------------------------------------------------------------------------- auth helpers


async def register(client: AsyncClient, email: str, password: str = PASSWORD) -> dict[str, Any]:
    response = await client.post(
        f"{API}/auth/register", json={"email": email, "password": password}
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


async def login(client: AsyncClient, email: str, password: str = PASSWORD) -> dict[str, Any]:
    response = await client.post(f"{API}/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def bearer(access_token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {access_token}"}


@pytest.fixture
async def authenticated(client: AsyncClient) -> dict[str, Any]:
    """Register + log in alice and make `client` send her access token."""
    await register(client, "alice@example.com")
    tokens = await login(client, "alice@example.com")
    client.headers.update(bearer(tokens["access_token"]))
    return tokens


UserClientFactory = Callable[[str], Awaitable[AsyncClient]]


@pytest.fixture
async def user_client(app: FastAPI) -> AsyncIterator[UserClientFactory]:
    """Factory: an extra client logged in as a newly registered user."""
    clients: list[AsyncClient] = []

    async def _make(email: str) -> AsyncClient:
        ac = make_client(app)
        clients.append(ac)
        await register(ac, email)
        tokens = await login(ac, email)
        ac.headers.update(bearer(tokens["access_token"]))
        return ac

    yield _make
    for ac in clients:
        await ac.aclose()


# --------------------------------------------------------------------------- bookmarks

CreateBookmark = Callable[..., Awaitable[dict[str, Any]]]


@pytest.fixture
def create_bookmark(client: AsyncClient) -> CreateBookmark:
    counter = {"n": 0}

    async def _create(**overrides: Any) -> dict[str, Any]:
        counter["n"] += 1
        payload: dict[str, Any] = {
            "url": f"https://example.org/articles/{counter['n']}",
            "title": f"Article {counter['n']}",
            "tags": [],
        }
        payload.update(overrides)
        response: Response = await client.post(f"{API}/bookmarks", json=payload)
        assert response.status_code == 201, response.text
        body: dict[str, Any] = response.json()
        return body

    return _create
