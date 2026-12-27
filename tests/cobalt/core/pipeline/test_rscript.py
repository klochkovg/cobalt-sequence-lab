import json
import os
import shutil
from dataclasses import replace
from pathlib import Path

import pytest

from cobalt.core.pipeline import RScriptError, Task, load_pipeline, run_rscript_task
from cobalt.core.pipeline.rscript import (
    build_command,
    docker_memory,
    env_key,
    script_paths,
    task_environment,
)

TEST_DATA = Path(__file__).parents[3] / "test_data"
RSCRIPT_SAMPLE = TEST_DATA / "pipeline_rscript_v1.yaml"
STATS_CSV = "id,length,gc_fraction\na,100,0.5\nb,300,0.25\nc,50,1.0\n"


def rtask(**changes) -> Task:
    values: dict = {
        "name": "r",
        "type": "rscript",
        "inputs": {"stats": "${tasks.s.outputs.table}"},
        "code": "cat('hi')\n",
        "outputs": {"summary": "out/summary.csv"},
    }
    values.update(changes)
    return Task(**values)


@pytest.fixture
def stats_file(tmp_path):
    path = tmp_path / "stats.csv"
    path.write_text(STATS_CSV)
    return path


def fake_rscript(tmp_path: Path, body: str) -> str:
    """An executable stand-in for Rscript; it gets `--vanilla script.R task.json` as $1..$3."""
    path = tmp_path / "fake-rscript"
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(0o755)
    return str(path)


def test_env_key():
    assert env_key("min_length") == "MIN_LENGTH"
    assert env_key("gc-fraction.v2") == "GC_FRACTION_V2"


@pytest.mark.parametrize(
    ("value", "expected"),
    [("4GB", "4g"), ("512MB", "512m"), ("2 gib", "2g"), ("1.5G", "1.5g"), (1024, "1024")],
)
def test_docker_memory(value, expected):
    assert docker_memory(value) == expected


def test_local_paths_and_environment(tmp_path, stats_file):
    task = rtask()
    paths = script_paths(task, {"stats": stats_file}, tmp_path)
    env = task_environment(paths, {"min_length": 100, "label": "x", "flag": True})

    assert paths.script == str(tmp_path / "script.R")
    assert env == {
        "COBALT_TASK_JSON": str(tmp_path / "task.json"),
        "COBALT_WORKDIR": str(tmp_path),
        "COBALT_INPUT_STATS": str(stats_file),
        "COBALT_PARAM_MIN_LENGTH": "100",
        "COBALT_PARAM_LABEL": "x",
        "COBALT_PARAM_FLAG": "true",
        "COBALT_OUTPUT_SUMMARY": str(tmp_path / "out" / "summary.csv"),
    }


def test_local_command(tmp_path, stats_file):
    task = rtask()
    paths = script_paths(task, {"stats": stats_file}, tmp_path)

    command = build_command(task, paths, {}, tmp_path, {"stats": stats_file}, rscript="R1")

    assert command == ["R1", "--vanilla", paths.script, paths.task_json]


def test_docker_command(tmp_path, stats_file):
    task = rtask(container="r-base:4.4.1", resources={"cpus": 2, "memory": "4GB"})
    inputs = {"stats": stats_file}
    paths = script_paths(task, inputs, tmp_path)
    env = task_environment(paths, {})

    command = build_command(task, paths, env, tmp_path, inputs, docker="dk", user="1:2")

    assert paths.inputs == {"stats": "/cobalt/inputs/stats/stats.csv"}
    assert paths.outputs == {"summary": "/cobalt/work/out/summary.csv"}
    assert command[:7] == ["dk", "run", "--rm", "--user", "1:2", "-w", "/cobalt/work"]
    joined = " ".join(command)
    assert f"-v {tmp_path.resolve()}:/cobalt/work" in joined
    assert f"-v {stats_file.resolve()}:/cobalt/inputs/stats/stats.csv:ro" in joined
    assert "-e COBALT_INPUT_STATS=/cobalt/inputs/stats/stats.csv" in joined
    assert "--cpus 2 --memory 4g" in joined
    assert command[-5:] == [
        "r-base:4.4.1",
        "Rscript",
        "--vanilla",
        "/cobalt/work/script.R",
        "/cobalt/work/task.json",
    ]


def test_docker_command_default_user(tmp_path, stats_file):
    task = rtask(container="r-base")
    paths = script_paths(task, {"stats": stats_file}, tmp_path)

    command = build_command(task, paths, {}, tmp_path, {"stats": stats_file})

    assert command[command.index("--user") + 1] == f"{os.getuid()}:{os.getgid()}"


