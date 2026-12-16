"""add users, refresh tokens, and per-user ownership of bookmarks and tags

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-16 12:00:00

Upgrading a database that already holds bookmarks/tags (created before users
existed): those rows are assigned to a placeholder user, LEGACY_OWNER_EMAIL, which
is created *disabled* with an unusable password hash, so nobody can log in as it.
Reassign the rows to a real account afterwards, e.g.::

    UPDATE bookmarks SET owner_id = <real user id> WHERE owner_id = <legacy id>;
    UPDATE tags      SET owner_id = <real user id> WHERE owner_id = <legacy id>;

On an empty database no placeholder user is created.

Downgrading drops users and ownership. It fails if two users own bookmarks with the
same URL or tags with the same name, because the old schema made those globally
unique; resolve such duplicates first.

All ALTERs use batch mode so this also runs on SQLite (Alembic recreates the table
there; on PostgreSQL batch mode emits plain ALTER TABLE statements). The data step
needs a live connection, so offline (`--sql`) mode is not supported.
"""

from collections.abc import Sequence
from datetime import datetime, timezone
from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: Union[str, None] = "0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

LEGACY_OWNER_EMAIL = "legacy-owner@example.invalid"
# Not a valid Argon2 hash: verification always fails.
UNUSABLE_PASSWORD_HASH = "!"


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
        sa.UniqueConstraint("email", name=op.f("uq_users_email")),
    )
    op.create_table(
        "refresh_tokens",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("family_id", sa.String(length=32), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_refresh_tokens_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_refresh_tokens")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_refresh_tokens_token_hash")),
    )
    op.create_index(op.f("ix_refresh_tokens_family_id"), "refresh_tokens", ["family_id"])
    op.create_index(op.f("ix_refresh_tokens_user_id"), "refresh_tokens", ["user_id"])

    # 1) nullable owner columns, 2) backfill, 3) NOT NULL + constraints.
    for table in ("bookmarks", "tags"):
        with op.batch_alter_table(table) as batch_op:
            batch_op.add_column(sa.Column("owner_id", sa.Integer(), nullable=True))

    _assign_existing_rows_to_legacy_owner()

    with op.batch_alter_table("bookmarks") as batch_op:
        batch_op.alter_column("owner_id", existing_type=sa.Integer(), nullable=False)
        batch_op.drop_constraint(op.f("uq_bookmarks_url"), type_="unique")
        batch_op.drop_index(op.f("ix_bookmarks_created_at"))
        batch_op.create_unique_constraint(op.f("uq_bookmarks_owner_id_url"), ["owner_id", "url"])
        batch_op.create_index(
            op.f("ix_bookmarks_owner_id_created_at"), ["owner_id", "created_at"]
        )
        batch_op.create_foreign_key(
            op.f("fk_bookmarks_owner_id_users"),
            "users",
            ["owner_id"],
            ["id"],
            ondelete="CASCADE",
        )

    with op.batch_alter_table("tags") as batch_op:
        batch_op.alter_column("owner_id", existing_type=sa.Integer(), nullable=False)
        batch_op.drop_constraint(op.f("uq_tags_name"), type_="unique")
        batch_op.create_unique_constraint(op.f("uq_tags_owner_id_name"), ["owner_id", "name"])
        batch_op.create_foreign_key(
            op.f("fk_tags_owner_id_users"),
            "users",
            ["owner_id"],
            ["id"],
            ondelete="CASCADE",
        )


def _assign_existing_rows_to_legacy_owner() -> None:
    bind = op.get_bind()
    has_rows = any(
        bind.execute(sa.text(f"SELECT 1 FROM {table} LIMIT 1")).first() is not None
        for table in ("bookmarks", "tags")
    )
    if not has_rows:
        return

    users = sa.table(
        "users",
        sa.column("id", sa.Integer()),
        sa.column("email", sa.String()),
        sa.column("password_hash", sa.String()),
        sa.column("is_active", sa.Boolean()),
        sa.column("created_at", sa.DateTime(timezone=True)),
        sa.column("updated_at", sa.DateTime(timezone=True)),
    )
    now = datetime.now(timezone.utc)
    bind.execute(
        users.insert().values(
            email=LEGACY_OWNER_EMAIL,
            password_hash=UNUSABLE_PASSWORD_HASH,
            is_active=False,
            created_at=now,
            updated_at=now,
        )
    )
    owner_id = bind.execute(
        sa.select(users.c.id).where(users.c.email == LEGACY_OWNER_EMAIL)
    ).scalar_one()

    for name in ("bookmarks", "tags"):
        table = sa.table(name, sa.column("owner_id", sa.Integer()))
        bind.execute(table.update().values(owner_id=owner_id))


def downgrade() -> None:
    with op.batch_alter_table("tags") as batch_op:
        batch_op.drop_constraint(op.f("fk_tags_owner_id_users"), type_="foreignkey")
        batch_op.drop_constraint(op.f("uq_tags_owner_id_name"), type_="unique")
        batch_op.create_unique_constraint(op.f("uq_tags_name"), ["name"])
        batch_op.drop_column("owner_id")

    with op.batch_alter_table("bookmarks") as batch_op:
        batch_op.drop_constraint(op.f("fk_bookmarks_owner_id_users"), type_="foreignkey")
        batch_op.drop_index(op.f("ix_bookmarks_owner_id_created_at"))
        batch_op.drop_constraint(op.f("uq_bookmarks_owner_id_url"), type_="unique")
        batch_op.create_unique_constraint(op.f("uq_bookmarks_url"), ["url"])
        batch_op.create_index(op.f("ix_bookmarks_created_at"), ["created_at"])
        batch_op.drop_column("owner_id")

    op.drop_index(op.f("ix_refresh_tokens_user_id"), table_name="refresh_tokens")
    op.drop_index(op.f("ix_refresh_tokens_family_id"), table_name="refresh_tokens")
    op.drop_table("refresh_tokens")
    op.drop_table("users")
