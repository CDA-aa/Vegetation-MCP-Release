"""Opacity-mask leaf cards and pixel-aligned silhouette comparisons."""

import json
import math
from pathlib import Path
from typing import Literal

import numpy as np
from mcp.types import ToolAnnotations
from PIL import Image

Channel = Literal["auto", "alpha", "luma"]


def _local(value):
    path = Path(value)
    if not path.is_absolute() or path.anchor.startswith(("\\\\", "//")):
        raise ValueError("Use an absolute local path")
    return path


def _load(path, threshold, channel):
    if not 1 <= threshold <= 255 or channel not in ("auto", "alpha", "luma"):
        raise ValueError("Use a threshold in 1..255 and auto, alpha or luma")
    with Image.open(path) as src:
        if max(src.size) > 8192:
            raise ValueError("Use a mask no larger than 8192 pixels per side")
        has_alpha = "A" in src.getbands() or "transparency" in src.info
        if channel == "alpha" and not has_alpha:
            raise ValueError("No alpha channel in this image")
        if has_alpha and channel != "luma":
            alpha = src.convert("RGBA").getchannel("A")
            if channel == "alpha" or alpha.getextrema()[0] < 255:
                return np.asarray(alpha) >= threshold
        if src.mode.startswith("I;16"):
            return np.asarray(src) >= threshold * 257
        return np.asarray(src.convert("L")) >= threshold


def _components(mask, min_pixels):
    """8-connected row runs; inclusive start and exclusive end x coordinates."""
    parents, spans, previous = [], [], []

    def find(i):
        while parents[i] != i:
            parents[i] = parents[parents[i]]
            i = parents[i]
        return i

    for y, row in enumerate(mask):
        edges = np.flatnonzero(np.diff(row, prepend=False, append=False)).tolist()
        current = []
        j = 0
        for left, right in zip(edges[::2], edges[1::2]):
            i = len(spans)
            if i >= 400_000:
                raise ValueError("Too many runs to split; clean noise or use a merged card")
            spans.append((y, left, right))
            parents.append(i)
            current.append((left, right, i))
            while j < len(previous) and previous[j][1] < left:
                j += 1
            k = j
            while k < len(previous) and previous[k][0] <= right:
                a, b = find(i), find(previous[k][2])
                parents[max(a, b)] = min(a, b)
                k += 1
        previous = current

    grouped = {}
    for i, span in enumerate(spans):
        grouped.setdefault(find(i), []).append(span)
    for runs in grouped.values():
        if sum(r - l for _, l, r in runs) < min_pixels:
            continue
        x0, x1 = min(s[1] for s in runs), max(s[2] for s in runs)
        y0, y1 = runs[0][0], runs[-1][0] + 1
        region = np.zeros((y1 - y0, x1 - x0), bool)
        for y, left, right in runs:
            region[y - y0, left - x0:right - x0] = True
        yield x0, y0, region


def _regions(mask, split, min_pixels):
    if split:
        yield from _components(mask, min_pixels)
    else:
        xs = np.flatnonzero(mask.any(axis=0))
        ys = np.flatnonzero(mask.any(axis=1))
        if xs.size:
            yield int(xs[0]), int(ys[0]), mask[ys[0]:ys[-1]+1, xs[0]:xs[-1]+1]


