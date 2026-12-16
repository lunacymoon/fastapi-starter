"""Data access for bookmarks and tags. Repositories never commit; the unit of work does."""

from collections.abc import Sequence
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Bookmark, Tag, bookmark_tags


class BookmarkRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, bookmark_id: int) -> Optional[Bookmark]:
        return await self.session.get(Bookmark, bookmark_id)

    async def get_by_url(self, url: str) -> Optional[Bookmark]:
        result = await self.session.execute(select(Bookmark).where(Bookmark.url == url))
        return result.scalar_one_or_none()

    async def list_page(
        self,
        *,
        offset: int,
        limit: int,
        tag: Optional[str] = None,
        search: Optional[str] = None,
    ) -> tuple[Sequence[Bookmark], int]:
        stmt = select(Bookmark)
        if tag is not None:
            stmt = stmt.where(Bookmark.tags.any(Tag.name == tag))
        if search:
            pattern = f"%{search.lower()}%"
            stmt = stmt.where(
                func.lower(Bookmark.title).like(pattern)
                | func.lower(Bookmark.description).like(pattern)
            )

        total_stmt = select(func.count()).select_from(stmt.order_by(None).subquery())
        total = (await self.session.execute(total_stmt)).scalar_one()

        page_stmt = (
            stmt.order_by(Bookmark.created_at.desc(), Bookmark.id.desc())
            .offset(offset)
            .limit(limit)
        )
        items = (await self.session.execute(page_stmt)).scalars().all()
        return items, total

    def add(self, bookmark: Bookmark) -> None:
        self.session.add(bookmark)

    async def delete(self, bookmark: Bookmark) -> None:
        await self.session.delete(bookmark)


class TagRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_or_create_many(self, names: Sequence[str]) -> list[Tag]:
        """Return Tag rows for `names` (in the given order), creating missing ones."""
        if not names:
            return []
        result = await self.session.execute(select(Tag).where(Tag.name.in_(names)))
        existing = {tag.name: tag for tag in result.scalars()}
        tags: list[Tag] = []
        for name in names:
            tag = existing.get(name)
            if tag is None:
                tag = Tag(name=name)
                self.session.add(tag)
                existing[name] = tag
            tags.append(tag)
        return tags

    async def list_with_counts(self) -> Sequence[tuple[str, int]]:
        """Tags that are in use, most used first."""
        count = func.count(bookmark_tags.c.bookmark_id)
        stmt = (
            select(Tag.name, count.label("bookmark_count"))
            .join(bookmark_tags, bookmark_tags.c.tag_id == Tag.id)
            .group_by(Tag.id, Tag.name)
            .order_by(count.desc(), Tag.name)
        )
        result = await self.session.execute(stmt)
        return [(name, int(n)) for name, n in result.all()]
