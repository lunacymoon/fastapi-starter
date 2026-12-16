import logging

import pytest
from fastapi import FastAPI
from httpx import AsyncClient


async def test_health_ok(client: AsyncClient) -> None:
    response = await client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["database"] == "ok"
    assert body["version"]


async def test_health_reports_database_outage(app: FastAPI, client: AsyncClient) -> None:
    await app.state.engine.dispose()

    class BrokenFactory:
        def __call__(self) -> None:
            raise ConnectionError("database is down")

    app.state.session_factory = BrokenFactory()

    response = await client.get("/health")

    assert response.status_code == 503
    assert response.json() == {
        "status": "degraded",
        "version": response.json()["version"],
        "database": "unavailable",
    }


async def test_openapi_schema_is_served(client: AsyncClient) -> None:
    response = await client.get("/openapi.json")

    assert response.status_code == 200
    assert "/api/v1/bookmarks" in response.json()["paths"]


async def test_openapi_declares_bearer_security(client: AsyncClient) -> None:
    schema = (await client.get("/openapi.json")).json()

    assert schema["components"]["securitySchemes"]["BearerAuth"] == {
        "type": "http",
        "scheme": "bearer",
        "bearerFormat": "JWT",
        "description": "Access token from `POST /api/v1/auth/login` (or `/auth/refresh`).",
    }
    paths = schema["paths"]
    assert paths["/api/v1/bookmarks"]["get"]["security"] == [{"BearerAuth": []}]
    assert paths["/api/v1/tags"]["get"]["security"] == [{"BearerAuth": []}]
    assert paths["/api/v1/auth/me"]["get"]["security"] == [{"BearerAuth": []}]
    assert "security" not in paths["/api/v1/auth/login"]["post"]
    assert "security" not in paths["/api/v1/auth/register"]["post"]


async def test_startup_warns_about_the_dev_secret_key(
    app: FastAPI, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger="app.main"):
        async with app.router.lifespan_context(app):
            pass

    assert "development SECRET_KEY" in caplog.text
