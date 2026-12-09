"""Core record model objects."""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass, field
from typing import Any

from cobalt.core.model.qc import RecordWarning, WarningKind


@dataclass(slots=True)
class SequenceRecord:
    """Simple sequence record container."""

    id: str
    description: str
    length: int
    # None, like the computed fields below, for a record with a length but no sequence content
    sequence: str | None
    gc_fraction: float | None
    ambiguity_fraction: float | None
    invalid_char_count: int | None
    alphabetic_class: str
    source_format: str
    type: str
    feature_count: int = 0
    organism: str | None = None
    molecule_type: str | None = None
    topology: str | None = None
    # Phred+33 (Sanger FASTQ) encoded per-base qualities; None for formats without qualities
    quality: str | None = None
    mean_quality: float | None = None
    min_quality: int | None = None
    # Share of bases with Phred quality of 30 or more
    q30_fraction: float | None = None
    # Path of the input file the record was read from; None for direct input
    source_file: str | None = None
    # CpG dinucleotide count and observed/expected CpG ratio; None for non-nucleotide records
    cpg_count: int | None = None
    cpg_oe: float | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SequenceRecord:
        """Build a record from a per-record dict as produced by processor.process_records."""
        return cls(
            id=data["id"],
            description=data["description"],
            length=int(data["length"]),
            sequence=None if data["sequence"] is None else str(data["sequence"]),
            gc_fraction=None if data["gc_fraction"] is None else float(data["gc_fraction"]),
            ambiguity_fraction=(
                None if data["ambiguity_fraction"] is None else float(data["ambiguity_fraction"])
            ),
            invalid_char_count=(
                None if data["invalid_char_count"] is None else int(data["invalid_char_count"])
            ),
            alphabetic_class=data["alphabetic_class"],
            source_format=data["source_format"],
            type=data["type"],
            feature_count=int(data.get("feature_count", 0)),
            organism=data.get("organism"),
            molecule_type=data.get("molecule_type"),
            topology=data.get("topology"),
            quality=data.get("quality"),
            mean_quality=(
                None if data.get("mean_quality") is None else float(data["mean_quality"])
            ),
            min_quality=None if data.get("min_quality") is None else int(data["min_quality"]),
            q30_fraction=(
                None if data.get("q30_fraction") is None else float(data["q30_fraction"])
            ),
            source_file=data.get("source_file"),
            cpg_count=None if data.get("cpg_count") is None else int(data["cpg_count"]),
            cpg_oe=None if data.get("cpg_oe") is None else float(data["cpg_oe"]),
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the record as a plain dict."""
        return asdict(self)


@dataclass(slots=True)
class AnalysisResult:
    """Simple result of multisequence file analysis"""

    warnings: list[RecordWarning]
    records_num: int
    min: int
    max: int
    mean: float
    type: str
    records: list[SequenceRecord] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AnalysisResult:
        """Build a result from the dict returned by processor.process_records."""
        return cls(
            warnings=[RecordWarning.from_dict(w) for w in data["warnings"]],
            records_num=int(data["records_num"]),
            min=int(data["min"]),
            max=int(data["max"]),
            mean=float(data["mean"]),
            type=data["type"],
            records=[SequenceRecord.from_dict(r) for r in data.get("records", [])],
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the result as a plain dict, with records converted to dicts too."""
        return asdict(self)

    def type_counts(self) -> dict[str, int]:
        """Number of records per molecule type, most common first."""
        return dict(Counter(record.type for record in self.records).most_common())

    def warning_counts(self) -> dict[WarningKind, int]:
        """Number of warnings per kind; every kind is present, zero if not found."""
        counts = Counter(warning.kind for warning in self.warnings)
        return {kind: counts[kind] for kind in WarningKind}


def validate_record(record: SequenceRecord) -> list[str]:
    """Validate record fields and return a list of issues.

    Stub implementation.
    """
    raise NotImplementedError("validate_record is not implemented yet")
