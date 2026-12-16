import pytest
from httpx import AsyncClient

from app.repositories.bookmark import BookmarkRepository
from tests.conftest import API, CreateBookmark

# Every test here runs as a logged-in user (alice); see tests/test_auth.py and
# tests/test_isolation.py for anonymous and cross-user behaviour.
pytestmark = pytest.mark.usefixtures("authenticated")

# --------------------------------------------------------------------------- create


async def test_create_bookmark(client: AsyncClient) -> None:
    response = await client.post(
        f"{API}/bookmarks",
        json={
            "url": "https://fastapi.tiangolo.com/",
            "title": "FastAPI",
            "description": "Modern web framework",
            "tags": ["web", "Python", " python "],
        },
    )

    assert response.status_code == 201
    body = response.json()
    assert body["id"] > 0
    assert body["url"] == "https://fastapi.tiangolo.com/"
    assert body["title"] == "FastAPI"
    assert body["description"] == "Modern web framework"
    assert body["tags"] == ["python", "web"]  # normalized, de-duplicated, sorted
    assert body["created_at"].endswith(("Z", "+00:00"))
    assert response.headers["Location"].endswith(f"{API}/bookmarks/{body['id']}")


async def test_create_bookmark_duplicate_url_returns_409(
    client: AsyncClient, create_bookmark: CreateBookmark
) -> None:
    await create_bookmark(url="https://example.org/dup")

    response = await client.post(
        f"{API}/bookmarks", json={"url": "https://example.org/dup", "title": "again"}
    )

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "BOOKMARK_ALREADY_EXISTS"
    assert error["details"] == {"url": "https://example.org/dup"}
    assert error["request_id"] == response.headers["X-Request-ID"]


async def test_create_bookmark_validation_error(client: AsyncClient) -> None:
    response = await client.post(
        f"{API}/bookmarks", json={"url": "not-a-url", "title": "", "tags": ["  "]}
    )

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "VALIDATION_ERROR"
    failed_fields = {tuple(d["loc"])[-1] for d in error["details"]}
    assert {"url", "title", "tags"} <= failed_fields


async def test_create_bookmark_rejects_too_long_tag(client: AsyncClient) -> None:
    response = await client.post(
        f"{API}/bookmarks",
        json={"url": "https://example.org/x", "title": "x", "tags": ["a" * 51]},
    )

    assert response.status_code == 422


async def test_tags_are_shared_between_bookmarks(
    client: AsyncClient, create_bookmark: CreateBookmark
) -> None:
    await create_bookmark(tags=["python"])
    await create_bookmark(tags=["python", "db"])

    response = await client.get(f"{API}/tags")

    assert response.status_code == 200
    assert response.json() == [
        {"name": "python", "bookmark_count": 2},
        {"name": "db", "bookmark_count": 1},
    ]


# --------------------------------------------------------------------------- read


async def test_get_bookmark(client: AsyncClient, create_bookmark: CreateBookmark) -> None:
    created = await create_bookmark(tags=["x"])

    response = await client.get(f"{API}/bookmarks/{created['id']}")

    assert response.status_code == 200
    assert response.json() == created


async def test_get_missing_bookmark_returns_404(client: AsyncClient) -> None:
    response = await client.get(f"{API}/bookmarks/999")

    assert response.status_code == 404
    error = response.json()["error"]
    assert error["code"] == "BOOKMARK_NOT_FOUND"
    assert error["message"] == "Bookmark 999 not found"


async def test_get_bookmark_with_invalid_id_returns_422(client: AsyncClient) -> None:
    response = await client.get(f"{API}/bookmarks/abc")

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


# --------------------------------------------------------------------------- list


async def test_list_bookmarks_paginates_newest_first(
    client: AsyncClient, create_bookmark: CreateBookmark
) -> None:
    created = [await create_bookmark() for _ in range(5)]

    page1 = (await client.get(f"{API}/bookmarks", params={"page": 1, "size": 2})).json()
    page3 = (await client.get(f"{API}/bookmarks", params={"page": 3, "size": 2})).json()

    assert page1["total"] == 5
    assert page1["pages"] == 3
    assert [b["id"] for b in page1["items"]] == [created[4]["id"], created[3]["id"]]
    assert [b["id"] for b in page3["items"]] == [created[0]["id"]]


async def test_list_bookmarks_empty(client: AsyncClient) -> None:
    response = await client.get(f"{API}/bookmarks")

    assert response.status_code == 200
    assert response.json() == {"items": [], "total": 0, "page": 1, "size": 20, "pages": 0}


async def test_list_bookmarks_filter_by_tag(
    client: AsyncClient, create_bookmark: CreateBookmark
) -> None:
    python = await create_bookmark(tags=["python", "web"])
    await create_bookmark(tags=["rust"])
    no_tags = await create_bookmark()

    response = await client.get(f"{API}/bookmarks", params={"tag": "Python"})

    body = response.json()
    assert body["total"] == 1
    assert [b["id"] for b in body["items"]] == [python["id"]]
    assert no_tags["id"] not in [b["id"] for b in body["items"]]


