"""Business rules for bookmarks. Knows nothing about HTTP.

A service instance acts on behalf of one user (`owner_id`) and only ever sees that
user's bookmarks and tags. Other users' rows surface as "not found", never as
"forbidden", so their existence is not revealed.
"""

import logging
from typing import Optional

from sqlalchemy.exc import IntegrityError

from app.core.errors import BookmarkAlreadyExistsError, BookmarkNotFoundError
from app.db.uow import UnitOfWork
from app.models import Bookmark
from app.schemas.bookmark import BookmarkCreate, BookmarkRead, BookmarkUpdate, TagRead
from app.schemas.common import Page, PageParams

logger = logging.getLogger(__name__)


class BookmarkService:
    def __init__(self, uow: UnitOfWork, owner_id: int) -> None:
        self.uow = uow
        self.owner_id = owner_id

    async def create(self, data: BookmarkCreate) -> BookmarkRead:
        url = str(data.url)
        await self._ensure_url_available(url)

        bookmark = Bookmark(
            owner_id=self.owner_id,
            url=url,
            title=data.title,
            description=data.description,
            tags=await self.uow.tags.get_or_create_many(self.owner_id, data.tags),
        )
        self.uow.bookmarks.add(bookmark)
        await self._commit(url)
        logger.info(
            "bookmark created", extra={"bookmark_id": bookmark.id, "user_id": self.owner_id}
        )
        return BookmarkRead.model_validate(bookmark)

    async def get(self, bookmark_id: int) -> BookmarkRead:
        return BookmarkRead.model_validate(await self._get_or_404(bookmark_id))

    async def list_bookmarks(
        self,
        params: PageParams,
        *,
        tag: Optional[str] = None,
        search: Optional[str] = None,
    ) -> Page[BookmarkRead]:
        items, total = await self.uow.bookmarks.list_page(
            owner_id=self.owner_id,
            offset=params.offset,
            limit=params.size,
            tag=tag.strip().lower() if tag else None,
            search=search.strip() if search else None,
        )
        return Page[BookmarkRead].build(
            [BookmarkRead.model_validate(item) for item in items], total, params
        )

    async def update(self, bookmark_id: int, data: BookmarkUpdate) -> BookmarkRead:
        bookmark = await self._get_or_404(bookmark_id)
        changes = data.model_dump(exclude_unset=True)

        if "url" in changes:
            url = str(data.url)
            if url != bookmark.url:
                await self._ensure_url_available(url)
            bookmark.url = url
        if "title" in changes:
            bookmark.title = changes["title"]
        if "description" in changes:
            bookmark.description = changes["description"]
        if "tags" in changes:
            bookmark.tags = await self.uow.tags.get_or_create_many(self.owner_id, changes["tags"])

        await self._commit(bookmark.url)
        return BookmarkRead.model_validate(bookmark)

    async def delete(self, bookmark_id: int) -> None:
        bookmark = await self._get_or_404(bookmark_id)
        await self.uow.bookmarks.delete(bookmark)
        await self.uow.commit()
        logger.info(
            "bookmark deleted", extra={"bookmark_id": bookmark_id, "user_id": self.owner_id}
        )

    async def list_tags(self) -> list[TagRead]:
        rows = await self.uow.tags.list_with_counts(self.owner_id)
        return [TagRead(name=name, bookmark_count=count) for name, count in rows]

    # ------------------------------------------------------------------ internals

    async def _get_or_404(self, bookmark_id: int) -> Bookmark:
        bookmark = await self.uow.bookmarks.get(self.owner_id, bookmark_id)
        if bookmark is None:
            raise BookmarkNotFoundError(f"Bookmark {bookmark_id} not found")
        return bookmark

    async def _ensure_url_available(self, url: str) -> None:
        if await self.uow.bookmarks.get_by_url(self.owner_id, url) is not None:
            raise BookmarkAlreadyExistsError(
                "A bookmark with this URL already exists", details={"url": url}
            )

    async def _commit(self, url: str) -> None:
        # The pre-check above gives a friendly error; the unique constraint is the
        # real guarantee under concurrent requests.
        try:
            await self.uow.commit()
        except IntegrityError as exc:
            await self.uow.rollback()
            raise BookmarkAlreadyExistsError(
                "A bookmark with this URL already exists", details={"url": url}
            ) from exc
