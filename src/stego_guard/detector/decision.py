"""The preliminary Stage 7.5 applicability and threshold policy."""

from .contracts import Status
from ..training.thresholds import decisions


def classify(point, score):
    return bool(decisions([score], point)[0])


def apply_policy(mode, bundle, scores, profile_match):
    registration = bundle.metadata["modes"][mode]
    key = registration["point"]
    point = bundle.thresholds[key]
    reason = registration["unavailable_reason"]
    if reason is None and not profile_match:
        reason = "unobserved_joint_jpeg_profile"
    common = dict(
        support_status=("investigated_input_profile" if profile_match else "unobserved_input_profile"),
        threshold_point=key, investigated_profile_match=profile_match,
        calibration_support=registration["calibration_support"],
    )
    if reason:
        return common | dict(status=Status.INSUFFICIENT_DOMAIN_SUPPORT, support_reason=reason)
    score_type = point["score_type"]
    score = scores[score_type]
    decision = classify(point, score)
    return common | dict(
        status=Status.SUSPICIOUS if decision else Status.NOT_DETECTED, decision=decision,
        decision_score=score, decision_score_type=score_type, threshold=point["threshold"],
        threshold_operator=point["comparison"],
    )
