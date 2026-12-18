"""Validate the exact deployment bytes and load frozen numerical FLD state."""

from dataclasses import dataclass
import hashlib
from importlib.metadata import version
from io import BytesIO
import json
from math import isfinite
import platform
from zipfile import BadZipFile

import numpy as np

from .contracts import AnalysisMode, DetectionFailure
from .registry import SCHEMA_VERSION
from ..training.jpeg_pilot_model import JpegFldModel
from ..training.spatial_pilot_model import FldNumericModel


@dataclass(frozen=True)
class Bundle:
    model: FldNumericModel
    metadata: dict
    thresholds: dict
    schema: dict


def verified_bytes(root, relative, stamp):
    root = root.resolve()
    path = (root / relative).resolve()
    if not path.is_relative_to(root):
        raise DetectionFailure("artifact_invalid", "Detector artifact path escapes the bundle.")
    try:
        with path.open("rb") as stream:
            data = stream.read(stamp["bytes"] + 1)
    except FileNotFoundError as exc:
        raise DetectionFailure("artifact_missing", f"Missing detector artifact {relative}.") from exc
    except OSError as exc:
        raise DetectionFailure("artifact_read_error", f"Cannot read detector artifact {relative}.") from exc
    if len(data) != stamp["bytes"] or hashlib.sha256(data).hexdigest() != stamp["sha256"]:
        raise DetectionFailure("artifact_integrity", f"Integrity check failed for detector artifact {relative}.")
    return data


def json_document(data):
    value = json.loads(data)
    if value["schema_version"] != SCHEMA_VERSION:
        raise ValueError("Incompatible artifact schema version")
    return value


def verify_runtime(profile):
    try:
        if (platform.python_version_tuple()[:2] != tuple(profile["python_minor"].split("."))
                or any(version(key) != value for key, value in profile["packages"].items())):
            raise ValueError("Runtime version mismatch")
        # Also check the native Rust extension, which the fallback extractor can otherwise bypass.
        import sealwatch as sw
        if sw.tools.rust_module("srm") is None:
            raise ValueError("Rust extension unavailable")
    except (ImportError, OSError, ValueError) as exc:
        raise DetectionFailure("runtime_profile_mismatch", "The pinned CPU inference environment is required.") from exc


def validate_feature_schema(schema, width):
    blocks = schema["ordered_blocks"]
    if (not blocks or len({name for name, _ in blocks}) != len(blocks)
            or any(not isinstance(name, str) or type(size) is not int or size < 1 for name, size in blocks)
            or sum(size for _, size in blocks) != width):
        raise ValueError("Invalid feature block order")
    end = 0
    for start, stop in schema["selected_spans"]:
        if not 0 <= end <= start < stop <= width:
            raise ValueError("Invalid selected feature span")
        end = stop
    if not end:
        raise ValueError("Empty feature selection")
    return np.concatenate([np.arange(start, stop, dtype=np.int64) for start, stop in schema["selected_spans"]])


def validate_numeric(raw, schema, registration):
    model_type = FldNumericModel if registration["branch"] == "spatial" else JpegFldModel
    model = model_type.load(BytesIO(raw))
    expected = registration["numeric_metadata"]
    if model.metadata != expected or model.weights.dtype != np.float64 or model.offsets.dtype != np.float64:
        raise ValueError("Invalid FLD metadata or numeric profile")
    columns = validate_feature_schema(schema, expected["input_width"])
    if (len(columns) != registration["feature_count"] or not np.array_equal(model.feature_columns, columns)
            or np.any(np.diff(np.sort(model.subspaces, axis=1), axis=1) == 0)):
        raise ValueError("Invalid FLD feature or subspace indices")
    for values in (model.feature_columns, model.subspaces, model.weights, model.offsets):
        values.setflags(write=False)
    return model


def validate_thresholds(metadata, thresholds):
    modes = metadata["modes"]
    if modes.keys() != set(AnalysisMode) or set(thresholds) != {mode["point"] for mode in modes.values()}:
        raise ValueError("Invalid detector mode registration")
    for mode in modes.values():
        point = thresholds[mode["point"]]
        threshold = point["threshold"]
        if (point["score_type"] != mode["score_type"] or point["comparison"] != ">="
                or point["target_fpr"] != mode["target_fpr"] or point["status"] != mode["historical_status"]
                or point["mode"] not in ("score", "always_negative")):
            raise ValueError("Invalid working point metadata")
        if point["mode"] == "score":
            if type(threshold) not in (int, float) or not isfinite(threshold):
                raise ValueError("Non-finite working threshold")
            if point["score_type"] == "fld_vote" and mode["unavailable_reason"] is None and not -1 <= threshold <= 1:
                raise ValueError("Vote threshold outside its active score scale")
        elif threshold is not None or mode["unavailable_reason"] is None:
            raise ValueError("Non-applicable working threshold")
        if mode["unavailable_reason"] is None and point["status"] != "estimated":
            raise ValueError("Working point lacks historical support")


def load_bundle(root, registry, branch):
    try:
        manifest = json_document(verified_bytes(root, "manifest.json", registry["manifest"]))
        model_id = registry["routing"][branch]
        registration = registry["models"][model_id]
        files = manifest["branches"][branch]
        if files["model_id"] != model_id or files["files"] != registration["deployment_files"]:
            raise ValueError("Bundle differs from the trusted branch registry")
        raw = {name: verified_bytes(root, f"{branch}/{name}", stamp) for name, stamp in files["files"].items()}
        schema = json_document(raw["feature_schema.json"])
        metadata = json_document(raw["metadata.json"])
        if (metadata != registration["deployment_metadata"] or schema["feature_version"] != metadata["feature_version"]
                or schema["order"] != "insertion_order_then_c_order_float32"):
            raise ValueError("Incompatible deployment profile")
        thresholds = json_document(raw["thresholds.json"])["points"]
        validate_thresholds(metadata, thresholds)
        model = validate_numeric(raw["model.npz"], schema, registration)
    except (ValueError, KeyError, TypeError, IndexError, OSError, EOFError, BadZipFile, OverflowError) as exc:
        raise DetectionFailure("artifact_invalid", "Detector numerical state or configuration is invalid.") from exc
    return Bundle(model, metadata, thresholds, schema)
