"""Operating points selected on the complete selection Validation."""

from decimal import Decimal

import numpy as np


TARGETS = {"fpr_05": 0.05, "fpr_01": 0.01}


def decisions(scores, point):
    # NumPy otherwise casts a Python scalar threshold to the FP32 score array's dtype.
    scores = np.asarray(scores, dtype=np.float64)
    if point["mode"] == "always_negative":
        return np.zeros(scores.shape, dtype=bool)
    if point["mode"] != "score":
        raise ValueError("Threshold is unavailable")
    threshold = np.float64(point["threshold"])
    if not np.isfinite(threshold):
        raise ValueError("Expected a finite score threshold")
    return scores >= threshold


def choose_threshold(labels, scores, target):
    """Choose the lowest feasible observed score, keeping ties together."""
    labels = np.asarray(labels)
    scores = np.asarray(scores, dtype=np.float64)
    if (labels.ndim != 1 or labels.shape != scores.shape or not np.isin(labels, [0, 1]).all()
            or not np.isfinite(scores).all() or not 0 <= target <= 1):
        raise ValueError("Expected finite binary data and a valid target FPR")
    cover = int(np.sum(labels == 0))
    stego = len(labels) - cover
    result = dict(score_type="logit", comparison=">=", target_fpr=target, cover=cover, stego=stego)
    if not cover:
        return result | dict(mode="unavailable", threshold=None, reason="no_cover",
                             allowed_fp=None, fpr=None, tpr=None, all_negative=None)
    budget = int(Decimal(str(target)) * cover)
    order = np.argsort(-scores, kind="stable")
    sorted_scores = scores[order]
    endpoints = np.flatnonzero(np.r_[sorted_scores[:-1] != sorted_scores[1:], True])
    false_positives = np.cumsum(labels[order] == 0)[endpoints]
    eligible = endpoints[false_positives <= budget]
    if len(eligible):
        threshold = float(sorted_scores[eligible[-1]])
        mode = "score"
    else:
        with np.errstate(over="ignore"):
            above = np.nextafter(sorted_scores[0], np.inf)
        threshold = float(above) if np.isfinite(above) else None
        mode = "score" if threshold is not None else "always_negative"
    predicted = decisions(scores, {"mode": mode, "threshold": threshold})
    return result | dict(mode=mode, threshold=threshold, allowed_fp=budget,
                         fpr=float(predicted[labels == 0].mean()),
                         tpr=float(predicted[labels == 1].mean()) if stego else None,
                         all_negative=not predicted.any())


def operating_points(labels, scores, *, manifest_sha256, checkpoint_id, windows):
    provenance = dict(validation_sha256=manifest_sha256, checkpoint_id=checkpoint_id, windows=windows)
    control = dict(mode="score", threshold=0.0, comparison=">=", score_type="logit",
                   sigmoid_threshold=0.5, target_fpr=None, allowed_fp=None)
    labels, scores = np.asarray(labels), np.asarray(scores)
    control["cover"] = int(np.sum(labels == 0))
    control["stego"] = int(np.sum(labels == 1))
    predicted = decisions(scores, control)
    control["all_negative"] = not predicted.any()
    for label, name in ((0, "fpr"), (1, "tpr")):
        selected = predicted[labels == label]
        control[name] = float(selected.mean()) if len(selected) else None
    return {"score_zero": control | provenance} | {
        name: choose_threshold(labels, scores, target) | provenance for name, target in TARGETS.items()
    }
