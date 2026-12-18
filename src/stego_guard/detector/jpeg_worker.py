"""Persistent, isolated libjpeg reader with a bounded non-pickle wire format."""

from concurrent.futures import ThreadPoolExecutor, TimeoutError
from contextlib import suppress
import json
from math import isfinite
import os
from pathlib import Path
import subprocess
import sys
import sysconfig
from tempfile import TemporaryDirectory
from threading import TIMEOUT_MAX

import numpy as np

from .contracts import DetectionFailure
from .features import jpeg_vector
from ..features.jpeg_pilot import UnsupportedJPEG, WIDTHS


HEADER_LIMIT = 128 * 1024
VECTOR_BYTES = 4 * WIDTHS["J1"]
WORKER_TIMEOUT_SECONDS = 60
ERROR_REPLY = "jpeg_decode_or_extract_error"
UNSUPPORTED_REPLIES = {"unsupported_format", "unsupported_precision", "unsupported_components",
                       "unavailable_components", "unsupported_geometry"}


def validate_timeout(seconds):
    if type(seconds) not in (int, float) or not 0 < seconds <= TIMEOUT_MAX or not isfinite(seconds):
        raise ValueError("JPEG timeout must be a finite positive interval supported by the platform")
    return seconds


def serve(path):
    # Keep native diagnostics and incidental Python output away from the protocol.
    with os.fdopen(os.dup(sys.stdout.fileno()), "wb") as target, open(os.devnull, "wb") as sink:
        os.dup2(sink.fileno(), sys.stdout.fileno())
        while sys.stdin.buffer.readline() == b"analyze\n":
            vector = None
            try:
                blocks, vector, key = jpeg_vector(path)
                reply = {"blocks": blocks, "profile": key}
            except UnsupportedJPEG as exc:
                reply = {"unsupported": exc.status}
            except (OSError, ValueError, RuntimeError, SyntaxError, EOFError, IndexError):
                reply = {"error": ERROR_REPLY}
            encoded = json.dumps(reply, ensure_ascii=True).encode("ascii")
            target.write(encoded + b"\n")
            if vector is not None:
                target.write(vector.astype("<f4", copy=False).tobytes())
            target.flush()


class JpegWorker:
    def __init__(self, timeout_seconds=WORKER_TIMEOUT_SECONDS):
        self._timeout_seconds = validate_timeout(timeout_seconds)
        self._directory = None
        self._process = None
        self._io = ThreadPoolExecutor(max_workers=1)

    def _start(self, snapshot):
        source = str(Path(__file__).resolve().parents[2])
        # Windows venv launchers can outlive or be detached from the real
        # decoder interpreter. Own the decoder process and its pipes directly.
        if os.name == "nt":
            executable = sys._base_executable
            paths = sysconfig.get_paths()
            package_paths = list(dict.fromkeys((paths["purelib"], paths["platlib"])))
            options = ["-I", "-S"]
        else:
            executable = sys.executable
            package_paths = []
            options = ["-I"]
        code = ("import sys; sys.path[0:0] = sys.argv[2:]; "
                "from stego_guard.detector.jpeg_worker import serve; serve(sys.argv[1])")
        env = os.environ | dict(OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1", OMP_NUM_THREADS="1",
                                TEMP=self._directory.name, TMP=self._directory.name, TMPDIR=self._directory.name)
        self._process = subprocess.Popen(
            [executable, *options, "-c", code, str(snapshot), source, *package_paths],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )

    def _exchange(self, process):
        process.stdin.write(b"analyze\n")
        process.stdin.flush()
        line = process.stdout.readline(HEADER_LIMIT + 1)
        if not line.endswith(b"\n") or len(line) > HEADER_LIMIT:
            raise ValueError("Invalid native worker reply")
        reply = json.loads(line)
        if not isinstance(reply, dict):
            raise ValueError("Invalid native worker reply")
        if reply.keys() == {"error"} and reply["error"] == ERROR_REPLY:
            return reply, None
        if (reply.keys() == {"unsupported"} and isinstance(reply["unsupported"], str)
                and reply["unsupported"] in UNSUPPORTED_REPLIES):
            return reply, None
        if reply.keys() != {"blocks", "profile"}:
            raise ValueError("Invalid native worker reply")
        blocks, profile = reply["blocks"], reply["profile"]
        if (not isinstance(blocks, list) or not blocks
                or any(not isinstance(block, list) or len(block) != 2 or not isinstance(block[0], str)
                       or type(block[1]) is not int or block[1] < 1 for block in blocks)
                or sum(block[1] for block in blocks) != WIDTHS["J1"]
                or not isinstance(profile, list) or len(profile) != 5
                or not isinstance(profile[0], str) or type(profile[1]) is not int
                or not isinstance(profile[2], str) or (profile[3] is not None and type(profile[3]) is not int)
                or profile[4] not in ("sequential", "progressive")):
            raise ValueError("Invalid native worker descriptor")
        data = process.stdout.read(VECTOR_BYTES)
        if len(data) != VECTOR_BYTES:
            raise ValueError("Incomplete native worker vector")
        return reply, np.frombuffer(data, dtype="<f4")

    def vector(self, data):
        if b"\xff\xd9" not in data:
            raise DetectionFailure("jpeg_decode_or_extract_error", "JPEG data is invalid or truncated.")
        pending = None
        snapshot = None
        try:
            if self._directory is None:
                self._directory = TemporaryDirectory(prefix="stegoguard-jpeg-")
            snapshot = Path(self._directory.name) / "input.jpg"
            snapshot.write_bytes(data)
            if self._process is None:
                self._start(snapshot)
            pending = self._io.submit(self._exchange, self._process)
            reply, vector = pending.result(timeout=self._timeout_seconds)
        except TimeoutError as exc:
            self._stop(pending)
            raise DetectionFailure("jpeg_worker_timeout", "The native JPEG worker exceeded its response timeout.") from exc
        except (OSError, ValueError) as exc:
            self._stop(pending)
            raise DetectionFailure("jpeg_worker_failure", "The native JPEG worker failed to return a valid response.") from exc
        finally:
            if snapshot is not None:
                snapshot.unlink(missing_ok=True)
        if "unsupported" in reply:
            raise DetectionFailure(reply["unsupported"], "Native JPEG components are unsupported.", unsupported=True)
        if "error" in reply:
            raise DetectionFailure(reply["error"], "JPEG decoding or feature extraction failed.")
        return [tuple(block) for block in reply["blocks"]], vector, reply["profile"]

    def _stop(self, pending=None):
        process, self._process = self._process, None
        if process is not None:
            if process.poll() is None:
                process.kill()
            process.wait()
            if pending is not None:
                # Killing the process unblocks the pipe reader before the handles close.
                try:
                    pending.result()
                except (OSError, ValueError):
                    pass
            with suppress(OSError):
                process.stdin.close()
            process.stdout.close()
        directory, self._directory = self._directory, None
        if directory is not None:
            directory.cleanup()

    def close(self):
        self._stop()
        self._io.shutdown()
