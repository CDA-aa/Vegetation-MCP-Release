"""Small procedural textures for stylized trees, written as PNG without dependencies."""

from __future__ import annotations

import math
import random
import struct
import zlib
from pathlib import Path

KINDS = ("streaks", "gradient", "leaf", "ridges")
# A cel-painted leaflet: narrow base, widest a little past the middle, pointed tip
# (half width along the blade, 0 = stem, 1 = tip).
LEAF_PROFILE = tuple(
    round(math.sin(math.pi * t) ** 0.8 * (0.7 + 0.6 * t) / 1.1166, 4)
    for t in (i / 32 for i in range(33))
)
MAX_SIZE = 2048


def _color(name, value):
    if (
        not isinstance(value, list)
        or len(value) != 3
        or any(type(c) not in (int, float) or not 0 <= c <= 1 for c in value)
    ):
        raise ValueError(f"{name} must be three numbers between 0 and 1")
    return tuple(float(c) for c in value)


def _png(path, width, height, rows):
    def chunk(kind, data):
        return (
            struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        )

    payload = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(b"".join(b"\0" + row for row in rows), 6))
        + chunk(b"IEND", b"")
    )
    with Path(path).open("xb") as stream:
        stream.write(payload)


def _mix(a, b, t):
    return tuple(a[i] + (b[i] - a[i]) * t for i in range(3))


def _bytes(color):
    return bytes(max(0, min(255, round(c * 255))) for c in color)


def _streaks(width, height, base, dark, light, seed, density, waviness):
    """Painted bark: flowing vertical strokes in three flat tones, tiling both ways."""
    rng = random.Random(seed)
    waves = [(rng.randint(1, 3), rng.uniform(0, math.tau), rng.uniform(0.4, 1.0)) for _ in range(3)]
    bands = [
        (rng.randint(density, density * 3), rng.randint(0, 2), rng.uniform(0, math.tau))
        for _ in range(5)
    ]
    tones = [_bytes(dark), _bytes(base), _bytes(light)]
    rows = []
    for y in range(height):
        v = y / height
        shift = sum(a * math.sin(math.tau * f * v + p) for f, p, a in waves) * waviness
        row = bytearray()
        for x in range(width):
            u = x / width + shift
            n = sum(math.sin(math.tau * (fu * u + fv * v) + p) for fu, fv, p in bands) / len(bands)
            row += tones[0 if n < -0.22 else 2 if n > 0.34 else 1]
        rows.append(bytes(row))
    return rows


def _gradient(width, height, base, tip, vein, vein_width):
    """A leaf blade: one colour at the stem running to another at the tip, with a midrib.

    Image row 0 is the tip, matching the V axis of a mesh that grows along +Y.
    """
    rows = []
    for y in range(height):
        t = 1 - y / max(height - 1, 1)
        body = _mix(base, tip, t**0.8)
        row = bytearray()
        for x in range(width):
            distance = abs(x / max(width - 1, 1) - 0.5)
            ridge = max(0.0, 1 - distance / vein_width) if vein_width > 0 else 0.0
            row += _bytes(_mix(body, vein, ridge * 0.85))
        rows.append(bytes(row))
    return rows


def _profile(profile, t):
    x = min(max(t, 0.0), 1.0) * (len(profile) - 1)
    i = min(int(x), len(profile) - 2)
    return profile[i] + (profile[i + 1] - profile[i]) * (x - i)


def _normal_bytes(dhdu, dhdv, strength):
    """A tangent-space normal (green = +v) as RGB bytes."""
    nx, ny, nz = -strength * dhdu, -strength * dhdv, 1.0
    length = math.sqrt(nx * nx + ny * ny + nz * nz)
    return bytes(round((c / length * 0.5 + 0.5) * 255) for c in (nx, ny, nz))


