"""Hand-drawn branch spines (observed with Modeler 10.2.0).

A node can carry an exact spine in ``Node/Extra/HandDrawn``. The Modeler draws its
``TransformedControlPoints``: a piecewise cubic Bezier (points 0, 3, 6 … on the
curve, the others handles) in the node's *start frame*. That frame is the parent's
spine frame at the start point, with z along the parent, and it is not stored
reliably in the file. So the frame is measured: draw the three-legged probe curve
(``draw_spine`` with ``probe: true``), give the branch a child leaf generator named
``Probe <generator name>`` scattered along it, let the Modeler save, and fit the
rotation that maps the probe onto where the leaves landed
(``measure_spine_frames``). Measure parents before children, because a child's
frame depends on its parent's final spine.

Pure Python: no numpy.
"""

from __future__ import annotations

import base64
import math
import random
import re
import struct
import xml.etree.ElementTree as ET

from .graph import GraphError

SPINE_FIELDS = {"node_id", "points", "frame", "start", "percent", "probe"}
MAX_SPINE_POINTS = 64
PROBE_PREFIX = "Probe "
# m_fAngleStartPercent as the Modeler writes it in its hand-drawn sample (purpose unknown)
ANGLE_START_PERCENT = "1.44233811"
# three perpendicular legs of unequal length along local x, y and z (scene units)
PROBE = [
    (0, 0, 0),
    (2, 0, 0),
    (4, 0, 0),
    (6, 0, 0),
    (6, 4 / 3, 0),
    (6, 8 / 3, 0),
    (6, 4, 0),
    (6, 4, 2.5 / 3),
    (6, 4, 5 / 3),
    (6, 4, 2.5),
]
_POSITION = re.compile(r"_node_\(X:([-\d.e+]+), Y:([-\d.e+]+), Z:([-\d.e+]+)\)$")
_IDENTITY = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))


# --- small vector helpers -----------------------------------------------------------
def _add(a, b):
    return tuple(x + y for x, y in zip(a, b))


def _sub(a, b):
    return tuple(x - y for x, y in zip(a, b))


def _scale(a, s):
    return tuple(x * s for x in a)


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def _apply(local, frame):
    """local @ frame (frame rows are the local axes in world space)."""
    return tuple(sum(local[i] * frame[i][j] for i in range(3)) for j in range(3))


def _unapply(world, frame):
    """world @ frame^T for an orthonormal frame."""
    return tuple(_dot(world, frame[i]) for i in range(3))


def _floats(values):
    return base64.b64encode(struct.pack(f"<{len(values)}f", *values)).decode()


# --- curves -----------------------------------------------------------------------------
def bezier_controls(points):
    """Catmull-Rom through the points, as piecewise cubic Bezier control points."""
    p = [tuple(map(float, q)) for q in points]
    ext = [_sub(_scale(p[0], 2), p[1]), *p, _sub(_scale(p[-1], 2), p[-2])]
    out = [p[0]]
    for i in range(len(p) - 1):
        a, b, c, d = ext[i], ext[i + 1], ext[i + 2], ext[i + 3]
        out += [_add(b, _scale(_sub(c, a), 1 / 6)), _sub(c, _scale(_sub(d, b), 1 / 6)), c]
    return out


def bezier(controls, samples=100):
    segments = (len(controls) - 1) // 3
    out = []
    for i in range(samples):
        u = i / (samples - 1) * segments
        k = min(int(u), segments - 1)
        t = u - k
        p0, p1, p2, p3 = controls[3 * k : 3 * k + 4]
        weights = ((1 - t) ** 3, 3 * (1 - t) ** 2 * t, 3 * (1 - t) * t * t, t**3)
        out.append(
            tuple(sum(w * q[j] for w, q in zip(weights, (p0, p1, p2, p3))) for j in range(3))
        )
    return out


def _polyline(controls):
    """The probe is a polyline: control points as written are its corners and samples."""
    return [tuple(map(float, c)) for c in controls]


