"""Epigenetics data structures (CpG islands; methylation data later, see Epigenetics.md)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class CpgIsland:
    """A CpG island within one sequence, in BED-style coordinates."""

    # 0-based start, inclusive
    start: int
    # 0-based end, exclusive
    end: int
    gc_fraction: float
    # Observed/expected CpG ratio of the island
    cpg_oe: float

    @property
    def length(self) -> int:
        """Island length in bases."""
        return self.end - self.start
