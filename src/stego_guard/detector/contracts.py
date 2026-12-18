"""Public, JSON-serializable single-image detector contract."""

from dataclasses import asdict, dataclass, field
from enum import StrEnum
import json


class AnalysisMode(StrEnum):
    STANDARD = "standard"
    RESEARCH = "research"
    STRICT = "strict"


class Status(StrEnum):
    SUSPICIOUS = "suspicious"
    NOT_DETECTED = "not_detected"
    UNSUPPORTED = "unsupported"
    INSUFFICIENT_DOMAIN_SUPPORT = "insufficient_domain_support"
    ANALYSIS_ERROR = "analysis_error"


MAX_FILE_BYTES = 32 * 1024 * 1024
MAX_PIXELS = 16_000_000


@dataclass(frozen=True)
class InputLimits:
    max_file_bytes: int = MAX_FILE_BYTES
    max_pixels: int = MAX_PIXELS

    def __post_init__(self):
        for value, maximum in ((self.max_file_bytes, MAX_FILE_BYTES), (self.max_pixels, MAX_PIXELS)):
            if type(value) is not int or not 1 <= value <= maximum:
                raise ValueError(f"Input limit must be an integer in [1, {maximum}]")


@dataclass(frozen=True)
class AnalysisResult:
    analysis_mode: AnalysisMode
    status: Status
    support_status: str
    schema_version: str = "1.0"
    support_reason: str | None = None
    technical_compatibility: bool | None = None
    investigated_profile_match: bool | None = None
    confirmed_source: str | None = None
    calibration_support: str | None = None
    file_format: str | None = None
    image_width: int | None = None
    image_height: int | None = None
    image_mode: str | None = None
    detector_branch: str | None = None
    model_id: str | None = None
    model_version: str | None = None
    model_sha256: str | None = None
    feature_version: str | None = None
    feature_count: int | None = None
    fld_vote: float | None = None
    fld_margin: float | None = None
    ranking_score_type: str | None = None
    ranking_score: float | None = None
    decision_score_type: str | None = None
    decision_score: float | None = None
    threshold: float | None = None
    threshold_operator: str | None = None
    threshold_point: str | None = None
    decision: bool | None = None
    decoder_profile: str | None = None
    fit_scope: str | None = None
    limitations: tuple[str, ...] = ()
    elapsed_ms: float = 0.0
    timings_ms: dict[str, float] = field(default_factory=dict)
    error_code: str | None = None
    error_message: str | None = None

    def to_dict(self):
        return asdict(self)

    def to_json(self, *, indent=None):
        return json.dumps(self.to_dict(), allow_nan=False, indent=indent)


class DetectionFailure(Exception):
    """A bounded diagnostic safe to include in a public analysis result."""

    def __init__(self, code: str, message: str, *, unsupported: bool = False):
        super().__init__(message)
        self.code = code
        self.unsupported = unsupported
