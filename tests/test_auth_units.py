"""Unit tests for auth building blocks (no app, no database)."""

from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from app.core.config import DEV_SECRET_KEY, Settings
from app.core.errors import AuthenticationError
from app.core.rate_limit import LoginRateLimiter, SlidingWindowCounter
from app.core.security import (
    PasswordHasher,
    create_access_token,
    decode_access_token,
    generate_refresh_token,
    hash_refresh_token,
)


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _settings(**overrides: object) -> Settings:
    return Settings(_env_file=None, **overrides)  # type: ignore[call-arg, arg-type]


# --------------------------------------------------------------------------- settings


@pytest.mark.parametrize("environment", ["staging", "production"])
def test_dev_secret_key_is_rejected_outside_dev(environment: str) -> None:
    with pytest.raises(ValidationError, match="SECRET_KEY"):
        _settings(environment=environment)


def test_short_secret_key_is_rejected_in_production() -> None:
    with pytest.raises(ValidationError, match="at least 32"):
        _settings(environment="production", secret_key="too-short")


def test_strong_secret_key_is_accepted_in_production() -> None:
    settings = _settings(environment="production", secret_key="s" * 32)

    assert not settings.uses_dev_secret_key


def test_dev_secret_key_is_the_default_locally() -> None:
    settings = _settings(environment="local")

    assert settings.uses_dev_secret_key
    assert settings.secret_key.get_secret_value() == DEV_SECRET_KEY
    assert DEV_SECRET_KEY not in repr(settings)  # SecretStr masks it


# --------------------------------------------------------------------------- passwords


def test_password_hasher_round_trip() -> None:
    hasher = PasswordHasher(time_cost=1, memory_cost_kib=8, parallelism=1)
    hashed = hasher.hash_sync("hunter22")

    assert hasher.verify_sync(hashed, "hunter22")
    assert not hasher.verify_sync(hashed, "hunter23")
    assert not hasher.needs_rehash(hashed)


def test_password_hasher_handles_garbage_hashes() -> None:
    hasher = PasswordHasher(time_cost=1, memory_cost_kib=8, parallelism=1)

    assert not hasher.verify_sync("!", "anything")  # e.g. the migration's legacy user
    assert hasher.needs_rehash("!")


# --------------------------------------------------------------------------- tokens


def test_access_token_round_trip() -> None:
    settings = _settings()
    token = create_access_token(42, settings, now=datetime.now(timezone.utc))

    assert decode_access_token(token, settings) == 42


def test_access_token_garbage() -> None:
    with pytest.raises(AuthenticationError):
        decode_access_token("not.a.jwt", _settings())


def test_refresh_tokens_are_random_and_hash_deterministically() -> None:
    a, b = generate_refresh_token(), generate_refresh_token()

    assert a != b
    assert len(a) >= 43  # 32 random bytes, base64url
    assert hash_refresh_token(a) == hash_refresh_token(a)
    assert len(hash_refresh_token(a)) == 64


# --------------------------------------------------------------------------- rate limiting


def test_sliding_window_blocks_at_limit_and_recovers() -> None:
    clock = FakeClock()
    counter = SlidingWindowCounter(limit=3, window_seconds=60, clock=clock)

    for _ in range(3):
        assert counter.retry_after("k") is None
        counter.hit("k")
        clock.now += 10
    # Failures at t=1000, 1010, 1020; now t=1030 -> oldest leaves the window at 1060.
    assert counter.retry_after("k") == 30

    clock.now = 1060
    assert counter.retry_after("k") is None


def test_sliding_window_forgets_keys_entirely_after_the_window() -> None:
    clock = FakeClock()
    counter = SlidingWindowCounter(limit=2, window_seconds=60, clock=clock)
    counter.hit("k")

    clock.now += 61
    counter.hit("k")
    assert counter.retry_after("k") is None  # only one event inside the window

    clock.now += 61
    assert counter.retry_after("k") is None
    assert "k" not in counter._events


def test_sliding_window_bounds_memory() -> None:
    clock = FakeClock()
    counter = SlidingWindowCounter(limit=1, window_seconds=60, max_keys=2, clock=clock)
    counter.hit("a")
    counter.hit("b")
    counter.hit("a")  # refreshes "a"; "b" is now least recently updated
    counter.hit("c")

    assert set(counter._events) == {"a", "c"}


def test_sliding_window_reset() -> None:
    counter = SlidingWindowCounter(limit=1, window_seconds=60)
    counter.hit("k")
    counter.reset("k")
    counter.reset("never-seen")

    assert counter.retry_after("k") is None


def test_login_rate_limiter_reports_the_longer_wait() -> None:
    clock = FakeClock()
    limiter = LoginRateLimiter(
        max_failures_per_account=1, max_failures_per_ip=2, window_seconds=100, clock=clock
    )
    limiter.record_failure("a@example.com", "1.2.3.4")
    clock.now += 50
    limiter.record_failure("b@example.com", "1.2.3.4")

    # Account a: blocked for 50 more seconds; IP: blocked for 50 too (oldest at t=1000).
    assert limiter.retry_after("a@example.com", "1.2.3.4") == 50
    # Account b on another IP: blocked by its own account limit for 100 s.
    assert limiter.retry_after("b@example.com", "5.6.7.8") == 100
    assert limiter.retry_after("c@example.com", "5.6.7.8") is None

    limiter.record_success("b@example.com")
    assert limiter.retry_after("b@example.com", "5.6.7.8") is None
