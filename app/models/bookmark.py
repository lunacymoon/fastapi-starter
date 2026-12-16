from typing import Optional

from sqlalchemy import Column, ForeignKey, Index, Integer, String, Table, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin

bookmark_tags = Table(
    "bookmark_tags",
    Base.metadata,
    Column(
        "bookmark_id",
        Integer,
        ForeignKey("bookmarks.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("tag_id", Integer, ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True),
    # The composite PK covers lookups by bookmark_id; filtering by tag needs its own index.
    Index("ix_bookmark_tags_tag_id", "tag_id"),
)


class Tag(Base):
    """Tags belong to a user: two users' "python" tags are different rows."""

    __tablename__ = "tags"
    __table_args__ = (UniqueConstraint("owner_id", "name", name="uq_tags_owner_id_name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(50), nullable=False)


class Bookmark(TimestampMixin, Base):
    __tablename__ = "bookmarks"
    __table_args__ = (
        # A URL is unique per user, not globally.
        UniqueConstraint("owner_id", "url", name="uq_bookmarks_owner_id_url"),
        # Serves the default listing: WHERE owner_id = ? ORDER BY created_at DESC.
        Index("ix_bookmarks_owner_id_created_at", "owner_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    url: Mapped[str] = mapped_column(String(2048), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # selectin: tags are loaded eagerly with one extra IN query, never lazily
    # (lazy loads would raise under asyncio).
    tags: Mapped[list[Tag]] = relationship(
        secondary=bookmark_tags,
        lazy="selectin",
        order_by=Tag.name,
    )
