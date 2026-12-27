from pathlib import Path

from cobalt.core.pipeline import load_pipeline, parse_pipeline
from cobalt.core.pipeline.render import format_graph, format_structure

SAMPLE = Path(__file__).parents[3] / "test_data" / "pipeline_test_v1.yaml"


def test_format_structure():
    text = format_structure(load_pipeline(SAMPLE))

    assert text.startswith("pipeline: fold-rna-from-fasta 0.1.0 (schema v1)")
    assert "  min_length: int = 20" in text
    assert "  sequences: fasta" in text
    assert "    resources: cpus=2, memory=4GB" in text
    assert "    depends on: normalize" in text
    assert "  structures: ${tasks.fold.outputs.structures}" in text
    tasks = [line.split()[0] for line in text.splitlines() if line.endswith("]")]
    assert tasks.index("validate") < tasks.index("normalize") < tasks.index("fold")


def test_format_graph():
    lines = format_graph(load_pipeline(SAMPLE)).splitlines()

    assert lines == ["validate -> normalize", "normalize -> fold", "inspect"]


def test_format_structure_rscript():
    text = format_structure(load_pipeline(SAMPLE.with_name("pipeline_rscript_v1.yaml")))

    assert "  summary [rscript]" in text
    assert "    script: rscript/summarize.R" in text
    assert "    outputs: summary=summary.csv" in text


def test_format_structure_inline_code():
    data = {
        "schema_version": 1,
        "pipeline": {"name": "p", "version": "1"},
        "tasks": {"r": {"type": "rscript", "code": "x <- 1\ny <- 2\n"}},
    }

    assert "    code: 2 lines" in format_structure(parse_pipeline(data))
