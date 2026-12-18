"""Adapt one application job to the public CPU detector."""

from datetime import datetime, timezone

from stego_guard.detector import AnalysisResult, Status

from ..contracts import AnalysisJob, CompletedAnalysis
from ..preview import current_stamp


class DetectorStartupError(RuntimeError):
    """Distinguish detector startup failures from failures on a single image."""


def failed_result(job, code, message):
    return AnalysisResult(
        job.mode, Status.ANALYSIS_ERROR, "analysis_failed", support_reason=code,
        error_code=code, error_message=message,
    )


class AnalysisService:
    def __init__(self, factory=None):
        self._factory = factory
        self._detector = None

    def run(self, job: AnalysisJob) -> CompletedAnalysis:
        if current_stamp(job.path) != job.stamp:
            return self.changed(job)
        if self._detector is None:
            try:
                factory = self._factory
                if factory is None:
                    from stego_guard.detector import Detector
                    factory = Detector
                self._detector = factory()
            except Exception as exc:
                raise DetectorStartupError from exc
        result = self._detector.analyze(job.path, job.mode)
        if current_stamp(job.path) != job.stamp:
            return self.changed(job)
        return self.completed(job, result)

    @staticmethod
    def completed(job, result):
        return CompletedAnalysis(job, result, datetime.now(timezone.utc))

    def changed(self, job):
        try:
            job.path.stat()
        except FileNotFoundError:
            code, message = "file_not_found", "Файл отсутствует."
        except OSError:
            code, message = "file_read_error", "Не удалось получить доступ к файлу."
        else:
            code, message = "source_changed", "Файл изменился. Выберите его снова."
        return self.completed(job, failed_result(job, code, message))

    def close(self):
        if self._detector is not None:
            self._detector.close()
