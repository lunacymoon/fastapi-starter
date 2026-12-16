"""Authentication is required everywhere, and users only ever see their own data."""

import pytest
from httpx import AsyncClient

from tests.conftest import API, UserClientFactory


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/bookmarks"),
        ("POST", "/bookmarks"),
        ("GET", "/bookmarks/1"),
        ("PATCH", "/bookmarks/1"),
        ("DELETE", "/bookmarks/1"),
        ("GET", "/tags"),
        ("GET", "/auth/me"),
    ],
)
async def test_protected_endpoints_require_a_token(
    client: AsyncClient, method: str, path: str
) -> None:
    response = await client.request(method, f"{API}{path}", json={})

    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert response.json()["error"]["code"] == "NOT_AUTHENTICATED"


async def test_other_users_bookmarks_are_not_found(user_client: UserClientFactory) -> None:
    alice = await user_client("alice@example.com")
    bob = await user_client("bob@example.com")
    created = (
        await alice.post(f"{API}/bookmarks", json={"url": "https://a.example/", "title": "A"})
    ).json()
    path = f"{API}/bookmarks/{created['id']}"

    # 404, not 403: bob cannot even learn that the id exists.
    for response in (
        await bob.get(path),
        await bob.patch(path, json={"title": "hijacked"}),
        await bob.delete(path),
    ):
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "BOOKMARK_NOT_FOUND"

    # Alice's bookmark is unchanged.
    assert (await alice.get(path)).json() == created


async def test_lists_and_tags_are_per_user(user_client: UserClientFactory) -> None:
    alice = await user_client("alice@example.com")
    bob = await user_client("bob@example.com")
    await alice.post(
        f"{API}/bookmarks",
        json={"url": "https://a.example/", "title": "A", "tags": ["python", "secret"]},
    )
    await bob.post(
        f"{API}/bookmarks", json={"url": "https://b.example/", "title": "B", "tags": ["python"]}
    )

    bob_list = (await bob.get(f"{API}/bookmarks")).json()
    assert bob_list["total"] == 1
    assert [b["url"] for b in bob_list["items"]] == ["https://b.example/"]
    assert (await bob.get(f"{API}/bookmarks", params={"tag": "secret"})).json()["total"] == 0
    assert (await bob.get(f"{API}/bookmarks", params={"q": "A"})).json()["total"] == 0

    assert (await bob.get(f"{API}/tags")).json() == [{"name": "python", "bookmark_count": 1}]
    assert (await alice.get(f"{API}/tags")).json() == [
        {"name": "python", "bookmark_count": 1},
        {"name": "secret", "bookmark_count": 1},
    ]


async def test_same_url_and_tag_names_are_allowed_for_different_users(
    user_client: UserClientFactory,
) -> None:
    alice = await user_client("alice@example.com")
    bob = await user_client("bob@example.com")
    payload = {"url": "https://shared.example/", "title": "Shared", "tags": ["news"]}

    assert (await alice.post(f"{API}/bookmarks", json=payload)).status_code == 201
    assert (await bob.post(f"{API}/bookmarks", json=payload)).status_code == 201
    # Still unique per user.
    assert (await bob.post(f"{API}/bookmarks", json=payload)).status_code == 409


async def test_url_update_conflict_only_checks_own_bookmarks(
    user_client: UserClientFactory,
) -> None:
    alice = await user_client("alice@example.com")
    bob = await user_client("bob@example.com")
    await alice.post(f"{API}/bookmarks", json={"url": "https://taken.example/", "title": "A"})
    mine = (
        await bob.post(f"{API}/bookmarks", json={"url": "https://b.example/", "title": "B"})
    ).json()

    response = await bob.patch(
        f"{API}/bookmarks/{mine['id']}", json={"url": "https://taken.example/"}
    )

    assert response.status_code == 200


async def test_deleting_own_bookmark_does_not_touch_other_users_tags(
    user_client: UserClientFactory,
) -> None:
    alice = await user_client("alice@example.com")
    bob = await user_client("bob@example.com")
    a = (
        await alice.post(
            f"{API}/bookmarks", json={"url": "https://a.example/", "title": "A", "tags": ["x"]}
        )
    ).json()
    await bob.post(
        f"{API}/bookmarks", json={"url": "https://b.example/", "title": "B", "tags": ["x"]}
    )

    assert (await alice.delete(f"{API}/bookmarks/{a['id']}")).status_code == 204

    assert (await alice.get(f"{API}/tags")).json() == []
    assert (await bob.get(f"{API}/tags")).json() == [{"name": "x", "bookmark_count": 1}]
