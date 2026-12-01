"""Tests of `cobalt-admin pipelines ...`."""

from pathlib import Path

from cobalt.server.admin.main import main

TEST_DATA = Path(__file__).parents[3] / "test_data"
PIPELINE_FILE = TEST_DATA / "pipeline_test_v1.yaml"
STORED = Path(".cobalt-server/pipelines/fold-rna-from-fasta/0.1.0/pipeline.yaml")


def pipelines_main(*args):
    return main(["pipelines", *args])


def test_add_list_show_remove(capsys):
    assert pipelines_main("add", str(PIPELINE_FILE)) == 0
    assert capsys.readouterr().out.strip() == f"fold-rna-from-fasta 0.1.0: {STORED.absolute()}"
    assert STORED.read_text() == PIPELINE_FILE.read_text()

    assert pipelines_main("list") == 0
    rows = [line.split(maxsplit=4) for line in capsys.readouterr().out.splitlines()]
    assert rows[0] == ["NAME", "VERSION", "CREATED", "BY", "DESCRIPTION"]
    assert rows[1][:2] == ["fold-rna-from-fasta", "0.1.0"]
    assert rows[1][3:] == ["-", "Inspect, validate, normalize, then fold each sequence."]

    assert pipelines_main("show", "fold-rna-from-fasta", "0.1.0") == 0
    assert capsys.readouterr().out == PIPELINE_FILE.read_text()

    assert pipelines_main("remove", "fold-rna-from-fasta", "0.1.0") == 0
    assert not STORED.exists()
    assert pipelines_main("list") == 0
    assert capsys.readouterr().out.splitlines()[1:] == []


def test_add_twice_fails(caplog):
    assert pipelines_main("add", str(PIPELINE_FILE)) == 0
    assert pipelines_main("add", str(PIPELINE_FILE)) == 1
    assert "pipeline already exists: fold-rna-from-fasta 0.1.0" in caplog.text


def test_add_invalid_file(tmp_path, caplog):
    bad = tmp_path / "bad.yaml"
    bad.write_text("schema_version: 9\n")
    assert pipelines_main("add", str(bad)) == 1
    assert f"{bad}: schema_version" in caplog.text


def test_add_missing_file(tmp_path, caplog):
    assert pipelines_main("add", str(tmp_path / "nope.yaml")) == 1
    assert "could not read" in caplog.text


def test_show_and_remove_unknown(caplog):
    assert pipelines_main("show", "nope", "1") == 1
    assert pipelines_main("remove", "nope", "1") == 1
    assert caplog.text.count("no such pipeline: nope 1") == 2
