"""Sequential batch runner. It shares the application analysis service."""

from datetime import datetime, timezone
import logging
from time import perf_counter

from ..batch import BatchFile, BatchResult, BatchState
from .analysis import DetectorStartupError, failed_result


FATAL_CODES = {"artifact_invalid", "runtime_profile_mismatch", "model_load_error", "detector_closed",
               "detector_startup"}
FATAL_MESSAGES = {
    "artifact_invalid": "Модель или её конфигурация не прошла проверку целостности.",
    "runtime_profile_mismatch": "Проверьте установку requirements.txt и запустите main.py через Python из .venv.",
    "model_load_error": "Ядро не смогло загрузить модель.",
    "detector_closed": "Экземпляр Detector завершил работу.",
    "detector_startup": "Не удалось инициализировать Detector. Проверьте окружение и артефакты.",
    "executor_error": "Не удалось продолжить пакет. Проверьте журнал приложения.",
}


def run_batch(job, service, begin_file, publish):
    started = datetime.now(timezone.utc)
    timer = perf_counter()
    state = BatchState.COMPLETED
    records = []
    reason = None
    for index, item in enumerate(job.items):
        if not begin_file(index):
            state = BatchState.STOPPED
            break
        analysis = job.analysis_job(item)
        try:
            record = service.run(analysis)
            code = record.result.error_code
            fatal = code in FATAL_CODES
        except Exception as exc:
            logging.getLogger(__name__).exception("Batch file analysis failed")
            code = "detector_startup" if isinstance(exc, DetectorStartupError) else "executor_error"
            record = service.completed(analysis, failed_result(analysis, code, FATAL_MESSAGES[code]))
            fatal = True
        records.append(record)
        publish(BatchFile(index, record))
        if fatal:
            state, reason = BatchState.FAILED, FATAL_MESSAGES[code]
            break
    return BatchResult(job, state, tuple(records), started, datetime.now(timezone.utc),
                       (perf_counter() - timer) * 1000, reason)