def test_run_writes_task_files_and_returns_outputs(tmp_path, stats_file):
    work = tmp_path / "work"
    rscript = fake_rscript(
        tmp_path, 'echo "args: $*"; echo warn >&2; echo done > "$COBALT_OUTPUT_SUMMARY"'
    )

    result = run_rscript_task(
        rtask(), {"stats": stats_file}, {"min_length": 100}, work, rscript=rscript
    )

    assert result.returncode == 0
    assert result.outputs == {"summary": work.resolve() / "out" / "summary.csv"}
    assert result.outputs["summary"].read_text() == "done\n"
    assert (work / "script.R").read_text() == "cat('hi')\n"
    document = json.loads((work / "task.json").read_text())
    assert document == {
        "task": "r",
        "inputs": {"stats": str(stats_file.resolve())},
        "params": {"min_length": 100},
        "outputs": {"summary": str(work.resolve() / "out" / "summary.csv")},
        "workdir": str(work.resolve()),
    }
    assert result.stdout_log.read_text().startswith(f"args: --vanilla {work.resolve()}/script.R")
    assert result.stderr_log.read_text() == "warn\n"


def test_run_reads_script_relative_to_base_dir(tmp_path, stats_file):
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "s.R").write_text("# from file\n")
    rscript = fake_rscript(tmp_path, 'touch "$COBALT_OUTPUT_SUMMARY"')

    run_rscript_task(
        rtask(code=None, script="scripts/s.R"),
        {"stats": stats_file},
        {},
        tmp_path / "work",
        base_dir=tmp_path,
        rscript=rscript,
    )

    assert (tmp_path / "work" / "script.R").read_text() == "# from file\n"


def test_run_failure_quotes_stderr(tmp_path, stats_file):
    rscript = fake_rscript(tmp_path, "echo 'Error in library(DSS): no package' >&2; exit 3")

    with pytest.raises(RScriptError, match=r"exit status 3:\nError in library\(DSS\)"):
        run_rscript_task(rtask(), {"stats": stats_file}, {}, tmp_path / "w", rscript=rscript)


def test_run_missing_output(tmp_path, stats_file):
    rscript = fake_rscript(tmp_path, "true")

    with pytest.raises(RScriptError, match=r"did not write declared output\(s\): summary"):
        run_rscript_task(rtask(), {"stats": stats_file}, {}, tmp_path / "w", rscript=rscript)


def test_run_timeout(tmp_path, stats_file):
    rscript = fake_rscript(tmp_path, "sleep 5")

    with pytest.raises(RScriptError, match="timed out after 0.2 s"):
        run_rscript_task(
            rtask(), {"stats": stats_file}, {}, tmp_path / "w", rscript=rscript, timeout=0.2
        )


def test_run_command_not_found(tmp_path, stats_file):
    with pytest.raises(RScriptError, match="command not found: /nonexistent/Rscript"):
        run_rscript_task(
            rtask(), {"stats": stats_file}, {}, tmp_path / "w", rscript="/nonexistent/Rscript"
        )


@pytest.mark.parametrize(
    ("inputs", "params", "message"),
    [
        ({}, {}, "missing input(s): stats"),
        ({"stats": Path("missing.csv")}, {}, "input stats: file not found"),
        ({"stats": Path("${tasks.s.outputs.table}")}, {}, "input stats is not resolved"),
        (None, {"n": "${params.n}"}, "param n is not resolved"),
    ],
)
def test_run_rejects_bad_inputs(tmp_path, stats_file, inputs, params, message):
    inputs = {"stats": stats_file} if inputs is None else inputs

    with pytest.raises(RScriptError, match=message.replace("(", r"\(").replace(")", r"\)")):
        run_rscript_task(rtask(), inputs, params, tmp_path / "w", rscript="unused")


def test_run_rejects_other_task_types(tmp_path):
    with pytest.raises(RScriptError, match="not an 'rscript' task"):
        run_rscript_task(Task(name="a", type="inspect"), {}, {}, tmp_path)


def test_run_missing_script_file(tmp_path, stats_file):
    with pytest.raises(RScriptError, match="could not read script"):
        run_rscript_task(
            rtask(code=None, script="nope.R"),
            {"stats": stats_file},
            {},
            tmp_path,
            base_dir=tmp_path,
        )


def run_sample(tmp_path: Path, stats_file: Path, **task_changes) -> Path:
    """Run the sample pipeline's R summary task on `stats_file`; return its summary file."""
    task = load_pipeline(RSCRIPT_SAMPLE).tasks["summary"]
    task = replace(task, **task_changes)
    result = run_rscript_task(
        task, {"stats": stats_file}, {"min_length": 100}, tmp_path / "work", base_dir=TEST_DATA
    )
    return result.outputs["summary"]


@pytest.mark.skipif(shutil.which("Rscript") is None, reason="Rscript is not installed")
def test_real_rscript(tmp_path, stats_file):
    summary = run_sample(tmp_path, stats_file)

    lines = summary.read_text().splitlines()
    assert lines[0] == '"records","mean_length","mean_gc_fraction"'
    assert lines[1] == "2,200,0.375"


@pytest.mark.skipif(
    os.environ.get("COBALT_TEST_DOCKER") != "1", reason="set COBALT_TEST_DOCKER=1 (pulls r-base)"
)
def test_real_rscript_in_docker(tmp_path, stats_file):
    summary = run_sample(tmp_path, stats_file, container="r-base:4.4.1", resources={"cpus": 1})

    assert summary.read_text().splitlines()[1] == "2,200,0.375"
