"""Fixed FP32 representations for the stage 6.2 Train-only diagnostic."""

from __future__ import annotations

from functools import lru_cache
import math
import random

import torch
from torch import Tensor
from torch.nn import functional as F


# Cross-correlation kernels and divisors. These are diagnostic filters, not an SRM.
BASIC_KERNELS = {
    "first_x": (((0, 0, 0), (0, -1, 1), (0, 0, 0)), 1),
    "first_y": (((0, 0, 0), (0, -1, 0), (0, 1, 0)), 1),
    "first_diag": (((0, 0, 0), (0, -1, 0), (0, 0, 1)), 1),
    "second_x": (((0, 0, 0), (1, -2, 1), (0, 0, 0)), 2),
    "second_y": (((0, 1, 0), (0, -2, 0), (0, 1, 0)), 2),
    "laplace": (((0, 1, 0), (1, -4, 1), (0, 1, 0)), 4),
}
RICH_LIKE_KERNELS = {
    "second_diag": (((1, 0, 0), (0, -2, 0), (0, 0, 1)), 2),
    "square": (((-1, 2, -1), (2, -4, 2), (-1, 2, -1)), 8),
    "third_x": (((-1, 3, -3, 1, 0),), 4),
    "fourth_x": (((1, -4, 6, -4, 1),), 8),
    "second_x_stride2": (((1, 0, -2, 0, 1),), 2),
}
REPRESENTATIONS = {
    "luma_pixels": "Statistical vector over pixels Y or L",
    "rgb_pixels": "Independent RGB pixel statistics",
    "hpf_luma": "Six basic high-pass maps and their statistics",
    "rich_like_luma": "Five illustrative high-order/multiscale maps and horizontal co-occurrences",
    "rgb_residuals": "Independent RGB high-pass maps and statistics",
    "rgb_cross": "RGB differences, residual correlations and 3-way co-occurrences",
    "rgb_residuals_cross": "Independent RGB residual statistics with appended cross-channel statistics",
    "ycbcr_residuals": "High-pass maps from decoded-RGB YCbCr",
    "pixel_dct_luma": "8x8 DCT of decoded luma, including AC statistics",
    "pixel_dct_ycbcr": "8x8 DCT of decoded-RGB YCbCr, including per-channel AC statistics",
    "haar_luma": "One-level orthonormal Haar transform of decoded luma",
}
RGB_ONLY = {"rgb_pixels", "rgb_residuals", "rgb_cross", "rgb_residuals_cross",
            "ycbcr_residuals", "pixel_dct_ycbcr"}
PATCH_REPRESENTATIONS = ("hpf_luma", "pixel_dct_luma", "rgb_cross")
HISTOGRAM_EDGES = (-0.125, -0.03125, -0.0078125, 0.0078125, 0.03125, 0.125)
TERNARY_THRESHOLD = 1.5 / 255
CORRELATION_VARIANCE_FLOOR = 1e-8
LUMA_WEIGHTS = (0.299, 0.587, 0.114)
Box = tuple[int, int, int, int]


def luma(x: Tensor, *, weights: Tensor | None = None) -> Tensor:
    if x.shape[1] == 1:
        return x
    if weights is None:
        weights = x.new_tensor(LUMA_WEIGHTS)
    return (x * weights.view(1, 3, 1, 1)).sum(1, keepdim=True)


def ycbcr(x: Tensor) -> Tensor:
    """Full-range floating Y' and centered Cb/Cr from decoded RGB."""
    y = luma(x)
    return torch.cat((y, (x[:, 2:3] - y) / 1.772, (x[:, 0:1] - y) / 1.402), dim=1)


@lru_cache(maxsize=8)
def filter_weights(bank: str, channels: int, device: torch.device) -> Tensor:
    entries = BASIC_KERNELS if bank == "basic" else RICH_LIKE_KERNELS
    side = 3 if bank == "basic" else 5
    weights = torch.zeros((len(entries), 1, side, side), dtype=torch.float32)
    for i, (kernel, divisor) in enumerate(entries.values()):
        height, width = len(kernel), len(kernel[0])
        top, left = (side - height) // 2, (side - width) // 2
        weights[i, 0, top:top + height, left:left + width] = torch.tensor(kernel) / divisor
    return weights.repeat(channels, 1, 1, 1).to(device)


def high_pass(x: Tensor, bank: str = "basic") -> Tensor:
    """Channel-wise valid cross-correlation with a common crop per bank."""
    return F.conv2d(x, filter_weights(bank, x.shape[1], x.device), groups=x.shape[1])


