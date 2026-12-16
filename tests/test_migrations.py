"""Run the real Alembic migrations against a temporary SQLite file.

CI additionally runs them against PostgreSQL (see .github/workflows/ci.yml).
"""

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic.config import Config

from alembic import command
from app.core.config import get_settings

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def db_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    path = tmp_path / "migrations.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{path}")
    get_settings.cache_clear()  # alembic/env.py reads the URL from settings
    yield path
    get_settings.cache_clear()


@pytest.fixture
def alembic_config() -> Config:
    # No ini file: keeps alembic from reconfiguring logging for the rest of the test run.
    config = Config()
    config.set_main_option("script_location", str(ROOT / "alembic"))
    return config


def _query(path: Path, sql: str) -> list[tuple[object, ...]]:
    with sqlite3.connect(path) as conn:
        return conn.execute(sql).fetchall()


def test_upgrade_fresh_database_creates_no_placeholder_user(
    db_path: Path, alembic_config: Config
) -> None:
    command.upgrade(alembic_config, "head")

    assert _query(db_path, "SELECT count(*) FROM users") == [(0,)]


def test_upgrade_from_previous_head_keeps_existing_data(
    db_path: Path, alembic_config: Config
) -> None:
    command.upgrade(alembic_config, "0001")
    with sqlite3.connect(db_path) as conn:
        conn.executescript(
            """
            INSERT INTO tags (id, name) VALUES (1, 'python');
            INSERT INTO bookmarks (id, url, title, created_at, updated_at)
                VALUES (1, 'https://example.org/', 'Example', '2026-01-01 00:00:00',
                        '2026-01-01 00:00:00');
            INSERT INTO bookmark_tags (bookmark_id, tag_id) VALUES (1, 1);
            """
        )

    command.upgrade(alembic_config, "head")

    [(owner_id, email, is_active, password_hash)] = _query(
        db_path, "SELECT id, email, is_active, password_hash FROM users"
    )
    assert email == "legacy-owner@example.invalid"
    assert is_active == 0
    assert password_hash == "!"  # never a valid Argon2 hash: nobody can log in
    assert _query(db_path, "SELECT owner_id, url FROM bookmarks") == [
        (owner_id, "https://example.org/")
    ]
    assert _query(db_path, "SELECT owner_id, name FROM tags") == [(owner_id, "python")]
    assert _query(db_path, "SELECT bookmark_id, tag_id FROM bookmark_tags") == [(1, 1)]


def test_downgrade_and_upgrade_again(db_path: Path, alembic_config: Config) -> None:
    command.upgrade(alembic_config, "head")
    command.downgrade(alembic_config, "base")
    command.upgrade(alembic_config, "head")

    tables = {row[0] for row in _query(db_path, "SELECT name FROM sqlite_master")}
    assert {"users", "refresh_tokens", "bookmarks", "tags", "bookmark_tags"} <= tables