# --- the HandDrawn block --------------------------------------------------------------
def hand_drawn_element(start, frame, local, percent):
    """A ``HandDrawn`` element drawing local control points from start in frame."""
    n = len(local)
    world = [_add(start, _apply(q, frame)) for q in bezier(local)]
    inverse = tuple(tuple(frame[j][i] for j in range(3)) for i in range(3))
    values = [
        ("NumHandDrawnPoints", str(len(world))),
        ("HandDrawnPoints", _floats([c for q in world for c in q])),
        ("NumTransformedControlPoints", str(n)),
        ("TransformedControlPoints", _floats([c for q in local for c in q])),
        ("NumControlPointOffsets", str(n)),
        ("ControlPointOffsets", _floats([0.0] * 3 * n)),
        ("NumControlPointStyles", str(n)),
        ("ControlPointStyles", base64.b64encode(struct.pack(f"<{n}i", *([0] * n))).decode()),
        ("m_vecStartPos", _floats(list(start))),
        ("m_matStart", _floats([c for row in frame for c in row])),
        ("m_matStartInverse", _floats([c for row in inverse for c in row])),
        ("m_vecOffset", _floats([0.0, 0.0, 0.0])),
        ("m_fStartSizeScalar", "1"),
        ("m_fControlPointScalar", "0.75"),
        ("m_bAllowFirstControlPointToMove", "false"),
        ("m_fAbsoluteStartPercent", f"{percent:.6g}"),
        ("m_fRelativeStartPercent", f"{percent:.6g}"),
        ("m_fRelativeStartPercentForParentCurve", f"{percent:.6g}"),
        ("m_fAngleStartPercent", ANGLE_START_PERCENT),
        ("m_uiSeedId", "0"),
        ("m_fLocalSizeScalar", "1"),
        ("m_fSink", "0"),
        ("m_fInheritedSizeScalar", "1"),
    ]
    element = ET.Element("HandDrawn")
    for tag, text in values:
        ET.SubElement(element, tag).text = text
    return element


def position(node):
    match = _POSITION.search(node.findtext("Name") or "")
    return tuple(float(v) for v in match.groups()) if match else None


def _nodes_of(graph, generator_id):
    nodes = graph.root.find("Nodes")
    return [
        n for n in ([] if nodes is None else nodes) if n.findtext("GeneratorGUID") == generator_id
    ]


def _vector(value, field):
    if (
        not isinstance(value, (list, tuple))
        or len(value) != 3
        or not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in value)
        or not all(math.isfinite(v) for v in value)
    ):
        raise GraphError(f"{field} must be [x, y, z]")
    return tuple(float(v) for v in value)


def _frame(value):
    if value is None:
        return _IDENTITY
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise GraphError("frame must be three rows [x, y, z]")
    rows = tuple(_vector(row, "frame row") for row in value)
    for i in range(3):
        for j in range(3):
            if abs(_dot(rows[i], rows[j]) - (1.0 if i == j else 0.0)) > 1e-2:
                raise GraphError("frame must be orthonormal (rows = local axes in world space)")
    return rows


def draw_spine(graph, op):
    """Write a spine into the single node of a generator the Modeler has generated.

    points: world-space polyline (2..64 points) from base to tip; or probe: true for
    the measuring curve. frame: the node's start frame (rows = local axes in world),
    as measured by measure_spine_frames; start: its start point (default: where the
    Modeler placed the node). The traced start is moved onto the node's start with a
    shift that fades out towards the tip, so the spine joins its parent without a hook.
    """
    nodes = _nodes_of(graph, op["node_id"])
    if len(nodes) != 1:
        raise GraphError(
            "draw_spine needs a generator with exactly one generated node "
            f"(found {len(nodes)}); set Generation:Absolute:Number 1 and save from the Modeler"
        )
    [node] = nodes
    start = _vector(op["start"], "start") if "start" in op else position(node)
    if start is None:
        raise GraphError("The node has no saved position; pass start")
    percent = op.get("percent", 0.0)
    if isinstance(percent, bool) or not isinstance(percent, (int, float)) or not 0 <= percent <= 1:
        raise GraphError("percent must be within 0..1")
    if op.get("probe"):
        if "points" in op or "frame" in op:
            raise GraphError("probe draws its own curve; omit points and frame")
        frame, local = _IDENTITY, _polyline(PROBE)
    else:
        points = op.get("points")
        if not isinstance(points, list) or not 2 <= len(points) <= MAX_SPINE_POINTS:
            raise GraphError(f"points must hold 2..{MAX_SPINE_POINTS} [x, y, z] points")
        world = [_vector(p, "point") for p in points]
        shift = _sub(start, world[0])
        last = len(world) - 1
        world = [_add(w, _scale(shift, (1 - i / last) ** 2)) for i, w in enumerate(world)]
        frame = _frame(op.get("frame"))
        local = bezier_controls([_unapply(_sub(w, start), frame) for w in world])
    extra = node.find("Extra")
    if extra is None:
        extra = ET.SubElement(node, "Extra")
    old = extra.find("HandDrawn")
    if old is not None:
        extra.remove(old)
    extra.append(hand_drawn_element(start, frame, local, float(percent)))
    forces = extra.find("m_bAllowForces")
    if forces is not None:
        forces.text = "false"  # forces would bend the drawn spine
    return {
        "op": "draw_spine",
        "node_id": op["node_id"],
        "control_points": len(local),
        "start": [round(v, 4) for v in start],
        "probe": bool(op.get("probe")),
    }