def _cells(region, other, grid):
    """Keep occupied quads. Refine shared edges until no other island leaks in."""
    y, x = (np.linspace(0, n, min(n, grid) + 1, dtype=int) for n in region.shape)

    def hits(pixels):
        rows = np.logical_or.reduceat(pixels, x[:-1], axis=1)
        return np.logical_or.reduceat(rows, y[:-1], axis=0)

    def refine(edges, bad):
        return np.union1d(edges, (edges[bad] + edges[bad + 1]) // 2)

    while True:
        used = hits(region)
        if used.sum() > 20000:
            raise ValueError("Too many cells for one leaf mesh")
        if other is None:
            break
        iy, ix = np.nonzero(used & hits(other))
        if not iy.size:
            break
        x, y = refine(x, ix), refine(y, iy)
        if x.size * y.size > 1_000_000:
            raise ValueError("Interleaved islands too complex; supply a single-leaf mask")
    return x, y, np.argwhere(used).tolist()


def _obj(mask, origin, region, grid, pivot, length, width, split):
    h, w = mask.shape
    x, y = origin
    rh, rw = region.shape
    if pivot is None:
        base = np.flatnonzero(region[-1])
        # A sample on the mask, even when the bottom row contains disjoint tips.
        pu = (x + int(base[len(base) // 2]) + .5) / w
        pv = 1 - (y + rh - .5) / h
    else:
        pu, pv = pivot
        if not (0 <= pu <= 1 and 0 <= pv <= 1):
            raise ValueError("Use bottom-left UV coordinates in 0..1")
        if not mask[min(h - 1, int((1 - pv) * h)), min(w - 1, int(pu * w))]:
            raise ValueError("The given pivot is on a transparent texel")
    other = mask[y:y+rh, x:x+rw] & ~region if split else None
    gx, gy, cells = _cells(region, other, grid)
    vertices = {}
    lines = ["# fan card, growth +Y and normal +Z", "vn 0 0 1"]

    def vertex(i, j):
        key = (i, j)
        if key not in vertices:
            u = (x + int(gx[j])) / w
            v = 1 - (y + int(gy[i])) / h
            lines.append(f"v {(u - pu) * width:.12g} {(v - pv) * length:.12g} 0")
            lines.append(f"vt {u:.12g} {v:.12g}")
            vertices[key] = len(vertices) + 1
        idx = vertices[key]
        return f"{idx}/{idx}/1"

    faces = []
    for i, j in cells:
        corners = ((i, j), (i+1, j), (i+1, j+1), (i, j+1))
        faces.append("f " + " ".join(vertex(*corner) for corner in corners))
    if len(vertices) > 20000:
        raise ValueError("Leaf exceeds embedded mesh limit of 20000 vertices")
    info = dict(pivot_uv=[pu, pv], bbox_ltrb=[x, y, x + rw, y + rh],
                pixels=int(region.sum()), vertices=len(vertices), triangles=2*len(faces))
    return info, "\n".join(lines + faces) + "\n"


def build_leaf_cards(
    mask_path: str,
    output_directory: str,
    split_islands: bool = False,
    pivot_uv: list[float] | None = None,
    threshold: int = 128,
    min_pixels: int = 16,
    grid: int = 18,
    length: float = 1.0,
    width: float | None = None,
    channel: Channel = "auto",
) -> dict:
    """Build planar UV-preserving leaf OBJ meshes from a grayscale opacity or alpha mask.
    Use a new folder and absolute paths. Default groups all fragments of one fan together.
    Supply its original bottom-left pivot_uv [u,v] or use a bottom opaque pixel.
    split_islands exports up to 64 separate 8-connected regions >= min_pixels with auto pivots.
    Length and width are full V/U spans in model units; width defaults to image aspect.
    Growth +Y, normal +Z. Use with the original texture and opacity. No SPM is edited.
    """
    src, folder = _local(mask_path), _local(output_directory)
    if folder.exists() or folder.is_symlink():
        raise FileExistsError(folder)
    if not 1 <= grid <= 96 or min_pixels < 1:
        raise ValueError("Use grid 1..96 and positive min_pixels")
    if pivot_uv is not None and (split_islands or len(pivot_uv) != 2):
        raise ValueError("A single pivot_uv [u,v] requires merged mode")
    mask = _load(src, threshold, channel)
    h, w = mask.shape
    if width is None:
        width = length * w / h
    if not all(math.isfinite(v) and v > 0 for v in (length, width)):
        raise ValueError("Use positive finite dimensions")
    cards, content = [], []
    for x, y, region in _regions(mask, split_islands, min_pixels):
        if len(cards) >= 64:
            raise ValueError("Over 64 islands; increase min_pixels or merge fragments")
        info, obj = _obj(mask, (x, y), region, grid, pivot_uv, length, width, split_islands)
        path = folder / f"leaf_{len(cards)+1:02d}.obj"
        cards.append(dict(obj=str(path), **info))
        content.append(obj)
    if not cards:
        raise ValueError("No foreground; check channel, threshold and island area")
    result = dict(mask=str(src), size=[w, h], threshold=threshold, channel=channel,
                  split_islands=split_islands, width=width, length=length, cards=cards)
    folder.mkdir(parents=True, exist_ok=False)
    for card, obj in zip(cards, content):
        with Path(card["obj"]).open("x", encoding="ascii") as f:
            f.write(obj)
    with (folder / "cards.json").open("x", encoding="utf8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    return result


def _outline(mask, exclude):
    """Envelope in fixed image coordinates, with exclusive right and bottom edges."""
    h, w = mask.shape
    occupied = mask.any(axis=0)
    xs, ys = np.flatnonzero(occupied), np.flatnonzero(mask.any(axis=1))
    if not xs.size:
        raise ValueError("No foreground in one of the masks")
    if exclude:
        occupied[slice(*exclude)] = False
    bottom = h - mask[::-1].argmax(axis=0)[occupied]
    x0, y0, x1, y1 = int(xs[0]), int(ys[0]), int(xs[-1]) + 1, int(ys[-1]) + 1
    return dict(bbox_ltrb=[x0, y0, x1, y1], width=x1-x0, height=y1-y0,
                foreground=int(mask.sum()), edge_columns=int(bottom.size),
                lower_y_median=float(np.median(bottom)) if bottom.size else None,
                lower_y_p90=float(np.percentile(bottom, 90)) if bottom.size else None,
                lower_y_max=int(bottom.max()) if bottom.size else None)


def compare_foliage_masks(
    reference_path: str,
    candidate_path: str,
    threshold: int = 128,
    bands: int = 8,
    trunk_columns: list[int] | None = None,
    channel: Channel = "auto",
) -> dict:
    """Compare white-on-black or alpha silhouettes with identical image size and camera.
    No resizing, translation or fitting. Boxes are [left,top,right,bottom) in pixels.
    Each band reports mean horizontal span including gaps. Lower edge statistics use
    the bottom occupied pixel boundary per occupied column, y positive downwards.
    Optionally exclude [x0,x1) trunk_columns from lower edges only, or use foliage-only masks.
    """
    a, b = (_load(_local(p), threshold, channel) for p in (reference_path, candidate_path))
    if a.shape != b.shape:
        raise ValueError("Masks must have the same dimensions; no rescaling")
    h, w = a.shape
    if not 1 <= bands <= 64:
        raise ValueError("Use 1..64 horizontal bands")
    if trunk_columns is not None and (
        len(trunk_columns) != 2 or not 0 <= trunk_columns[0] < trunk_columns[1] <= w
    ):
        raise ValueError("Use trunk_columns [x0,x1) inside the image width")
    ref, cand = _outline(a, trunk_columns), _outline(b, trunk_columns)
    common = int(np.count_nonzero(a & b))
    total = ref["foreground"] + cand["foreground"] - common

    def spans(mask):
        return np.where(mask.any(axis=1), w - mask.argmax(axis=1) - mask[:, ::-1].argmax(axis=1), 0)

    first, second = spans(a), spans(b)
    edges = np.linspace(0, h, min(h, bands) + 1, dtype=int).tolist()
    profile = []
    for lo, hi in zip(edges, edges[1:]):
        u, v = first[lo:hi].mean(), second[lo:hi].mean()
        profile.append(dict(y=[lo, hi], reference=float(u), candidate=float(v), delta=float(v-u)))
    delta = {k: cand[k]-ref[k] if cand[k] is not None and ref[k] is not None else None
             for k in ("width", "height", "lower_y_median", "lower_y_p90", "lower_y_max")}
    return dict(size=[w, h], iou=common/total, intersection=common, union=total,
                reference=ref, candidate=cand, candidate_minus_reference=delta, bands=profile)


def register(app):
    for function, read in [(build_leaf_cards, False), (compare_foliage_masks, True)]:
        flags = ToolAnnotations(readOnlyHint=read, destructiveHint=False,
                                openWorldHint=False, idempotentHint=read)
        app.tool(annotations=flags)(function)
