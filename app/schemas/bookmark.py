from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator, model_validator

MAX_TAGS = 20
MAX_TAG_LENGTH = 50


def normalize_tags(value: list[str]) -> list[str]:
    """Trim, lowercase and de-duplicate tags while preserving order."""
    seen: dict[str, None] = {}
    for raw in value:
        tag = raw.strip().lower()
        if not tag:
            raise ValueError("tags must not be blank")
        if len(tag) > MAX_TAG_LENGTH:
            raise ValueError(f"tag '{tag[:20]}...' exceeds {MAX_TAG_LENGTH} characters")
        seen.setdefault(tag, None)
    return list(seen)


class BookmarkBase(BaseModel):
    title: str = Field(min_length=1, max_length=200, examples=["FastAPI docs"])
    description: Optional[str] = Field(default=None, max_length=2000)


class BookmarkCreate(BookmarkBase):
    url: HttpUrl = Field(examples=["https://fastapi.tiangolo.com/"])
    tags: list[str] = Field(default_factory=list, max_length=MAX_TAGS, examples=[["python"]])

    @field_validator("tags")
    @classmethod
    def _normalize_tags(cls, value: list[str]) -> list[str]:
        return normalize_tags(value)


class BookmarkUpdate(BaseModel):
    """Partial update (PATCH): only fields that are sent are changed."""

    url: Optional[HttpUrl] = None
    title: Optional[str] = Field(default=None, min_length=1, max_length=200)
    description: Optional[str] = Field(default=None, max_length=2000)
    tags: Optional[list[str]] = Field(default=None, max_length=MAX_TAGS)

    @field_validator("tags")
    @classmethod
    def _normalize_tags(cls, value: Optional[list[str]]) -> Optional[list[str]]:
        return None if value is None else normalize_tags(value)

    @model_validator(mode="after")
    def _reject_explicit_nulls(self) -> "BookmarkUpdate":
        for name in ("url", "title", "tags"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"'{name}' cannot be null")
        return self


class BookmarkRead(BookmarkBase):
    model_config = ConfigDict(from_attributes=True)

    id: int
    url: str
    tags: list[str]
    created_at: datetime
    updated_at: datetime

    @field_validator("tags", mode="before")
    @classmethod
    def _tag_names(cls, value: Any) -> Any:
        # ORM objects carry Tag instances; the API exposes sorted plain names.
        return sorted(getattr(tag, "name", tag) for tag in value)


class TagRead(BaseModel):
    name: str
    bookmark_count: int
