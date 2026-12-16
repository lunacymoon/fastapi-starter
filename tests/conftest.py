from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient, Response

from app.core.config import Settings
from app.main import create_app
from app.models import Base

API = "/api/v1"


@pytest.fixture
def settings() -> Settings:
    return Settings(
        environment="test",
        database_url="sqlite+aiosqlite:///:memory:",
        log_level="WARNING",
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


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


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