OPERATIONS = {"draw_spine": (draw_spine, SPINE_FIELDS)}


# --- measuring frames ---------------------------------------------------------------
def _horn(pairs):
    """Rotation R (3x3, rows) minimising sum |q - p @ R|^2 over (p, q) pairs (Horn 1987)."""
    s = [[sum(p[i] * q[j] for p, q in pairs) for j in range(3)] for i in range(3)]
    n = [
        [s[0][0] + s[1][1] + s[2][2], s[1][2] - s[2][1], s[2][0] - s[0][2], s[0][1] - s[1][0]],
        [s[1][2] - s[2][1], s[0][0] - s[1][1] - s[2][2], s[0][1] + s[1][0], s[2][0] + s[0][2]],
        [s[2][0] - s[0][2], s[0][1] + s[1][0], -s[0][0] + s[1][1] - s[2][2], s[1][2] + s[2][1]],
        [s[0][1] - s[1][0], s[2][0] + s[0][2], s[1][2] + s[2][1], -s[0][0] - s[1][1] + s[2][2]],
    ]
    w, x, y, z = _top_eigenvector(n)
    m = (
        (w * w + x * x - y * y - z * z, 2 * (x * y - w * z), 2 * (x * z + w * y)),
        (2 * (x * y + w * z), w * w - x * x + y * y - z * z, 2 * (y * z - w * x)),
        (2 * (x * z - w * y), 2 * (y * z + w * x), w * w - x * x - y * y + z * z),
    )
    # m maps p -> q as column vectors; rows of R (q = p @ R) are m transposed
    return tuple(tuple(m[j][i] for j in range(3)) for i in range(3))


def _top_eigenvector(matrix, sweeps=50):
    """Eigenvector of the largest eigenvalue of a symmetric 4x4 matrix (Jacobi)."""
    a = [list(map(float, row)) for row in matrix]
    v = [[1.0 if i == j else 0.0 for j in range(4)] for i in range(4)]
    for _ in range(sweeps):
        off = sum(a[i][j] ** 2 for i in range(4) for j in range(4) if i != j)
        if off < 1e-22:
            break
        for p in range(3):
            for q in range(p + 1, 4):
                if abs(a[p][q]) < 1e-30:
                    continue
                theta = (a[q][q] - a[p][p]) / (2 * a[p][q])
                t = math.copysign(1.0, theta) / (abs(theta) + math.sqrt(theta * theta + 1))
                c = 1 / math.sqrt(t * t + 1)
                s = t * c
                for k in range(4):  # rotate columns p, q
                    akp, akq = a[k][p], a[k][q]
                    a[k][p], a[k][q] = c * akp - s * akq, s * akp + c * akq
                for k in range(4):  # rotate rows p, q
                    apk, aqk = a[p][k], a[q][k]
                    a[p][k], a[q][k] = c * apk - s * aqk, s * apk + c * aqk
                for k in range(4):
                    vkp, vkq = v[k][p], v[k][q]
                    v[k][p], v[k][q] = c * vkp - s * vkq, s * vkp + c * vkq
    top = max(range(4), key=lambda i: a[i][i])
    q = [v[k][top] for k in range(4)]
    norm = math.sqrt(sum(x * x for x in q))
    return [x / norm for x in q]


