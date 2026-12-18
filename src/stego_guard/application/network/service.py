"""Verify a capture, extract immutable image bodies and own their workspace."""

import hashlib
from io import BytesIO
import os
from pathlib import Path
import stat
from tempfile import TemporaryDirectory
from time import monotonic, perf_counter
import warnings

from PIL import Image

from stego_guard.detector import InputLimits

from ..contracts import FileStamp
from ..services.batch_sources import redirected
from . import tshark
from .contracts import CaptureError, CaptureInfo, CaptureResult, ExtractedObject, Limits, ObjectState
from .http import responses
from .reassembly import collect, packets


MAGIC = {
    b"\xd4\xc3\xb2\xa1": "PCAP", b"\xa1\xb2\xc3\xd4": "PCAP",
    b"\x4d\x3c\xb2\xa1": "PCAP", b"\xa1\xb2\x3c\x4d": "PCAP",
    b"\x0a\x0d\x0d\x0a": "PCAPNG",
}
PNG = b"\x89PNG\r\n\x1a\n"
JPEG = b"\xff\xd8\xff"


def source_stamp(info, limits):
    if not stat.S_ISREG(info.st_mode) or redirected(info):
        raise CaptureError("capture_type", "Выберите обычный файл дампа.")
    if info.st_size > limits.capture_bytes:
        raise CaptureError("capture_size", "Размер дампа превышает установленный предел.")
    return FileStamp.from_stat(info)


def identify_capture(stream):
    header = stream.read(24)
    format = MAGIC.get(header[:4])
    if format is None:
        raise CaptureError("capture_format", "Поддерживаются сохранённые PCAP и PCAPNG.")
    if ((format == "PCAP" and len(header) < 24) or
            (format == "PCAPNG" and header[8:12] not in (b"\x4d\x3c\x2b\x1a", b"\x1a\x2b\x3c\x4d"))):
        raise CaptureError("capture_header", "Повреждён заголовок сетевого дампа.")
    stream.seek(0)
    return format


def capture_hash(stream, stamp, check):
    read_ms = hash_ms = volume = 0
    hasher = hashlib.sha256()
    while True:
        check()
        start = perf_counter()
        block = stream.read(min(1024 * 1024, stamp.size + 1 - volume))
        read_ms += (perf_counter() - start) * 1000
        if not block:
            break
        volume += len(block)
        if volume > stamp.size:
            raise CaptureError("capture_changed", "Дамп изменился во время чтения.")
        start = perf_counter()
        hasher.update(block)
        hash_ms += (perf_counter() - start) * 1000
    if volume != stamp.size:
        raise CaptureError("capture_changed", "Дамп изменился во время чтения.")
    stream.seek(0)
    return hasher.hexdigest(), read_ms, hash_ms


def image_geometry(data, format):
    if format == "PNG" and not data.endswith(b"\x00\x00\x00\x00IEND\xaeB`\x82"):
        raise ValueError("PNG end")
    if format == "JPEG" and not data.endswith(b"\xff\xd9"):
        raise ValueError("JPEG end")
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        with Image.open(BytesIO(data), formats=[format]) as image:
            size = image.size
            if size[0] * size[1] > InputLimits().max_pixels:
                raise ValueError("Pixel budget")
            if format == "PNG":
                image.verify()
            else:
                image.load()
        if format == "PNG":
            with Image.open(BytesIO(data), formats=[format]) as image:
                image.load()
    return size


