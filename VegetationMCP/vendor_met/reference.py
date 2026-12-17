"""Compare Modeler captures of a tree with a reference drawing (front and side).

Each view is cut to the tree, scaled so both trees have the same height, and placed
with the trunk's foot on the same point. Then it reports how well the silhouettes
overlap (IoU for the whole tree, the bark and the foliage), how far the extents
differ, the trunk's width and centre at several heights, and the median colour of
bark and of light, mid and dark leaves. Images written: overlay (render over the
reference with the reference's outlines), difference map (yellow = both, red =
reference only, blue = render only) and a side-by-side strip.

Needs Pillow and numpy (``pip install dcc-mcp-speedtree[compare]``).
"""

from __future__ import annotations

from pathlib import Path

CANVAS = (640, 520)
FOOT = (320, 490)
HEIGHT = 440
TRUNK_LEVELS = (0.05, 0.1, 0.15, 0.2, 0.25, 0.3)


class ReferenceError(ValueError):
    pass


def _libraries():
    try:
        import numpy as np
        from PIL import Image, ImageFilter
    except ImportError as exc:  # optional extra
        raise ReferenceError(
            "Comparing images needs Pillow and numpy: pip install dcc-mcp-speedtree[compare]"
        ) from exc
    return np, Image, ImageFilter


def _load(path, box=None):
    np, Image, _ = _libraries()
    path = Path(path)
    if not path.is_file():
        raise ReferenceError(f"Image not found: {path}")
    image = Image.open(path).convert("RGB")
    if box is not None:
        if not (isinstance(box, (list, tuple)) and len(box) == 4):
            raise ReferenceError("crop must be [left, top, right, bottom]")
        image = image.crop(tuple(int(v) for v in box))
    return np.asarray(image)


