"""Import every model here so Alembic's autogenerate sees the full metadata."""

from app.db.base import Base
from app.models.bookmark import Bookmark, Tag, bookmark_tags
from app.models.user import RefreshToken, User

__all__ = ["Base", "Bookmark", "RefreshToken", "Tag", "User", "bookmark_tags"]
