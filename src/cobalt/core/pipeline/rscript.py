"""Run one `rscript` pipeline task: an R script, locally with `Rscript` or in a container.

The script talks to cobalt through files in the task's work directory:

- `script.R`: the task's script (copied from `script`, or written from inline `code`)
- `task.json`: `{"task", "inputs", "params", "outputs", "workdir"}`, the input files, parameter
  values and the output files the script must write; also passed as the script's first argument
- `stdout.log`, `stderr.log`: what the script printed

The same values are in environment variables, so a base R script needs no JSON package:
`COBALT_TASK_JSON`, `COBALT_WORKDIR`, `COBALT_INPUT_<KEY>`, `COBALT_PARAM_<KEY>` and
`COBALT_OUTPUT_<KEY>` (keys upper-cased, other characters than letters and digits as `_`;
parameters that aren't strings as JSON). With a `container`, the paths are the container's:
the work directory is mounted at /cobalt/work and each input, read-only, at
/cobalt/inputs/<key>/<file name>.

Inputs and params are passed already resolved: references (`${...}`) are the caller's job.
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from cobalt.core.pipeline.model import REF, RSCRIPT_TASK, Task

log = logging.getLogger(__name__)

SCRIPT_NAME = "script.R"
TASK_JSON_NAME = "task.json"
STDOUT_NAME = "stdout.log"
STDERR_NAME = "stderr.log"
CONTAINER_WORKDIR = "/cobalt/work"
CONTAINER_INPUTS = "/cobalt/inputs"
# Lines of stderr quoted in the message of a failed run
STDERR_TAIL_LINES = 20

_ENV_UNSAFE = re.compile(r"[^A-Za-z0-9]")
_PATH_UNSAFE = re.compile(r"[^A-Za-z0-9._-]")
_MEMORY = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([KMGT])i?B?\s*$", re.IGNORECASE)


class RScriptError(Exception):
    """An rscript task that couldn't run or failed; the message is ready to be logged."""


@dataclass(frozen=True)
class RScriptResult:
    """A finished rscript task: its output files (host paths) and logs."""

    outputs: dict[str, Path]
    returncode: int
    stdout_log: Path
    stderr_log: Path


@dataclass(frozen=True)
class ScriptPaths:
    """Paths as the script sees them: host paths locally, container paths in a container."""

    workdir: str
    script: str
    task_json: str
    inputs: dict[str, str]
    outputs: dict[str, str]


def env_key(key: str) -> str:
    """Return `key` as an environment variable suffix: upper-cased, non-alphanumerics as `_`."""
    return _ENV_UNSAFE.sub("_", key).upper()


def script_paths(task: Task, inputs: Mapping[str, Path], workdir: Path) -> ScriptPaths:
    """Return the paths of the task's files as its script will see them."""
    if task.container is None:
        root = str(workdir)
        return ScriptPaths(
            workdir=root,
            script=str(workdir / SCRIPT_NAME),
            task_json=str(workdir / TASK_JSON_NAME),
            inputs={key: str(path) for key, path in inputs.items()},
            outputs={key: str(workdir / name) for key, name in task.outputs.items()},
        )
    return ScriptPaths(
        workdir=CONTAINER_WORKDIR,
        script=f"{CONTAINER_WORKDIR}/{SCRIPT_NAME}",
        task_json=f"{CONTAINER_WORKDIR}/{TASK_JSON_NAME}",
        inputs={key: _container_input(key, path) for key, path in inputs.items()},
        outputs={key: f"{CONTAINER_WORKDIR}/{name}" for key, name in task.outputs.items()},
    )


def _container_input(key: str, path: Path) -> str:
    return f"{CONTAINER_INPUTS}/{_PATH_UNSAFE.sub('_', key)}/{path.name}"


def task_document(
    task: Task, paths: ScriptPaths, params: Mapping[str, object]
) -> dict[str, object]:
    """Return the content of `task.json`."""
    return {
        "task": task.name,
        "inputs": dict(paths.inputs),
        "params": dict(params),
        "outputs": dict(paths.outputs),
        "workdir": paths.workdir,
    }


def task_environment(paths: ScriptPaths, params: Mapping[str, object]) -> dict[str, str]:
    """Return the `COBALT_*` environment variables of the task."""
    env = {"COBALT_TASK_JSON": paths.task_json, "COBALT_WORKDIR": paths.workdir}
    env |= {f"COBALT_INPUT_{env_key(k)}": v for k, v in paths.inputs.items()}
    env |= {
        f"COBALT_PARAM_{env_key(k)}": v if isinstance(v, str) else json.dumps(v)
        for k, v in params.items()
    }
    env |= {f"COBALT_OUTPUT_{env_key(k)}": v for k, v in paths.outputs.items()}
    return env


def docker_memory(value: object) -> str:
    """Return a `resources.memory` value in docker's notation: `4GB` -> `4g`, `512MB` -> `512m`."""
    text = str(value)
    match = _MEMORY.match(text)
    if match is None:
        return text.strip()
    return f"{match.group(1)}{match.group(2).lower()}"


