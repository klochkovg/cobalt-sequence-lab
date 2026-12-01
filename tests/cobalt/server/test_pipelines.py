"""Tests of the pipeline store: registered definitions in the database and the pipelines dir."""

import hashlib
from pathlib import Path, PurePosixPath

import pytest

from cobalt.server.db import Database
from cobalt.server.pipelines import (
    DEFINITION_FILENAME,
    PipelineExistsError,
    PipelineStore,
    PipelineStoreError,
)
from cobalt.server.users import UserStore

TEST_DATA = Path(__file__).parents[2] / "test_data"
DEFINITION = (TEST_DATA / "pipeline_test_v1.yaml").read_text()
NAME, VERSION = "fold-rna-from-fasta", "0.1.0"


def definition(name=NAME, version=VERSION):
    """A minimal valid definition of pipeline `name` `version`."""
    return (
        "schema_version: 1\n"
        f"pipeline: {{name: '{name}', version: '{version}', description: demo}}\n"
        "inputs: {sequences: {type: fasta}}\n"
        "tasks:\n"
        "  inspect: {type: inspect, inputs: {file: '${inputs.sequences}'}}\n"
    )


@pytest.fixture
def db(tmp_path):
    db = Database(tmp_path / "users.sqlite3")
    yield db
    db.close()


@pytest.fixture
def pipelines_dir(tmp_path):
    return tmp_path / "pipelines"


@pytest.fixture
def store(db, pipelines_dir):
    return PipelineStore(db, pipelines_dir)


def test_add_writes_file_and_row(store, pipelines_dir):
    record = store.add(DEFINITION)
    assert (record.name, record.version) == (NAME, VERSION)
    assert record.description == "Inspect, validate, normalize, then fold each sequence."
    assert record.file_path == PurePosixPath(NAME, VERSION, DEFINITION_FILENAME)
    assert record.sha256 == hashlib.sha256(DEFINITION.encode()).hexdigest()
    assert record.created_by is None
    target = pipelines_dir / NAME / VERSION / DEFINITION_FILENAME
    assert store.path(record) == target
    assert target.read_text() == DEFINITION
    assert store.get(NAME, VERSION) == record
    assert store.definition(record) == DEFINITION
    assert len(store) == 1


def test_list_by_name_and_version(store):
    store.add(definition("b", "1.0"))
    store.add(definition("a", "2.0"))
    store.add(definition("a", "1.0"))
    assert [(r.name, r.version) for r in store.list_pipelines()] == [
        ("a", "1.0"),
        ("a", "2.0"),
        ("b", "1.0"),
    ]


def test_get_missing(store):
    assert store.get(NAME, VERSION) is None


def test_duplicate_refused_and_file_kept(store, pipelines_dir):
    record = store.add(DEFINITION)
    changed = DEFINITION.replace("Inspect, validate", "Changed")
    with pytest.raises(PipelineExistsError, match=f"already exists: {NAME} {VERSION}"):
        store.add(changed)
    assert store.path(record).read_text() == DEFINITION
    assert len(store) == 1


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("tasks: [", "invalid YAML"),
        ("schema_version: 1\n", "pipeline"),
        (definition(name="../evil"), "invalid pipeline name"),
        (definition(name="a/b"), "invalid pipeline name"),
        (definition(name=".hidden"), "invalid pipeline name"),
        (definition(version=".."), "invalid pipeline version"),
        (definition(name="x" * 101), "invalid pipeline name"),
    ],
)
def test_invalid_definition_leaves_nothing(store, pipelines_dir, text, message):
    with pytest.raises(PipelineStoreError, match=message):
        store.add(text)
    assert len(store) == 0
    assert not pipelines_dir.exists()


def test_failed_write_rolls_back(store, pipelines_dir):
    # A file where the pipelines directory should be: the definition can't be written
    pipelines_dir.write_text("not a directory")
    with pytest.raises(OSError):
        store.add(DEFINITION)
    assert len(store) == 0


def test_changed_definition_detected(store):
    record = store.add(DEFINITION)
    store.path(record).write_text(DEFINITION + "# edited\n")
    with pytest.raises(PipelineStoreError, match="changed after it was registered"):
        store.definition(record)


def test_missing_definition_detected(store):
    record = store.add(DEFINITION)
    store.path(record).unlink()
    with pytest.raises(PipelineStoreError, match="could not read definition"):
        store.definition(record)


def test_remove_deletes_file_and_empty_dirs(store, pipelines_dir):
    store.add(definition("a", "1.0"))
    store.add(definition("a", "2.0"))
    store.remove("a", "1.0")
    assert store.get("a", "1.0") is None
    assert not (pipelines_dir / "a" / "1.0").exists()
    assert (pipelines_dir / "a" / "2.0" / DEFINITION_FILENAME).is_file()
    store.remove("a", "2.0")
    assert not (pipelines_dir / "a").exists()
    assert pipelines_dir.is_dir()
    # Registered again after removal
    store.add(definition("a", "1.0"))


def test_remove_missing(store):
    with pytest.raises(PipelineStoreError, match="no such pipeline"):
        store.remove(NAME, VERSION)


def test_created_by_follows_user(db, pipelines_dir):
    users = UserStore(db)
    ada, _ = users.add_user("ada")
    store = PipelineStore(db, pipelines_dir)
    assert store.add(DEFINITION, created_by=ada).created_by == "ada"
    users.rename_user("ada", "Ada")
    assert store.get(NAME, VERSION).created_by == "Ada"
    users.remove_user("Ada")
    assert store.get(NAME, VERSION).created_by is None


def test_in_memory_store():
    store = PipelineStore(Database())
    record = store.add(DEFINITION)
    assert store.path(record) is None
    assert store.definition(record) == DEFINITION
    store.remove(NAME, VERSION)
    assert len(store) == 0


def test_persists_across_reopen(tmp_path, pipelines_dir):
    path = tmp_path / "users.sqlite3"
    db = Database(path)
    PipelineStore(db, pipelines_dir).add(DEFINITION)
    db.close()
    db = Database(path)
    store = PipelineStore(db, pipelines_dir)
    assert store.definition(store.get(NAME, VERSION)) == DEFINITION
    db.close()
