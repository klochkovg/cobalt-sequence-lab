import pytest

from cobalt.core.analysis.cpg import (
    bisulfite_convert,
    count_cpg,
    cpg_observed_expected,
    find_cpg_islands,
)
from cobalt.core.model.epigenetics import CpgIsland


@pytest.mark.parametrize(
    ("seq", "expected"),
    [("", 0), ("AATT", 0), ("GC", 0), ("CG", 1), ("CGCG", 2), ("acgTcg", 2), ("CCGG", 1)],
)
def test_count_cpg(seq, expected):
    assert count_cpg(seq) == expected


@pytest.mark.parametrize(
    ("seq", "expected"),
    [
        # 2 CpG * 4 bases / (2 C * 2 G)
        ("CGCG", 2.0),
        ("cgcg", 2.0),
        # 1 CpG * 4 / (2 * 2)
        ("CGGC", 1.0),
        ("GGCC", 0.0),
        # Ns are not counted as bases: same as CGCG
        ("CGCGNNNN", 2.0),
        # RNA: 1 CpG * 4 / (1 * 1)
        ("ACGU", 4.0),
    ],
)
def test_cpg_observed_expected(seq, expected):
    assert cpg_observed_expected(seq) == pytest.approx(expected)


@pytest.mark.parametrize("seq", ["", "AATT", "CCAA", "GGTT", "NNNN"])
def test_cpg_observed_expected_undefined_without_c_or_g(seq):
    assert cpg_observed_expected(seq) is None


def test_stubs_not_implemented():
    with pytest.raises(NotImplementedError):
        find_cpg_islands("CG" * 200)
    with pytest.raises(NotImplementedError):
        bisulfite_convert("ACGT")


def test_cpg_island_length():
    assert CpgIsland(start=10, end=210, gc_fraction=0.6, cpg_oe=0.7).length == 200
