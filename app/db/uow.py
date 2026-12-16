"""Unit of Work: one transaction per request, shared by all repositories."""

from types import TracebackType
from typing import Optional

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.repositories.bookmark import BookmarkRepository, TagRepository
from app.repositories.user import RefreshTokenRepository, UserRepository


class UnitOfWork:
    """Usage::

        async with UnitOfWork(session_factory) as uow:
            uow.bookmarks.add(...)
            await uow.commit()

    Anything not committed explicitly is rolled back on exit.
    """

    session: AsyncSession
    bookmarks: BookmarkRepository
    tags: TagRepository
    users: UserRepository
    refresh_tokens: RefreshTokenRepository

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def __aenter__(self) -> "UnitOfWork":
        self.session = self._session_factory()
        self.bookmarks = BookmarkRepository(self.session)
        self.tags = TagRepository(self.session)
        self.users = UserRepository(self.session)
        self.refresh_tokens = RefreshTokenRepository(self.session)
        return self

    async def __aexit__(
        self,
        exc_type: Optional[type[BaseException]],
        exc: Optional[BaseException],
        tb: Optional[TracebackType],
    ) -> None:
        try:
            await self.session.rollback()  # no-op if already committed
        finally:
            await self.session.close()

    async def commit(self) -> None:
        await self.session.commit()

    async def rollback(self) -> None:
        await self.session.rollback()
