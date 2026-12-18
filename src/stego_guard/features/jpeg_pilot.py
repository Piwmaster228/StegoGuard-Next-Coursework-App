"""Single-image descriptors and native JPEG inspection for stage 7.3.2."""

from functools import lru_cache
import hashlib
import io
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops


DECODER = "6b"
VERSIONS = {"J0": "jpeg_pixel_dct_luminance.v1", "J1": "jpeg_jrm_luminance.v1",
            "J2": "jpeg_dctr_luminance.v1"}
WIDTHS = {"J0": 576, "J1": 11255, "J2": 8000}
COMPONENTS = ("Y", "Cb", "Cr", "K")


class UnsupportedJPEG(ValueError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def jpeg_dependencies():
    import jpeglib
    import sealwatch as sw

    if jpeglib.version.get() != DECODER:
        jpeglib.version.set(DECODER)
    if sw.tools.get_backend() != sw.tools.BACKEND_RUST:
        sw.tools.set_backend(sw.tools.BACKEND_RUST)
    return jpeglib, sw


@lru_cache(maxsize=1)
def quality_tables():
    # Generate only the standard encoder's QF lookup tables in memory.
    # The IJG scaling rule starts from the two standard quality-50 tables.
    buffer = io.BytesIO()
    Image.new("RGB", (8, 8)).save(buffer, "JPEG", quality=50)
    with Image.open(buffer) as fixture:
        base = np.asarray(list(fixture.quantization.values()), dtype=np.int32).reshape(2, 8, 8)
    return {q: np.clip((base * (5000 // q if q < 50 else 200 - 2 * q) + 50) // 100, 1, 255)
            for q in range(1, 101)}


def identify_quality(tables):
    """Return all exact IJG matches based on active component tables."""
    if len(tables) not in (1, 3):
        return []
    return [q for q, standard in quality_tables().items()
            if all(np.array_equal(table, standard[int(i > 0)]) for i, table in enumerate(tables))]


def file_sha256(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_native(path):
    jpeglib, _ = jpeg_dependencies()
    with Image.open(path) as image:
        if image.format != "JPEG":
            raise UnsupportedJPEG("unsupported_format", f"Found {image.format}")
        if image.bits != 8:
            raise UnsupportedJPEG("unsupported_precision", f"Found {image.bits} bits")
        header = {"format": image.format, "bits": image.bits, "width": image.width, "height": image.height,
                  "mode": image.mode, "jpeg_scan": "progressive" if image.info.get("progressive") else "sequential",
                  "component_ids": [item[0] for item in image.layer]}
    jpeg = jpeglib.read_dct(path)
    count = jpeg.jpeg_color_space.channels
    names = COMPONENTS[:count] if jpeg.jpeg_color_space.name in ("JCS_GRAYSCALE", "JCS_YCbCr") else ()
    if not names or count != len(header["component_ids"]):
        raise UnsupportedJPEG("unsupported_components", str(jpeg.jpeg_color_space))
    components = {name: getattr(jpeg, name) for name in names}
    tables = [jpeg.get_component_qt(i) for i in range(count)]
    if (any(values is None or values.shape != (*jpeg.block_dims[i], 8, 8)
            for i, values in enumerate(components.values()))
            or any(t is None or t.shape != (8, 8) or np.any(t <= 0) for t in tables)):
        raise UnsupportedJPEG("unavailable_components", "Invalid DCT array or quantization table")
    sampling = jpeg.samp_factor.tolist()
    subsampling = {((1, 1), (1, 1), (1, 1)): "4:4:4", ((1, 2), (1, 1), (1, 1)): "4:2:2",
                   ((2, 1), (1, 1), (1, 1)): "4:4:0", ((2, 2), (1, 1), (1, 1)): "4:2:0",
                   ((1, 4), (1, 1), (1, 1)): "4:1:1"}.get(tuple(map(tuple, sampling)), "other")
    qf = identify_quality(tables)
    return header | {"colorspace": jpeg.jpeg_color_space.name, "components": count, "sampling_vh": sampling,
                     "subsampling": subsampling if count == 3 else "grayscale",
                     "qt_ids": jpeg.quant_tbl_no.tolist(), "quantization_tables": jpeg.qt.tolist(),
                     "active_quantization_tables": [t.tolist() for t in tables], "qf_candidates": qf,
                     "qf": qf[0] if len(qf) == 1 else None,
                     "dct_shapes": {name: list(values.shape) for name, values in components.items()},
                     "native_markers": [str(marker.type) for marker in jpeg.markers]}, components


def is_color(path, mode):
    if mode == "L":
        return False
    with Image.open(path) as image:
        r, g, b = image.convert("RGB").split()
        return bool(ImageChops.difference(r, g).getbbox() or ImageChops.difference(g, b).getbbox())


def pixel_dct(path):
    import torch

    from .diagnostics import block_dct
    from .signal_preservation import ac_statistics

    with Image.open(path) as image:
        image.draft("L", image.size)
        pixels = np.array(image, dtype=np.uint8)
    if pixels.ndim != 2:
        raise UnsupportedJPEG("unsupported_components", "Decoded luminance is unavailable")
    with torch.inference_mode():
        return ac_statistics(block_dct(torch.from_numpy(pixels)[None, None].float().div_(255)))[0].numpy()


def dctr_input(header, y, sw):
    qt = np.asarray(header["active_quantization_tables"][0])
    return sw.tools.jpeg.decompress(y=y, qt=qt)[:header["height"], :header["width"]] - 128


def extract(path, model, native=None, *, jrm_extractor=None):
    """Return schema, vector and parsed input, preserving the upstream feature order."""
    header, components = read_native(path) if native is None else native
    if min(header["width"], header["height"]) < 24:
        raise UnsupportedJPEG("unsupported_geometry", "JPEG pilot requires at least 24×24")
    if model == "J0":
        from .signal_preservation import feature_names

        schema = [(name, 1) for name in feature_names()["dct"]]
        vector = pixel_dct(path)
    else:
        _, sw = jpeg_dependencies()
        if model == "J1":
            features = (jrm_extractor or sw.jrm.extract)(components["Y"])
        elif model == "J2":
            qf = header["qf"]
            if qf is None:
                raise UnsupportedJPEG("unsupported_qf", "No unique IJG match for active quantization tables")
            q = min(8 * 50 / qf, 100) if qf < 50 else max(8 * (2 - qf / 50), .2)
            features = sw.dctr.extract(x=dctr_input(header, components["Y"], sw), q=q)
        else:
            raise ValueError(f"Unknown JPEG model {model}")
        schema = [(name, int(value.size)) for name, value in features.items()]
        vector = np.concatenate([value.ravel(order="C") for value in features.values()]).astype(np.float32)
    if not np.isfinite(vector).all() or vector.shape != (WIDTHS[model],):
        raise ValueError(f"Invalid {model} descriptor: {vector.shape}")
    return schema, vector, header


def integral_histogram(columns, T, absolute=False):
    """Exact integer histogram for the Sealwatch JRM half-integer bins."""
    low = 0 if absolute else -T
    bins = T - low + 1
    values = np.clip(columns, low, T) - low
    codes = values[:, 0] * bins + values[:, 1]
    return np.bincount(codes, minlength=bins * bins).reshape(bins, bins).astype(np.float64)


@lru_cache(maxsize=1)
def fast_jrm_implementation():
    """Bind the uncalibrated Sealwatch JRM to equivalent integer counting kernels."""
    from importlib import import_module
    from types import FunctionType

    jrm = import_module("sealwatch.jrm.jrm")
    integral = import_module("sealwatch.jrm.integral")
    normalize, symmetrize = integral.normalize, integral.sign_symmetrize

    def mode_columns(plane, targets):
        ny, nx = np.asarray(plane.shape) // 8 - targets.max(axis=0) // 8
        # Sample order has no effect on a histogram. The block grid stays intact.
        return np.stack([plane[a:a + 8 * ny:8, b:b + 8 * nx:8].ravel()
                         for a, b in targets], axis=1)

    def integral_features(absolute, differences, T):
        def hist(plane, dy, dx, bins):
            height, width = plane.shape
            ay, by, ax, bx = max(0, -dy), max(0, dy), max(0, -dx), max(0, dx)
            end_y, end_x = height - abs(dy), width - abs(dx)
            codes = bins * plane[ay:ay + end_y, ax:ax + end_x].astype(np.int16)
            codes += plane[by:by + end_y, bx:bx + end_x]
            omit = bins * bins
            if max(abs(dy), abs(dx)) < 8:
                # The validity test is periodic in the JPEG block size.
                for y0 in range(8):
                    if (y0 + ay) // 8 != (y0 + by) // 8:
                        codes[y0::8] = omit
                for x0 in range(8):
                    if (x0 + ax) // 8 != (x0 + bx) // 8:
                        codes[:, x0::8] = omit
            codes[-ay % 8::8, -ax % 8::8] = omit
            codes[-by % 8::8, -bx % 8::8] = omit
            return np.bincount(codes.ravel(), minlength=omit + 1)[:omit].reshape(bins, bins)

        features = {}
        clipped = np.clip(absolute, 0, T).astype(np.uint8)
        for name, offsets in integral.ABSOLUTE.items():
            frequency = sum(hist(clipped, dy, dx, T + 1) for dy, dx in offsets)
            features[f"Ax_T{T}_{name}"] = normalize(frequency.flatten(order="F").astype(float))
        for diff_name, plane in differences.items():
            clipped = (np.clip(plane, -T, T) + T).astype(np.uint8)
            for prefix, offsets in (("Df", integral.FREQUENCY), ("Ds", integral.SPATIAL)):
                for name, (dy, dx) in offsets.items():
                    features[f"{prefix}{diff_name}_T{T}_{name}"] = normalize(
                        symmetrize(hist(clipped, dy, dx, 2 * T + 1)))
        return features

    # Give the upstream functions private namespaces so concurrent jobs and other
    # Sealwatch users never see a modified module.
    by_mode = FunctionType(jrm._mode_specific_features.__code__,
                           vars(jrm) | {"cooccurrence": integral_histogram, "stack_columns": mode_columns})
    return FunctionType(jrm._extract_features.__code__,
                        vars(jrm) | {"_mode_specific_features": by_mode, "compute_integral_features": integral_features})


def fast_jrm(y):
    return fast_jrm_implementation()(y)