def extract_objects(candidates, directory, limits, check, timings):
    objects = []
    image_count = volume = 0
    timings["image_hash_ms"] = 0.0
    for index, response in enumerate(candidates, 1):
        check()
        if index > limits.responses:
            raise CaptureError("response_limit", "Превышен лимит HTTP-ответов.")
        prefix = bytes(response.body[:8])
        format = "PNG" if prefix.startswith(PNG) else "JPEG" if prefix.startswith(JPEG) else None
        candidate = format is not None or (response.mime or "").startswith("image/")
        size = len(response.body) if response.state != "unconfirmed" else None
        state, reason = ObjectState(response.state), response.reason
        extra = {}
        object_id = f"http-{index:05d}"
        if state == ObjectState.COMPLETE:
            if not candidate:
                state = ObjectState.NON_IMAGE
            elif format is None:
                state, reason = ObjectState.REJECTED, "unsupported_image_format"
            elif size > min(limits.object_bytes, InputLimits().max_file_bytes):
                state, reason = ObjectState.REJECTED, "image_size_limit"
            elif image_count >= min(limits.images, 1000) or volume + size > limits.workspace_bytes:
                state, reason = ObjectState.REJECTED, "workspace_limit"
            else:
                data = bytes(response.body)
                try:
                    width, height = image_geometry(data, format)
                except (OSError, ValueError, SyntaxError, EOFError, IndexError, Image.DecompressionBombError,
                        Image.DecompressionBombWarning):
                    state, reason = ObjectState.REJECTED, "image_decode_or_pixels"
                else:
                    check()
                    start = perf_counter()
                    digest = hashlib.sha256(data).hexdigest()
                    timings["image_hash_ms"] += (perf_counter() - start) * 1000
                    path = directory / f"{object_id}.{format.lower()}"
                    with path.open("xb") as file:
                        file.write(data)
                    # The final mtime on Windows may be flushed when the handle closes.
                    stamp = FileStamp.from_stat(path.stat())
                    image_count += 1
                    volume += size
                    extra = dict(width=width, height=height, sha256=digest, path=path, stamp=stamp)
        objects.append(ExtractedObject(
            id=object_id, name=response.name, state=state, candidate=candidate, protocol=response.protocol,
            stream=response.stream, sender=response.sender, receiver=response.receiver, first_frame=response.first_frame,
            last_frame=response.last_frame, frame_time=response.frame_time, mime=response.mime, size=size,
            format=format, reason=reason, **extra,
        ))
    return tuple(objects)


def extract(request, cancelled, *, limits=Limits(), executable=None):
    start = perf_counter()
    deadline = monotonic() + limits.seconds
    result = CaptureResult(CaptureInfo(request.path.name), limits)

    def check():
        tshark.check_deadline(deadline, cancelled)

    try:
        check()
        path = request.path
        stamp = source_stamp(path.lstat(), limits)
        result.info.size = stamp.size
        with path.open("rb", buffering=0) as stream:
            if source_stamp(os.fstat(stream.fileno()), limits) != stamp:
                raise CaptureError("capture_changed", "Дамп заменён после выбора.")
            result.info.format = identify_capture(stream)
            executable = executable if executable is not None else tshark.locate()
            if executable is None:
                raise CaptureError("tshark_missing", "TShark не найден. Установите Wireshark с TShark.")
            result.workspace = TemporaryDirectory(prefix="stegoguard-capture-")
            directory = Path(result.workspace.name)
            result.version = tshark.version(executable, directory, deadline, cancelled)
            hashed, read_ms, hash_ms = capture_hash(stream, stamp, check)
            result.info.sha256 = hashed
            result.timings_ms.update(capture_read_ms=read_ms, capture_hash_ms=hash_ms)
            result.info.packets = 0
            started = perf_counter()
            rows = tshark.packet_rows(executable, stream, directory, deadline, cancelled, limits.stdout_bytes)
            try:
                flows = collect(packets(rows, result.info, limits), limits)
            finally:
                rows.close()
            result.timings_ms["tshark_ms"] = (perf_counter() - started) * 1000
            check()
            if FileStamp.from_stat(os.fstat(stream.fileno())) != stamp or FileStamp.from_stat(path.lstat()) != stamp:
                raise CaptureError("capture_changed", "Дамп изменился во время разбора.")
        started = perf_counter()
        result.objects = extract_objects(responses(flows, result.info, check), directory, limits, check, result.timings_ms)
        result.timings_ms["extraction_ms"] = (perf_counter() - started) * 1000
        check()
    except CaptureError as exc:
        result.error_code, result.error = exc.code, str(exc)
    except (OSError, ValueError, OverflowError) as exc:
        result.error_code = "capture_io" if isinstance(exc, OSError) else "capture_data"
        result.error = "Не удалось прочитать или обработать сетевой дамп."
    finally:
        result.timings_ms["total_ms"] = (perf_counter() - start) * 1000
        if result.error_code:
            result.objects = ()
        if not any(item.path is not None for item in result.objects):
            result.close()
    return result
