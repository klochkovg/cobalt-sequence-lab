"""CpG analysis from sequence alone: the first step toward epigenetics (see Epigenetics.md)."""

from __future__ import annotations

from cobalt.core.model.epigenetics import CpgIsland

# CpG island thresholds of Gardiner-Garden & Frommer (1987). The stricter Takai & Jones (2002)
# criteria are length >= 500, GC >= 0.55, O/E >= 0.65.
ISLAND_MIN_LENGTH = 200
ISLAND_MIN_GC = 0.5
ISLAND_MIN_OE = 0.6

UNAMBIGUOUS_BASES = frozenset("ACGTU")


def count_cpg(seq: str) -> int:
    """Return the number of CpG dinucleotides (C followed by G) in `seq`, case-insensitive.

    "CG" cannot overlap itself, so a plain substring count is exact.
    """
    return seq.upper().count("CG")


def cpg_observed_expected(seq: str) -> float | None:
    """Return the observed/expected CpG ratio of `seq` (Gardiner-Garden & Frommer).

    O/E = CpG * N / (C * G), where N counts only unambiguous bases (A, C, G, T, U), so runs of
    N or other ambiguity codes don't lower the ratio. None when there is no C or no G.
    """
    upper = seq.upper()
    c = upper.count("C")
    g = upper.count("G")
    if c == 0 or g == 0:
        return None
    n = sum(1 for base in upper if base in UNAMBIGUOUS_BASES)
    return upper.count("CG") * n / (c * g)


def find_cpg_islands(
    seq: str,
    min_length: int = ISLAND_MIN_LENGTH,
    min_gc: float = ISLAND_MIN_GC,
    min_oe: float = ISLAND_MIN_OE,
    window: int = ISLAND_MIN_LENGTH,
) -> list[CpgIsland]:
    """Find CpG islands with a sliding window, merging overlapping windows that pass.

    Stub implementation.
    """
    raise NotImplementedError("find_cpg_islands is not implemented yet")


def bisulfite_convert(seq: str, methylated_cpg: bool = False) -> str:
    """Return the in-silico bisulfite conversion of `seq` (unmethylated C -> T).

    With `methylated_cpg`, C in a CpG context is kept (assumed methylated).

    Stub implementation.
    """
    raise NotImplementedError("bisulfite_convert is not implemented yet")
