"""Registration, login, refresh-token rotation and logout. Knows nothing about HTTP."""

import logging
from datetime import timedelta

from sqlalchemy.exc import IntegrityError

from app.core.config import Settings
from app.core.errors import (
    AuthenticationError,
    EmailAlreadyRegisteredError,
    InvalidCredentialsError,
    InvalidRefreshTokenError,
    RefreshTokenReusedError,
    TooManyLoginAttemptsError,
)
from app.core.rate_limit import LoginRateLimiter
from app.core.security import (
    PasswordHasher,
    create_access_token,
    decode_access_token,
    generate_refresh_token,
    hash_refresh_token,
    new_token_family,
)
from app.db.base import utcnow
from app.db.uow import UnitOfWork
from app.models import RefreshToken, User
from app.schemas.auth import LoginRequest, TokenPair, UserCreate, UserRead

logger = logging.getLogger(__name__)


class AuthService:
    def __init__(
        self,
        uow: UnitOfWork,
        settings: Settings,
        hasher: PasswordHasher,
        limiter: LoginRateLimiter,
    ) -> None:
        self.uow = uow
        self.settings = settings
        self.hasher = hasher
        self.limiter = limiter

    # ------------------------------------------------------------------ registration

    async def register(self, data: UserCreate) -> UserRead:
        if await self.uow.users.get_by_email(data.email) is not None:
            raise EmailAlreadyRegisteredError("This email is already registered")

        user = User(email=data.email, password_hash=await self.hasher.hash(data.password))
        self.uow.users.add(user)
        try:
            await self.uow.commit()
        except IntegrityError as exc:  # lost a race with a concurrent registration
            await self.uow.rollback()
            raise EmailAlreadyRegisteredError("This email is already registered") from exc
        logger.info("user registered", extra={"user_id": user.id})
        return UserRead.model_validate(user)

    # ------------------------------------------------------------------ login

    async def login(self, data: LoginRequest, *, client_ip: str) -> TokenPair:
        retry_after = self.limiter.retry_after(data.email, client_ip)
        if retry_after is not None:
            logger.warning("login throttled", extra={"client_ip": client_ip})
            raise TooManyLoginAttemptsError(
                "Too many failed login attempts; try again later",
                details={"retry_after": retry_after},
                headers={"Retry-After": str(retry_after)},
            )

        user = await self.uow.users.get_by_email(data.email)
        if user is None:
            await self.hasher.dummy_verify(data.password)  # equalize timing
            valid = False
        else:
            valid = await self.hasher.verify(user.password_hash, data.password)

        if user is None or not valid or not user.is_active:
            self.limiter.record_failure(data.email, client_ip)
            logger.info("login failed", extra={"client_ip": client_ip})
            # One message for every case: no hint whether the email exists.
            raise InvalidCredentialsError("Incorrect email or password")

        self.limiter.record_success(data.email)
        if self.hasher.needs_rehash(user.password_hash):
            # Cost parameters were raised since this hash was made: upgrade it now,
            # while we have the plaintext.
            user.password_hash = await self.hasher.hash(data.password)

        now = utcnow()
        await self.uow.refresh_tokens.delete_expired_for_user(user.id, now)
        tokens = self._issue_tokens(user.id, family_id=new_token_family())
        await self.uow.commit()
        logger.info("user logged in", extra={"user_id": user.id})
        return tokens

    # ------------------------------------------------------------------ refresh

    async def refresh(self, raw_token: str) -> TokenPair:
        """Rotate: consume the presented refresh token and issue a new pair.

        Presenting an already-used token is treated as theft (either the legitimate
        client or an attacker holds a stale copy), so the whole family is revoked and
        both parties must log in again.
        """
        now = utcnow()
        token = await self.uow.refresh_tokens.get_by_hash(hash_refresh_token(raw_token))
        if token is None or token.revoked_at is not None or token.expires_at <= now:
            raise InvalidRefreshTokenError("Invalid or expired refresh token")

        if token.used_at is not None or not await self.uow.refresh_tokens.mark_used(token.id, now):
            revoked = await self.uow.refresh_tokens.revoke_family(token.family_id, now)
            await self.uow.commit()
            logger.warning(
                "refresh token reuse detected; token family revoked",
                extra={"user_id": token.user_id, "revoked_tokens": revoked},
            )
            raise RefreshTokenReusedError(
                "Refresh token was already used; all sessions from this login were revoked"
            )

        user = await self.uow.users.get(token.user_id)
        if user is None or not user.is_active:
            await self.uow.rollback()
            raise InvalidRefreshTokenError("Invalid or expired refresh token")

        tokens = self._issue_tokens(user.id, family_id=token.family_id)
        await self.uow.commit()
        return tokens

    # ------------------------------------------------------------------ logout

    async def logout(self, raw_token: str) -> None:
        """Revoke the session (token family) the refresh token belongs to.

        Idempotent and silent: unknown or already revoked tokens are not an error, so
        the endpoint cannot be used to probe whether a token is valid.
        """
        token = await self.uow.refresh_tokens.get_by_hash(hash_refresh_token(raw_token))
        if token is None:
            return
        await self.uow.refresh_tokens.revoke_family(token.family_id, utcnow())
        await self.uow.commit()
        logger.info("user logged out", extra={"user_id": token.user_id})

    async def logout_all(self, user: User) -> None:
        revoked = await self.uow.refresh_tokens.revoke_all_for_user(user.id, utcnow())
        await self.uow.commit()
        logger.info("user logged out everywhere", extra={"user_id": user.id, "revoked": revoked})

    # ------------------------------------------------------------------ access tokens

    async def authenticate(self, access_token: str) -> User:
        """Resolve a bearer access token to an active user."""
        user_id = decode_access_token(access_token, self.settings)
        user = await self.uow.users.get(user_id)
        if user is None or not user.is_active:
            raise AuthenticationError("User not found or inactive")
        return user

    # ------------------------------------------------------------------ internals

    def _issue_tokens(self, user_id: int, *, family_id: str) -> TokenPair:
        now = utcnow()
        raw_refresh = generate_refresh_token()
        self.uow.refresh_tokens.add(
            RefreshToken(
                user_id=user_id,
                family_id=family_id,
                token_hash=hash_refresh_token(raw_refresh),
                created_at=now,
                expires_at=now + timedelta(seconds=self.settings.refresh_token_ttl_seconds),
            )
        )
        return TokenPair(
            access_token=create_access_token(user_id, self.settings, now=now),
            refresh_token=raw_refresh,
            expires_in=self.settings.access_token_ttl_seconds,
            refresh_expires_in=self.settings.refresh_token_ttl_seconds,
        )
