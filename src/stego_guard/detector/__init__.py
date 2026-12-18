"""StegoGuard-Next single-image detector API."""

from .contracts import AnalysisMode, AnalysisResult, InputLimits, Status

__all__ = ["AnalysisMode", "AnalysisResult", "Detector", "InputLimits", "Status"]


def __getattr__(name):
    if name == "Detector":
        from .engine import Detector
        return Detector
    raise AttributeError(name)
