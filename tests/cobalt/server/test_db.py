"""Tests of the shared server database: schema versions and migrations."""

import sqlite3

import pytest

from cobalt.server.config import ServerConfig
from cobalt.server.db import MIGRATIONS, SCHEMA_VERSION, Database, DatabaseError, db_path


@pytest.fixture
def path(tmp_path):
    return tmp_path / "users.sqlite3"


def tables(db):
    rows = db.conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    return {row["name"] for row in rows}


def test_new_database_has_all_tables(path):
    db = Database(path)
    assert {"users", "api_keys", "roles", "pipelines"} <= tables(db)
    assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 4
    assert db.conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    db.close()


def test_in_memory_database():
    db = Database()
    assert db.where == "the in-memory database"
    assert "pipelines" in tables(db)
    db.close()


def test_version_3_database_gets_pipelines(path):
    # A database written before pipelines were registered
    with sqlite3.connect(path) as conn:
        for migration in MIGRATIONS[:3]:
            for statement in migration:
                conn.execute(statement)
        conn.execute(
            "INSERT INTO users (name, created_at) VALUES ('ada', '2026-01-01T00:00:00+00:00')"
        )
        conn.execute("PRAGMA user_version = 3")
    conn.close()
    db = Database(path)
    assert "pipelines" in tables(db)
    names = [row["name"] for row in db.conn.execute("SELECT name FROM users ORDER BY id")]
    assert names == ["lab user", "ada"]
    db.close()
    with sqlite3.connect(path) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    conn.close()


def test_newer_schema_refused(path):
    Database(path).close()
    with sqlite3.connect(path) as conn:
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    conn.close()
    with pytest.raises(DatabaseError, match="newer cobalt"):
        Database(path)


def test_unopenable_database(tmp_path):
    with pytest.raises(DatabaseError, match="could not open database"):
        Database(tmp_path / "missing-dir" / "users.sqlite3")


def test_db_path(tmp_path):
    assert db_path(ServerConfig(storage_dir=tmp_path)) == tmp_path / "users.sqlite3"
