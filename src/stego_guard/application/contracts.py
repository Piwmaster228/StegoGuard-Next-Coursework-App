"""Application records. Source context stays outside the detector."""

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from uuid import UUID, uuid4

from stego_guard.detector import AnalysisMode, AnalysisResult


class SourceKind(StrEnum):
    LOCAL = "local_file"
    BATCH = "batch_file"
    CAPTURE = "network_capture"


@dataclass(frozen=True)
class SourceContext:
    kind: SourceKind = SourceKind.LOCAL
    batch_id: str | None = None
    capture_id: str | None = None
    flow_id: str | None = None
    protocol: str | None = None
    transferred_at: datetime | None = None


@dataclass(frozen=True)
class FileStamp:
    size: int
    modified_ns: int
    changed_ns: int
    device: int
    inode: int

    @classmethod
    def from_stat(cls, info):
        return cls(info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_dev, info.st_ino)


@dataclass(frozen=True)
class AnalysisJob:
    path: Path
    mode: AnalysisMode
    stamp: FileStamp | None
    source: SourceContext = field(default_factory=SourceContext)
    id: UUID = field(default_factory=uuid4)


@dataclass(frozen=True)
class CompletedAnalysis:
    job: AnalysisJob
    result: AnalysisResult
    completed_at: datetime


@dataclass(frozen=True)
class PreviewRequest:
    path: Path
    id: UUID = field(default_factory=uuid4)
