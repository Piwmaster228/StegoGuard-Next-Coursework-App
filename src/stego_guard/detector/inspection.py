"""Bound and inspect the submitted bytes before decoding any feature input."""

from io import BytesIO
import os
from pathlib import Path
import stat
from struct import error as StructError, unpack_from
import warnings
from zlib import decompressobj, error as ZlibError

from PIL import Image, UnidentifiedImageError

from .contracts import DetectionFailure, InputLimits


PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
ADAM7 = ((0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4),
         (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2))


def verify_png_raster(data, width, height, end):
    """Check that the grayscale zlib stream contains exactly the declared scanlines."""
    if data[28]:
        remaining = sum(((width - x + dx - 1) // dx + 1) * ((height - y + dy - 1) // dy)
                        for x, y, dx, dy in ADAM7)
    else:
        remaining = height * (width + 1)
    decoder = decompressobj()
    view = memoryview(data)
    offset = len(PNG_SIGNATURE)
    while offset < end - 8:
        length, chunk = unpack_from(">I4s", view, offset)
        start = offset + 8
        offset = start + length + 4
        if offset > end - 8:
            raise ValueError("Invalid PNG chunk extent")
        if chunk == b"IDAT":
            remaining -= len(decoder.decompress(view[start:start + length], remaining + 1))
            if remaining < 0 or decoder.unused_data or decoder.unconsumed_tail:
                raise ValueError("PNG raster exceeds the declared dimensions")
    if remaining or not decoder.eof:
        raise ValueError("PNG raster is incomplete")


def snapshot(path: Path, limits: InputLimits):
    try:
        info = path.stat()
        if not stat.S_ISREG(info.st_mode):
            raise DetectionFailure("not_regular_file", "Input must be a regular file.")
        if info.st_size > limits.max_file_bytes:
            raise DetectionFailure("file_size_limit", "Input exceeds the file size limit.", unsupported=True)
        with path.open("rb") as stream:
            opened = os.fstat(stream.fileno())
            if not stat.S_ISREG(opened.st_mode):
                raise DetectionFailure("not_regular_file", "Input must be a regular file.")
            if opened.st_size > limits.max_file_bytes:
                raise DetectionFailure("file_size_limit", "Input exceeds the file size limit.", unsupported=True)
            data = stream.read(limits.max_file_bytes + 1)
            final = os.fstat(stream.fileno())
    except FileNotFoundError as exc:
        raise DetectionFailure("file_not_found", "Input file is missing.") from exc
    except (OSError, ValueError) as exc:
        raise DetectionFailure("file_read_error", "Input file cannot be accessed.") from exc
    if len(data) > limits.max_file_bytes:
        raise DetectionFailure("file_size_limit", "Input exceeds the file size limit.", unsupported=True)
    if len(data) != opened.st_size or (opened.st_size, opened.st_mtime_ns) != (final.st_size, final.st_mtime_ns):
        raise DetectionFailure("incomplete_file_read", "Input changed or could not be read completely.")
    return data


def inspect(data: bytes, limits: InputLimits, details: dict):
    expected = None
    if data.startswith(PNG_SIGNATURE) or (data and PNG_SIGNATURE.startswith(data)) or data.startswith(b"\x89PNG"):
        expected = "PNG"
    elif data.startswith(b"\xff\xd8"):
        expected = "JPEG"
    details["file_format"] = expected
    stream = BytesIO(data)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            image = Image.open(stream, formats=[expected] if expected else None)
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise DetectionFailure("pixel_limit", "Image exceeds the decoded pixel limit.", unsupported=True) from exc
    except UnidentifiedImageError as exc:
        known_other = (data.startswith((b"GIF87a", b"GIF89a", b"BM", b"II*\0", b"MM\0*"))
                       or (data.startswith(b"RIFF") and data[8:12] == b"WEBP"))
        if expected or known_other or not data:
            raise DetectionFailure("invalid_image_header", "Image header is invalid or truncated.") from exc
        raise DetectionFailure("unsupported_format", "Input format is unsupported.", unsupported=True) from exc
    except (OSError, ValueError, SyntaxError, EOFError, IndexError, OverflowError, StructError) as exc:
        raise DetectionFailure("invalid_image_header", "Image header is invalid or truncated.") from exc
    with image:
        details.update(file_format=image.format, image_width=image.width, image_height=image.height,
                       image_mode=image.mode)
        if image.width * image.height > limits.max_pixels:
            raise DetectionFailure("pixel_limit", "Image exceeds the decoded pixel limit.", unsupported=True)
        if image.format == "PNG":
            precision, color_type = data[24:26]
            if (precision, color_type, image.mode) != (8, 0, "L") or "transparency" in image.info:
                raise DetectionFailure("unsupported_png_mode", "PNG requires native opaque 8-bit grayscale.",
                                       unsupported=True)
            if image.size != (512, 512):
                raise DetectionFailure("unsupported_geometry", "Spatial PNG requires 512 by 512 pixels.",
                                       unsupported=True)
            if getattr(image, "n_frames", 1) != 1 or image.get_format_mimetype() == "image/apng":
                raise DetectionFailure("unsupported_animation", "Animated PNG is unsupported.", unsupported=True)
            try:
                image.verify()
                position = stream.tell()
                if data[position - 8:position] != b"\0\0\0\0IEND" or stream.read(4) != b"\xaeB\x60\x82":
                    raise ValueError("Invalid PNG IEND")
                verify_png_raster(data, image.width, image.height, position)
            except (OSError, ValueError, SyntaxError, EOFError, IndexError, StructError, ZlibError) as exc:
                raise DetectionFailure("image_decode_error", "PNG data is invalid or truncated.") from exc
        elif image.format == "JPEG":
            if image.bits != 8 or image.mode not in ("L", "RGB") or len(image.layer) not in (1, 3):
                raise DetectionFailure("unsupported_jpeg_components", "JPEG requires 8-bit grayscale or YCbCr.",
                                       unsupported=True)
            if min(image.size) < 24:
                raise DetectionFailure("unsupported_geometry", "JPEG dimensions must both be at least 24 pixels.",
                                       unsupported=True)
        else:
            raise DetectionFailure("unsupported_format", "Input format is unsupported.", unsupported=True)
    return details["file_format"]
