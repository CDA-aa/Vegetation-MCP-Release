"""Mesh assets embedded in the observed SPM format.

Leaf and frond generators only use meshes whose geometry is stored in the
project (``EmbeddedData_v7``); a mesh that merely names a file is ignored for
them. The layout below was read from the installed samples and verified by
loading generated meshes in Modeler 10.2.0.
"""

from __future__ import annotations

import base64
import math
import struct
import xml.etree.ElementTree as ET
from pathlib import Path

from .graph import GraphError

MAX_OBJ_BYTES = 16 * 1024 * 1024
MAX_VERTICES = 20000
# Floats per vertex: position 3, normal 3, tangent (along +V) 3, binormal (along +U) 3,
# UV 2, unused 2, colour 3, UV again 2, unused 16.
_VERTEX_FLOATS = 37
_DEFAULTS = (
    ("Filename", ""),
    ("FixWinding", "false"),
    ("FlipNormals", "false"),
    ("Embedded", "true"),
    ("CollisionScale", "1"),
    ("Weight", "1"),
    ("WindX", "0"),
    ("WindY", "1"),
    ("WindZ", "0"),
    ("Flip", "0"),
    ("Orient", "6"),
    ("SpineStyle", "0"),
    ("PivotStyle", "0"),
    ("RippleDirectionIsNormal", "true"),
    ("RippleDirX", "0"),
    ("RippleDirY", "0"),
    ("RippleDirZ", "1"),
    ("Unitized", "false"),
    ("Collection", "false"),
    ("MoreLodsMeshID", "-1"),
    ("Scale", "1"),
)


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _unit(v, fallback):
    size = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
    return (v[0] / size, v[1] / size, v[2] / size) if size > 1e-12 else fallback


def read_obj(path):
    """Read positions, UVs, normals and polygons from a Wavefront OBJ.

    Returns ``(vertices, polygons)`` where each vertex is ``(position, uv,
    normal-or-None)`` and each polygon lists three or four vertex indices;
    larger faces are fanned into triangles.
    """
    path = Path(path)
    if path.stat().st_size > MAX_OBJ_BYTES:
        raise GraphError("OBJ file exceeds the size limit")
    positions, uvs, normals = [], [], []
    vertices, lookup, polygons = [], {}, []
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
        for line in text.splitlines():
            parts = line.split()
            if not parts or parts[0].startswith("#"):
                continue
            if parts[0] == "v":
                positions.append(tuple(float(x) for x in parts[1:4]))
            elif parts[0] == "vt":
                uvs.append((float(parts[1]), float(parts[2])))
            elif parts[0] == "vn":
                normals.append(tuple(float(x) for x in parts[1:4]))
            elif parts[0] == "f":
                corners = []
                for token in parts[1:]:
                    fields = (token.split("/") + ["", ""])[:3]
                    key = tuple(
                        (int(f) - 1 if int(f) > 0 else count + int(f)) if f else None
                        for f, count in zip(fields, (len(positions), len(uvs), len(normals)))
                    )
                    if key not in lookup:
                        lookup[key] = len(vertices)
                        vertices.append(
                            (
                                positions[key[0]],
                                uvs[key[1]] if key[1] is not None else (0.0, 0.0),
                                normals[key[2]] if key[2] is not None else None,
                            )
                        )
                    corners.append(lookup[key])
                if len(corners) in (3, 4):
                    polygons.append(tuple(corners))
                else:
                    polygons += [
                        (corners[0], corners[i], corners[i + 1]) for i in range(1, len(corners) - 1)
                    ]
    except (ValueError, IndexError, TypeError) as exc:
        raise GraphError("Malformed OBJ file") from exc
    if not polygons or len(vertices) > MAX_VERTICES:
        raise GraphError(f"OBJ must contain faces and at most {MAX_VERTICES} vertices")
    if any(not math.isfinite(x) for position, uv, _ in vertices for x in (*position, *uv)):
        raise GraphError("OBJ contains non-finite coordinates")
    return vertices, polygons


def _frames(vertices, polygons):
    """Per-vertex normal, +V tangent and +U binormal."""
    count = len(vertices)
    normal = [[0.0, 0.0, 0.0] for _ in range(count)]
    along_v = [[0.0, 0.0, 0.0] for _ in range(count)]
    along_u = [[0.0, 0.0, 0.0] for _ in range(count)]
    for polygon in polygons:
        a, b, c = polygon[0], polygon[1], polygon[-1]
        (p0, t0, _), (p1, t1, _), (p2, t2, _) = vertices[a], vertices[b], vertices[c]
        e1, e2 = _sub(p1, p0), _sub(p2, p0)
        face = _cross(e1, e2)
        du1, dv1, du2, dv2 = t1[0] - t0[0], t1[1] - t0[1], t2[0] - t0[0], t2[1] - t0[1]
        det = du1 * dv2 - du2 * dv1
        for index in polygon:
            for i in range(3):
                normal[index][i] += face[i]
                if abs(det) > 1e-12:
                    along_u[index][i] += (e1[i] * dv2 - e2[i] * dv1) / det
                    along_v[index][i] += (e2[i] * du1 - e1[i] * du2) / det
    frames = []
    for index, (_, _, given) in enumerate(vertices):
        n = _unit(given or normal[index], (0.0, 0.0, 1.0))
        frames.append(
            (n, _unit(along_v[index], (0.0, 1.0, 0.0)), _unit(along_u[index], (1.0, 0.0, 0.0)))
        )
    return frames


def _b64(fmt, values):
    return base64.b64encode(struct.pack(f"<{len(values)}{fmt}", *values)).decode("ascii")


def embedded_data(vertices, polygons):
    frames = _frames(vertices, polygons)
    floats, triangles, quads = [], [], []
    for (position, uv, _), (normal, tangent, binormal) in zip(vertices, frames):
        row = [*position, *normal, *tangent, *binormal, *uv, 0.0, 0.0, 1.0, 1.0, 1.0, *uv]
        floats += row + [0.0] * (_VERTEX_FLOATS - len(row))
    for polygon in polygons:
        if len(polygon) == 4:
            a, b, c, d = polygon
            triangles += [a, b, c, a, c, d]
            quads += [a, b, c, d]
        else:
            triangles += polygon
            quads += [*polygon, polygon[2]]
    lows = [min(v[0][i] for v in vertices) for i in range(3)]
    highs = [max(v[0][i] for v in vertices) for i in range(3)]
    data = ET.Element(
        "EmbeddedData_v7",
        NumVertices=str(len(vertices)),
        NumIndices=str(len(triangles)),
        NumQuadIndices=str(len(quads)),
        NumAnchors="0",
        NumLayers="0",
    )
    ET.SubElement(data, "Vertices").text = _b64("f", floats)
    ET.SubElement(data, "Indices").text = _b64("i", triangles)
    ET.SubElement(data, "QuadIndices").text = _b64("i", quads)
    ET.SubElement(data, "Extents").text = _b64("f", lows + highs)
    ET.SubElement(data, "OrigExtents").text = _b64("f", lows + highs)
    ET.SubElement(data, "OrigScale").text = "1"
    ET.SubElement(data, "Anchors")
    return data, len(triangles) // 3


def build(identity, name, vertices, polygons):
    mesh = ET.Element("Mesh", ID=str(identity), Name=name)
    for tag, value in _DEFAULTS:
        ET.SubElement(mesh, tag).text = value
    data, triangles = embedded_data(vertices, polygons)
    mesh.append(data)
    ET.SubElement(mesh, "Lod_1")
    ET.SubElement(mesh, "Lod_2")
    return mesh, triangles
