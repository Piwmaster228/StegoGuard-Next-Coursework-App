"""Whole-block SRMQ1 selection and safe, versioned numeric FLD state."""

from dataclasses import dataclass
import json

import numpy as np


MODEL_VERSION = "spatial_statistical_pilot.v1"


def validate_native_png_header(path):
    """Reject lower-bit-depth grayscale PNGs that Pillow also decodes as L."""
    with open(path, "rb") as file:
        header = file.read(33)
    expected = b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR\x00\x00\x02\x00\x00\x00\x02\x00\x08\x00"
    if len(header) != 33 or not header.startswith(expected):
        raise ValueError("Expected a native 8-bit grayscale PNG with a 512×512 IHDR")


def block_catalog(items):
    result, start = [], 0
    for name, count in items:
        order, model = name.split("_", 1)
        suffix, _, quantization = model.rpartition("_q")
        if not suffix or quantization != "1" or count <= 0:
            raise ValueError(f"Unexpected SRMQ1 block name or width: {name}")
        directions = {"hv": "merged horizontal and vertical variants", "h": "horizontal variant", "v": "vertical variant"}
        direction_key = "hv" if suffix.endswith("hv") else suffix[-1]
        result.append({"submodel": name, "start": start, "stop": start + count, "dimensions": count,
                       "family": order, "residual_order_or_support": {"s1": "order 1", "s2": "order 2", "s3": "order 3",
                           "s3x3": "3x3", "s5x5": "5x5", "s35": "merged 3x3 and 5x5"}[order],
                       "direction_variant": directions.get(direction_key, "combined per submodel definition"),
                       "quantization_q": 1, "residual_quantization_step": {"s1": 1, "s2": 2, "s3": 3,
                           "s3x3": 4, "s5x5": 12, "s35": "4 and 12"}[order],
                       "truncation": 2, "cooccurrence_order": 4,
                       "statistic": "symmetrized MINMAX co-occurrence" if suffix.startswith("minmax") else "symmetrized SPAM co-occurrence"})
        start += count
    if start != 12753 or len({block["submodel"] for block in result}) != len(result):
        raise ValueError("Invalid SRMQ1 block catalogue")
    return result


def rank_blocks(train, catalogue):
    """Score paired shifts with per-coordinate second-moment normalization."""
    difference = train[1::2].astype(np.float64) - train[::2]
    moment = np.mean(difference ** 2, axis=0)
    signal = np.divide(difference.mean(0) ** 2, moment, out=np.zeros_like(moment), where=moment > 0)
    return sorted(((b["submodel"], float(signal[b["start"]:b["stop"]].mean())) for b in catalogue),
                  key=lambda item: (-item[1], item[0]))


def select_blocks(catalogue, order, fraction):
    by_name = {b["submodel"]: b for b in catalogue}
    if set(order) != by_name.keys() or len(order) != len(catalogue) or not 0 < fraction <= 1:
        raise ValueError("Expected a complete ranked catalogue and a valid target fraction")
    widths = np.cumsum([by_name[name]["dimensions"] for name in order])
    length = int(np.argmin(np.abs(widths - fraction * widths[-1]))) + 1
    selected = set(order[:length])
    blocks = [b for b in catalogue if b["submodel"] in selected]
    indices = np.concatenate([np.arange(b["start"], b["stop"], dtype=np.int64) for b in blocks])
    return blocks, indices


def assert_train_pairs(rows):
    if (not rows or len(rows) % 2 or any(row["split"] != "train" for row in rows) or
            any(cover["group_id"] != stego["group_id"] or (str(cover["label"]), str(stego["label"])) != ("0", "1")
                for cover, stego in zip(rows[::2], rows[1::2], strict=True)) or
            len({row["group_id"] for row in rows}) * 2 != len(rows)):
        raise ValueError("Every fit requires unique paired Train originals in Cover/Stego order")


@dataclass(frozen=True)
class FldNumericModel:
    feature_columns: np.ndarray
    subspaces: np.ndarray
    weights: np.ndarray
    offsets: np.ndarray
    metadata: dict

    def __post_init__(self):
        cols, sub, weights, offsets = self.feature_columns, self.subspaces, self.weights, self.offsets
        width = self.metadata["input_width"]
        if (self.metadata["version"] != MODEL_VERSION or cols.ndim != 1 or not len(cols) or cols.dtype.kind not in "iu" or
                np.any(cols < 0) or np.any(cols >= width) or np.any(np.diff(cols.astype(np.int64)) <= 0) or
                sub.ndim != 2 or sub.shape != weights.shape or sub.dtype.kind not in "iu" or
                sub.shape != (self.metadata["learners"], self.metadata["d_sub"]) or np.any(sub < 0) or
                np.any(sub >= len(cols)) or offsets.shape != (len(sub),) or
                not np.isfinite(weights).all() or not np.isfinite(offsets).all()):
            raise ValueError("Invalid numerical FLD state or feature schema")

    def scores(self, features):
        x = np.asarray(features)
        if x.ndim != 2 or x.shape[1] != self.metadata["input_width"] or not np.isfinite(x).all():
            raise ValueError("Feature matrix does not match the FLD model schema")
        # Match Sealwatch's separate BLAS products and the sign of each individual margin.
        margins = np.stack([x[:, self.feature_columns[cols]] @ w - b for cols, w, b in
                            zip(self.subspaces, self.weights, self.offsets, strict=True)])
        return {"fld_vote": np.sign(margins).mean(0), "fld_margin": margins.mean(0)}

    def save(self, path):
        tmp = path.with_suffix(".npz.part")
        with tmp.open("wb") as handle:
            np.savez(handle, feature_columns=self.feature_columns, subspaces=self.subspaces,
                     weights=self.weights, offsets=self.offsets, metadata=json.dumps(self.metadata, allow_nan=False))
        tmp.replace(path)

    @classmethod
    def load(cls, path):
        with np.load(path, allow_pickle=False) as file:
            return cls(file["feature_columns"], file["subspaces"], file["weights"], file["offsets"],
                       json.loads(file["metadata"].item()))