def correlation(left: Tensor, right: Tensor) -> Tensor:
    left = left.flatten(2)
    right = right.flatten(2)
    left = left - left.mean(-1, keepdim=True)
    right = right - right.mean(-1, keepdim=True)
    energy = ((left.square().mean(-1) + CORRELATION_VARIANCE_FLOOR)
              * (right.square().mean(-1) + CORRELATION_VARIANCE_FLOOR)).sqrt()
    return (left * right).mean(-1) / energy


def moments(maps: Tensor) -> Tensor:
    values = maps.flatten(2)
    mean = values.mean(-1)
    centered = values - mean.unsqueeze(-1)
    variance = centered.square().mean(-1)
    std = variance.sqrt()
    standardized = centered / std.clamp_min(1e-7).unsqueeze(-1)
    quantile_samples = values[..., ::(values.shape[-1] + 4095) // 4096].contiguous()
    quantiles = torch.quantile(quantile_samples, values.new_tensor([0.1, 0.5, 0.9]), dim=-1)
    stats = (mean, variance, std, values.abs().mean(-1), standardized.pow(3).mean(-1),
             torch.where(std > 1e-7, standardized.pow(4).mean(-1) - 3, 0), *quantiles.unbind())
    return torch.stack(stats, dim=-1).flatten(1)


def count_categories(indices: Tensor, bins: int) -> Tensor:
    values = indices.flatten(2)
    counts = torch.zeros((*values.shape[:2], bins), dtype=torch.int64, device=values.device)
    counts.scatter_add_(2, values, torch.ones_like(values))
    return (counts.float() / values.shape[-1]).flatten(1)


def ternary(x: Tensor) -> Tensor:
    return (x > TERNARY_THRESHOLD).long() + (x >= -TERNARY_THRESHOLD).long()


def residual_vector(maps: Tensor, *, cooccurrence: bool = False) -> Tensor:
    hist = count_categories(torch.bucketize(maps, maps.new_tensor(HISTOGRAM_EDGES)), 7)
    horizontal = correlation(maps[..., :-1], maps[..., 1:])
    vertical = correlation(maps[..., :-1, :], maps[..., 1:, :])
    features = [moments(maps), hist, horizontal, vertical]
    if cooccurrence:
        codes = ternary(maps)
        features.append(count_categories(3 * codes[..., :-1] + codes[..., 1:], 9))
    return torch.cat(features, dim=1)


def rgb_cross(x: Tensor, maps: Tensor) -> tuple[Tensor, Tensor]:
    differences = torch.stack((x[:, 0] - x[:, 1], x[:, 0] - x[:, 2], x[:, 1] - x[:, 2]), 1)
    # One same-site triplet is enough to test the cross-channel idea without constructing CRMQ1.
    residuals = maps[:, ::len(BASIC_KERNELS)].contiguous()
    r, g, b = ternary(residuals).unbind(1)
    joint = count_categories((9 * r + 3 * g + b).unsqueeze(1), 27)
    left, right = [0, 0, 1], [1, 2, 2]
    return residuals, torch.cat((moments(differences), correlation(x[:, left], x[:, right]),
                                correlation(residuals[:, left], residuals[:, right]), joint), dim=1)


@lru_cache(maxsize=4)
def dct_basis(device: torch.device) -> Tensor:
    x = torch.arange(8, dtype=torch.float64)
    scale = torch.full((8, 1), 0.5, dtype=torch.float64)
    scale[0] = 1 / math.sqrt(8)
    return (scale * torch.cos(math.pi * x[:, None] * (x + 0.5) / 8)).float().to(device)


def block_dct(x: Tensor, level: float | Tensor = 0.5, *, basis: Tensor | None = None) -> Tensor:
    """Orthogonal DCT-II of decoded pixels, with right/bottom truncation to complete blocks."""
    blocks = (x - level).unfold(-2, 8, 8).unfold(-2, 8, 8)
    if basis is None:
        basis = dct_basis(x.device)
    return (basis @ blocks) @ basis.T


def dct_vector(coefficients: Tensor) -> Tensor:
    ac = coefficients.flatten(-2)[..., 1:]
    # A continuous near-zero statistic avoids treating FP32 rounding at one threshold as signal.
    magnitude = ac.abs()
    by_mode = (magnitude.mean((2, 3)), ac.var((2, 3), correction=0).sqrt(),
               (1 - 255 * magnitude).clamp_min(0).mean((2, 3)))
    bands = torch.arange(8, device=ac.device)
    order = (bands[:, None] + bands).flatten()[1:]
    features = [m.flatten(1) for m in by_mode]
    for mask in (order <= 3, (order > 3) & (order <= 7), order > 7):
        band = ac[..., mask]
        features.extend((band.abs().mean((2, 3, 4)),
                         correlation(band[:, :, :, :-1], band[:, :, :, 1:]),
                         correlation(band[:, :, :-1], band[:, :, 1:])))
    return torch.cat(features, dim=1)


def haar(x: Tensor) -> Tensor:
    """Orthonormal LL, LH, HL, HH, concatenated channel-wise within each band."""
    h, w = x.shape[-2:]
    x = x[..., :h - h % 2, :w - w % 2]
    a, b = x[..., ::2, ::2], x[..., ::2, 1::2]
    c, d = x[..., 1::2, ::2], x[..., 1::2, 1::2]
    return torch.cat(((a + b + c + d) / 2, (a - b + c - d) / 2,
                      (a + b - c - d) / 2, (a - b - c + d) / 2), dim=1)


def extract(name: str, x: Tensor) -> tuple[Tensor, Tensor]:
    """Return (maps, vector) for a BxCxHxW FP32 batch in [0,1], H/W >= 16."""
    if (x.ndim != 4 or x.dtype != torch.float32 or x.shape[1] not in (1, 3)
            or min(x.shape[-2:]) < 16 or (name in RGB_ONLY and x.shape[1] != 3)):
        raise ValueError(f"Unsupported image batch for {name}: {tuple(x.shape)}, {x.dtype}")
    if name in ("rgb_cross", "rgb_residuals_cross"):
        maps = high_pass(x)
        residuals, cross = rgb_cross(x, maps)
        if name == "rgb_cross":
            return residuals, cross
        return maps, torch.cat((residual_vector(maps), cross), dim=1)
    if name in ("luma_pixels", "rgb_pixels"):
        maps = luma(x) if name == "luma_pixels" else x
        return maps, moments(maps)
    if name in ("hpf_luma", "rich_like_luma", "rgb_residuals", "ycbcr_residuals"):
        channels = x if name == "rgb_residuals" else ycbcr(x) if name == "ycbcr_residuals" else luma(x)
        rich_like = name == "rich_like_luma"
        maps = high_pass(channels, "rich_like" if rich_like else "basic")
        return maps, residual_vector(maps, cooccurrence=rich_like)
    if name in ("pixel_dct_luma", "pixel_dct_ycbcr"):
        if name == "pixel_dct_luma":
            maps = block_dct(luma(x))
        else:
            maps = block_dct(ycbcr(x), x.new_tensor([0.5, 0, 0]).view(1, 3, 1, 1))
        return maps, dct_vector(maps)
    if name == "haar_luma":
        maps = haar(luma(x))
        return maps, moments(maps)
    raise ValueError(f"Unknown representation {name!r}")


def patch_windows(width: int, height: int, size: int, alignment: tuple[int, int], *,
                  seed: int, cover_id: str, count: int, epoch: int = 0,
                  disjoint: bool = False) -> list[Box]:
    """Plan an ordered set of unique windows, independent of the image and label."""
    if size > min(width, height):
        return []
    ax, ay = alignment
    if count < 0 or size < 1 or min(ax, ay) < 1:
        raise ValueError("Invalid patch count, size or alignment")
    rng = random.Random(f"stegoguard-features-v1:{seed}:{epoch}:{cover_id}:{size}:{disjoint}")
    sx, sy = (math.ceil(size / ax) * ax, math.ceil(size / ay) * ay) if disjoint else alignment
    x0 = rng.randrange(min(sx - 1, (width - size) % sx) // ax + 1) * ax if disjoint else 0
    y0 = rng.randrange(min(sy - 1, (height - size) % sy) // ay + 1) * ay if disjoint else 0
    nx, ny = (width - size - x0) // sx + 1, (height - size - y0) // sy + 1
    left_top = ((x0 + (index % nx) * sx, y0 + (index // nx) * sy)
                for index in rng.sample(range(nx * ny), min(count, nx * ny)))
    return [(left, top, left + size, top + size) for left, top in left_top]


def union_pixels(boxes: list[Box]) -> int:
    edges = sorted({x for box in boxes for x in (box[0], box[2])})
    area = 0
    for left, right in zip(edges, edges[1:]):
        bottom = 0
        for top, end in sorted((t, b) for x1, t, x2, b in boxes if x1 <= left and right <= x2):
            area += (right - left) * max(0, end - max(top, bottom))
            bottom = max(bottom, end)
    return area
