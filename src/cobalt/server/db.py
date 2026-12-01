"""The server database: one SQLite file shared by the user store and the pipeline store.

`cobalt-server` keeps `<storage_dir>/users.sqlite3` (the name predates the pipelines table and
stays, so existing installations keep their data). The schema is versioned with
`PRAGMA user_version`; opening a database applies the missing migrations in `MIGRATIONS`.

This module must not import the optional `server` dependencies (fastapi, uvicorn).
"""

from __future__ import annotations

import logging
import sqlite3
import threading
from dataclasses import dataclass
from pathlib import Path

from cobalt.server.config import ServerConfig

log = logging.getLogger(__name__)

DB_FILENAME = "users.sqlite3"
# How long a writer waits for another process's lock before failing
BUSY_TIMEOUT_MS = 5000
DEFAULT_USER_NAME = "lab user"


@dataclass(frozen=True, slots=True)
class Role:
    """A role of the server's users; the roles and their ids are fixed."""

    id: int
    name: str


# The predefined roles; their ids are stored in users.role_id, so they never change
ROLES: tuple[Role, ...] = (Role(1, "admin"), Role(2, "user"), Role(3, "guest"))
DEFAULT_ROLE_ID = 2

# Statements of each schema version; MIGRATIONS[n] upgrades version n to n + 1. Never edit a
# released entry: append a new one.
MIGRATIONS: tuple[tuple[str, ...], ...] = (
    (
        """CREATE TABLE users (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL,
            is_default INTEGER NOT NULL DEFAULT 0
        )""",
        """CREATE TABLE api_keys (
            id INTEGER PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            key_hash TEXT NOT NULL UNIQUE,
            hint TEXT NOT NULL,
            created_at TEXT NOT NULL
        )""",
        "CREATE INDEX api_keys_user_id ON api_keys(user_id)",
        f"""INSERT INTO users (name, created_at, is_default)
            VALUES ('{DEFAULT_USER_NAME}', strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now'), 1)""",
    ),
    # 1 -> 2: optional password; NULL means the user has none
    ("ALTER TABLE users ADD COLUMN password_hash TEXT",),
    # 2 -> 3: roles; email and description of a user
    (
        "CREATE TABLE roles (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE)",
        "INSERT INTO roles (id, name) VALUES "
        + ", ".join(f"({role.id}, '{role.name}')" for role in ROLES),
        "ALTER TABLE users ADD COLUMN email TEXT",
        "ALTER TABLE users ADD COLUMN description TEXT NOT NULL DEFAULT ''",
        f"""ALTER TABLE users ADD COLUMN role_id INTEGER NOT NULL DEFAULT {DEFAULT_ROLE_ID}
            REFERENCES roles(id)""",
    ),
    # 3 -> 4: registered pipelines; file_path is relative to <storage_dir>/pipelines
    (
        """CREATE TABLE pipelines (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            version TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            file_path TEXT NOT NULL UNIQUE,
            sha256 TEXT NOT NULL,
            created_at TEXT NOT NULL,
            created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            UNIQUE (name, version)
        )""",
    ),
)
SCHEMA_VERSION = len(MIGRATIONS)


def db_path(config: ServerConfig) -> Path:
    """Return the database file of the server configured by `config`."""
    return config.storage_dir / DB_FILENAME


class DatabaseError(Exception):
    """A database operation that failed; the message is ready to log."""


class Database:
    """An open, migrated server database; share `conn` only while holding `lock`.

    `path` None keeps the database in memory (nothing is written). Raises DatabaseError if the
    file can't be opened or was written by a newer cobalt.
    """

    def __init__(self, path: Path | None = None) -> None:
        self.path = path
        self.lock = threading.Lock()
        try:
            # isolation_level None: no implicit transactions, each write commits unless in BEGIN
            self.conn = sqlite3.connect(
                ":memory:" if path is None else path,
                check_same_thread=False,
                isolation_level=None,
            )
        except sqlite3.Error as exc:
            raise DatabaseError(f"could not open database {path}: {exc}") from None
        self.conn.row_factory = sqlite3.Row
        try:
            self.conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
            if path is not None:
                self.conn.execute("PRAGMA journal_mode = WAL")
            # Migrations run with foreign keys off (SQLite's procedure for schema changes: e.g.
            # ADD COLUMN ... REFERENCES with a default is refused while they are on)
            self._migrate()
            self.conn.execute("PRAGMA foreign_keys = ON")
        except sqlite3.Error as exc:
            self.conn.close()
            raise DatabaseError(f"could not open database {path}: {exc}") from None
        except DatabaseError:
            self.conn.close()
            raise

    @property
    def where(self) -> str:
        """The database, for messages."""
        return "the in-memory database" if self.path is None else str(self.path)

    def _migrate(self) -> None:
        # IMMEDIATE takes the write lock first, so two processes don't both migrate
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            version = self.conn.execute("PRAGMA user_version").fetchone()[0]
            if version > SCHEMA_VERSION:
                raise DatabaseError(
                    f"{self.where}: schema version {version} is newer than {SCHEMA_VERSION} "
                    "(written by a newer cobalt)"
                )
            for step in range(version, SCHEMA_VERSION):
                for statement in MIGRATIONS[step]:
                    self.conn.execute(statement)
            if version < SCHEMA_VERSION:
                if self.conn.execute("PRAGMA foreign_key_check").fetchone() is not None:
                    raise DatabaseError(f"{self.where}: migration broke a foreign key")
                self.conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
                log.info("%s: schema version %d -> %d", self.where, version, SCHEMA_VERSION)
            self.conn.execute("COMMIT")
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise

    def close(self) -> None:
        """Close the database connection."""
        with self.lock:
            self.conn.close()
