"""Password hashing (Argon2id), JWT access tokens and opaque refresh tokens.

Pure helpers: no database, no HTTP. The auth service composes them.
"""

import asyncio
import hashlib
import secrets
import uuid
from datetime import datetime, timedelta
from typing import Any

import jwt
from argon2 import PasswordHasher as _Argon2Hasher
from argon2.exceptions import InvalidHashError, VerificationError

from app.core.config import Settings
from app.core.errors import AuthenticationError

JWT_ALGORITHM = "HS256"
ACCESS_TOKEN_TYPE = "access"


# --------------------------------------------------------------------------- passwords


class PasswordHasher:
    """Argon2id hashing. Hashing is deliberately slow, so the async methods run it in a
    worker thread instead of blocking the event loop."""

    def __init__(self, *, time_cost: int, memory_cost_kib: int, parallelism: int) -> None:
        self._hasher = _Argon2Hasher(
            time_cost=time_cost, memory_cost=memory_cost_kib, parallelism=parallelism
        )
        # Verified against when the user does not exist, so "unknown email" and
        # "wrong password" take the same time (no user enumeration via timing).
        self._dummy_hash = self._hasher.hash(secrets.token_urlsafe(16))

    @classmethod
    def from_settings(cls, settings: Settings) -> "PasswordHasher":
        return cls(
            time_cost=settings.argon2_time_cost,
            memory_cost_kib=settings.argon2_memory_cost_kib,
            parallelism=settings.argon2_parallelism,
        )

    def hash_sync(self, password: str) -> str:
        return self._hasher.hash(password)

    def verify_sync(self, password_hash: str, password: str) -> bool:
        try:
            return self._hasher.verify(password_hash, password)
        except (VerificationError, InvalidHashError):
            return False

    def needs_rehash(self, password_hash: str) -> bool:
        """True when the hash was made with different (e.g. older, weaker) parameters."""
        try:
            return self._hasher.check_needs_rehash(password_hash)
        except InvalidHashError:
            return True

    async def hash(self, password: str) -> str:
        return await asyncio.to_thread(self.hash_sync, password)

    async def verify(self, password_hash: str, password: str) -> bool:
        return await asyncio.to_thread(self.verify_sync, password_hash, password)

    async def dummy_verify(self, password: str) -> None:
        await self.verify(self._dummy_hash, password)


# --------------------------------------------------------------------------- access tokens


def create_access_token(user_id: int, settings: Settings, *, now: datetime) -> str:
    claims: dict[str, Any] = {
        "sub": str(user_id),
        "type": ACCESS_TOKEN_TYPE,
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "iat": now,
        "exp": now + timedelta(seconds=settings.access_token_ttl_seconds),
        "jti": uuid.uuid4().hex,
    }
    return jwt.encode(claims, settings.secret_key.get_secret_value(), algorithm=JWT_ALGORITHM)


def decode_access_token(token: str, settings: Settings) -> int:
    """Validate signature, expiry, issuer, audience and type; return the user id."""
    try:
        claims = jwt.decode(
            token,
            settings.secret_key.get_secret_value(),
            algorithms=[JWT_ALGORITHM],  # pinned: never trust the token's own `alg`
            audience=settings.jwt_audience,
            issuer=settings.jwt_issuer,
            options={"require": ["exp", "iat", "sub", "iss", "aud"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise AuthenticationError("Access token has expired") from exc
    except jwt.PyJWTError as exc:
        raise AuthenticationError("Invalid access token") from exc

    subject = claims.get("sub")
    if claims.get("type") != ACCESS_TOKEN_TYPE or not isinstance(subject, str):
        raise AuthenticationError("Invalid access token")
    try:
        return int(subject)
    except ValueError as exc:
        raise AuthenticationError("Invalid access token") from exc


# --------------------------------------------------------------------------- refresh tokens


def generate_refresh_token() -> str:
    """An opaque, high-entropy (256-bit) random token. Only its hash is stored."""
    return secrets.token_urlsafe(32)


def hash_refresh_token(token: str) -> str:
    # A fast hash is enough here (unlike passwords): the token has 256 bits of
    # entropy, so brute-forcing a leaked hash is infeasible.
    return hashlib.sha256(token.encode()).hexdigest()


def new_token_family() -> str:
    return uuid.uuid4().hex
