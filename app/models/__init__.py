"""Import every model here so Alembic's autogenerate sees the full metadata."""

from app.db.base import Base
from app.models.bookmark import Bookmark, Tag, bookmark_tags

__all__ = ["Base", "Bookmark", "Tag", "bookmark_tags"]
