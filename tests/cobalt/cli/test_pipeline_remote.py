import json
import logging
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from cobalt.cli import pipeline
from cobalt.cli.client import ServerError
from cobalt.cli.main import main
from cobalt.cli.remote import SERVER_ENV
from cobalt.server.app import build_app

SAMPLE = Path(__file__).parents[2] / "test_data" / "pipeline_test_v1.yaml"
SERVER = "http://lab-a:8000"


@pytest.fixture
def server(monkeypatch):
    """Answer the client's requests with a real app; record (method, path) of each request."""
    monkeypatch.delenv(SERVER_ENV, raising=False)
    client = TestClient(build_app())
    calls = []

    def answer(resp):
        if resp.status_code >= 400:
            raise ServerError(f"server answered {resp.status_code}: {resp.json()['detail']}")
        return resp.json()

    def fake_get_json(server_url, path):
        assert server_url == SERVER
        calls.append(("GET", path))
        return answer(client.get(f"/api{path}"))

    def fake_post_json(server_url, path, body):
        assert server_url == SERVER
        calls.append(("POST", path))
        return answer(client.post(f"/api{path}", json=body))

    monkeypatch.setattr(pipeline, "get_json", fake_get_json)
    monkeypatch.setattr(pipeline, "post_json", fake_post_json)
    return calls


def cobalt(*argv):
    return main(["--server", SERVER, "pipeline", *argv])


def test_list_empty(server, capsys):
    assert cobalt("list") == 0
    assert capsys.readouterr().out == "no pipelines\n"
    assert server == [("GET", "/pipelines")]


def test_add_list_show(server, capsys):
    assert cobalt("add", str(SAMPLE)) == 0
    assert capsys.readouterr().out == "registered fold-rna-from-fasta 0.1.0\n"

    assert cobalt("list") == 0
    header, row = capsys.readouterr().out.splitlines()
    assert header.split() == ["NAME", "VERSION", "CREATED", "BY", "DESCRIPTION"]
    assert row.startswith("fold-rna-from-fasta  0.1.0    ")
    assert row.endswith("UTC  -   Inspect, validate, normalize, then fold each sequence.")

    assert cobalt("show", "fold-rna-from-fasta", "0.1.0") == 0
    assert capsys.readouterr().out == SAMPLE.read_text()
    assert server == [
        ("POST", "/pipelines"),
        ("GET", "/pipelines"),
        ("GET", "/pipelines/fold-rna-from-fasta/0.1.0"),
    ]


def test_json_output(server, capsys):
    assert cobalt("add", str(SAMPLE), "--json") == 0
    added = json.loads(capsys.readouterr().out)
    assert (added["name"], added["version"]) == ("fold-rna-from-fasta", "0.1.0")

    assert cobalt("list", "--json") == 0
    assert json.loads(capsys.readouterr().out) == [added]

    assert cobalt("show", "fold-rna-from-fasta", "0.1.0", "--json") == 0
    assert json.loads(capsys.readouterr().out) == {**added, "definition": SAMPLE.read_text()}


def test_add_twice_conflicts(server, caplog, capsys):
    assert cobalt("add", str(SAMPLE)) == 0
    capsys.readouterr()
    with caplog.at_level(logging.ERROR):
        assert cobalt("add", str(SAMPLE)) == 1
    assert "cobalt pipeline add: server answered 409" in caplog.text
    assert capsys.readouterr().out == ""


def test_add_invalid_definition(server, tmp_path, caplog, capsys):
    bad = tmp_path / "bad.yaml"
    bad.write_text("pipeline: [unclosed\n")
    with caplog.at_level(logging.ERROR):
        assert cobalt("add", str(bad)) == 1
    assert "cobalt pipeline add: server answered 422" in caplog.text
    assert capsys.readouterr().out == ""


def test_add_missing_file(server, tmp_path, caplog):
    with caplog.at_level(logging.ERROR):
        assert cobalt("add", str(tmp_path / "missing.yaml")) == 1
    assert "cobalt pipeline add: could not read" in caplog.text
    assert server == []


def test_show_unknown(server, caplog):
    with caplog.at_level(logging.ERROR):
        assert cobalt("show", "nope", "1.0") == 1
    assert "cobalt pipeline show: server answered 404: pipeline not found: nope 1.0" in caplog.text


def test_show_quotes_path_segments(server, caplog):
    assert cobalt("show", "a/b", "1 0") == 1
    assert server == [("GET", "/pipelines/a%2Fb/1%200")]


@pytest.mark.parametrize("action", ["check", "graph"])
def test_local_actions_do_not_call_server(server, action, capsys):
    assert cobalt(action, str(SAMPLE)) == 0
    assert capsys.readouterr().out
    assert server == []