async def test_list_bookmarks_search(client: AsyncClient, create_bookmark: CreateBookmark) -> None:
    match = await create_bookmark(title="Async SQLAlchemy tips")
    await create_bookmark(title="Unrelated", description="nothing here")
    desc_match = await create_bookmark(title="Misc", description="about sqlalchemy sessions")

    body = (await client.get(f"{API}/bookmarks", params={"q": "SQLAlchemy"})).json()

    assert {b["id"] for b in body["items"]} == {match["id"], desc_match["id"]}


async def test_list_bookmarks_invalid_pagination(client: AsyncClient) -> None:
    for params in ({"page": 0}, {"size": 0}, {"size": 101}):
        response = await client.get(f"{API}/bookmarks", params=params)
        assert response.status_code == 422, params
        assert response.json()["error"]["code"] == "VALIDATION_ERROR"


# --------------------------------------------------------------------------- update


async def test_update_bookmark_partial(
    client: AsyncClient, create_bookmark: CreateBookmark
) -> None:
    created = await create_bookmark(title="old", description="keep me", tags=["a"])

    response = await client.patch(
        f"{API}/bookmarks/{created['id']}", json={"title": "new", "tags": ["b", "c"]}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["title"] == "new"
    assert body["description"] == "keep me"
    assert body["tags"] == ["b", "c"]
    assert body["url"] == created["url"]
    assert body["updated_at"] >= created["updated_at"]


async def test_update_bookmark_clears_description(
    client: AsyncClient, create_bookmark: CreateBookmark
) -> None:
    created = await create_bookmark(description="temp")

    response = await client.patch(f"{API}/bookmarks/{created['id']}", json={"description": None})

    assert response.status_code == 200
    assert response.json()["description"] is None


async def test_update_bookmark_url(client: AsyncClient, create_bookmark: CreateBookmark) -> None:
    created = await create_bookmark()

    response = await client.patch(
        f"{API}/bookmarks/{created['id']}", json={"url": "https://example.org/moved"}
    )

    assert response.status_code == 200
    assert response.json()["url"] == "https://example.org/moved"


async def test_update_bookmark_same_url_is_not_a_conflict(
    client: AsyncClient, create_bookmark: CreateBookmark
) -> None:
    created = await create_bookmark()

    response = await client.patch(f"{API}/bookmarks/{created['id']}", json={"url": created["url"]})

    assert response.status_code == 200


async def test_update_bookmark_url_conflict(
    client: AsyncClient, create_bookmark: CreateBookmark
) -> None:
    first = await create_bookmark()
    second = await create_bookmark()

    response = await client.patch(f"{API}/bookmarks/{second['id']}", json={"url": first["url"]})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "BOOKMARK_ALREADY_EXISTS"


async def test_update_bookmark_rejects_null_title(
    client: AsyncClient, create_bookmark: CreateBookmark
) -> None:
    created = await create_bookmark()

    response = await client.patch(f"{API}/bookmarks/{created['id']}", json={"title": None})

    assert response.status_code == 422


async def test_update_missing_bookmark_returns_404(client: AsyncClient) -> None:
    response = await client.patch(f"{API}/bookmarks/999", json={"title": "x"})

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "BOOKMARK_NOT_FOUND"


# --------------------------------------------------------------------------- delete


async def test_delete_bookmark(client: AsyncClient, create_bookmark: CreateBookmark) -> None:
    created = await create_bookmark(tags=["gone"])

    response = await client.delete(f"{API}/bookmarks/{created['id']}")

    assert response.status_code == 204
    assert response.content == b""
    assert (await client.get(f"{API}/bookmarks/{created['id']}")).status_code == 404
    assert (await client.get(f"{API}/tags")).json() == []


async def test_delete_missing_bookmark_returns_404(client: AsyncClient) -> None:
    response = await client.delete(f"{API}/bookmarks/999")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "BOOKMARK_NOT_FOUND"


# --------------------------------------------------------------------------- concurrency


async def test_unique_constraint_is_the_final_guard(
    client: AsyncClient, create_bookmark: CreateBookmark, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Simulate a race: the pre-check passes, but the DB unique constraint fires on commit."""
    await create_bookmark(url="https://example.org/race")

    async def _no_existing(self: BookmarkRepository, owner_id: int, url: str) -> None:
        return None

    monkeypatch.setattr(BookmarkRepository, "get_by_url", _no_existing)

    response = await client.post(
        f"{API}/bookmarks", json={"url": "https://example.org/race", "title": "race"}
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "BOOKMARK_ALREADY_EXISTS"
