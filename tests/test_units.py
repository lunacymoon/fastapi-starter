"""Fast unit tests for pure helpers (no app, no database)."""

from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from app.db.base import UTCDateTime
from app.schemas.bookmark import BookmarkCreate, normalize_tags
from app.schemas.common import Page, PageParams


def test_normalize_tags_trims_lowercases_and_dedupes() -> None:
    assert normalize_tags([" Python", "python", "Web "]) == ["python", "web"]


def test_normalize_tags_rejects_blank() -> None:
    with pytest.raises(ValueError, match="blank"):
        normalize_tags(["ok", "   "])


def test_bookmark_create_limits_tag_count() -> None:
    with pytest.raises(ValidationError):
        BookmarkCreate(url="https://example.org", title="t", tags=[f"t{i}" for i in range(21)])  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("total", "size", "expected_pages"),
    [(0, 10, 0), (1, 10, 1), (10, 10, 1), (11, 10, 2)],
)
def test_page_count(total: int, size: int, expected_pages: int) -> None:
    page: Page[int] = Page.build([], total, PageParams(page=1, size=size))
    assert page.pages == expected_pages


def test_page_params_offset() -> None:
    assert PageParams(page=3, size=20).offset == 40


def test_utc_datetime_normalizes_to_utc() -> None:
    column_type = UTCDateTime()
    taipei = timezone(timedelta(hours=8))
    value = datetime(2026, 1, 1, 8, 0, tzinfo=taipei)

    stored = column_type.process_bind_param(value, dialect=None)  # type: ignore[arg-type]
    assert stored == datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc)
    assert stored is not None and stored.tzinfo == timezone.utc


def test_utc_datetime_rejects_naive_values() -> None:
    with pytest.raises(ValueError, match="Naive"):
        UTCDateTime().process_bind_param(datetime(2026, 1, 1), dialect=None)  # type: ignore[arg-type]


def test_utc_datetime_restores_tzinfo_from_naive_db_values() -> None:
    loaded = UTCDateTime().process_result_value(datetime(2026, 1, 1), dialect=None)  # type: ignore[arg-type]
    assert loaded is not None and loaded.tzinfo == timezone.utc
