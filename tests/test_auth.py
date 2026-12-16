import hashlib
from datetime import datetime, timedelta, timezone

import jwt
import pytest
from fastapi import FastAPI
from httpx import AsyncClient, Response
from pydantic import SecretStr
from sqlalchemy import select, update

from app.core.config import Settings
from app.core.security import JWT_ALGORITHM, PasswordHasher, create_access_token
from app.models import RefreshToken, User
from tests.conftest import API, PASSWORD, bearer, login, make_client, register

# --------------------------------------------------------------------------- helpers


async def _refresh(client: AsyncClient, token: str) -> Response:
    return await client.post(f"{API}/auth/refresh", json={"refresh_token": token})


async def _set_active(app: FastAPI, email: str, active: bool) -> None:
    async with app.state.session_factory() as session:
        await session.execute(update(User).where(User.email == email).values(is_active=active))
        await session.commit()


def _forge(settings: Settings, **overrides: object) -> str:
    now = datetime.now(timezone.utc)
    claims: dict[str, object] = {
        "sub": "1",
        "type": "access",
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "iat": now,
        "exp": now + timedelta(minutes=5),
    }
    claims.update(overrides)
    claims = {k: v for k, v in claims.items() if v is not None}
    return jwt.encode(claims, settings.secret_key.get_secret_value(), algorithm=JWT_ALGORITHM)


# --------------------------------------------------------------------------- register


async def test_register(client: AsyncClient) -> None:
    response = await client.post(
        f"{API}/auth/register", json={"email": "  Alice@Example.COM ", "password": PASSWORD}
    )

    assert response.status_code == 201
    body = response.json()
    assert body["email"] == "alice@example.com"  # normalized
    assert body["is_active"] is True
    assert set(body) == {"id", "email", "is_active", "created_at"}  # never the hash


async def test_register_stores_argon2id_hash(app: FastAPI, client: AsyncClient) -> None:
    await register(client, "alice@example.com")

    async with app.state.session_factory() as session:
        user = (await session.execute(select(User))).scalar_one()

    assert user.password_hash.startswith("$argon2id$")
    assert PASSWORD not in user.password_hash


