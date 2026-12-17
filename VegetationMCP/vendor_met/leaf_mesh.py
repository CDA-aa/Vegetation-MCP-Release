"""Procedural leaf meshes written as OBJ for use as SpeedTree mesh assets.

The mesh grows from the origin along +Y, the direction a leaf points away from
its twig, matching the installed samples' leaf cards.
"""

from __future__ import annotations

import math
from pathlib import Path

MAX_LEAVES = 64
MAX_SEGMENTS = 16


def _number(name, value, low, high):
    if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError(f"{name} must be a number between {low} and {high}")
    return float(value)


def _blade(length, width, segments, fold, droop, point):
    """One leaf along +Y in its own frame: rows of (left, mid, right) vertices and UVs."""
    rows = []
    for i in range(segments + 1):
        t = i / segments
        # A pointed oval: widest before the middle, closing to a tip.
        half = 0.5 * width * math.sin(math.pi * t**point) ** 0.85 if 0 < t < 1 else 0.0
        bend = -droop * length * t * t
        crease = fold * half
        y = length * t
        rows.append(
            (
                ((-half, y, bend + crease), (0.5 - half / width if width else 0.5, t)),
                ((0.0, y, bend), (0.5, t)),
                ((half, y, bend + crease), (0.5 + half / width if width else 0.5, t)),
            )
        )
    return rows


def _rotate_x(p, angle):
    c, s = math.cos(angle), math.sin(angle)
    return (p[0], p[1] * c - p[2] * s, p[1] * s + p[2] * c)


def _rotate_y(p, angle):
    c, s = math.cos(angle), math.sin(angle)
    return (p[0] * c + p[2] * s, p[1], -p[0] * s + p[2] * c)


def rosette(
    leaves=7,
    length=1.0,
    width=0.32,
    spread=55.0,
    droop=0.15,
    fold=0.25,
    point=0.8,
    segments=5,
    rings=1,
):
    """Vertices, UVs and quads of leaves fanned around +Y like a whorl.

    ``spread`` is each leaf's angle from the axis in degrees: 0 is a closed
    bud, 90 a flat star. Extra ``rings`` add shorter, more upright leaves inside.
    """
    if type(leaves) is not int or not 1 <= leaves <= MAX_LEAVES:
        raise ValueError(f"leaves must be an integer between 1 and {MAX_LEAVES}")
    if type(segments) is not int or not 2 <= segments <= MAX_SEGMENTS:
        raise ValueError(f"segments must be an integer between 2 and {MAX_SEGMENTS}")
    if type(rings) is not int or not 1 <= rings <= 4:
        raise ValueError("rings must be an integer between 1 and 4")
    length = _number("length", length, 0.01, 100)
    width = _number("width", width, 0.01, 100)
    spread = _number("spread", spread, 0, 120)
    droop = _number("droop", droop, -1, 1)
    fold = _number("fold", fold, -1, 1)
    point = _number("point", point, 0.3, 2)
    vertices, uvs, faces = [], [], []
    for ring in range(rings):
        scale = 1 - 0.28 * ring
        tilt = math.radians(spread * (1 - 0.45 * ring))
        count = leaves if ring == 0 else max(3, leaves - 2 * ring)
        blade = _blade(length * scale, width * scale, segments, fold, droop, point)
        for index in range(count):
            turn = 2 * math.pi * (index + 0.5 * ring) / count
            base = len(vertices)
            for row in blade:
                for position, uv in row:
                    vertices.append(_rotate_y(_rotate_x(position, tilt), turn))
                    uvs.append(uv)
            for i in range(segments):
                a, b = base + 3 * i, base + 3 * (i + 1)
                faces.append((a, a + 1, b + 1, b))
                faces.append((a + 1, a + 2, b + 2, b + 1))
    return vertices, uvs, faces


def _normals(vertices, faces):
    """Area-weighted vertex normals; the Modeler's OBJ reader expects them."""
    sums = [[0.0, 0.0, 0.0] for _ in vertices]
    for a, b, c, d in faces:
        p, q, r = vertices[a], vertices[b], vertices[d]
        u = [q[i] - p[i] for i in range(3)]
        v = [r[i] - p[i] for i in range(3)]
        n = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
        for index in (a, b, c, d):
            for i in range(3):
                sums[index][i] += n[i]
    result = []
    for n in sums:
        size = math.sqrt(sum(x * x for x in n)) or 1.0
        result.append(tuple(x / size for x in n))
    return result


def write_obj(path, vertices, uvs, faces):
    """Write triangles with UVs and normals, the form the installed samples use."""
    lines = ["# Wavefront OBJ leaf mesh", "o leaf"]
    lines += [f"v {x:.6f} {y:.6f} {z:.6f}" for x, y, z in vertices]
    lines += [f"vt {u:.6f} {v:.6f}" for u, v in uvs]
    lines += [f"vn {x:.6f} {y:.6f} {z:.6f}" for x, y, z in _normals(vertices, faces)]
    for a, b, c, d in faces:
        for triangle in ((a, b, c), (a, c, d)):
            lines.append("f " + " ".join(f"{i + 1}/{i + 1}/{i + 1}" for i in triangle))
    with Path(path).open("x", encoding="ascii", newline="\n") as stream:
        stream.write("\n".join(lines) + "\n")


def create_leaf_mesh(output_path, **shape):
    """Write a rosette leaf mesh to a new OBJ file."""
    output = Path(output_path).expanduser().resolve()
    if output.suffix.lower() != ".obj":
        raise ValueError("The leaf mesh path must end in .obj")
    vertices, uvs, faces = rosette(**shape)
    write_obj(output, vertices, uvs, faces)
    ys = [v[1] for v in vertices]
    radius = max(math.hypot(v[0], v[2]) for v in vertices)
    return {
        "path": str(output),
        "vertices": len(vertices),
        "triangles": 2 * len(faces),
        "height": round(max(ys) - min(ys), 4),
        "radius": round(radius, 4),
        "axis": "+Y from the origin",
    }
