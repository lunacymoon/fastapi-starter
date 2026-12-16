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