async def test_register_duplicate_email_is_case_insensitive(client: AsyncClient) -> None:
    await register(client, "alice@example.com")

    response = await client.post(
        f"{API}/auth/register", json={"email": "ALICE@example.com", "password": PASSWORD}
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "EMAIL_ALREADY_REGISTERED"


async def test_register_race_on_unique_email(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The pre-check passes, but the DB unique constraint fires on commit."""
    from app.repositories.user import UserRepository

    await register(client, "alice@example.com")

    async def _no_user(self: UserRepository, email: str) -> None:
        return None

    monkeypatch.setattr(UserRepository, "get_by_email", _no_user)
    response = await client.post(
        f"{API}/auth/register", json={"email": "alice@example.com", "password": PASSWORD}
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "EMAIL_ALREADY_REGISTERED"


@pytest.mark.parametrize(
    "payload",
    [
        {"email": "not-an-email", "password": PASSWORD},
        {"email": "a@example.com", "password": "short"},
        {"email": "a@example.com", "password": "x" * 129},
        {"email": "a@example.com"},
    ],
)
async def test_register_validation(client: AsyncClient, payload: dict[str, str]) -> None:
    response = await client.post(f"{API}/auth/register", json=payload)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


# --------------------------------------------------------------------------- login


async def test_login_returns_token_pair(client: AsyncClient, settings: Settings) -> None:
    await register(client, "alice@example.com")

    response = await client.post(
        f"{API}/auth/login", json={"email": "Alice@Example.com", "password": PASSWORD}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["expires_in"] == settings.access_token_ttl_seconds
    assert body["refresh_expires_in"] == settings.refresh_token_ttl_seconds
    claims = jwt.decode(
        body["access_token"],
        settings.secret_key.get_secret_value(),
        algorithms=[JWT_ALGORITHM],
        audience=settings.jwt_audience,
    )
    assert claims["type"] == "access"
    assert claims["exp"] - claims["iat"] == settings.access_token_ttl_seconds


@pytest.mark.parametrize(
    ("email", "password"),
    [("alice@example.com", "wrong password"), ("nobody@example.com", PASSWORD)],
)
async def test_login_failure_does_not_reveal_which_part_was_wrong(
    client: AsyncClient, email: str, password: str
) -> None:
    await register(client, "alice@example.com")

    response = await client.post(f"{API}/auth/login", json={"email": email, "password": password})

    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    error = response.json()["error"]
    assert error["code"] == "INVALID_CREDENTIALS"
    assert error["message"] == "Incorrect email or password"


async def test_login_inactive_user_is_rejected(app: FastAPI, client: AsyncClient) -> None:
    await register(client, "alice@example.com")
    await _set_active(app, "alice@example.com", False)

    response = await client.post(
        f"{API}/auth/login", json={"email": "alice@example.com", "password": PASSWORD}
    )

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "INVALID_CREDENTIALS"


async def test_login_upgrades_outdated_password_hash(app: FastAPI, client: AsyncClient) -> None:
    await register(client, "alice@example.com")
    async with app.state.session_factory() as session:
        old_hash = (await session.execute(select(User.password_hash))).scalar_one()

    # Simulate raising the cost parameters in a new release.
    app.state.password_hasher = PasswordHasher(time_cost=2, memory_cost_kib=16, parallelism=1)
    await login(client, "alice@example.com")

    async with app.state.session_factory() as session:
        new_hash = (await session.execute(select(User.password_hash))).scalar_one()
    assert new_hash != old_hash
    assert "t=2" in new_hash and "m=16" in new_hash
    await login(client, "alice@example.com")  # still works with the upgraded hash


# --------------------------------------------------------------------------- rate limiting


async def test_login_is_throttled_per_account(app: FastAPI, client: AsyncClient) -> None:
    await register(client, "alice@example.com")
    limit = app.state.settings.login_max_failures_per_account
    bad = {"email": "alice@example.com", "password": "wrong password"}

    for _ in range(limit):
        assert (await client.post(f"{API}/auth/login", json=bad)).status_code == 401

    # Locked even with the correct password: the password is not even checked.
    response = await client.post(
        f"{API}/auth/login", json={"email": "alice@example.com", "password": PASSWORD}
    )
    assert response.status_code == 429
    error = response.json()["error"]
    assert error["code"] == "TOO_MANY_LOGIN_ATTEMPTS"
    retry_after = int(response.headers["Retry-After"])
    assert 0 < retry_after <= app.state.settings.login_failure_window_seconds
    assert error["details"] == {"retry_after": retry_after}

    # Another account from the same IP is unaffected (per-IP limit is higher).
    await register(client, "bob@example.com")
    await login(client, "bob@example.com")


async def test_successful_login_resets_account_failures(app: FastAPI, client: AsyncClient) -> None:
    await register(client, "alice@example.com")
    limit = app.state.settings.login_max_failures_per_account
    bad = {"email": "alice@example.com", "password": "wrong password"}

    for _ in range(limit - 1):
        await client.post(f"{API}/auth/login", json=bad)
    await login(client, "alice@example.com")
    for _ in range(limit - 1):
        assert (await client.post(f"{API}/auth/login", json=bad)).status_code == 401

    await login(client, "alice@example.com")


async def test_login_is_throttled_per_ip(app: FastAPI, client: AsyncClient) -> None:
    """Password spraying: one IP, a different account each time."""
    limit = app.state.settings.login_max_failures_per_ip
    for i in range(limit):
        response = await client.post(
            f"{API}/auth/login", json={"email": f"user{i}@example.com", "password": "guess"}
        )
        assert response.status_code == 401

    response = await client.post(
        f"{API}/auth/login", json={"email": "fresh@example.com", "password": "guess"}
    )
    assert response.status_code == 429

    # A different IP is not affected.
    async with make_client(app, client_ip="10.0.0.2") as other:
        await register(other, "fresh@example.com")
        await login(other, "fresh@example.com")


# --------------------------------------------------------------------------- access tokens / me


async def test_me(client: AsyncClient) -> None:
    user = await register(client, "alice@example.com")
    tokens = await login(client, "alice@example.com")

    response = await client.get(f"{API}/auth/me", headers=bearer(tokens["access_token"]))

    assert response.status_code == 200
    assert response.json() == user


async def test_me_without_token(client: AsyncClient) -> None:
    response = await client.get(f"{API}/auth/me")

    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert response.json()["error"]["code"] == "NOT_AUTHENTICATED"


async def test_me_with_non_bearer_scheme(client: AsyncClient) -> None:
    response = await client.get(f"{API}/auth/me", headers={"Authorization": "Basic Zm9vOmJhcg=="})

    assert response.status_code == 401


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"exp": datetime(2020, 1, 1, tzinfo=timezone.utc)}, "Access token has expired"),
        ({"type": "refresh"}, "Invalid access token"),
        ({"aud": "someone-else"}, "Invalid access token"),
        ({"iss": "someone-else"}, "Invalid access token"),
        ({"sub": "not-a-number"}, "Invalid access token"),
        ({"sub": None}, "Invalid access token"),
    ],
)
async def test_me_rejects_bad_tokens(
    client: AsyncClient, settings: Settings, overrides: dict[str, object], message: str
) -> None:
    await register(client, "alice@example.com")

    response = await client.get(f"{API}/auth/me", headers=bearer(_forge(settings, **overrides)))

    assert response.status_code == 401
    assert response.json()["error"]["message"] == message


async def test_me_rejects_token_signed_with_another_key(client: AsyncClient) -> None:
    await register(client, "alice@example.com")
    other = Settings(secret_key=SecretStr("x" * 40), _env_file=None)  # type: ignore[call-arg]

    response = await client.get(f"{API}/auth/me", headers=bearer(_forge(other)))

    assert response.status_code == 401
    assert response.json()["error"]["message"] == "Invalid access token"


async def test_me_rejects_unsigned_token(client: AsyncClient, settings: Settings) -> None:
    """alg=none must never be accepted."""
    await register(client, "alice@example.com")
    claims = jwt.decode(_forge(settings), options={"verify_signature": False})
    unsigned = jwt.encode(claims, key=None, algorithm="none")

    response = await client.get(f"{API}/auth/me", headers=bearer(unsigned))

    assert response.status_code == 401


async def test_access_token_of_deactivated_user_stops_working(
    app: FastAPI, client: AsyncClient
) -> None:
    await register(client, "alice@example.com")
    tokens = await login(client, "alice@example.com")
    await _set_active(app, "alice@example.com", False)

    response = await client.get(f"{API}/auth/me", headers=bearer(tokens["access_token"]))

    assert response.status_code == 401


async def test_access_token_for_missing_user(client: AsyncClient, settings: Settings) -> None:
    token = create_access_token(999, settings, now=datetime.now(timezone.utc))

    response = await client.get(f"{API}/auth/me", headers=bearer(token))

    assert response.status_code == 401


# --------------------------------------------------------------------------- refresh


async def test_refresh_rotates_tokens(client: AsyncClient) -> None:
    await register(client, "alice@example.com")
    first = await login(client, "alice@example.com")

    response = await _refresh(client, first["refresh_token"])

    assert response.status_code == 200
    second = response.json()
    assert second["refresh_token"] != first["refresh_token"]
    me = await client.get(f"{API}/auth/me", headers=bearer(second["access_token"]))
    assert me.status_code == 200
    # ... and the new refresh token works in turn.
    assert (await _refresh(client, second["refresh_token"])).status_code == 200


async def test_refresh_tokens_are_stored_hashed(app: FastAPI, client: AsyncClient) -> None:
    await register(client, "alice@example.com")
    tokens = await login(client, "alice@example.com")

    async with app.state.session_factory() as session:
        row = (await session.execute(select(RefreshToken))).scalar_one()

    assert row.token_hash == hashlib.sha256(tokens["refresh_token"].encode()).hexdigest()
    assert tokens["refresh_token"] not in row.token_hash


async def test_refresh_token_reuse_revokes_the_whole_family(client: AsyncClient) -> None:
    await register(client, "alice@example.com")
    stolen = await login(client, "alice@example.com")
    other_session = await login(client, "alice@example.com")  # e.g. another device

    rotated = (await _refresh(client, stolen["refresh_token"])).json()

    # The old token is presented again (by an attacker, or by the victim after the
    # attacker already rotated it): reuse detected.
    reuse = await _refresh(client, stolen["refresh_token"])
    assert reuse.status_code == 401
    assert reuse.json()["error"]["code"] == "REFRESH_TOKEN_REUSED"

    # Every token of that family is now dead, including the latest one...
    latest = await _refresh(client, rotated["refresh_token"])
    assert latest.status_code == 401
    assert latest.json()["error"]["code"] == "INVALID_REFRESH_TOKEN"
    # ...and presenting the stolen one again stays rejected.
    assert (await _refresh(client, stolen["refresh_token"])).status_code == 401

    # Sessions from other logins (other families) are untouched.
    assert (await _refresh(client, other_session["refresh_token"])).status_code == 200


async def test_refresh_reuse_is_detected_when_the_conditional_update_loses_a_race(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two concurrent refreshes with one token: the loser must be treated as reuse."""
    from app.repositories.user import RefreshTokenRepository

    await register(client, "alice@example.com")
    tokens = await login(client, "alice@example.com")

    async def _already_consumed(self: RefreshTokenRepository, token_id: int, now: datetime) -> bool:
        return False

    monkeypatch.setattr(RefreshTokenRepository, "mark_used", _already_consumed)
    response = await _refresh(client, tokens["refresh_token"])

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "REFRESH_TOKEN_REUSED"


async def test_refresh_with_unknown_token(client: AsyncClient) -> None:
    response = await _refresh(client, "definitely-not-a-token")

    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert response.json()["error"]["code"] == "INVALID_REFRESH_TOKEN"


async def test_refresh_with_expired_token(
    client: AsyncClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    await register(client, "alice@example.com")
    tokens = await login(client, "alice@example.com")

    later = datetime.now(timezone.utc) + timedelta(seconds=settings.refresh_token_ttl_seconds + 1)
    monkeypatch.setattr("app.services.auth.utcnow", lambda: later)
    response = await _refresh(client, tokens["refresh_token"])

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "INVALID_REFRESH_TOKEN"


async def test_refresh_for_deactivated_user(app: FastAPI, client: AsyncClient) -> None:
    await register(client, "alice@example.com")
    tokens = await login(client, "alice@example.com")
    await _set_active(app, "alice@example.com", False)

    response = await _refresh(client, tokens["refresh_token"])

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "INVALID_REFRESH_TOKEN"


async def test_login_purges_expired_refresh_tokens(
    app: FastAPI, client: AsyncClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    await register(client, "alice@example.com")
    await login(client, "alice@example.com")

    later = datetime.now(timezone.utc) + timedelta(seconds=settings.refresh_token_ttl_seconds + 1)
    monkeypatch.setattr("app.services.auth.utcnow", lambda: later)
    await login(client, "alice@example.com")

    async with app.state.session_factory() as session:
        rows = (await session.execute(select(RefreshToken))).scalars().all()
    assert len(rows) == 1
    assert rows[0].expires_at > later


# --------------------------------------------------------------------------- logout


async def test_logout_revokes_the_session(client: AsyncClient) -> None:
    await register(client, "alice@example.com")
    tokens = await login(client, "alice@example.com")
    rotated = (await _refresh(client, tokens["refresh_token"])).json()

    response = await client.post(
        f"{API}/auth/logout", json={"refresh_token": rotated["refresh_token"]}
    )

    assert response.status_code == 204
    refresh = await _refresh(client, rotated["refresh_token"])
    assert refresh.status_code == 401
    assert refresh.json()["error"]["code"] == "INVALID_REFRESH_TOKEN"


async def test_logout_is_idempotent_and_silent(client: AsyncClient) -> None:
    await register(client, "alice@example.com")
    tokens = await login(client, "alice@example.com")

    for token in (tokens["refresh_token"], tokens["refresh_token"], "unknown-token"):
        response = await client.post(f"{API}/auth/logout", json={"refresh_token": token})
        assert response.status_code == 204


async def test_logout_all_revokes_every_session(client: AsyncClient) -> None:
    await register(client, "alice@example.com")
    laptop = await login(client, "alice@example.com")
    phone = await login(client, "alice@example.com")

    response = await client.post(f"{API}/auth/logout-all", headers=bearer(laptop["access_token"]))

    assert response.status_code == 204
    for tokens in (laptop, phone):
        assert (await _refresh(client, tokens["refresh_token"])).status_code == 401


async def test_logout_all_requires_authentication(client: AsyncClient) -> None:
    response = await client.post(f"{API}/auth/logout-all")

    assert response.status_code == 401
