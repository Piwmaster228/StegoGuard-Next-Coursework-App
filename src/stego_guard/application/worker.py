"""Serial executor with a cancellable waiting slot and a queue of UI events."""

from dataclasses import dataclass
from enum import StrEnum
import logging
from queue import Queue
from threading import Condition, Thread
from time import perf_counter
from uuid import UUID

from .batch import BatchFile, BatchJob, BatchResult
from .contracts import AnalysisJob, CompletedAnalysis, PreviewRequest
from .network.contracts import CaptureRequest, CaptureResult, CaptureInfo, Limits
from .network.service import extract
from .preview import Preview, read_preview
from .services.analysis import AnalysisService, failed_result
from .services.batch_analysis import run_batch
from .services.batch_sources import BatchLoad, Discovery, discover


class Phase(StrEnum):
    WAITING = "waiting"
    RUNNING = "running"
    ITEM_FINISHED = "item_finished"
    CANCELLED = "cancelled"
    FINISHED = "finished"


@dataclass(frozen=True)
class Event:
    id: UUID
    phase: Phase
    payload: Preview | CompletedAnalysis | BatchFile | BatchResult | Discovery | CaptureResult | None = None


class Worker:
    def __init__(self, detector_factory=None, *, history=None):
        self.events = Queue()
        self._condition = Condition()
        self._pending = None
        self._active = None
        self._stop_requested = False
        self._closing = False
        self.history = history
        self._stored = False
        self._sensitive = False
        self._service = AnalysisService(detector_factory)
        self._thread = Thread(target=self._serve, name="StegoGuard executor")
        self._thread.start()

    @property
    def stopped(self):
        return not self._thread.is_alive()

    def submit(self, task: AnalysisJob | PreviewRequest | BatchJob | BatchLoad | CaptureRequest,
               *, settings=None, capture=None):
        with self._condition:
            if self._closing or self._active is not None or self._pending is not None:
                raise RuntimeError("Executor is unavailable")
            self._stop_requested = False
            self._sensitive = bool(settings and settings.store_endpoints)
            self._stored = bool(self.history and settings and settings.history_enabled
                                and self.history.begin(task, capture, self._sensitive))
            self._pending = task
            self.events.put(Event(task.id, Phase.WAITING))
            self._condition.notify()

    def cancel_pending(self, id: UUID):
        with self._condition:
            if self._pending is not None and self._pending.id == id:
                self._drop_pending()
                return True
            if isinstance(self._active, AnalysisJob) and self._active.id == id:
                self._stop_requested = True
            return False

    def stop_batch(self, id: UUID) -> bool:
        return self._request_stop(id, BatchJob)

    def stop_capture(self, id: UUID) -> bool:
        return self._request_stop(id, CaptureRequest)

    def _request_stop(self, id, task_type):
        with self._condition:
            for task in (self._pending, self._active):
                if isinstance(task, task_type) and task.id == id:
                    self._stop_requested = True
                    return True
            return False

    def shutdown(self):
        with self._condition:
            self._closing = True
            self._drop_pending()
            self._condition.notify()

    def join(self):
        self._thread.join()

    def _drop_pending(self):
        if self._pending is not None:
            if self._stored:
                self.history.finish(self._pending.id, None, self._sensitive)
            self.events.put(Event(self._pending.id, Phase.CANCELLED))
            self._pending = None

    def _serve(self):
        try:
            while True:
                with self._condition:
                    self._condition.wait_for(lambda: self._closing or self._pending is not None)
                    if self._closing:
                        return
                    task, self._pending = self._pending, None
                    self._active = task
                    if self._stored:
                        self.history.running(task.id)
                    self.events.put(Event(task.id, Phase.RUNNING))
                started = perf_counter()
                payload = self._execute(task)
                with self._condition:
                    if self._stored:
                        self.history.finish(task.id, payload, self._sensitive,
                                            elapsed=(perf_counter() - started) * 1000,
                                            stopped=self._stop_requested)
                    self._active = None
                    self.events.put(Event(task.id, Phase.FINISHED, payload))
        finally:
            self._service.close()

    def _execute(self, task):
        if isinstance(task, BatchJob):
            return run_batch(
                task, self._service, lambda index: self._begin_file(task.id, index),
                lambda item: self._publish_file(task.id, item),
            )
        try:
            if isinstance(task, CaptureRequest):
                return extract(task, self._capture_cancelled)
            if isinstance(task, BatchLoad):
                return discover(task, self._keep_discovering)
            if isinstance(task, PreviewRequest):
                return read_preview(task.path)
            return self._service.run(task)
        except Exception:
            logging.getLogger(__name__).exception("Background task failed (%s)", task.id)
            if isinstance(task, PreviewRequest):
                return Preview(None, error="Не удалось подготовить предпросмотр.")
            if isinstance(task, CaptureRequest):
                return CaptureResult(CaptureInfo(task.path.name), Limits(), error_code="executor_error",
                                     error="Ошибка исполнителя при обработке дампа.")
            if isinstance(task, BatchLoad):
                report = Discovery()
                report.issue("Не удалось сформировать список файлов.")
                return report
            result = failed_result(task, "executor_error", "Сбой исполнителя. Проверьте окружение и артефакты.")
            return self._service.completed(task, result)

    def _publish_file(self, id, item):
        if self._stored:
            self.history.item(id, item.index, item.record)
        self.events.put(Event(id, Phase.ITEM_FINISHED, item))

    def _begin_file(self, id, index):
        with self._condition:
            if self._closing or self._stop_requested:
                return False
            self.events.put(Event(id, Phase.RUNNING, BatchFile(index)))
            return True

    def _keep_discovering(self):
        with self._condition:
            return not self._closing

    def _capture_cancelled(self):
        with self._condition:
            return self._closing or self._stop_requested