def _random_rotation(rng):
    u1, u2, u3 = rng.random(), rng.random(), rng.random()
    w = math.sqrt(1 - u1) * math.sin(2 * math.pi * u2)
    x = math.sqrt(1 - u1) * math.cos(2 * math.pi * u2)
    y = math.sqrt(u1) * math.sin(2 * math.pi * u3)
    z = math.sqrt(u1) * math.cos(2 * math.pi * u3)
    m = (
        (w * w + x * x - y * y - z * z, 2 * (x * y - w * z), 2 * (x * z + w * y)),
        (2 * (x * y + w * z), w * w - x * x + y * y - z * z, 2 * (y * z - w * x)),
        (2 * (x * z - w * y), 2 * (y * z + w * x), w * w - x * x - y * y + z * z),
    )
    return m


def _norm(v):
    length = math.sqrt(_dot(v, v))
    return _scale(v, 1 / length) if length > 1e-9 else None


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _legs_guess(targets):
    """Read the frame off the probe's legs: leaves within 5.5 of the start lie on the
    x leg, those 6.2..7.1 away on the y leg (|(6, y, 0)| for y in 1..4)."""
    near = [t for t in targets if 0.3 < math.sqrt(_dot(t, t)) < 5.5]
    if len(near) < 2:
        return None
    x = _norm(tuple(sum(c) for c in zip(*(_norm(t) for t in near))))
    if x is None:
        return None
    middle = [t for t in targets if 6.2 < math.sqrt(_dot(t, t)) < 7.1]
    ys = [_norm(_sub(t, _scale(x, 6.0))) for t in middle]
    ys = [y for y in ys if y is not None]
    if not ys:
        return None
    y = tuple(sum(c) for c in zip(*ys))
    y = _norm(_sub(y, _scale(x, _dot(y, x))))
    if y is None:
        return None
    return (x, y, _cross(x, y))


def fit_frame(probes, start, starts=24, iterations=25):
    """The start frame that puts the probe curve through the probe leaves.

    Returns (frame rows, rms distance of the leaves from the fitted curve)."""
    targets = [_sub(p, start) for p in probes]
    curve = []
    corners = _polyline(PROBE)
    for a, b in zip(corners, corners[1:]):
        for k in range(10):
            curve.append(_add(a, _scale(_sub(b, a), k / 10)))
    curve.append(corners[-1])
    rng = random.Random(0)
    guess = _legs_guess(targets)
    initial = ([guess] if guess else []) + [_random_rotation(rng) for _ in range(starts)]
    best = None
    for number, frame in enumerate(initial):
        if best is not None and best[1] < 0.15 and number > 0:
            break  # the leg reading already fits
        for _ in range(iterations):
            placed = [_apply(c, frame) for c in curve]
            pairs = []
            for t in targets:
                i = min(
                    range(len(placed)),
                    key=lambda k: sum((a - b) ** 2 for a, b in zip(placed[k], t)),
                )
                pairs.append((curve[i], t))
            frame = _horn(pairs)
        placed = [_apply(c, frame) for c in curve]
        error = math.sqrt(
            sum(min(sum((a - b) ** 2 for a, b in zip(p, t)) for p in placed) for t in targets)
            / max(len(targets), 1)
        )
        if best is None or error < best[1]:
            best = (frame, error)
    return best


GOOD_FIT = 0.08  # probe fits are ~0.02..0.06 when every probe leaf is above ground


def _decode(text):
    raw = base64.b64decode(text or "")
    values = struct.unpack(f"<{len(raw) // 4}f", raw)
    return [tuple(values[i : i + 3]) for i in range(0, len(values) - 2, 3)]


def _rotate_between(v, a, b):
    """v turned by the smallest rotation taking unit vector a onto unit vector b."""
    k = _cross(a, b)
    sine = math.sqrt(_dot(k, k))
    if sine < 1e-12:
        return v
    k = _scale(k, 1 / sine)
    cosine = _dot(a, b)
    return _add(
        _add(_scale(v, cosine), _scale(_cross(k, v), sine)),
        _scale(k, _dot(k, v) * (1 - cosine)),
    )


