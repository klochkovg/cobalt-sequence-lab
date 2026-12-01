"""The pipeline store of the server: registered pipeline definitions.

Each pipeline (a name and a version, immutable once registered) is a row of the `pipelines`
table in the server database (`cobalt.server.db`) and a definition file at
`<storage_dir>/pipelines/<name>/<version>/pipeline.yaml`. The row holds the file's path relative
to the pipelines directory and the SHA-256 of its text, checked when the definition is read.
`cobalt-admin pipelines ...` and the `/pipelines` endpoints manage it.

This module must not import the optional `server` dependencies (fastapi, uvicorn).
"""

from __future__ import annotations

import hashlib
import logging
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath

import yaml

from cobalt.core.io.files import write_text_atomic
from cobalt.core.pipeline.loader import PipelineFileError, parse_pipeline
from cobalt.core.pipeline.model import Pipeline
from cobalt.core.pipeline.run import utc_now
from cobalt.server.db import Database
from cobalt.server.users import User

log = logging.getLogger(__name__)

DEFINITION_FILENAME = "pipeline.yaml"
MAX_COMPONENT_LENGTH = 100
# Pipeline names and versions are directory names: no separators, no leading dot
COMPONENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")

_PIPELINE_COLUMNS = (
    "pipelines.id, pipelines.name, pipelines.version, pipelines.description, "
    "pipelines.file_path, pipelines.sha256, pipelines.created_at, users.name AS created_by"
)
# Pipelines with the name of the user who registered them (NULL once that user is removed)
_PIPELINES_FROM = "pipelines LEFT JOIN users ON users.id = pipelines.created_by"


class PipelineStoreError(Exception):
    """A pipeline store operation that failed; the message is ready to log."""


class PipelineExistsError(PipelineStoreError):
    """The pipeline version to register is already registered."""


@dataclass(frozen=True, slots=True)
class PipelineRecord:
    """A registered pipeline: its header and where its definition is stored."""

    id: int
    name: str
    version: str
    description: str
    file_path: PurePosixPath
    sha256: str
    created_at: datetime
    created_by: str | None

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> PipelineRecord:
        return cls(
            id=row["id"],
            name=row["name"],
            version=row["version"],
            description=row["description"],
            file_path=PurePosixPath(row["file_path"]),
            sha256=row["sha256"],
            created_at=datetime.fromisoformat(row["created_at"]),
            created_by=row["created_by"],
        )


def text_sha256(text: str) -> str:
    """Return the SHA-256 (hex) of `text` encoded as UTF-8."""
    return hashlib.sha256(text.encode()).hexdigest()


def parse_definition(text: str) -> Pipeline:
    """Parse and validate the pipeline definition `text`; raise PipelineStoreError if invalid."""
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise PipelineStoreError(f"invalid YAML: {exc}") from None
    try:
        return parse_pipeline(data)
    except PipelineFileError as exc:
        raise PipelineStoreError(str(exc)) from None


def _check_component(value: str, what: str) -> str:
    if len(value) > MAX_COMPONENT_LENGTH or not COMPONENT.fullmatch(value) or value in {".", ".."}:
        raise PipelineStoreError(
            f"invalid pipeline {what} {value!r}: use letters, digits, '.', '_' and '-', "
            f"starting with a letter or digit, at most {MAX_COMPONENT_LENGTH} characters"
        )
    return value