def _background(rgb):
    """The most common colour: a drawing or viewport is mostly background, and its
    edges can carry frames or borders of another colour."""
    np, _, _ = _libraries()
    sample = rgb[::4, ::4].reshape(-1, 3).astype(np.int32) // 4
    keys = sample[:, 0] * 4096 + sample[:, 1] * 64 + sample[:, 2]
    values, counts = np.unique(keys, return_counts=True)
    key = int(values[np.argmax(counts)])
    return np.array([key // 4096, key // 64 % 64, key % 64]) * 4 + 2


def _masks(rgb, background):
    """tree, bark, foliage, and the leaf classes light / mid / dark."""
    np, _, _ = _libraries()
    a = rgb.astype(np.int32)
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    tree = np.abs(a - background).max(axis=2) > 24
    foliage = tree & (g > r + 4)
    bark = tree & (r > g + 8)
    leaf = tree & (g >= r - 4) & (g > b + 15)
    s = r + g
    return {
        "tree": tree,
        "bark": bark,
        "foliage": foliage,
        "leaf_light": leaf & (s > 330),
        "leaf_mid": leaf & (s <= 330) & (s > 230),
        "leaf_dark": leaf & (s <= 230),
    }


def _clean(mask, grow=5):
    np, Image, ImageFilter = _libraries()
    image = Image.fromarray((mask * 255).astype(np.uint8))
    image = image.filter(ImageFilter.MinFilter(3)).filter(ImageFilter.MaxFilter(grow))
    return np.asarray(image) > 127


def _place(rgb):
    """The view scaled to HEIGHT and shifted so its trunk foot sits on FOOT."""
    np, Image, _ = _libraries()
    background = _background(rgb)
    masks = _masks(rgb, background)
    tree, bark = _clean(masks["tree"]), _clean(masks["bark"], 3)
    rows = np.where(tree.any(axis=1))[0]
    bark_rows = np.where(bark.any(axis=1))[0]
    if len(rows) == 0 or len(bark_rows) == 0:
        raise ReferenceError("No tree (or no bark) found against the background")
    top, foot_y = rows[0], bark_rows[-1]
    band = bark[int(foot_y - 0.10 * (foot_y - top)) : int(foot_y - 0.04 * (foot_y - top)) + 1]
    columns = np.where(band)[1]
    foot_x = float(np.median(columns)) if len(columns) else float(np.median(np.where(bark)[1]))
    scale = HEIGHT / max(foot_y - top, 1)
    image = Image.fromarray(rgb)
    image = image.resize((round(image.width * scale), round(image.height * scale)), Image.LANCZOS)
    fill = tuple(int(v) for v in background)
    canvas = Image.new("RGB", CANVAS, fill)
    canvas.paste(image, (round(FOOT[0] - foot_x * scale), round(FOOT[1] - foot_y * scale)))
    return np.asarray(canvas), np.array(fill)


def _iou(a, b):
    return float((a & b).sum() / max((a | b).sum(), 1))


def _extent(mask):
    np, _, _ = _libraries()
    cols, rows = np.where(mask.any(axis=0))[0], np.where(mask.any(axis=1))[0]
    if len(cols) == 0:
        return None
    return {
        "left": round(float(cols[0] - FOOT[0]) / HEIGHT, 3),
        "right": round(float(cols[-1] - FOOT[0]) / HEIGHT, 3),
        "top": round(float(FOOT[1] - rows[0]) / HEIGHT, 3),
    }


def _trunk(bark):
    """Trunk left/right edge and width at fractions of the tree height (tree heights)."""
    np, _, _ = _libraries()
    out = {}
    for level in TRUNK_LEVELS:
        y = int(FOOT[1] - level * HEIGHT)
        xs = np.where(bark[y])[0]
        if len(xs) == 0:
            continue
        runs = np.split(xs, np.where(np.diff(xs) > 3)[0] + 1)
        run = min(
            runs,
            key=lambda r: (
                0 if r[0] <= FOOT[0] <= r[-1] else min(abs(r[0] - FOOT[0]), abs(r[-1] - FOOT[0]))
            ),
        )
        out[str(level)] = {
            "left": round(float(run[0] - FOOT[0]) / HEIGHT, 3),
            "right": round(float(run[-1] - FOOT[0]) / HEIGHT, 3),
            "width": round(float(run[-1] - run[0]) / HEIGHT, 3),
        }
    return out


def _colours(rgb, masks):
    np, _, _ = _libraries()
    out = {}
    for name in ("bark", "leaf_light", "leaf_mid", "leaf_dark"):
        pixels = rgb[masks[name]]
        if len(pixels):
            out[name] = {
                "median": [int(v) for v in np.median(pixels, axis=0)],
                "share": round(float(masks[name].sum() / max(masks["tree"].sum(), 1)), 3),
            }
    return out


def _outline(mask):
    np, Image, ImageFilter = _libraries()
    grown = (
        np.asarray(Image.fromarray((mask * 255).astype(np.uint8)).filter(ImageFilter.MaxFilter(5)))
        > 127
    )
    return grown & ~mask


def compare_views(views, output_dir, name="compare"):
    """views: [{"label", "reference", "reference_crop"?, "render", "render_crop"?}, ...]."""
    np, Image, _ = _libraries()
    if not isinstance(views, list) or not 1 <= len(views) <= 4:
        raise ReferenceError("Give 1..4 views")
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    report, overlays, diffs, strips = [], [], [], []
    for view in views:
        want, want_bg = _place(_load(view["reference"], view.get("reference_crop")))
        got, got_bg = _place(_load(view["render"], view.get("render_crop")))
        wm, gm = _masks(want, want_bg), _masks(got, got_bg)
        clean = {k: (_clean(wm[k]), _clean(gm[k])) for k in ("tree", "bark", "foliage")}
        report.append(
            {
                "label": view.get("label", f"view {len(report) + 1}"),
                "iou": {k: round(_iou(*v), 3) for k, v in clean.items()},
                "extent": {
                    "reference": _extent(clean["tree"][0]),
                    "render": _extent(clean["tree"][1]),
                },
                "trunk": {
                    "reference": _trunk(clean["bark"][0]),
                    "render": _trunk(clean["bark"][1]),
                },
                "trunk_grooves": {
                    "reference": _view_reading(want, (0, 0))["trunk_grooves"],
                    "render": _view_reading(got, (0, 0))["trunk_grooves"],
                },
                "colours": {"reference": _colours(want, wm), "render": _colours(got, gm)},
            }
        )
        blend = (0.45 * want + 0.55 * got).astype(np.uint8)
        blend[_outline(clean["foliage"][0])] = (255, 255, 255)
        blend[_outline(clean["bark"][0])] = (255, 0, 0)
        overlays.append(np.concatenate([want, blend], axis=0))
        w, g = clean["tree"]
        diff = np.full(w.shape + (3,), 235, np.uint8)
        diff[w & g], diff[w & ~g], diff[~w & g] = (230, 200, 40), (220, 40, 40), (40, 90, 220)
        diffs.append(diff)
        strips += [want, got]
    paths = {}
    for key, panels, axis in (
        ("overlay", overlays, 1),
        ("diff", diffs, 1),
        ("side_by_side", strips, 1),
    ):
        path = output / f"{name}_{key}.png"
        Image.fromarray(np.concatenate(panels, axis=axis)).save(path)
        paths[key] = str(path)
    return {"views": report, "images": paths}


# --- reading a reference drawing -------------------------------------------------------
def _trunk_trace(bark, foot_y, foot_x, top_y):
    """Follow the trunk up from the foot, row by row, while it stays one piece.

    Returns [(y, centre_x, width)] in pixels. Each edge is followed on its own: where
    one swings outwards by more than a quarter of the trunk's width within six rows,
    a limb joins and the trunk forks; above the root zone the trace stops there. It
    also stops where the bark vanishes for a few rows (foliage)."""
    np, _, _ = _libraries()
    trace, centre, misses = [], foot_x, 0
    height = foot_y - top_y
    for y in range(foot_y, top_y, -1):
        xs = np.where(bark[y])[0]
        runs = np.split(xs, np.where(np.diff(xs) > 2)[0] + 1) if len(xs) else []
        runs = [r for r in runs if r[0] - 3 <= centre <= r[-1] + 3]
        if not runs:
            misses += 1
            if misses > 0.03 * height:
                break
            continue
        misses = 0
        left, right = int(runs[0][0]), int(runs[0][-1])
        if foot_y - y > 0.12 * height and len(trace) > 6:
            width = float(np.median([w for _, _, w in trace[-20:]]))
            _, back_centre, back_width = trace[-6]
            back_left, back_right = back_centre - back_width / 2, back_centre + back_width / 2
            if back_left - left > 0.25 * width or right - back_right > 0.25 * width:
                break  # a limb joins: the trunk forks here
        centre = (left + right) / 2
        trace.append((y, centre, right - left))
    return trace


def _clumps(light, height, offset, scale=4):
    """Centres of the light leaf clusters: local maxima of light-leaf density over a
    disc about one clump across (5% of the tree height), so touching clusters still
    count separately."""
    np, Image, ImageFilter = _libraries()
    h, w = light.shape[0] // scale * scale, light.shape[1] // scale * scale
    coarse = light[:h, :w].reshape(h // scale, scale, w // scale, scale).mean(axis=(1, 3))
    radius = max(2, round(0.05 * height / scale))
    blur = ImageFilter.BoxBlur(radius)
    density = np.asarray(Image.fromarray((coarse * 255).astype(np.uint8)).filter(blur), float)
    density /= 255
    top = ImageFilter.MaxFilter(2 * radius + 1)
    peaks = np.asarray(Image.fromarray((density * 255).astype(np.uint8)).filter(top), float)
    peaks /= 255
    found = []
    for y, x in zip(*np.nonzero((density >= peaks - 1e-6) & (density > 0.35 * density.max()))):
        if any((y - fy) ** 2 + (x - fx) ** 2 < (1.5 * radius) ** 2 for fy, fx, _ in found):
            continue
        found.append((int(y), int(x), float(density[y, x])))
    clumps = []
    for y, x, value in found:
        y0, x0 = max(0, y - 2 * radius), max(0, x - 2 * radius)
        area = coarse[y0 : y + 2 * radius + 1, x0 : x + 2 * radius + 1].sum() * scale * scale
        clumps.append(
            {
                "centre": [
                    round((x + 0.5) * scale + offset[0], 1),
                    round((y + 0.5) * scale + offset[1], 1),
                ],
                "radius": round(float(min((area / np.pi) ** 0.5, 2.5 * radius * scale)), 1),
                "density": round(value, 2),
            }
        )
    clumps.sort(key=lambda c: c["centre"][1])
    return clumps


def _grooves(rgb, bark, trace, foot_y, height, bands=8):
    """How the bark lines run on the trunk, per height band from above the roots up to
    the fork: their angle from the trunk's axis in degrees (+ = leaning right going
    up) and how clearly they share it (coherence 0..1). Only the middle 60% of the
    trunk's width counts, away from the silhouette. A twisted trunk shows grooves
    leaning one way; a helix leans the same way seen from any side."""
    np, Image, ImageFilter = _libraries()
    if len(trace) < 10:
        return []
    inner = np.zeros_like(bark)
    axis = {}
    for y, centre, width in trace:
        a, b = int(centre - 0.3 * width), int(centre + 0.3 * width)
        inner[y, a : b + 1] = bark[y, a : b + 1]
        axis[y] = centre
    gray = np.asarray(
        Image.fromarray(rgb).convert("L").filter(ImageFilter.GaussianBlur(1.2)), float
    )
    gy, gx = np.gradient(gray)
    rows = sorted(axis)
    low, high = int(foot_y - 0.12 * height), trace[-1][0]
    edges = np.linspace(low, high, bands + 1).astype(int)
    out = []
    for a, b in zip(edges[:-1], edges[1:]):
        band = inner.copy()
        band[:b] = False
        band[a:] = False
        if band.sum() < 50:
            continue
        jxx, jyy, jxy = (gx * gx)[band].sum(), (gy * gy)[band].sum(), (gx * gy)[band].sum()
        tilt = 0.5 * np.degrees(np.arctan2(2 * jxy, jxx - jyy))  # = the lines' tilt from vertical
        below = axis[min(rows, key=lambda v: abs(v - a))]
        above = axis[min(rows, key=lambda v: abs(v - b))]
        lean = np.degrees(np.arctan2(above - below, max(a - b, 1)))  # the axis's own tilt
        coherence = np.sqrt((jxx - jyy) ** 2 + 4 * jxy**2) / max(jxx + jyy, 1e-9)
        out.append(
            {
                "height": round(float(foot_y - (a + b) / 2) / height, 3),
                "angle": round(float(((tilt - lean + 90) % 180) - 90), 1),
                "coherence": round(float(coherence), 2),
            }
        )
    return out


def _view_reading(rgb, offset):
    np, Image, ImageFilter = _libraries()
    background = _background(rgb)
    masks = _masks(rgb, background)
    tree, bark = _clean(masks["tree"]), _clean(masks["bark"], 3)
    rows, bark_rows = np.where(tree.any(axis=1))[0], np.where(bark.any(axis=1))[0]
    if len(rows) == 0 or len(bark_rows) == 0:
        raise ReferenceError("No tree (or no bark) found against the background")
    top, foot_y = int(rows[0]), int(bark_rows[-1])
    height = foot_y - top
    band = bark[int(foot_y - 0.10 * height) : int(foot_y - 0.04 * height) + 1]
    foot_x = float(np.median(np.where(band)[1]))
    trace = _trunk_trace(bark, foot_y, foot_x, top)
    # the last rows before the fork already widen into the joining limb: trim them
    middle = [w for y, _, w in trace if 0.15 * height < foot_y - y < 0.3 * height]
    if middle:
        usual = float(np.median(middle))
        while (
            len(trace) > 2 and foot_y - trace[-1][0] > 0.15 * height and trace[-1][2] > 1.15 * usual
        ):
            trace.pop()
    step = max(1, len(trace) // 12)
    grooves = _grooves(rgb, bark, trace, foot_y, height)
    trunk = [trace[i] for i in range(0, len(trace), step)]
    if trace and trunk[-1] is not trace[-1]:
        trunk.append(trace[-1])
    # clumps: peaks of the light-leaf density, at least a clump radius apart
    clumps = _clumps(masks["leaf_light"], height, offset)
    return {
        "background": [int(v) for v in background],
        "foot": [round(foot_x + offset[0], 1), foot_y + offset[1]],
        "top": top + offset[1],
        "height_px": height,
        "trunk": [
            [round(float(c) + offset[0], 1), int(y) + offset[1], int(w)] for y, c, w in trunk
        ],
        "trunk_grooves": grooves,
        "trunk_fork_height": round((foot_y - trace[-1][0]) / height, 3) if trace else 0.0,
        "clumps": clumps,
        "colours": _colours(rgb, masks),
    }


def _pair_by_height(front, side, tolerance):
    """Match front and side items by height (y), nearest first, each used once."""
    pairs, used = [], set()
    candidates = sorted(
        (
            (abs(f["centre"][1] - s["centre"][1]), i, j)
            for i, f in enumerate(front)
            for j, s in enumerate(side)
        ),
    )
    taken = set()
    for gap, i, j in candidates:
        if gap > tolerance or i in taken or j in used:
            continue
        taken.add(i)
        used.add(j)
        pairs.append((front[i], side[j]))
    return pairs


def analyze_views(views, tree_height=22.0):
    """Read a front/side reference: foot, trunk centreline and widths, light-leaf
    clumps and colours per view; with views labelled front and side, also a draft
    skeleton (pixels, with origin and scale) pairing the two by height."""
    if not isinstance(views, list) or not 1 <= len(views) <= 4:
        raise ReferenceError("Give 1..4 views")
    readings = {}
    for view in views:
        box = view.get("crop")
        rgb = _load(view["reference"], box)
        label = view.get("label", f"view {len(readings) + 1}")
        readings[label] = _view_reading(rgb, (box[0], box[1]) if box else (0, 0))
    result = {"views": readings}
    if "front" in readings and "side" in readings:
        front, side = readings["front"], readings["side"]
        ground = round((front["foot"][1] + side["foot"][1]) / 2)
        height = (front["height_px"] + side["height_px"]) / 2
        units = round(tree_height / height, 5)
        # trunk: pair the two traces by height, up to the lower fork
        f_trunk = {y: (x, w) for x, y, w in front["trunk"]}
        s_rows = sorted((y, x, w) for x, y, w in side["trunk"])
        top = max(min(f_trunk), min(y for y, _, _ in s_rows))
        f_pts = [(y, x, w) for y, (x, w) in sorted(f_trunk.items()) if y >= top]
        trunk_front, trunk_side, widths = [], [], []
        for y, x, w in sorted(f_pts, reverse=True):
            nearest = min(s_rows, key=lambda r: abs(r[0] - y))
            trunk_front.append([round(x), y])
            trunk_side.append([round(nearest[1]), y])
            t = (ground - y) / max(ground - top, 1)
            widths.append([round(t, 3), round((w + nearest[2]) / 2)])
        pairs = _pair_by_height(front["clumps"], side["clumps"], tolerance=0.12 * height)
        result["skeleton_draft"] = {
            "origin": {
                "front_x": round(front["foot"][0]),
                "side_x": round(side["foot"][0]),
                "ground_y": ground,
                "units_per_px": units,
            },
            "trunk": {"front": trunk_front, "side": trunk_side, "width": widths, "pair": "y"},
            "clumps": [
                {
                    "front": [round(f["centre"][0]), round(f["centre"][1])],
                    "side": [round(s["centre"][0]), round(s["centre"][1])],
                    "size": round((f["radius"] + s["radius"]) / 2),
                }
                for f, s in pairs
            ],
            "unpaired_clumps": {
                "front": [c for c in front["clumps"] if all(c is not f for f, _ in pairs)],
                "side": [c for c in side["clumps"] if all(c is not s for _, s in pairs)],
            },
        }
    return result