def _spine_frames(graph, generator):
    """(point, frame) along a generator's drawn spine, its start frame carried along
    by parallel transport; None unless its single node carries a HandDrawn spine."""
    nodes = _nodes_of(graph, generator)
    block = nodes[0].find("Extra/HandDrawn") if len(nodes) == 1 else None
    if block is None:
        return None
    local = _decode(block.findtext("TransformedControlPoints"))
    start = _decode(block.findtext("m_vecStartPos"))
    rows = _decode(block.findtext("m_matStart"))
    if len(local) < 4 or not start or len(rows) != 3:
        return None
    points = [_add(start[0], _apply(q, rows)) for q in bezier(local, 400)]
    x, previous = rows[0], _norm(rows[2])
    out = []
    for a, b in zip(points, points[1:]):
        tangent = _norm(_sub(b, a))
        if tangent is None:
            continue
        x = _rotate_between(x, previous, tangent)
        x = _norm(_sub(x, _scale(tangent, _dot(x, tangent)))) or x
        out.append((a, (x, _cross(tangent, x), tangent)))
        previous = tangent
    return out


def _carried_frame(spine, start):
    return min(spine, key=lambda pair: sum((u - v) ** 2 for u, v in zip(pair[0], start)))[1]


def measure_frames(graph, generator_ids):
    """Fit the start frame of each generator from its ``Probe <name>`` leaves.

    Children of one parent share how their frame is rolled against the parent's
    spine frame. A branch whose probe fits badly (its probe hit the ground, as a
    root's does) takes its frame from the best-fitting sibling: the parent's frame
    carried to its own start, rolled like that sibling's."""
    names = {g.findtext("GUID"): g.findtext("Name") for g in graph._generators()}
    by_name = {v: k for k, v in names.items()}
    parents = {link.findtext("TargetGUID"): link.findtext("SourceGUID") for link in graph._links()}
    result = []
    for generator in generator_ids:
        name = names[generator]
        nodes = _nodes_of(graph, generator)
        if len(nodes) != 1 or position(nodes[0]) is None:
            raise GraphError(f"{name}: needs exactly one generated node (save from the Modeler)")
        probe = by_name.get(PROBE_PREFIX + name)
        if probe is None:
            raise GraphError(f"{name}: no child generator named '{PROBE_PREFIX}{name}'")
        leaves = [position(n) for n in _nodes_of(graph, probe)]
        leaves = [p for p in leaves if p is not None]
        if len(leaves) < 8:
            raise GraphError(f"{name}: only {len(leaves)} probe leaves were generated; need 8+")
        start = position(nodes[0])
        frame, error = fit_frame(leaves, start)
        result.append(
            {
                "id": generator,
                "name": name,
                "start": [round(v, 5) for v in start],
                "frame": [[round(v, 6) for v in row] for row in frame],
                "error": round(error, 4),
                "probe_leaves": len(leaves),
                "method": "probe",
            }
        )
    spines = {}
    for entry in result:
        if entry["error"] <= GOOD_FIT:
            continue
        parent = parents.get(entry["id"])
        siblings = [
            e
            for e in result
            if e is not entry and parents.get(e["id"]) == parent and e["error"] <= GOOD_FIT
        ]
        if parent is None or not siblings:
            continue
        if parent not in spines:
            spines[parent] = _spine_frames(graph, parent)
        spine = spines[parent]
        if not spine:
            continue
        best = min(siblings, key=lambda e: e["error"])
        carried = _carried_frame(spine, best["start"])
        x = best["frame"][0]
        roll = math.atan2(_dot(x, carried[1]), _dot(x, carried[0]))
        own = _carried_frame(spine, entry["start"])
        x = _add(_scale(own[0], math.cos(roll)), _scale(own[1], math.sin(roll)))
        frame = (x, _cross(own[2], x), own[2])
        entry["frame"] = [[round(v, 6) for v in row] for row in frame]
        entry["method"] = f"sibling:{best['name']}"
    return result
