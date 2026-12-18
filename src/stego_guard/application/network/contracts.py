"""Capture, object and extraction records kept outside the detector."""

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID, uuid4

from ..contracts import FileStamp


@dataclass(frozen=True)
class Limits:
    capture_bytes: int = 512 * 2**20
    object_bytes: int = 32 * 2**20
    workspace_bytes: int = 128 * 2**20
    tcp_bytes: int = 64 * 2**20
    stdout_bytes: int = 1280 * 2**20
    frames: int = 500_000
    flows: int = 25_000
    segments: int = 150_000
    images: int = 1000
    responses: int = 4000
    seconds: float = 120


PROTOCOLS = ("PCAP", "PCAPNG", "TCP", "HTTP/1.0", "HTTP/1.1")


class CaptureError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class ObjectState(StrEnum):
    COMPLETE = "complete"
    INCOMPLETE = "incomplete"
    UNCONFIRMED = "unconfirmed"
    REJECTED = "rejected"
    NON_IMAGE = "non_image"


@dataclass(frozen=True)
class Endpoint:
    ip: str
    port: int


@dataclass(frozen=True)
class Packet:
    number: int
    timestamp: datetime | None
    stream: int
    sender: Endpoint
    receiver: Endpoint
    sequence: int
    syn: bool
    ack: bool
    data: bytes = field(repr=False)
    declared_length: int


@dataclass(frozen=True)
class CaptureRequest:
    path: Path
    id: UUID = field(default_factory=uuid4)


@dataclass
class CaptureInfo:
    name: str
    size: int | None = None
    format: str | None = None
    sha256: str | None = None
    packets: int | None = None
    first_time: datetime | None = None
    last_time: datetime | None = None
    truncated_frames: int = 0
    unparsed_tcp_frames: int = 0
    tls_streams: int = 0
    unsupported_streams: int = 0


@dataclass(frozen=True)
class ExtractedObject:
    id: str
    name: str
    state: ObjectState
    candidate: bool
    protocol: str
    stream: int | None
    sender: Endpoint | None
    receiver: Endpoint | None
    first_frame: int | None
    last_frame: int | None
    frame_time: datetime | None
    mime: str | None
    size: int | None
    format: str | None = None
    width: int | None = None
    height: int | None = None
    sha256: str | None = None
    reason: str | None = None
    path: Path | None = field(default=None, repr=False)
    stamp: FileStamp | None = field(default=None, repr=False)


@dataclass
class CaptureResult:
    info: CaptureInfo
    limits: Limits
    version: str | None = None
    objects: tuple[ExtractedObject, ...] = ()
    timings_ms: dict[str, float] = field(default_factory=dict)
    error_code: str | None = None
    error: str | None = None
    workspace: TemporaryDirectory | None = field(default=None, repr=False)

    def close(self):
        if self.workspace is not None:
            self.workspace.cleanup()
            self.workspace = None
