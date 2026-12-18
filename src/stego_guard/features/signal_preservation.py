"""Fixed diagnostic statistics for stage 7.2.3.1."""

import torch

from .diagnostics import (BASIC_KERNELS, RICH_LIKE_KERNELS, block_dct, count_categories, dct_vector,
                          high_pass, luma, residual_vector)


DIMENSIONS = {"m0": 522, "basic": 126, "dct": 576, "cooc": 300, "rich": 105, "m0_cooc": 822}
POOLING = {"mean": 64, "mean_abs": 64, "std": 64, "rms": 64, "mean_std": 128, "mean_std_abs": 192}
AC_HIST_EDGES = (0.25, 1, 2, 4)
CONTENT = ("mean_luma", "pixel_variance", "mean_local_std", "edge_rms", "mean_abs_basic_residual")


def quantize_residuals(maps_8bit):
    """Round FP32 responses in 8-bit units, saturating them to five levels."""
    return maps_8bit.round().clamp(-2, 2).to(torch.int64)


def cooccurrences(maps_8bit):
    """Ordered pairs over valid horizontal and vertical neighbours."""
    if maps_8bit.ndim != 4 or min(maps_8bit.shape[-2:]) < 2:
        raise ValueError("Co-occurrence requires maps with two spatial positions per direction")
    values = quantize_residuals(maps_8bit) + 2
    horizontal = count_categories(5 * values[..., :-1] + values[..., 1:], 25)
    vertical = count_categories(5 * values[..., :-1, :] + values[..., 1:, :], 25)
    return torch.cat((horizontal, vertical), dim=1)


def residual_statistics(maps):
    flat = maps.flatten(2)
    rms = flat.square().mean(-1).sqrt()
    zero = (flat == 0).float().mean(-1)
    small_nonzero = ((flat != 0) & (flat.abs() <= 1 / 255)).float().mean(-1)
    return torch.cat((residual_vector(maps), rms, zero, small_nonzero), dim=1)


def ac_statistics(coefficients):
    ac = coefficients[:, 0].flatten(-2)[..., 1:].movedim(-1, 1).flatten(2)
    energy = ac.square().mean(-1)
    edges = ac.new_tensor(AC_HIST_EDGES)
    hist = count_categories(torch.bucketize(ac.abs().mul(255), edges), len(AC_HIST_EDGES) + 1)
    return torch.cat((dct_vector(coefficients), energy, hist), dim=1)


def image_statistics(y, maps):
    """Photometric covariates for post-hoc content analysis."""
    pixels = y.flatten(1)
    blocks = y.unfold(-2, 8, 8).unfold(-2, 8, 8).flatten(-2)
    edges_x = (y[..., 1:] - y[..., :-1]).square().flatten(1).mean(1)
    edges_y = (y[..., 1:, :] - y[..., :-1, :]).square().flatten(1).mean(1)
    return torch.stack((pixels.mean(1), pixels.var(1, correction=0),
                        blocks.std(-1, correction=0).flatten(1).mean(1),
                        ((edges_x + edges_y) / 2).sqrt(),
                        maps.abs().flatten(1).mean(1)), dim=1)


def extract_handcrafted(images, *, extended):
    """M0's existing order plus separate, registered experimental families."""
    if (images.dtype != torch.float32 or images.ndim != 4 or images.shape[1] not in (1, 3)
            or min(images.shape[-2:]) < 16):
        raise ValueError("Expected FP32 NCHW native crops of at least 16×16")
    rgb = images.repeat(1, 3, 1, 1) if images.shape[1] == 1 else images
    rgb_maps = high_pass(rgb)
    coefficients = block_dct(luma(rgb))
    result = {"m0": torch.cat((residual_vector(rgb_maps), dct_vector(coefficients)), dim=1)}
    y = luma(images)
    maps = rgb_maps[:, :6] if images.shape[1] == 1 else high_pass(y)
    if extended:
        result.update(basic=residual_statistics(maps), dct=ac_statistics(coefficients),
                      rich=residual_statistics(high_pass(y, "rich_like")),
                      cooc=cooccurrences(high_pass(y * 255)))
    return result, image_statistics(y, maps), maps


def pooling_statistics(maps):
    """Per-channel population statistics on frozen, pre-GAP FP32 activations."""
    if maps.ndim != 4 or maps.dtype != torch.float32 or not maps.shape[-2] or not maps.shape[-1]:
        raise ValueError("Expected nonempty FP32 spatial feature maps")
    flat = maps.flatten(2)
    std, mean = torch.std_mean(flat, dim=-1, correction=0)
    mean_abs = flat.abs().mean(-1)
    # Scaling by the channel maximum keeps the RMS computation finite for large inputs.
    scale = flat.abs().amax(-1)
    rms = (flat / torch.where(scale == 0, 1, scale).unsqueeze(-1)).square().mean(-1).sqrt() * scale
    return {"mean": mean, "mean_abs": mean_abs, "std": std, "rms": rms,
            "mean_std": torch.cat((mean, std), dim=1),
            "mean_std_abs": torch.cat((mean, std, mean_abs), dim=1)}


def residual_names(filters, *, augmented=False):
    names = [f"moment/{name}/{stat}" for name in filters for stat in
             ("mean", "var", "std", "mean_abs", "skew", "excess", "q10", "q50", "q90")]
    names += [f"hist/{name}/{i}" for name in filters for i in range(7)]
    names += [f"correlation/{axis}/{name}" for axis in ("horizontal", "vertical") for name in filters]
    if augmented:
        names += [f"{stat}/{name}" for stat in ("rms", "zero", "small_nonzero_le1") for name in filters]
    return names


def feature_names():
    modes = [f"{u},{v}" for u in range(8) for v in range(8) if u or v]
    dct = [f"ac/{stat}/{mode}" for stat in ("mean_abs", "std", "near_zero") for mode in modes]
    dct += [f"ac_band/{band}/{stat}" for band in ("le3", "4to7", "ge8")
            for stat in ("mean_abs", "corr_horizontal", "corr_vertical")]
    cooc = [f"{axis}/{name}/{a},{b}" for axis in ("horizontal", "vertical") for name in BASIC_KERNELS
            for a in range(-2, 3) for b in range(-2, 3)]
    m0 = residual_names([f"{c}/{name}" for c in "RGB" for name in BASIC_KERNELS]) + dct
    return {"m0": m0, "basic": residual_names(BASIC_KERNELS, augmented=True),
            "rich": residual_names(RICH_LIKE_KERNELS, augmented=True),
            "dct": dct + [f"ac/energy/{mode}" for mode in modes]
            + [f"ac/hist_abs/{mode}/{i}" for mode in modes for i in range(5)],
            "cooc": cooc, "m0_cooc": m0 + cooc}