def _leaf(width, height, base, rim, rib, profile, strength):
    """A flat painted leaflet, graded towards the tip, with a thin dark rim on the
    outline and a faint midrib; plus its normal map (a gently domed blade, a shallow
    midrib groove, faint side veins). Row 0 is the tip (v = 1), like _gradient. The
    rim follows ``profile``: give the leaf mesh the same outline."""

    def blade_at(y):
        return min(max((1 - (y + 0.5) / height - 0.01) / 0.98, 0.0), 1.0)

    def height_at(u, t):
        t = min(max(t, 0.0), 1.0)
        half = max(0.48 * _profile(profile, t), 1e-3)
        across = min(abs(u - 0.5) / half, 1.0)
        dome = 0.5 * (1 - across**2) * math.sin(math.pi * t) ** 0.5
        groove = -0.12 * math.exp(-(((u - 0.5) / 0.015) ** 2)) * min(max(1.1 - t, 0), 1)
        veins = 0.025 * math.sin(math.tau * (9 * t - 3 * abs(u - 0.5) / 0.48)) * (1 - across)
        return dome + groove + veins

    rows, normals = [], []
    du, dt = 1 / width, 1 / height
    for y in range(height):
        t = blade_at(y)
        half = max(0.48 * _profile(profile, t), 1e-3)
        row, normal = bytearray(), bytearray()
        for x in range(width):
            u = (x + 0.5) / width
            across = abs(u - 0.5) / half
            shade = 0.86 + 0.18 * t**0.7 + 0.06 * (1 - min(across, 1.0) ** 2)
            colour = tuple(c * shade for c in base)
            midrib = math.exp(-(((u - 0.5) / 0.012) ** 2)) * min(max(1.1 - t, 0), 1)
            colour = _mix(colour, rib, 0.10 * midrib)
            edge = min(max((across - 0.86) / 0.08, 0.0), 1.0)
            row += _bytes(_mix(colour, rim, edge))
            if normal is not None:
                dhdu = (height_at(u + du, t) - height_at(u - du, t)) / (2 * du) / 40
                dhdv = (height_at(u, t + dt) - height_at(u, t - dt)) / (2 * dt) / 40
                normal += _normal_bytes(dhdu, dhdv, strength)
        rows.append(bytes(row))
        normals.append(bytes(normal))
    return rows, normals


def _ridges(width, height, body, groove, light, strands, waviness, seed, strength):
    """Painted bark: broad flat-topped strands flowing up the trunk, a painted light
    band on one side of each, thin dark grooves between; tiles both ways. Plus its
    normal map from the same height field."""
    rng = random.Random(seed)
    phase = [rng.uniform(0, math.tau) for _ in range(3)]
    amount = waviness / 0.04 * 0.28  # waviness 0.04 (the default) = gentle flow

    def warp(u, v):
        return amount * (
            math.sin(math.tau * v + phase[0])
            + 0.43 * math.sin(math.tau * (2 * v + u) + phase[1])
            + 0.21 * math.sin(math.tau * (3 * v - 2 * u) + phase[2])
        )

    def ridge(u, v):
        s = u * strands + warp(u, v)
        f = s - math.floor(s)
        return f, math.floor(s), math.sin(math.pi * f) ** 0.3

    rows, normals = [], []
    du, dv = 1 / width, 1 / height
    for y in range(height):
        v = (y + 0.5) / height
        row, normal = bytearray(), bytearray()
        for x in range(width):
            u = (x + 0.5) / width
            f, cell, profile = ridge(u, v)
            tone = 0.85 + 0.3 * ((math.sin(cell * 12.9898) * 43758.5453) % 1.0)
            band = math.exp(-(((f - 0.35) / 0.12) ** 2))
            lit = min(max(0.55 * band + 0.25 * (tone - 0.85), 0.0), 1.0)
            colour = _mix(groove, tuple(c * tone for c in body), profile)
            colour = tuple(colour[i] + (light[i] - body[i]) * lit for i in range(3))
            row += _bytes(colour)
            dhdu = (ridge(u + du, v)[2] - ridge(u - du, v)[2]) / 2 * 5
            dhdv = (ridge(u, v + dv)[2] - ridge(u, v - dv)[2]) / 2 * 5
            normal += _normal_bytes(dhdu, -dhdv, strength)  # rows run down, v runs up
        rows.append(bytes(row))
        normals.append(bytes(normal))
    return rows, normals


