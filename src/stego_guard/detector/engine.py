"""Reusable CPU-only image analysis entry point."""

from math import isfinite
from pathlib import Path
from threading import RLock
from time import perf_counter

import numpy as np

from .artifact_loader import load_bundle, verify_runtime
from .contracts import AnalysisMode, AnalysisResult, DetectionFailure, InputLimits, Status
from .decision import apply_policy
from .features import spatial_vector
from .inspection import inspect, snapshot
from .jpeg_worker import JpegWorker, WORKER_TIMEOUT_SECONDS, validate_timeout
from .registry import DEFAULT_ARTIFACTS, read_registry


def _spatial(data):
    blocks, vector = spatial_vector(data)
    return blocks, vector, None


class Detector:
    """Cache validated numerical models and one native JPEG worker per instance."""

    def __init__(self, artifact_dir=None, *, limits: InputLimits | None = None,
                 jpeg_timeout_seconds: float = WORKER_TIMEOUT_SECONDS):
        self._artifact_dir = Path(artifact_dir) if artifact_dir is not None else DEFAULT_ARTIFACTS
        self._limits = limits if limits is not None else InputLimits()
        self._jpeg_timeout = validate_timeout(jpeg_timeout_seconds)
        self._registry = read_registry()
        self._models = {}
        self._worker = None
        self._closed = False
        self._lock = RLock()
        self._extractors = {"spatial": _spatial, "jpeg": self._jpeg}

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        with self._lock:
            self._closed = True
            if self._worker is not None:
                self._worker.close()
                self._worker = None
            self._models.clear()

    def _bundle(self, branch):
        if branch not in self._models:
            bundle = load_bundle(self._artifact_dir, self._registry, branch)
            verify_runtime(bundle.metadata["runtime"])
            self._models[branch] = bundle
        return self._models[branch]

    def _jpeg(self, data):
        if self._worker is None:
            self._worker = JpegWorker(self._jpeg_timeout)
        return self._worker.vector(data)

    def _extract(self, branch, bundle, data):
        blocks, vector, header = self._extractors[branch](data)
        if (blocks != [tuple(block) for block in bundle.schema["ordered_blocks"]]
                or vector.dtype != np.dtype("float32")
                or vector.shape != (bundle.model.metadata["input_width"],) or not np.isfinite(vector).all()):
            raise DetectionFailure("feature_schema_mismatch", "Extracted features differ from the frozen schema.")
        return vector, header

    def analyze(self, image_path, mode: AnalysisMode | str = AnalysisMode.STANDARD) -> AnalysisResult:
        mode = AnalysisMode(mode)
        start = perf_counter()
        with self._lock:
            return self._analyze(Path(image_path), mode, start)

    def _analyze(self, path, mode, start):
        details, timings = {}, {}
        last = start

        def finish_step(name):
            nonlocal last
            now = perf_counter()
            timings[name] = (now - last) * 1000
            last = now

        step = "inspection"
        try:
            if self._closed:
                raise DetectionFailure("detector_closed", "This detector instance has been closed.")
            data = snapshot(path, self._limits)
            detected = inspect(data, self._limits, details)
            finish_step(step)
            branch = self._registry["formats"][detected]
            details["detector_branch"] = branch
            details["technical_compatibility"] = True
            step = "model_load"
            bundle = self._bundle(branch)
            meta = bundle.metadata
            details.update(
                model_id=meta["model_id"], model_version=bundle.model.metadata["version"],
                model_sha256=meta["model_sha256"], decoder_profile=meta["decoder_profile"],
                feature_version=meta["feature_version"], feature_count=len(bundle.model.feature_columns),
                fit_scope=meta["fit_scope"], limitations=tuple(meta["limitations"]),
            )
            finish_step(step)
            step = "feature_extraction"
            vector, header = self._extract(branch, bundle, data)
            profile_match = header is None or header in meta["applicable_headers"]
            finish_step(step)
            step = "classification"
            if branch == "jpeg":
                vector = vector.astype(np.float64)
            scores = {name: float(score[0]) for name, score in bundle.model.scores(vector[None]).items()}
            if not all(map(isfinite, scores.values())):
                raise DetectionFailure("nonfinite_score", "The detector returned a non-finite score.")
            details.update(**scores, ranking_score_type="fld_vote", ranking_score=scores["fld_vote"])
            finish_step(step)
            step = "result"
            details.update(apply_policy(mode, bundle, scores, profile_match))
        except DetectionFailure as exc:
            if exc.unsupported:
                details["technical_compatibility"] = False
            details.update(
                status=Status.UNSUPPORTED if exc.unsupported else Status.ANALYSIS_ERROR,
                support_status="technically_unsupported" if exc.unsupported else "analysis_failed",
                support_reason=exc.code, error_code=exc.code, error_message=str(exc),
            )
        except (OSError, ValueError, ImportError, RuntimeError, SyntaxError, EOFError, IndexError, MemoryError):
            code = f"{step}_error"
            details.update(status=Status.ANALYSIS_ERROR, support_status="analysis_failed", support_reason=code,
                           error_code=code, error_message=f"Analysis failed during {step.replace('_', ' ')}.")
        finish_step(step)
        return AnalysisResult(analysis_mode=mode, **details, elapsed_ms=(perf_counter() - start) * 1000,
                              timings_ms=timings)
