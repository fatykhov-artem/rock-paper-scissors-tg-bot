from __future__ import annotations

import pytest

from rps_bot.infrastructure.migrations import MigrationError, discover_migrations


def test_discover_migrations_sorts_versions_and_ignores_other_files(tmp_path) -> None:
    (tmp_path / "README.md").write_text("docs", encoding="utf-8")
    (tmp_path / "0002_add_index.sql").write_text("SELECT 2;", encoding="utf-8")
    (tmp_path / "0001_create_table.sql").write_text("SELECT 1;", encoding="utf-8")

    migrations = discover_migrations(tmp_path)

    assert [(item.version, item.name) for item in migrations] == [
        ("0001", "create_table"),
        ("0002", "add_index"),
    ]


def test_discover_migrations_rejects_invalid_filename(tmp_path) -> None:
    (tmp_path / "bad-name.sql").write_text("SELECT 1;", encoding="utf-8")

    with pytest.raises(MigrationError, match="Invalid migration filename"):
        discover_migrations(tmp_path)


def test_discover_migrations_rejects_duplicate_version(tmp_path) -> None:
    (tmp_path / "0001_one.sql").write_text("SELECT 1;", encoding="utf-8")
    (tmp_path / "0001_two.sql").write_text("SELECT 2;", encoding="utf-8")

    with pytest.raises(MigrationError, match="Duplicate migration version"):
        discover_migrations(tmp_path)


def test_discover_migrations_requires_directory(tmp_path) -> None:
    with pytest.raises(MigrationError, match="not found"):
        discover_migrations(tmp_path / "missing")
