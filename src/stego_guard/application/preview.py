"""Bounded Pillow decoding for display only."""

from dataclasses import dataclass
from io import BytesIO
import os
from pathlib import Path
import stat
from struct import error as StructError

from PIL import Image, UnidentifiedImageError

from stego_guard.detector import InputLimits

from .contracts import FileStamp


DISPLAY_LIMIT = (960, 720)


@dataclass(frozen=True)
class Preview:
    stamp: FileStamp | None
    image: Image.Image | None = None
    format: str | None = None
    size: tuple[int, int] | None = None
    mode: str | None = None
    details: tuple[str, ...] = ()
    error: str | None = None


def current_stamp(path: Path):
    try:
        return FileStamp.from_stat(path.stat())
    except OSError:
        return None


def read_preview(path: Path, limits=InputLimits()) -> Preview:
    stamp = None
    metadata = {}
    try:
        info = path.stat()
        stamp = FileStamp.from_stat(info)
        if not stat.S_ISREG(info.st_mode):
            return Preview(stamp, error="Выберите обычный файл.")
        if stamp.size > limits.max_file_bytes:
            return Preview(stamp, error="Файл превышает лимит 32 МиБ.")
        with path.open("rb") as stream:
            opened = os.fstat(stream.fileno())
            if not stat.S_ISREG(opened.st_mode) or FileStamp.from_stat(opened) != stamp:
                return Preview(stamp, error="Файл изменился. Выберите его снова.")
            data = stream.read(limits.max_file_bytes + 1)
            final = FileStamp.from_stat(os.fstat(stream.fileno()))
        if final != stamp or len(data) != stamp.size or current_stamp(path) != stamp:
            return Preview(stamp, error="Файл изменился. Выберите его снова.")
        with Image.open(BytesIO(data), formats=("PNG", "JPEG")) as image:
            metadata = dict(format=image.format, size=image.size, mode=image.mode)
            if image.width * image.height > limits.max_pixels:
                return Preview(stamp, **metadata, error="Изображение превышает лимит 16 000 000 пикселей.")
            details = []
            if image.format == "JPEG":
                details.append("Прогрессивный JPEG" if image.info.get("progressive") else "Последовательный JPEG")
                details.append(f"{image.bits} бит на компонент")
            elif getattr(image, "n_frames", 1) > 1:
                details.append(f"Кадров: {image.n_frames}")
            display_mode = "RGBA" if "A" in image.getbands() or "transparency" in image.info else "RGB"
            image.thumbnail(DISPLAY_LIMIT, Image.Resampling.LANCZOS)
            return Preview(stamp, image.convert(display_mode), **metadata, details=tuple(details))
    except FileNotFoundError:
        error = "Файл отсутствует."
    except PermissionError:
        error = "Нет доступа к файлу."
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        error = "Изображение превышает лимит 16 000 000 пикселей."
    except UnidentifiedImageError:
        error = "Не удалось распознать PNG или JPEG."
    except (OSError, ValueError, SyntaxError, EOFError, IndexError, StructError, OverflowError, MemoryError):
        error = "Не удалось прочитать или декодировать изображение."
    return Preview(stamp, **metadata, error=error)
