"""Transform application events into privacy-filtered local history records."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import timezone
import ipaddress
import math
import os
from pathlib import PureWindowsPath
from queue import SimpleQueue
import re

from ..batch import BatchJob, BatchResult
from ..contracts import AnalysisJob, CompletedAnalysis, SourceKind
from ..export import LIMITATIONS
from ..network.contracts import CaptureRequest, CaptureResult, ObjectState, PROTOCOLS
from ..services.batch_analysis import FATAL_CODES
from .repository import HistoryRepository, encode, utc_now


TOKEN = re.compile(r"[A-Za-z0-9_.+:-]{1,128}")
TIMING = re.compile(r"[a-z][a-z0-9_]{0,40}")
NUMERIC = frozenset("""
    image_width image_height feature_count fld_vote fld_margin ranking_score decision_score
    threshold elapsed_ms
""".split())
BOOLEAN = {"technical_compatibility", "investigated_profile_match", "decision"}


def token(value):
    return value if isinstance(value, str) and TOKEN.fullmatch(value) else None


def number(value):
    return value if type(value) in (int, float) and math.isfinite(value) else None


def timings(values):
    return {key: value for key, value in values.items() if isinstance(key, str)
            and TIMING.fullmatch(key) and number(value) is not None}


def stamp(value):
    return value.astimezone(timezone.utc).isoformat()


def clean_result(result):
    data = {}
    for key, value in result.to_dict().items():
        if key == "timings_ms":
            data[key] = timings(value)
        elif key == "limitations":
            data[key] = [note for note in value if isinstance(note, str) and note in LIMITATIONS]
        elif key == "error_message":
            data[key] = None
        elif key in NUMERIC:
            data[key] = number(value)
        elif key in BOOLEAN:
            data[key] = value if type(value) is bool else None
        elif key == "threshold_operator":
            data[key] = value if value in (">=", "<=", ">", "<", "==") else None
        else:
            data[key] = token(value)
    # Missing measurements otherwise count as zero in the SQLite timing statistics.
    if data["status"] == "analysis_error" and data["elapsed_ms"] == 0 and not data["timings_ms"]:
        data["elapsed_ms"] = None
    return data


def filename(name):
    name = PureWindowsPath(name).name
    return "".join(char for char in name if char.isprintable())[:255] or "image"


def capture_fields(capture):
    info = capture.info
    return encode({
        "name": filename(info.name), "size": info.size,
        "format": token(info.format), "sha256": token(info.sha256),
        "tshark_version": token(capture.version), "packets": info.packets,
        "truncated_frames": info.truncated_frames, "unparsed_tcp_frames": info.unparsed_tcp_frames,
        "tls_streams": info.tls_streams, "unsupported_streams": info.unsupported_streams,
        "profile": PROTOCOLS, "timings_ms": timings(capture.timings_ms),
        "counts": dict(Counter(item.state.value for item in capture.objects)),
        "error_code": token(capture.error_code),
        "state": capture_state(capture),
    })


def endpoint(value):
    if value is None:
        return None
    try:
        return {"ip": str(ipaddress.ip_address(value.ip.split("%", 1)[0])), "port": value.port}
    except ValueError:
        return None


def network_item(ordinal, item, state, sensitive):
    format = token(item.format)
    context = {
        "object_id": token(item.id), "sha256": token(item.sha256), "protocol": token(item.protocol),
        "extraction_state": item.state.value, "reason": token(item.reason),
    }
    if sensitive:
        context["endpoints"] = {
            "sender": endpoint(item.sender), "receiver": endpoint(item.receiver), "stream": item.stream,
            "first_frame": item.first_frame, "last_frame": item.last_frame,
            "frame_time": stamp(item.frame_time) if item.frame_time else None,
        }
    # Network-origin names can contain decoded URLs or header values.
    name = f"{token(item.id) or 'http-object'}{'.' + format.lower() if format else ''}"
    return (ordinal, name, format, item.size, item.width, item.height, state, encode(context))


def object_rows(capture, sensitive, selected=()):
    by_path = {item.path: item for item in capture.objects if item.path is not None}
    selected_paths = {item.path for item in selected}
    rows = [network_item(index, by_path[item.path], "unchecked", sensitive)
            for index, item in enumerate(selected)]
    for item in capture.objects:
        if item.path is not None and item.path not in selected_paths:
            rows.append(network_item(len(rows), item, "not_selected", sensitive))
        elif item.path is None and item.state != ObjectState.NON_IMAGE:
            rows.append(network_item(len(rows), item, "extraction_error", sensitive))
    return rows


def local_item(ordinal, item):
    return (ordinal, filename(item.path.name), None, item.stamp.size if item.stamp else None,
            None, None, "unchecked", None)


def capture_state(capture):
    return {"cancelled": "stopped", None: "completed"}.get(capture.error_code, "failed")


class History:
    """FIFO storage executor. The analysis and Tk threads never use its SQLite connections."""

    def __init__(self, path):
        self.repository = HistoryRepository(path)
        self.errors = SimpleQueue()
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="StegoGuard history")
        self._lock = None
        self._ready = False
        self._executor.submit(self._initialize)

    def _initialize(self):
        try:
            self.repository.path.parent.mkdir(parents=True, exist_ok=True)
            lock = self.repository.path.with_suffix(".lock").open("a+b")
            try:
                if os.name == "nt":
                    import msvcrt
                    lock.seek(0)
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except Exception:
                lock.close()
                raise
            self._lock = lock
            self.repository.initialize()
            self._ready = True
        except Exception as exc:
            self.errors.put(type(exc).__name__)

    def submit(self, operation, *args, **kwargs):
        def run():
            if not self._ready:
                raise RuntimeError("History unavailable")
            return operation(*args, **kwargs)
        return self._executor.submit(run)

    def _write(self, operation, *args, **kwargs):
        future = self.submit(operation, *args, **kwargs)

        def completed(done):
            error = done.exception()
            if error is not None:
                self.errors.put(type(error).__name__)

        future.add_done_callback(completed)

    def begin(self, task, capture, sensitive):
        if not isinstance(task, (AnalysisJob, CaptureRequest, BatchJob)):
            return False
        self._write(self._begin, task, capture, sensitive, utc_now())
        return True

    def _begin(self, task, capture, sensitive, created):
        if isinstance(task, AnalysisJob):
            kind, phase, name, mode = "single", "analysis", filename(task.path.name), task.mode
            rows, count, metadata = [local_item(0, task)], 1, None
        elif isinstance(task, CaptureRequest):
            kind, phase, name, mode = "network", "extraction", filename(task.path.name), None
            rows, count, metadata = [], 0, None
        elif isinstance(task, BatchJob):
            kind = "network" if task.source.kind == SourceKind.CAPTURE else "batch"
            phase, mode, count = "analysis", task.mode, len(task.items)
            if capture is not None:
                name, metadata = filename(capture.info.name), capture_fields(capture)
                rows = object_rows(capture, sensitive, task.items)
            else:
                first = filename(task.items[0].path.name)
                name, metadata = (first if count == 1 else f"{first} + {count - 1}"), None
                rows = [local_item(index, item) for index, item in enumerate(task.items)]
        self.repository.start((str(task.id), kind, phase, name, mode, created, count, metadata), rows)

    def running(self, id):
        self._write(self.repository.running, str(id), utc_now())

    def item(self, id, index, record):
        self._write(self._item, id, index, record)

    def _item(self, id, index, record):
        self.repository.record(str(id), index, stamp(record.completed_at), clean_result(record.result))

    def finish(self, id, payload, sensitive, *, elapsed=None, stopped=False):
        self._write(self._finish, id, payload, sensitive, utc_now(), elapsed, stopped)

    def _finish(self, id, payload, sensitive, at, elapsed, stopped):
        reason, extra = None, {}
        if isinstance(payload, CompletedAnalysis):
            data = clean_result(payload.result)
            reason = data["error_code"]
            state = "completed"
            if stopped:
                state = "stopped"
            elif reason in FATAL_CODES or reason == "executor_error":
                state = "failed"
            extra["results"] = [(0, stamp(payload.completed_at), data)]
        elif isinstance(payload, BatchResult):
            state, at, elapsed = payload.state, stamp(payload.completed_at), payload.elapsed_ms
            if payload.error and payload.records:
                reason = token(payload.records[-1].result.error_code)
            extra["results"] = [(i, stamp(record.completed_at), clean_result(record.result))
                                for i, record in enumerate(payload.records)]
        elif isinstance(payload, CaptureResult):
            state, reason = capture_state(payload), token(payload.error_code)
            extra.update(capture=capture_fields(payload), items=object_rows(payload, sensitive))
        else:
            state, reason = "stopped", "cancelled"

        # Partial results are already committed. Replay as a fallback for an earlier transient write failure.
        self.repository.finish(str(id), state, at, elapsed, reason, **extra)

    def shutdown(self):
        future = self._executor.submit(self._release)
        self._executor.shutdown(wait=False)
        return future

    def _release(self):
        if self._lock:
            self._lock.close()
