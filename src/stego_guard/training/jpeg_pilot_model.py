"""Numerical, pickle-free state for the JPEG pilot."""

from dataclasses import dataclass
import json

import numpy as np

from .spatial_pilot_model import FldNumericModel, MODEL_VERSION as SPATIAL_NUMERIC_VERSION


MODEL_VERSION = "jpeg_mobile_pilot.v1"


class JpegFldModel(FldNumericModel):
    def __post_init__(self):
        if self.metadata["version"] != MODEL_VERSION:
            raise ValueError("Invalid JPEG FLD state version")
        # Reuse the numerical contract without giving the JPEG checkpoint a spatial schema.
        FldNumericModel(self.feature_columns, self.subspaces, self.weights, self.offsets,
                        self.metadata | {"version": SPATIAL_NUMERIC_VERSION})


@dataclass(frozen=True)
class JpegLogisticModel:
    mean: np.ndarray
    scale: np.ndarray
    weights: np.ndarray
    bias: float
    metadata: dict

    def __post_init__(self):
        shape = (self.metadata["input_width"],)
        if (self.metadata["version"] != MODEL_VERSION
                or any(array.shape != shape or not np.isfinite(array).all()
                       for array in (self.mean, self.scale, self.weights))
                or np.any(self.scale <= 0) or not np.isfinite(self.bias)):
            raise ValueError("Invalid numerical logistic state")

    def scores(self, features):
        x = np.asarray(features, dtype=np.float64)
        if x.ndim != 2 or x.shape[1] != len(self.mean) or not np.isfinite(x).all():
            raise ValueError("Feature matrix does not match the logistic model schema")
        return {"logit": ((x - self.mean) / self.scale) @ self.weights + self.bias}

    def save(self, path):
        temporary = path.with_suffix(".npz.part")
        with temporary.open("wb") as file:
            np.savez(file, mean=self.mean, scale=self.scale, weights=self.weights, bias=self.bias,
                     metadata=json.dumps(self.metadata, allow_nan=False))
        temporary.replace(path)

    @classmethod
    def load(cls, path):
        with np.load(path, allow_pickle=False) as file:
            return cls(file["mean"], file["scale"], file["weights"], float(file["bias"].item()),
                       json.loads(file["metadata"].item()))
