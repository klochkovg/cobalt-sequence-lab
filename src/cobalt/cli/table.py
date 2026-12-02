"""Plain-text tables for command output."""

from __future__ import annotations

from collections.abc import Sequence


def format_table(rows: Sequence[Sequence[str]]) -> str:
    """Align `rows` (the header first) in columns two spaces apart; the last column isn't padded."""
    if not rows:
        return ""
    columns = len(rows[0])
    widths = [max(len(row[col]) for row in rows) for col in range(columns - 1)]
    return "\n".join(
        "  ".join([*(cell.ljust(width) for cell, width in zip(row, widths, strict=False)), row[-1]])
        for row in rows
    )
