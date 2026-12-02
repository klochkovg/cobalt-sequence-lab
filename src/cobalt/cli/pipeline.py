"""CLI command: pipeline. `check` and `graph` work on a local definition file; `list`, `show`
and `add` work on the pipelines registered on a cobalt server, so they need client mode
(--server URL or $COBALT_SERVER)."""

from __future__ import annotations

import argparse
import json
import logging
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import quote

from cobalt.cli.client import ServerError, get_json, post_json
from cobalt.cli.run import report_server_only
from cobalt.cli.runs import format_time
from cobalt.cli.table import format_table
from cobalt.core.pipeline import PipelineFileError, load_pipeline
from cobalt.core.pipeline.render import format_graph, format_structure

log = logging.getLogger(__name__)

LOCAL_ACTIONS = frozenset({"check", "graph"})
TABLE_HEADER = ("NAME", "VERSION", "CREATED", "BY", "DESCRIPTION")


def build_parser() -> argparse.ArgumentParser:
    """Build parser for pipeline command."""
    parser = argparse.ArgumentParser(prog="cobalt pipeline")
    output = argparse.ArgumentParser(add_help=False)
    output.add_argument(
        "--json", action="store_true", help="Print the server's JSON answer instead of text"
    )
    subparsers = parser.add_subparsers(dest="action", required=True)
    check = subparsers.add_parser(
        "check", help="Validate the pipeline schema and DAG and print its structure"
    )
    check.add_argument("pipeline", help="Pipeline definition (YAML)")
    graph = subparsers.add_parser("graph", help="Print the pipeline DAG")
    graph.add_argument("pipeline", help="Pipeline definition (YAML)")
    subparsers.add_parser(
        "list", parents=[output], help="List the pipelines registered on the server"
    )
    show = subparsers.add_parser(
        "show", parents=[output], help="Print the definition of a pipeline registered on the server"
    )
    show.add_argument("name", help="Pipeline name")
    show.add_argument("version", help="Pipeline version")
    add = subparsers.add_parser(
        "add", parents=[output], help="Register the pipeline defined in a YAML file on the server"
    )
    add.add_argument("pipeline", help="Pipeline definition (YAML)")
    return parser


def main(argv: Sequence[str] | None = None, server: str | None = None) -> int:
    """Entry point for the pipeline command; `server` is the server URL, None in local mode.

    `check` and `graph` always run locally, whatever `server` is.
    """
    args = build_parser().parse_args(argv)
    if args.action in LOCAL_ACTIONS:
        return check_or_graph(args.action, Path(args.pipeline))
    if server is None:
        return report_server_only(f"pipeline {args.action}", server)
    return remote(args, server)


def check_or_graph(action: str, path: Path) -> int:
    """Load the definition at `path` and print its structure (`check`) or its DAG (`graph`)."""
    try:
        pipeline = load_pipeline(path)
    except PipelineFileError as exc:
        log.error("%s", exc)
        return 1
    log.info(
        "%s: pipeline %s %s, %d tasks",
        path,
        pipeline.info.name,
        pipeline.info.version,
        len(pipeline.tasks),
    )
    if action == "check":
        print(format_structure(pipeline))
    else:
        print(format_graph(pipeline))
    return 0


def remote(args: argparse.Namespace, server: str) -> int:
    """Run the `list`, `show` or `add` action in `args` on the server at `server`."""
    action = args.action
    try:
        if action == "list":
            data = get_json(server, "/pipelines")
        elif action == "show":
            path = f"/pipelines/{quote(args.name, safe='')}/{quote(args.version, safe='')}"
            data = get_json(server, path)
        else:
            try:
                text = Path(args.pipeline).read_text()
            except OSError as exc:
                log.error("cobalt pipeline add: could not read %s: %s", args.pipeline, exc)
                return 1
            data = post_json(server, "/pipelines", {"pipeline": text})
    except ServerError as exc:
        log.error("cobalt pipeline %s: %s", action, exc)
        return 1

    if args.json:
        print(json.dumps(data, indent=2))
    elif action == "list":
        print(format_pipelines(data))
    elif action == "show":
        definition = str(data["definition"])
        print(definition, end="" if definition.endswith("\n") else "\n")
    else:
        print(f"registered {data['name']} {data['version']}")
    return 0


def format_pipelines(pipelines: Sequence[Mapping[str, Any]]) -> str:
    """Format registered pipelines (`GET /pipelines`) as an aligned table, one per line."""
    if not pipelines:
        return "no pipelines"
    rows = [TABLE_HEADER] + [
        (
            str(pipeline["name"]),
            str(pipeline["version"]),
            format_time(pipeline.get("created_at")),
            str(pipeline.get("created_by") or "-"),
            str(pipeline.get("description") or ""),
        )
        for pipeline in pipelines
    ]
    return format_table(rows)


if __name__ == "__main__":
    raise SystemExit(main())
