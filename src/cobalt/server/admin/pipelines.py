"""`cobalt-admin pipelines ...`: manage the pipelines registered on the server.

A pipeline is registered from its YAML definition: the name and version come from its
`pipeline:` header, and a registered version never changes (remove it to register it again).
The commands work on the database and the pipelines directory directly, also while the server
runs.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from cobalt.server.admin.table import format_table
from cobalt.server.config import PIPELINES_DIRNAME, ServerConfig
from cobalt.server.db import Database, DatabaseError, db_path
from cobalt.server.pipelines import PipelineRecord, PipelineStore, PipelineStoreError


def add_parser(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Add the `pipelines` command and its actions."""
    pipelines = commands.add_parser(
        "pipelines",
        help="Register, list, show and remove pipelines",
        description=(
            "Manage the pipelines registered on the server; definitions are kept in "
            f"<storage-dir>/{PIPELINES_DIRNAME}/<name>/<version>/"
        ),
    )
    pipelines.set_defaults(run=run)
    actions = pipelines.add_subparsers(dest="pipelines_command", required=True, metavar="ACTION")

    add = actions.add_parser("add", help="Register the pipeline defined in a YAML file")
    add.add_argument("file", type=Path, help="Pipeline definition (YAML)")
    actions.add_parser("list", help="List the registered pipelines")
    show = actions.add_parser("show", help="Print the definition of a registered pipeline")
    remove = actions.add_parser("remove", help="Unregister a pipeline and delete its definition")
    for parser in (show, remove):
        parser.add_argument("name", help="Pipeline name")
        parser.add_argument("version", help="Pipeline version")


def format_pipelines(records: list[PipelineRecord]) -> str:
    """Return the `pipelines list` table."""
    rows = [("NAME", "VERSION", "CREATED", "BY", "DESCRIPTION")]
    for record in records:
        created = record.created_at.isoformat(timespec="seconds")
        rows.append(
            (record.name, record.version, created, record.created_by or "-", record.description)
        )
    return format_table(rows)


def run(args: argparse.Namespace, config: ServerConfig, config_path: Path) -> int:
    """Run the `pipelines` action in `args` on the store under `config.storage_dir`."""
    try:
        config.storage_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise DatabaseError(
            f"could not create storage directory {config.storage_dir}: {exc}"
        ) from None
    db = Database(db_path(config))
    try:
        _run_action(args, PipelineStore(db, config.storage_dir / PIPELINES_DIRNAME))
    finally:
        db.close()
    return 0


def _run_action(args: argparse.Namespace, store: PipelineStore) -> None:
    command = args.pipelines_command
    if command == "add":
        try:
            text = args.file.read_text()
        except OSError as exc:
            raise PipelineStoreError(f"could not read {args.file}: {exc}") from None
        try:
            record = store.add(text)
        except PipelineStoreError as exc:
            raise PipelineStoreError(f"{args.file}: {exc}") from None
        sys.stdout.write(f"{record.name} {record.version}: {store.path(record)}\n")
    elif command == "list":
        sys.stdout.write(format_pipelines(store.list_pipelines()) + "\n")
    elif command == "show":
        sys.stdout.write(store.definition(_record(store, args.name, args.version)))
    elif command == "remove":
        store.remove(args.name, args.version)
    else:  # pragma: no cover - argparse only allows the actions above
        raise ValueError(f"unknown pipelines action: {command}")


def _record(store: PipelineStore, name: str, version: str) -> PipelineRecord:
    record = store.get(name, version)
    if record is None:
        raise PipelineStoreError(f"no such pipeline: {name} {version}")
    return record
