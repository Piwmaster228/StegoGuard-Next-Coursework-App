"""Adapters around the existing SRMQ1 and native JRM extractors."""

from io import BytesIO

import numpy as np
from PIL import Image

from ..features.jpeg_pilot import extract, fast_jrm, read_native


def spatial_vector(data):
    import sealwatch as sw

    with Image.open(BytesIO(data), formats=["PNG"]) as image:
        pixels = np.array(image, dtype=np.uint8)
    sw.tools.set_backend(sw.BACKEND_RUST)
    features = sw.srmq1.extract(pixels)
    schema = [(name, value.size) for name, value in features.items()]
    vector = np.concatenate([value.ravel(order="C") for value in features.values()]).astype(np.float32)
    return schema, vector


def jpeg_header_key(info):
    return [info["colorspace"], info["components"], info["subsampling"], info["qf"], info["jpeg_scan"]]


def jpeg_vector(path):
    # Validate the entropy stream before crossing into libjpeg. Only the native
    # coefficient path below supplies classifier features.
    with Image.open(path, formats=["JPEG"]) as image:
        tables = image.quantization
        if any(table_id not in tables or len(tables[table_id]) != 64 or min(tables[table_id]) <= 0
               for _, _, _, table_id in image.layer):
            raise ValueError("Invalid active JPEG quantization table")
        image.draft("L", image.size)
        image.load()
    native = read_native(path)
    schema, vector, info = extract(path, "J1", native, jrm_extractor=fast_jrm)
    return schema, vector, jpeg_header_key(info)
