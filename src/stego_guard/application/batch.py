"""Batch input, execution records and derived totals."""

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
import os
from pathlib import Path
from uuid import UUID, uuid4

from stego_guard.detector import AnalysisMode, Status

from .contracts import AnalysisJob, CompletedAnalysis, FileStamp, SourceContext, SourceKind


MAX_BATCH_ITEMS = 1000


def path_key(path):
    return os.path.normcase(os.path.abspath(path))


@dataclass(frozen=True)
class BatchItem:
    path: Path
    stamp: FileStamp | None
    relative_path: Path | None = None
    source: SourceContext | None = None


@dataclass(frozen=True)
class BatchJob:
    items: tuple[BatchItem, ...]
    mode: AnalysisMode
    source: SourceContext = field(default_factory=lambda: SourceContext(SourceKind.BATCH))
    id: UUID = field(default_factory=uuid4)

    def __post_init__(self):
        object.__setattr__(self, "items", tuple(self.items))
        object.__setattr__(self, "mode", AnalysisMode(self.mode))
        if not 1 <= len(self.items) <= MAX_BATCH_ITEMS:
            raise ValueError(f"Допустимо от 1 до {MAX_BATCH_ITEMS} файлов.")
        if self.mode == AnalysisMode.STRICT:
            raise ValueError("Рабочая точка Strict недоступна.")
        if len({path_key(item.path) for item in self.items}) != len(self.items):
            raise ValueError("В составе пакета есть повторяющиеся пути.")

    def analysis_job(self, item):
        source = item.source or self.source
        if source.kind == SourceKind.BATCH and source.batch_id is None:
            source = SourceContext(SourceKind.BATCH, batch_id=str(self.id))
        return AnalysisJob(item.path, self.mode, item.stamp, source=source)


class BatchState(StrEnum):
    WAITING = "waiting"
    RUNNING = "running"
    COMPLETED = "completed"
    STOPPED = "stopped"
    FAILED = "failed"


@dataclass(frozen=True)
class BatchFile:
    index: int
    record: CompletedAnalysis | None = None


@dataclass(frozen=True)
class BatchResult:
    job: BatchJob
    state: BatchState
    records: tuple[CompletedAnalysis, ...]
    started_at: datetime
    completed_at: datetime
    elapsed_ms: float
    error: str | None = None

    @property
    def totals(self):
        return totals(len(self.job.items), self.records)


def totals(size, records):
    counts = Counter(record.result.status for record in records)
    binary = sum(record.result.decision is not None for record in records)
    scored = sum(record.result.ranking_score is not None for record in records)
    return {
        "total": size,
        "completed": len(records),
        "statuses": {status.value: counts[status] for status in Status},
        "remaining": size - len(records),
        "binary_decisions": binary,
        "scored": scored,
        "binary_coverage": binary / size if size else None,
        "score_coverage": scored / size if size else None,
        "processing_ms": sum(record.result.elapsed_ms for record in records),
    }
