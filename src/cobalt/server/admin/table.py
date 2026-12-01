"""Plain-text tables of `cobalt-admin` listings."""

from __future__ import annotations

from collections.abc import Sequence


def format_table(rows: Sequence[Sequence[str]]) -> str:
    """Return `rows` as columns two spaces apart; the last column isn't padded."""
    widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]) - 1)]
    return "\n".join(
        "  ".join(f"{cell:<{width}}" for cell, width in zip(row[:-1], widths, strict=True))
        + f"  {row[-1]}"
        for row in rows
    )
