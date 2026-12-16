import json
import logging

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.core.logging import JSONFormatter, request_id_ctx


async def test_request_id_is_generated(client: AsyncClient) -> None:
    response = await client.get("/health")

    request_id = response.headers["X-Request-ID"]
    assert len(request_id) == 32


async def test_valid_incoming_request_id_is_propagated(client: AsyncClient) -> None:
    response = await client.get("/health", headers={"X-Request-ID": "trace-abc.123"})

    assert response.headers["X-Request-ID"] == "trace-abc.123"


async def test_invalid_incoming_request_id_is_replaced(client: AsyncClient) -> None:
    response = await client.get("/health", headers={"X-Request-ID": "bad id with spaces"})

    assert response.headers["X-Request-ID"] != "bad id with spaces"


async def test_unknown_route_uses_error_format(client: AsyncClient) -> None:
    response = await client.get("/nope")

    assert response.status_code == 404
    error = response.json()["error"]
    assert error["code"] == "NOT_FOUND"
    assert error["request_id"] == response.headers["X-Request-ID"]


async def test_method_not_allowed_uses_error_format(client: AsyncClient) -> None:
    response = await client.put("/health")

    assert response.status_code == 405
    assert response.json()["error"]["code"] == "METHOD_NOT_ALLOWED"


async def test_unhandled_exception_returns_500_without_leaking(app: FastAPI) -> None:
    @app.get("/boom")
    async def boom() -> None:
        raise RuntimeError("secret internal detail")

    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/boom", headers={"X-Request-ID": "req-500"})

    assert response.status_code == 500
    body = response.json()
    assert body["error"]["code"] == "INTERNAL_ERROR"
    assert "secret" not in response.text
    assert body["error"]["request_id"] == "req-500"
    assert response.headers["X-Request-ID"] == "req-500"


async def test_access_log_is_emitted(client: AsyncClient, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger="app.access"):
        await client.get("/health")

    record = next(r for r in caplog.records if r.name == "app.access")
    assert record.__dict__["status_code"] == 200
    assert record.__dict__["path"] == "/health"


def test_json_formatter_includes_request_id_and_extras() -> None:
    token = request_id_ctx.set("rid-1")
    try:
        record = logging.LogRecord("test", logging.INFO, __file__, 1, "hello %s", ("world",), None)
        record.user_id = 7
        line = json.loads(JSONFormatter().format(record))
    finally:
        request_id_ctx.reset(token)

    assert line["message"] == "hello world"
    assert line["level"] == "INFO"
    assert line["request_id"] == "rid-1"
    assert line["user_id"] == 7


def test_json_formatter_serializes_exceptions() -> None:
    try:
        raise ValueError("bad")
    except ValueError:
        import sys

        record = logging.LogRecord("t", logging.ERROR, __file__, 1, "oops", (), sys.exc_info())
    line = json.loads(JSONFormatter().format(record))

    assert "ValueError: bad" in line["exc_info"]
