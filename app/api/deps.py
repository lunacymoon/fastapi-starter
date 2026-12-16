"""FastAPI dependencies: wiring between HTTP and the service layer."""

from collections.abc import AsyncIterator
from typing import Optional

from fastapi import Depends, Request, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.errors import AuthenticationError
from app.core.rate_limit import LoginRateLimiter
from app.core.security import PasswordHasher
from app.db.uow import UnitOfWork
from app.models import User
from app.services.auth import AuthService
from app.services.bookmark import BookmarkService

# Declares the "BearerAuth" security scheme in OpenAPI (the Authorize button in /docs).
# auto_error=False so a missing token goes through our own 401 error format.
bearer_scheme = HTTPBearer(
    scheme_name="BearerAuth",
    bearerFormat="JWT",
    description="Access token from `POST /api/v1/auth/login` (or `/auth/refresh`).",
    auto_error=False,
)


def get_session_factory(request: Request) -> async_sessionmaker[AsyncSession]:
    factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory
    return factory


def get_app_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_password_hasher(request: Request) -> PasswordHasher:
    hasher: PasswordHasher = request.app.state.password_hasher
    return hasher


def get_login_limiter(request: Request) -> LoginRateLimiter:
    limiter: LoginRateLimiter = request.app.state.login_limiter
    return limiter


async def get_uow(
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> AsyncIterator[UnitOfWork]:
    async with UnitOfWork(session_factory) as uow:
        yield uow


def get_auth_service(
    uow: UnitOfWork = Depends(get_uow),
    settings: Settings = Depends(get_app_settings),
    hasher: PasswordHasher = Depends(get_password_hasher),
    limiter: LoginRateLimiter = Depends(get_login_limiter),
) -> AuthService:
    return AuthService(uow, settings, hasher, limiter)


async def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Security(bearer_scheme),
    auth: AuthService = Depends(get_auth_service),
) -> User:
    if credentials is None:
        raise AuthenticationError("Not authenticated")
    return await auth.authenticate(credentials.credentials)


def get_bookmark_service(
    uow: UnitOfWork = Depends(get_uow),
    user: User = Depends(get_current_user),
) -> BookmarkService:
    # Scoped to the caller: the service cannot see other users' data.
    return BookmarkService(uow, owner_id=user.id)