class PipelineStore:
    """Registered pipelines of the server; safe to use from several threads.

    `db` is the server database (shared with the user store). `pipelines_dir` None keeps the
    definitions in memory (nothing is written to disk).
    """

    def __init__(self, db: Database, pipelines_dir: Path | None = None) -> None:
        self.db = db
        self.pipelines_dir = pipelines_dir
        # Definitions by relative file path, when there is no pipelines_dir
        self._texts: dict[str, str] = {}

    def path(self, record: PipelineRecord) -> Path | None:
        """Return the definition file of `record`, None without a `pipelines_dir`."""
        return None if self.pipelines_dir is None else self.pipelines_dir / record.file_path

    def add(self, text: str, created_by: User | None = None) -> PipelineRecord:
        """Register the pipeline defined by `text` and return its record.

        The name and version come from the definition's `pipeline:` header. Raises
        PipelineStoreError if the definition is invalid or that version is already registered,
        OSError if the file can't be written.
        """
        pipeline = parse_definition(text)
        name = _check_component(pipeline.info.name, "name")
        version = _check_component(pipeline.info.version, "version")
        file_path = PurePosixPath(name, version, DEFINITION_FILENAME)
        target = None if self.pipelines_dir is None else self.pipelines_dir / file_path
        now = utc_now().isoformat(timespec="seconds")
        conn = self.db.conn
        with self.db.lock:
            conn.execute("BEGIN IMMEDIATE")
            written = False
            try:
                conn.execute(
                    "INSERT INTO pipelines "
                    "(name, version, description, file_path, sha256, created_at, created_by) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        name,
                        version,
                        pipeline.info.description,
                        str(file_path),
                        text_sha256(text),
                        now,
                        None if created_by is None else created_by.id,
                    ),
                )
                # The row is new, so no registered definition is overwritten here
                if target is None:
                    self._texts[str(file_path)] = text
                else:
                    write_text_atomic(target, text)
                written = True
                conn.execute("COMMIT")
            except sqlite3.IntegrityError:
                conn.execute("ROLLBACK")
                raise PipelineExistsError(f"pipeline already exists: {name} {version}") from None
            except BaseException:
                conn.execute("ROLLBACK")
                if written:
                    self._discard(file_path)
                raise
        record = self.get(name, version)
        assert record is not None
        log.info("registered pipeline %s %s", name, version)
        return record

    def list_pipelines(self) -> list[PipelineRecord]:
        """Return all registered pipelines, by name and version."""
        with self.db.lock:
            rows = self.db.conn.execute(
                f"SELECT {_PIPELINE_COLUMNS} FROM {_PIPELINES_FROM} "
                "ORDER BY pipelines.name, pipelines.version"
            ).fetchall()
        return [PipelineRecord.from_row(row) for row in rows]

    def get(self, name: str, version: str) -> PipelineRecord | None:
        """Return pipeline `name` `version`, or None if it isn't registered."""
        with self.db.lock:
            row = self.db.conn.execute(
                f"SELECT {_PIPELINE_COLUMNS} FROM {_PIPELINES_FROM} "
                "WHERE pipelines.name = ? AND pipelines.version = ?",
                (name, version),
            ).fetchone()
        return None if row is None else PipelineRecord.from_row(row)

    def definition(self, record: PipelineRecord) -> str:
        """Return the definition text of `record`.

        Raises PipelineStoreError if the file is missing, unreadable or was changed since it
        was registered.
        """
        target = self.path(record)
        if target is None:
            text = self._texts.get(str(record.file_path))
            if text is None:
                raise PipelineStoreError(f"definition of {record.name} {record.version} is missing")
        else:
            try:
                text = target.read_text()
            except OSError as exc:
                raise PipelineStoreError(
                    f"could not read definition of {record.name} {record.version}: {exc}"
                ) from None
        if text_sha256(text) != record.sha256:
            raise PipelineStoreError(
                f"definition of {record.name} {record.version} was changed after it was "
                f"registered: {target or record.file_path}"
            )
        return text

    def remove(self, name: str, version: str) -> None:
        """Unregister pipeline `name` `version` and delete its definition file."""
        record = self.get(name, version)
        if record is None:
            raise PipelineStoreError(f"no such pipeline: {name} {version}")
        with self.db.lock:
            self.db.conn.execute("DELETE FROM pipelines WHERE id = ?", (record.id,))
        self._discard(record.file_path)
        log.info("removed pipeline %s %s", name, version)

    def _discard(self, file_path: PurePosixPath) -> None:
        """Delete a definition and the directories it leaves empty (version, then name)."""
        if self.pipelines_dir is None:
            self._texts.pop(str(file_path), None)
            return
        target = self.pipelines_dir / file_path
        try:
            target.unlink(missing_ok=True)
            for directory in (target.parent, target.parent.parent):
                if any(directory.iterdir()):
                    break
                directory.rmdir()
        except OSError as exc:
            log.warning("could not delete %s: %s", target, exc)

    def __len__(self) -> int:
        with self.db.lock:
            count: int = self.db.conn.execute("SELECT count(*) FROM pipelines").fetchone()[0]
        return count