def build_command(
    task: Task,
    paths: ScriptPaths,
    env: Mapping[str, str],
    workdir: Path,
    inputs: Mapping[str, Path],
    rscript: str = "Rscript",
    docker: str = "docker",
    user: str | None = None,
) -> list[str]:
    """Return the command that runs the task: `Rscript` locally, `docker run` with a container.

    `user` is docker's `--user` value; by default the current uid:gid, so files written to the
    work directory belong to the caller.
    """
    run_script = ["--vanilla", paths.script, paths.task_json]
    if task.container is None:
        return [rscript, *run_script]

    command = [docker, "run", "--rm", "--user", user or _current_user(), "-w", paths.workdir]
    command += ["-v", f"{_mount_source(workdir)}:{CONTAINER_WORKDIR}"]
    for key, path in inputs.items():
        command += ["-v", f"{_mount_source(path)}:{paths.inputs[key]}:ro"]
    for name, value in env.items():
        command += ["-e", f"{name}={value}"]
    if "cpus" in task.resources:
        command += ["--cpus", str(task.resources["cpus"])]
    if "memory" in task.resources:
        command += ["--memory", docker_memory(task.resources["memory"])]
    return [*command, task.container, "Rscript", *run_script]


def _current_user() -> str:
    return f"{os.getuid()}:{os.getgid()}"


def _mount_source(path: Path) -> str:
    source = str(path.resolve())
    if ":" in source:
        raise RScriptError(f"can't mount a path containing ':' into a container: {source}")
    return source


def run_rscript_task(
    task: Task,
    inputs: Mapping[str, Path],
    params: Mapping[str, object],
    workdir: Path,
    base_dir: Path | None = None,
    rscript: str = "Rscript",
    docker: str = "docker",
    timeout: float | None = None,
) -> RScriptResult:
    """Run the `rscript` task `task` in `workdir` and return its declared outputs.

    `inputs` maps each of the task's input keys to an existing file; `params` holds the
    parameter values. A relative `task.script` is read from `base_dir` (the pipeline file's
    directory; default: the current directory). `workdir` is created if needed.

    Raises RScriptError if the task can't be started, fails, times out or doesn't write all of
    its declared outputs.
    """
    if task.type != RSCRIPT_TASK:
        raise RScriptError(f"task {task.name}: not an {RSCRIPT_TASK!r} task: {task.type!r}")
    _check_resolved(task, inputs, params)
    source = _script_source(task, base_dir)

    workdir.mkdir(parents=True, exist_ok=True)
    workdir = workdir.resolve()
    inputs = {key: Path(path).resolve() for key, path in inputs.items()}
    for name in task.outputs.values():
        (workdir / name).parent.mkdir(parents=True, exist_ok=True)

    paths = script_paths(task, inputs, workdir)
    env = task_environment(paths, params)
    (workdir / SCRIPT_NAME).write_text(source)
    (workdir / TASK_JSON_NAME).write_text(
        json.dumps(task_document(task, paths, params), indent=2) + "\n"
    )
    command = build_command(task, paths, env, workdir, inputs, rscript=rscript, docker=docker)

    stdout_log, stderr_log = workdir / STDOUT_NAME, workdir / STDERR_NAME
    where = f"in container {task.container}" if task.container else "locally"
    log.info("task %s: running R script %s", task.name, where)
    log.debug("task %s: %s", task.name, command)
    try:
        with open(stdout_log, "wb") as out, open(stderr_log, "wb") as err:
            completed = subprocess.run(
                command,
                cwd=workdir,
                env={**os.environ, **env} if task.container is None else None,
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=err,
                timeout=timeout,
                check=False,
            )
    except FileNotFoundError:
        raise RScriptError(f"task {task.name}: command not found: {command[0]}") from None
    except subprocess.TimeoutExpired:
        raise RScriptError(
            f"task {task.name}: timed out after {timeout} s{_stderr_tail(stderr_log)}"
        ) from None

    if completed.returncode != 0:
        raise RScriptError(
            f"task {task.name}: R script failed with exit status {completed.returncode}"
            f"{_stderr_tail(stderr_log)}"
        )
    outputs = {key: workdir / name for key, name in task.outputs.items()}
    missing = sorted(key for key, path in outputs.items() if not path.is_file())
    if missing:
        raise RScriptError(
            f"task {task.name}: R script did not write declared output(s): "
            + ", ".join(f"{key} ({task.outputs[key]})" for key in missing)
        )
    log.info("task %s: succeeded, %d output(s)", task.name, len(outputs))
    return RScriptResult(
        outputs=outputs,
        returncode=completed.returncode,
        stdout_log=stdout_log,
        stderr_log=stderr_log,
    )


def _check_resolved(task: Task, inputs: Mapping[str, Path], params: Mapping[str, object]) -> None:
    missing = sorted(set(task.inputs) - set(inputs))
    if missing:
        raise RScriptError(f"task {task.name}: missing input(s): {', '.join(missing)}")
    for key, path in inputs.items():
        if REF.search(str(path)):
            raise RScriptError(f"task {task.name}: input {key} is not resolved: {path}")
        if not Path(path).is_file():
            raise RScriptError(f"task {task.name}: input {key}: file not found: {path}")
    for key, value in params.items():
        if isinstance(value, str) and REF.search(value):
            raise RScriptError(f"task {task.name}: param {key} is not resolved: {value}")


def _script_source(task: Task, base_dir: Path | None) -> str:
    if task.code is not None:
        return task.code
    if task.script is None:
        raise RScriptError(f"task {task.name}: needs one of script or code")
    path = Path(task.script)
    if not path.is_absolute():
        path = (base_dir or Path.cwd()) / path
    try:
        return path.read_text()
    except OSError as exc:
        raise RScriptError(f"task {task.name}: could not read script {path}: {exc}") from None


def _stderr_tail(path: Path) -> str:
    try:
        lines = path.read_text(errors="replace").splitlines()
    except OSError:
        return ""
    tail = lines[-STDERR_TAIL_LINES:]
    return ":\n" + "\n".join(tail) if tail else ""