def create_texture(
    output_path,
    kind,
    base,
    accent=None,
    highlight=None,
    width=256,
    height=512,
    seed=1,
    density=4,
    waviness=0.04,
    vein_width=0.03,
    normal_path=None,
    normal_strength=1.0,
    profile=None,
):
    """Write a new PNG.

    ``streaks`` paints bark from ``base`` with darker ``accent`` and lighter
    ``highlight`` strokes. ``gradient`` paints a leaf from ``base`` (stem) to
    ``accent`` (tip) with a ``highlight`` midrib.
    """
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {list(KINDS)}")
    output = Path(output_path).expanduser().resolve()
    if output.suffix.lower() != ".png":
        raise ValueError("The texture path must end in .png")
    for name, value in (("width", width), ("height", height)):
        if type(value) is not int or not 8 <= value <= MAX_SIZE:
            raise ValueError(f"{name} must be an integer between 8 and {MAX_SIZE}")
    if type(seed) is not int or type(density) is not int or not 1 <= density <= 32:
        raise ValueError("seed must be an integer and density an integer between 1 and 32")
    for name, value, high in (("waviness", waviness, 0.5), ("vein_width", vein_width, 0.5)):
        if type(value) not in (int, float) or not 0 <= value <= high:
            raise ValueError(f"{name} must be between 0 and {high}")
    base = _color("base", base)
    normal = None
    if normal_path is not None:
        if kind not in ("leaf", "ridges"):
            raise ValueError("normal_path is available for kind leaf and ridges")
        normal = Path(normal_path).expanduser().resolve()
        if normal.suffix.lower() != ".png" or normal == output:
            raise ValueError("normal_path must be another .png path")
    if type(normal_strength) not in (int, float) or not 0 < normal_strength <= 10:
        raise ValueError("normal_strength must be within 0..10")
    if kind == "leaf":
        outline = LEAF_PROFILE if profile is None else profile
        if (
            not isinstance(outline, (list, tuple))
            or not 3 <= len(outline) <= 129
            or any(type(v) not in (int, float) or not 0 <= v <= 1 for v in outline)
        ):
            raise ValueError("profile must list 3..129 half widths within 0..1, stem to tip")
        rim = _color("accent", accent) if accent is not None else (0.24, 0.26, 0.09)
        rib = (
            _color("highlight", highlight) if highlight is not None else _mix(base, (1, 1, 1), 0.15)
        )
        rows, normals = _leaf(width, height, base, rim, rib, outline, 2.2 * normal_strength)
    elif kind == "ridges":
        groove = _color("accent", accent) if accent is not None else _mix(base, (0, 0, 0), 0.5)
        light = (
            _color("highlight", highlight) if highlight is not None else _mix(base, (1, 1, 1), 0.3)
        )
        rows, normals = _ridges(
            width, height, base, groove, light, density, waviness, seed, normal_strength
        )
    if kind in ("leaf", "ridges"):
        _png(output, width, height, rows)
        result = {"path": str(output), "kind": kind, "width": width, "height": height}
        if normal is not None:
            _png(normal, width, height, normals)
            result["normal_path"] = str(normal)
        return result
    if kind == "streaks":
        dark = _color("accent", accent) if accent is not None else _mix(base, (0, 0, 0), 0.35)
        light = (
            _color("highlight", highlight) if highlight is not None else _mix(base, (1, 1, 1), 0.2)
        )
        rows = _streaks(width, height, base, dark, light, seed, density, waviness)
    else:
        tip = _color("accent", accent) if accent is not None else _mix(base, (1, 1, 1), 0.3)
        vein = _color("highlight", highlight) if highlight is not None else tip
        rows = _gradient(width, height, base, tip, vein, vein_width)
    _png(output, width, height, rows)
    return {"path": str(output), "kind": kind, "width": width, "height": height}
