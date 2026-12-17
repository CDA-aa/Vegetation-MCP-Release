"""Layered fan palms. Imported units, local Z up, bottom-left UVs."""

import math
import random

import numpy as np
from PIL import Image

from growth import Builder, Z
from materials import SLOTS, discover
from mesh import unit


def sources(spec):
    maps = {}
    for key, item in spec.palette.items():
        entry = discover(item.color, True)
        u, v = item.pivot
        with Image.open(entry[1][0]) as mask:
            pixel = (round(u * (mask.width - 1)), round((1 - v) * (mask.height - 1)))
            if mask.convert("L").getpixel(pixel) < 128:
                raise ValueError(f"Fan {key}: pivot is transparent. Move it onto the blade base.")
        maps[key] = entry
    return maps


def layout(spec):
    n = math.ceil(math.sqrt(len(spec.palette)))
    return n, n * spec.tile, max(8, spec.tile // 64)


def atlas(spec, maps, folder):
    # Keep the same three mesh streams for SPM, OBJ, preview and silhouette matching.
    n, size, gap = layout(spec)
    side = spec.tile - 2 * gap
    dest = folder / "Maps"
    dest.mkdir(exist_ok=True)
    result = {}
    for slot, mode, fill in [(0, "RGB", 0), (1, "L", 0), (2, "RGB", (128, 128, 255)), (3, "L", 80)]:
        if not any(slot in entry for entry in maps.values()):
            continue
        image = Image.new(mode, (size, size), fill)
        for i, key in enumerate(spec.palette):
            if slot not in maps[key]:
                continue
            with Image.open(maps[key][slot][0]) as im:
                tile = im.convert(mode).resize((side, side), Image.Resampling.LANCZOS)
            if slot == 0:
                tile = tile.point([min(255, round(k * gain)) for gain in spec.palette[key].gain
                                   for k in range(256)])
            # UVs use the bottom of a tile, PIL uses the top of the image.
            x, y = (i % n) * spec.tile, (i // n) * spec.tile
            if slot != 1:
                # Extend edge texels into the gutters to avoid black lines in smaller mips.
                pad = np.pad(np.asarray(tile), [(gap, gap)] * 2 + [(0, 0)] * (mode == "RGB"), "edge")
                image.paste(Image.fromarray(pad), (x, y))
            else:
                image.paste(tile, (x + gap, y + gap))
        file = dest / ("Fans" + SLOTS[slot][0] + ".png")
        image.save(file, compress_level=2)
        result[slot] = (file, image.size)
    return result


def surface(tri, low, high, z, radial):
    """Intersect a horizontal trunk section with a radial half-line."""
    cross = tri[(low <= z) & (high > z)]
    if not len(cross):
        raise ValueError(f"No trunk surface at z={z:.4f}")
    a, b = cross, np.roll(cross, -1, axis=1)
    change = (a[:, :, 2] > z) != (b[:, :, 2] > z)
    a, b = a[change], b[change]
    p = a + (b - a) * ((z - a[:, 2]) / (b[:, 2] - a[:, 2]))[:, None]
    center = (p.max(0) + p.min(0)) / 2
    segments = p.reshape(-1, 2, 3)
    sideways = (segments - center) @ np.cross(Z, radial)
    delta = sideways[:, 1] - sideways[:, 0]
    hit = (sideways[:, 0] * sideways[:, 1] <= 0) & (abs(delta) > 1e-12)
    if not hit.any():
        raise ValueError(f"Open trunk section at z={z:.4f}. Adjust layer heights.")
    frac = -sideways[hit, 0] / delta[hit]
    a, b = segments[hit].transpose(1, 0, 2)
    points = a + (b - a) * frac[:, None]
    k = int(np.argmax(points @ radial))
    if (points[k] - center) @ radial < -1e-8:
        raise ValueError("Missing outward trunk surface")
    face = int(np.flatnonzero((low <= z) & (high > z))[hit][k])
    return points[k], face


def plan(trunk, cfg):
    tri = trunk.pos[trunk.idx]
    low, high = tri[:, :, 2].min(1), tri[:, :, 2].max(1)
    base, h = low.min(), high.max() - low.min()
    anchors = []
    for layer in cfg.palm.layers:
        rng = random.Random(f"{cfg.seed}:{layer.name}")
        def rand():
            return rng.uniform(-layer.variation, layer.variation)
        lo, hi = layer.heights
        keys = list(layer.leaves)
        for i in range(layer.count):
            if i % len(keys) == 0:
                rng.shuffle(keys)
            angle = math.radians(layer.phase) + math.tau * (i + rand()) / layer.count
            radial = np.array([math.cos(angle), math.sin(angle), 0.])
            # Stagger attachment heights around the trunk rather than spiralling a seam.
            t = ((i * 0.618034 + 0.5) % 1)
            z = base + h * np.clip(lo + (hi - lo) * t, 0.0001, 0.9999)
            # Scans often end in a slanted, open rim. Only move down within the
            # requested layer, and expose the shift instead of floating a stem.
            for candidate in np.linspace(z, max(base + lo * h, z - 0.04 * h), 12):
                try:
                    point, face = surface(tri, low, high, candidate, radial)
                    break
                except ValueError as error:
                    reason = str(error)
            else:
                raise ValueError(f"{layer.name}: {reason}. Lower the height interval.")
            pitch = math.radians(layer.pitch + 30 * rand())
            direction = math.cos(pitch) * radial + math.sin(pitch) * Z
            anchors.append(dict(
                layer=layer.name, leaf=keys[i % len(keys)], point=point.tolist(),
                face=face, snap=float(z - candidate), radial=radial.tolist(), direction=direction.tolist(),
                stem=layer.stem * (1 + rand()), length=layer.length * (1 + rand()),
                width=layer.width * (1 + rand()), tilt=layer.tilt + 45 * rand(),
                bend=layer.bend * (1 + rand()), fold=layer.fold, roll=rand() * 100,
                twist=rng.uniform(-layer.twist, layer.twist), droop=layer.droop,
                thickness=layer.thickness,
            ))
    return anchors


def fan(builder, spec, item, origin, radial, full):
    # Integrate elevation over arc length. Changing bend preserves midrib length.
    nx, ny = (18, 10) if full else (10, 6)
    u, v = np.meshgrid(np.linspace(0, 1, nx + 1), np.linspace(0, 1, ny + 1))
    pu, pv = spec.palette[item["leaf"]].pivot
    t = v - pv
    x = (u - pu) * item["width"]
    pitch = math.radians(item["tilt"])
    arc = t * math.radians(item["bend"])
    dist = item["length"] * t * np.sinc(arc / (2 * np.pi))
    def direction(elevation):
        return np.cos(elevation)[..., None] * radial + np.sin(elevation)[..., None] * Z
    axis = direction(pitch - arc)
    mid = origin + dist[..., None] * direction(pitch - arc * 0.5)
    roll = np.deg2rad(item["roll"] + t * item["twist"])
    lateral = np.cross(radial, Z)
    side = np.cos(roll)[..., None] * lateral + np.sin(roll)[..., None] * np.cross(axis, lateral)
    normal = np.cross(side, axis)
    pleat = 0.012 * item["width"] * np.cos(2 * np.pi * u * (nx // 2)) * t
    cup = item["fold"] * np.abs(x) + pleat
    pos = mid + x[..., None] * side + cup[..., None] * normal
    edge = np.abs(2 * (u - pu))
    pos[..., 2] -= item["length"] * item["droop"] * edge**1.5 * np.clip(2 * t, 0, 1)
    # Pin the interpolated attachment triangle, including folds between samples.
    col, row = int(pu * nx), int(pv * ny)
    a, b = pu * nx - col, pv * ny - row
    cell = pos[row:row + 2, col:col + 2]
    if a + b > 1:
        cell, a, b = cell[::-1, ::-1], 1 - a, 1 - b
    joint = cell[0, 0] * (1 - a - b) + cell[0, 1] * a + cell[1, 0] * b
    pos += origin - joint
    dv, du = np.gradient(pos, axis=(0, 1))
    normals = unit(np.cross(du, dv))
    n, size, gap = layout(spec)
    index = list(spec.palette).index(item["leaf"])
    uv = np.stack([u, v], axis=-1)
    uv = (gap + 0.5 + uv * (spec.tile - 2 * gap - 1)) / size
    uv += np.array([index % n, n - 1 - index // n]) / n
    start = len(builder.p)
    builder.p.extend(pos.reshape(-1, 3))
    builder.n.extend(normals.reshape(-1, 3))
    builder.uv.extend(uv.reshape(-1, 2))
    for j in range(ny):
        for i in range(nx):
            k = start + j * (nx + 1) + i
            b = k + nx + 1
            builder.faces.extend([(k, k + 1, b), (b, k + 1, b + 1)])


def generate(trunk, anchors, cfg):
    stems, fans = Builder(), Builder()
    u, v, x, y = cfg.palm.stem_uv
    full = cfg.detail == "full"
    sides = 6 if full else 4
    for item in anchors:
        p = np.array(item["point"])
        d = np.array(item["direction"])
        radial = np.array(item["radial"])
        length = item["stem"]
        radius = min(item["thickness"] * item["length"], 0.12 * length)
        end = p + d * length
        points = [p - radial * radius, p]
        for t in (0.33, 0.67, 1.):
            points.append(p + length * (t * d + 0.25 * t * (1 - t) * Z))
        first = len(stems.p)
        stems.branch(points, radius * np.array([1.8, 1.6, 1.0, 0.74, 0.54]), sides, 0)
        for k in range(first, len(stems.p)):
            row, col = divmod(k - first, sides + 1)
            stems.uv[k] = (u + (x - u) * col / sides, v + (y - v) * row / 4)
        fan(fans, cfg.palm, item, end, radial, full)
    return {"Trunk": trunk, "Boughs1": stems.finish(), "Fans": fans.finish()}
