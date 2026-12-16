from typing import Optional

from fastapi import APIRouter, Depends, Query, Request, Response, status

from app.api.deps import get_bookmark_service
from app.core.errors import error_responses
from app.schemas.bookmark import BookmarkCreate, BookmarkRead, BookmarkUpdate, TagRead
from app.schemas.common import Page, PageParams
from app.services.bookmark import BookmarkService

# Every route depends on get_bookmark_service -> get_current_user, so all of them
# require a valid access token and only see the caller's data. 401 is documented here.
_AUTH_ERRORS = error_responses(401)
router = APIRouter(prefix="/bookmarks", tags=["bookmarks"], responses=_AUTH_ERRORS)
tags_router = APIRouter(prefix="/tags", tags=["tags"], responses=_AUTH_ERRORS)


@router.post(
    "",
    response_model=BookmarkRead,
    status_code=status.HTTP_201_CREATED,
    responses=error_responses(409, 422),
    summary="Create a bookmark",
)
async def create_bookmark(
    payload: BookmarkCreate,
    request: Request,
    response: Response,
    service: BookmarkService = Depends(get_bookmark_service),
) -> BookmarkRead:
    bookmark = await service.create(payload)
    response.headers["Location"] = str(request.url_for("get_bookmark", bookmark_id=bookmark.id))
    return bookmark


@router.get(
    "",
    response_model=Page[BookmarkRead],
    responses=error_responses(422),
    summary="List bookmarks (paginated, filterable by tag)",
)
async def list_bookmarks(
    page: int = Query(1, ge=1, description="1-based page number"),
    size: int = Query(20, ge=1, le=100, description="Items per page"),
    tag: Optional[str] = Query(None, max_length=50, description="Only bookmarks with this tag"),
    q: Optional[str] = Query(None, max_length=100, description="Search in title/description"),
    service: BookmarkService = Depends(get_bookmark_service),
) -> Page[BookmarkRead]:
    return await service.list_bookmarks(PageParams(page=page, size=size), tag=tag, search=q)


@router.get(
    "/{bookmark_id}",
    response_model=BookmarkRead,
    responses=error_responses(404),
    summary="Get a bookmark",
)
async def get_bookmark(
    bookmark_id: int,
    service: BookmarkService = Depends(get_bookmark_service),
) -> BookmarkRead:
    return await service.get(bookmark_id)


@router.patch(
    "/{bookmark_id}",
    response_model=BookmarkRead,
    responses=error_responses(404, 409, 422),
    summary="Partially update a bookmark",
)
async def update_bookmark(
    bookmark_id: int,
    payload: BookmarkUpdate,
    service: BookmarkService = Depends(get_bookmark_service),
) -> BookmarkRead:
    return await service.update(bookmark_id, payload)


@router.delete(
    "/{bookmark_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=error_responses(404),
    summary="Delete a bookmark",
)
async def delete_bookmark(
    bookmark_id: int,
    service: BookmarkService = Depends(get_bookmark_service),
) -> Response:
    await service.delete(bookmark_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@tags_router.get("", response_model=list[TagRead], summary="List tags in use with counts")
async def list_tags(service: BookmarkService = Depends(get_bookmark_service)) -> list[TagRead]:
    return await service.list_tags()
