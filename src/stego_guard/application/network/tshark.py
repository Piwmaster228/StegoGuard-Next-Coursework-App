"""Bounded read-only TShark adapter. Capture data goes through stdin."""

from contextlib import contextmanager, suppress
import os
from pathlib import Path
from queue import Empty, Full, Queue
import re
import subprocess
from threading import Event, Thread
from time import monotonic

from .contracts import CaptureError


FIELDS = (
    "frame.number", "frame.time_epoch", "frame.cap_len", "frame.len",
    "tcp.stream", "ip.src", "ip.dst", "ipv6.src", "ipv6.dst", "tcp.srcport", "tcp.dstport",
    "tcp.seq_raw", "tcp.flags.syn", "tcp.flags.ack", "tcp.len", "tcp.payload",
)
FRAME_LINE_BYTES = 256 * 1024
BLOCK_BYTES = 64 * 1024


def locate():
    program_files = os.environ.get("ProgramFiles")
    directories = [Path(program_files) / "Wireshark"] if program_files else []
    directories += [Path(entry.strip('"')) for entry in os.get_exec_path()]
    executable = "tshark.exe" if os.name == "nt" else "tshark"
    for directory in directories:
        if directory.is_absolute():
            candidate = directory / executable
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return candidate.resolve()
    return None


def check_deadline(deadline, cancelled):
    if cancelled():
        raise CaptureError("cancelled", "Извлечение остановлено.")
    if monotonic() >= deadline:
        raise CaptureError("timeout", "Превышено время обработки дампа.")


@contextmanager
def output(executable, args, stdin, directory, deadline, cancelled, max_bytes):
    check_deadline(deadline, cancelled)
    environment = {key: value for key, value in os.environ.items()
                   if not key.upper().startswith("WIRESHARK_") and key.upper() != "SSLKEYLOGFILE"}
    environment["WIRESHARK_CONFIG_DIR"] = str(directory)
    if not executable.is_absolute():
        raise CaptureError("tshark_missing", "Требуется абсолютный путь к TShark.")
    try:
        process = subprocess.Popen(
            [str(executable), *args], stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            cwd=directory, env=environment, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError as exc:
        raise CaptureError("tshark_start", "Не удалось запустить TShark.") from exc

    queue, done = Queue(maxsize=8), Event()

    def send(item):
        while not done.is_set():
            try:
                queue.put(item, timeout=0.1)
                return
            except Full:
                continue

    def read():
        try:
            while not done.is_set():
                block = process.stdout.read1(BLOCK_BYTES)
                if not block:
                    break
                send(block)
        except OSError as exc:
            send(exc)
        finally:
            send(None)

    def blocks():
        size = 0
        while True:
            check_deadline(deadline, cancelled)
            try:
                item = queue.get(timeout=0.05)
            except Empty:
                continue
            if item is None:
                break
            if isinstance(item, OSError):
                raise CaptureError("tshark_pipe", "Не удалось прочитать вывод TShark.")
            size += len(item)
            if size > max_bytes:
                raise CaptureError("output_limit", "Превышен лимит вывода TShark.")
            yield item
        while process.poll() is None:
            check_deadline(deadline, cancelled)
            done.wait(0.02)
        if process.returncode:
            raise CaptureError("tshark_exit", f"TShark завершился с кодом {process.returncode}. Проверьте дамп.")

    reader = Thread(target=read, name="TShark reader")
    reader.start()
    try:
        yield blocks()
    finally:
        done.set()
        if process.poll() is None:
            with suppress(ProcessLookupError):
                process.kill()
        process.wait()
        reader.join()
        process.stdout.close()


def version(executable, directory, deadline, cancelled):
    with output(executable, ("-v",), subprocess.DEVNULL, directory, deadline, cancelled, 64 * 1024) as blocks:
        banner = b"".join(blocks)
    match = re.match(rb"TShark \(Wireshark\) (\d+\.\d+\.\d+)", banner)
    if not match:
        raise CaptureError("tshark_version", "Не удалось подтвердить версию TShark.")
    return match[1].decode("ascii")


def packet_rows(executable, stream, directory, deadline, cancelled, max_bytes):
    # Do not let dissectors load keys, decompress HTTP content or write objects.
    args = ["-n", "-r", "-", "--disable-all-protocols"]
    for protocol in ("eth", "null", "sll", "vlan", "ip", "ipv6", "tcp"):
        args += ["--enable-protocol", protocol]
    args += ["-o", "tcp.desegment_tcp_streams:FALSE", "-o", "tcp.analyze_sequence_numbers:FALSE",
             "-o", "ip.defragment:FALSE", "-o", "ipv6.defragment:FALSE",
             "-T", "fields", "-E", "separator=/t", "-E", "occurrence=a"]
    for name in FIELDS:
        args += ["-e", name]
    with output(executable, args, stream, directory, deadline, cancelled, max_bytes) as blocks:
        remainder = b""
        for block in blocks:
            lines = (remainder + block).split(b"\n")
            remainder = lines.pop()
            if len(remainder) > FRAME_LINE_BYTES:
                raise CaptureError("frame_limit", "Строка TCP превышает предел размера кадра.")
            for line in lines:
                if len(line) > FRAME_LINE_BYTES:
                    raise CaptureError("frame_limit", "Строка TCP превышает предел размера кадра.")
                row = line.rstrip(b"\r").split(b"\t")
                if len(row) != len(FIELDS):
                    raise CaptureError("tshark_fields", "Неожиданный формат полей TShark.")
                yield row
        if remainder:
            raise CaptureError("tshark_fields", "TShark вернул незавершённую строку.")
